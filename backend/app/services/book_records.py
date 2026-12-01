"""
Kolibre-side bookkeeping for a book that is about to stop existing at a given
(library, calibre_book_id) — either deleted outright, or moved to another
library by "copia ed elimina l'originale".

Calibre's own metadata.db knows nothing about reading positions, sessions,
highlights, per-device state or hashes: those live only in app.db, keyed by
(library, calibre_book_id). Whoever removes a book from Calibre therefore has
to say what happens to that half, and there is exactly one right answer per
case — which is why this lives here and not inlined at each call site. It used
to be inlined in books.py's delete_book only, and library_transfer.py (the
move) simply didn't do it: the moved book kept its progress, sessions and
highlights pinned to a source id that no longer resolved, every device holding
it was never told to drop its copy, and the endpoint answered 200.

**La regola, dal 30/11/2026 (Paolo, F1 e F2).** Eliminare un libro toglie
tutto quello che gli appartiene; traslocarlo o accorparlo sposta tutto.
L'eliminazione: le note nel cestino (recuperabili, non vedove), sessioni,
posizioni e letture di pagina via, le impronte del libro nell'elenco di
quelle da ignorare (cosi' un lettore che rimanda il file non lo fa
rinascere: ne' come sessioni orfane, ne' come libro nuovo), e via anche i
dati di servizio (caratteri, copertura, qualita', coppie «sono diversi»,
decisioni sugli appunti di Obsidian). Il trasloco e l'accorpamento: la
copia sul lettore resta se il file di arrivo e' lo stesso (services/
device_moves.py).
"""

from datetime import datetime
from typing import Iterable, Optional, Tuple

from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import models

# Rows keyed by (library, calibre_book_id) that represent work the USER did —
# they follow the book on a move, and are dropped on a real delete.
_READING_MODELS = (
    models.ReadingPosition,
    models.ReadingSession,
    models.StatsHashPairing,
    models.BookHashHistory,
    # Le letture misurate in caratteri (19/11/2026). Stanno qui per la stessa
    # ragione delle sessioni: se accorpando due doppioni le sessioni si
    # spostano e queste no, il libro che resta avrebbe un tempo di lettura e
    # nessuna posizione, e la tabella resterebbe piena di righe che puntano a
    # un libro che non c'e' piu'. Il loro vincolo di unicita' non contiene il
    # libro — e' (dispositivo, genere, istante, pagina) — quindi uno
    # spostamento non puo' scontrarsi, al contrario di `ReadingPosition`.
    models.LetturaDiPagina,
)


def _risolvi_le_posizioni_che_si_scontrano(
    db: Session,
    library: str,
    calibre_book_id: int,
    migrate_to: Tuple[str, int],
) -> int:
    """
    Fa posto, dove due posizioni di lettura finirebbero sulla stessa chiave.

    Gira PRIMA dello spostamento e lascia dietro di se' una situazione in cui
    la `UPDATE` di `release_book` non puo' piu' scontrarsi: per ogni utente
    che ha una posizione su tutti e due i libri resta **una** riga sola, la
    piu' recente per `updated_at`, e sta dalla parte giusta.

    Il perche' della scelta e il difetto che chiude stanno nel docstring di
    `release_book`. Qui le due cose da sapere leggendo:

    * **`user_id` nullo non si scontra.** In SQLite (e nello standard) una
      UNIQUE non vede due NULL come uguali, quindi due posizioni senza utente
      possono convivere e non vanno toccate — toccarle vorrebbe dire
      inventare uno scontro che il database non ha.
    * **Non committa**, come tutto il resto qui dentro: siamo dentro la
      transazione di chi accorpa o sposta.

    Torna quante righe ha risolto, per il registro di chi chiama.
    """
    lib_a, id_a = migrate_to
    risolte = 0

    in_arrivo = db.query(models.ReadingPosition).filter(
        models.ReadingPosition.library == library,
        models.ReadingPosition.calibre_book_id == calibre_book_id,
        models.ReadingPosition.user_id.isnot(None),
    ).all()

    for riga in in_arrivo:
        gia_la = db.query(models.ReadingPosition).filter(
            models.ReadingPosition.library == lib_a,
            models.ReadingPosition.calibre_book_id == id_a,
            models.ReadingPosition.user_id == riga.user_id,
        ).first()
        if gia_la is None or gia_la.id == riga.id:
            continue

        # `updated_at` puo' essere nullo su righe antiche (la colonna ha un
        # default, non un NOT NULL): una data che non c'e' perde, perche'
        # «non so quando» non puo' battere «so quando».
        quando_arriva = riga.updated_at
        quando_c_era = gia_la.updated_at
        arriva_piu_nuova = (
            quando_arriva is not None
            and (quando_c_era is None or quando_arriva > quando_c_era)
        )

        if arriva_piu_nuova:
            # La riga che era sul libro da tenere si toglie, e quella in
            # arrivo le prende il posto con lo spostamento di `release_book`.
            db.delete(gia_la)
        else:
            db.delete(riga)
        risolte += 1

    if risolte:
        db.flush()
    return risolte


def _hashes_of(db: Session, library: str, calibre_book_id: int, fmt: Optional[str] = None) -> set:
    """Tutte le impronte che hanno descritto questo libro (o questo suo
    formato): la viva, lo storico, e quelle misurate sui lettori alla
    consegna — un lettore manda le sue statistiche con l'impronta della SUA
    copia, che puo' essere una di quelle vecchie."""
    out = set()
    for model in (models.BookHash, models.BookHashHistory):
        q = db.query(model.file_hash).filter(
            model.library == library, model.calibre_book_id == calibre_book_id)
        if fmt:
            q = q.filter(model.format == fmt)
        out |= {h for (h,) in q.all() if h}
    q = db.query(models.DeviceBook.delivery_hash).filter(
        models.DeviceBook.library == library, models.DeviceBook.calibre_book_id == calibre_book_id)
    if fmt:
        q = q.filter(models.DeviceBook.format == fmt)
    out |= {h for (h,) in q.all() if h}
    return out


def ignore_hashes_of_deleted_book(db: Session, hashes: Iterable[str], library: str,
                                  calibre_book_id: int, title: Optional[str] = None,
                                  fmt: Optional[str] = None) -> int:
    """
    Le impronte di un libro eliminato: le sue statistiche si tolgono dai
    lettori. Torna quante impronte sono entrate negli ordini.

    Fino al 30/11/2026 andavano in `stats_hash_discards` (ragione
    `DISCARD_BOOK_DELETED`), per sempre. Dal 01/12 (D3, strada d4) nasce un
    ordine per ogni lettore, che dura finche' il lettore non ha tolto quelle
    righe o per 60 giorni: vedi services/stats_purges.py. La regola di prima
    resta: **mai un'impronta che descrive anche un altro libro**, e le
    sessioni orfane gia' arrivate con quelle impronte si tolgono.
    """
    from . import stats_purges
    return stats_purges.queue_for_deleted_book(db, hashes, library, calibre_book_id, title, fmt)


def _archive_hashes_on_target(db: Session, library: str, calibre_book_id: int,
                              migrate_to: Tuple[str, int]) -> None:
    """
    Le impronte vive del libro che se ne va diventano storico del libro che
    resta. Un lettore che ha la copia di partenza (tenuta col trasloco, F2,
    o semplicemente mai rimossa) continua a mandare statistiche, posizioni e
    note con quell'impronta: senza questo non risolverebbe piu' a niente, e
    il conflitto «capitoli uguali» non saprebbe di che capitoli e' la copia.
    """
    lib_a, id_a = migrate_to
    for live in db.query(models.BookHash).filter(
        models.BookHash.library == library,
        models.BookHash.calibre_book_id == calibre_book_id,
    ).all():
        if not live.file_hash:
            continue
        if db.query(models.BookHash.id).filter(
            models.BookHash.library == lib_a, models.BookHash.calibre_book_id == id_a,
            models.BookHash.file_hash == live.file_hash,
        ).first():
            continue
        if db.query(models.BookHashHistory.id).filter(
            models.BookHashHistory.library == lib_a, models.BookHashHistory.calibre_book_id == id_a,
            models.BookHashHistory.format == live.format,
            models.BookHashHistory.file_hash == live.file_hash,
        ).first():
            continue
        db.add(models.BookHashHistory(
            library=lib_a, calibre_book_id=id_a, format=live.format,
            file_hash=live.file_hash, chapter_fingerprint=live.chapter_fingerprint,
        ))
    db.flush()


def _drop_service_rows(db: Session, library: str, calibre_book_id: int) -> dict:
    """
    I dati di servizio di un libro eliminato (F1): niente che una persona
    abbia scritto, tutto ricalcolabile o privo di senso senza il libro. Con
    un id che Calibre riassegna, resterebbero numeri di un altro libro.
    """
    counts = {}
    for name, model in (("text_stats", models.BookTextStats),
                        ("coverage", models.BookReadingCoverage),
                        ("quality", models.QualitaLibro),
                        ("alignment_queue", models.EpubDaAllineare),
                        ("rejected_suggestions", models.SuggerimentoRifiutato),
                        ("notes_decisions_book", models.DecisioneDiAppunti)):
        counts[name] = db.query(model).filter(
            model.library == library, model.calibre_book_id == calibre_book_id,
        ).delete(synchronize_session=False)
    counts["distinct_pairs"] = db.query(models.DuplicatiDistinti).filter(or_(
        (models.DuplicatiDistinti.library_a == library) & (models.DuplicatiDistinti.book_a == calibre_book_id),
        (models.DuplicatiDistinti.library_b == library) & (models.DuplicatiDistinti.book_b == calibre_book_id),
    )).delete(synchronize_session=False)
    # Le decisioni sulle singole note (i conflitti con Obsidian): le note
    # vanno nel cestino, e una decisione su una nota cestinata non ha piu'
    # niente da decidere. Se la nota torna dal cestino, il conflitto si
    # ripresenta e si decide di nuovo.
    durevoli = [d for (d,) in db.query(models.Highlight.id_durevole).filter(
        models.Highlight.library == library,
        models.Highlight.calibre_book_id == calibre_book_id,
        models.Highlight.id_durevole.isnot(None),
    ).all()]
    counts["notes_decisions"] = db.query(models.DecisioneDiNota).filter(
        models.DecisioneDiNota.id_durevole.in_(durevoli),
    ).delete(synchronize_session=False) if durevoli else 0
    return counts


#: Gli stati in cui il file e' sul lettore (per i conti dell'avviso).
_ON_DEVICE = ("synced", "pending_delete", "delete_declined", "pending_replace", "pending_move")


def deletion_impact(db: Session, library: str, ids: Iterable[int]) -> dict:
    """
    Che cosa sparisce eliminando questi libri, per la finestra di conferma
    (F1): note (andranno nel cestino), sessioni di lettura, posizioni,
    dispositivi che hanno il file. Un conto per libro e il totale; i
    dispositivi nel totale sono distinti (un lettore con tre dei libri conta
    uno).
    """
    ids = sorted({int(i) for i in ids})
    per_book = {i: {"notes": 0, "sessions": 0, "positions": 0, "devices": 0} for i in ids}
    if not ids:
        return {"books": {}, "totals": {"notes": 0, "sessions": 0, "positions": 0, "devices": 0}}
    from sqlalchemy import func

    for key, model, extra in (
        ("notes", models.Highlight, models.Highlight.deleted_at.is_(None)),
        ("sessions", models.ReadingSession, None),
        ("positions", models.ReadingPosition, None),
    ):
        q = db.query(model.calibre_book_id, func.count(model.id)).filter(
            model.library == library, model.calibre_book_id.in_(ids))
        if extra is not None:
            q = q.filter(extra)
        for book_id, n in q.group_by(model.calibre_book_id).all():
            per_book[book_id][key] = n
    devices_all = set()
    for book_id, device_id in db.query(models.DeviceBook.calibre_book_id, models.DeviceBook.device_id).filter(
        models.DeviceBook.library == library, models.DeviceBook.calibre_book_id.in_(ids),
        models.DeviceBook.status.in_(_ON_DEVICE),
    ).distinct().all():
        per_book[book_id]["devices"] += 1
        devices_all.add(device_id)
    totals = {k: sum(b[k] for b in per_book.values()) for k in ("notes", "sessions", "positions")}
    totals["devices"] = len(devices_all)
    return {"books": {str(i): v for i, v in per_book.items()}, "totals": totals}


def release_format(db: Session, library: str, calibre_book_id: int, fmt: str,
                   title: Optional[str] = None) -> dict:
    """
    Un formato tolto dal libro (F1): la sua impronta (viva e storico) va
    fra quelle da ignorare, e le copie di quel formato sui lettori si
    tolgono, forzate come per l'eliminazione del libro intero — il file non
    esiste piu' sul server. Le letture restano: sono del libro, non del
    formato. Non fa commit.
    """
    fmt = (fmt or "").upper()
    hashes = _hashes_of(db, library, calibre_book_id, fmt)
    for model in (models.BookHash, models.BookHashHistory):
        db.query(model).filter(
            model.library == library, model.calibre_book_id == calibre_book_id, model.format == fmt,
        ).delete(synchronize_session=False)
    ignored = ignore_hashes_of_deleted_book(db, hashes, library, calibre_book_id, title, fmt)
    devices = db.query(models.DeviceBook).filter(
        models.DeviceBook.library == library,
        models.DeviceBook.calibre_book_id == calibre_book_id,
        models.DeviceBook.format == fmt,
    ).update({"status": "pending_delete", "last_error": None, "removal_forced": True},
             synchronize_session=False)
    return {"hashes_purged": ignored, "device_copies": devices}


def release_book(
    db: Session,
    library: str,
    calibre_book_id: int,
    migrate_to: Optional[Tuple[str, int]] = None,
    title: Optional[str] = None,
) -> dict:
    """
    Detaches every app.db row from (library, calibre_book_id). Does NOT commit —
    the caller decides when, so this can join an existing transaction.

    Torna i conti di quello che ha fatto (per il registro, e per sapere se
    le statistiche vanno rifatte). `title` e' il titolo del libro, letto da
    chi chiama PRIMA di cancellarlo da Calibre: finisce accanto alle
    impronte ignorate, per dire a un lettore che rimanda il file di quale
    libro si tratta.

    migrate_to=(target_library, target_book_id): the book still exists, just
    somewhere else, so reading data is repointed instead of dropped.

    **Lo scontro di due posizioni di lettura, e perche' non era un'ipotesi.**
    Fino al 19/11/2026 qui c'era scritto che lo spostamento era al sicuro
    dagli scontri «perche' l'id di arrivo e' appena stato creato dalla copia
    che precede la cancellazione». Vero per lo spostamento di un libro fra
    biblioteche — falso per l'**accorpamento dei doppioni**
    (`duplicates.accorpa`), dove il libro da tenere esiste da sempre e puo'
    essere stato letto. `ReadingPosition` ha una UNIQUE su
    `(user_id, library, calibre_book_id)`: due libri letti dallo stesso
    utente e la `UPDATE` si schiantava, con un 500 e la transazione
    dell'accorpamento a meta'. Trovato il 19/11/2026 da una prova che era
    diventata capace di vederlo (vedi sotto).

    **Chi vince.** La riga con `updated_at` piu' recente, che non e' una
    regola inventata qui: e' la regola che `ReadingPosition` ha gia' scritta
    addosso — «l'ultimo che scrive, per orologio, si prende il posto di
    quella corrente». Quindi se la posizione del libro assorbito e' piu'
    nuova prende il posto di quella del libro tenuto, e se e' piu' vecchia
    si butta. In entrambi i casi **la posizione piu' avanti nel tempo
    sopravvive**, che e' quella che descrive dove la persona sta leggendo.

    **Perche' una prova lo ha visto solo adesso.** Perche' prima di quel
    giorno Kolibre riscriveva ogni EPUB per incorporarci il conteggio
    pagine, e questo rendeva un libro **diverso dalla propria copia byte per
    byte**: l'accorpamento automatico dei file identici, che e' la strada da
    cui si arriva qui, non scattava mai sulla coppia che avrebbe fatto
    scontrare le due posizioni. Spenta l'incorporazione (19/11/2026, poi
    tolta del tutto il 24/11), i doppioni sono tornati davvero identici e
    il difetto e' venuto fuori al primo giro.

    **Le note, sull'eliminazione.** Fino al 30/11/2026 restavano appese al
    libro che non c'era piu' («vedove», per non distruggere testo scritto da
    una persona). Paolo, F1: vanno nel CESTINO (`deleted_at`), da dove si
    recuperano — non si perdono, e non restano in giro come se il libro ci
    fosse. Sul trasloco migrano, come sempre.

    **Le copie sui lettori, sul trasloco** (F2): quelle il cui file e'
    uguale a quello di arrivo restano sul lettore e cambiano solo nome
    (services/device_moves.py); le altre vanno in rimozione come prima.
    """
    now = datetime.utcnow()
    summary = {"moved_device_copies": 0}
    deleted_hashes = set()
    if migrate_to:
        _risolvi_le_posizioni_che_si_scontrano(
            db, library, calibre_book_id, migrate_to)
        # Prima di tutto il resto: le impronte del libro di partenza servono
        # a riconoscere i capitoli delle copie sui lettori.
        from . import device_moves
        summary["moved_device_copies"] = len(
            device_moves.plan_for_release(db, library, calibre_book_id, migrate_to))
        _archive_hashes_on_target(db, library, calibre_book_id, migrate_to)
    else:
        deleted_hashes = _hashes_of(db, library, calibre_book_id)

    for model in _READING_MODELS:
        q = db.query(model).filter(
            model.library == library, model.calibre_book_id == calibre_book_id
        )
        if migrate_to:
            q.update(
                {"library": migrate_to[0], "calibre_book_id": migrate_to[1]},
                synchronize_session=False,
            )
        else:
            summary[model.__tablename__] = q.delete(synchronize_session=False)

    highlights = db.query(models.Highlight).filter(
        models.Highlight.library == library,
        models.Highlight.calibre_book_id == calibre_book_id,
    )
    if migrate_to:
        highlights.update(
            {"library": migrate_to[0], "calibre_book_id": migrate_to[1]},
            synchronize_session=False,
        )
    else:
        # Le decisioni sulle note si leggono PRIMA di cestinarle: dopo,
        # sono ancora li', ma la regola e' una sola (vedi _drop_service_rows).
        summary.update(_drop_service_rows(db, library, calibre_book_id))
        summary["notes_trashed"] = highlights.filter(
            models.Highlight.deleted_at.is_(None),
        ).update({"deleted_at": now}, synchronize_session=False)

    # The live hash always goes: it points at a file under the OLD library
    # path. On a move the target book got its own BookHash when its copy was
    # written (library_transfer's upsert_book_hash), so there is nothing to
    # carry over — and leaving this row would make the same hash resolve to
    # two books, one of which is gone.
    db.query(models.BookHash).filter(
        models.BookHash.library == library,
        models.BookHash.calibre_book_id == calibre_book_id,
    ).delete(synchronize_session=False)
    if not migrate_to:
        # DOPO aver tolto le impronte del libro: il controllo «quest'impronta
        # descrive anche un altro libro?» non deve trovare il libro stesso.
        summary["hashes_purged"] = ignore_hashes_of_deleted_book(
            db, deleted_hashes, library, calibre_book_id, title)

    # 'pending_delete' rather than a row deletion, in both cases: it's what
    # makes _build_removes tell every device holding this book to remove its
    # local copy on the next sync (same status the manual "Elimina da
    # dispositivo" action queues). On a move the device re-downloads the
    # book under its new library, which is the correct end state.
    #
    # Forzata solo quando il libro e' eliminato davvero (Paolo, 26/11/2026):
    # un libro che non esiste piu' non puo' restare su un lettore, qualunque
    # sia la sua regola di rimozione. Il trasloco e l'accorpamento (c'e'
    # `migrate_to`) seguono la regola del dispositivo.
    db.query(models.DeviceBook).filter(
        models.DeviceBook.library == library,
        models.DeviceBook.calibre_book_id == calibre_book_id,
    ).update({"status": "pending_delete", "last_error": None,
              "removal_forced": migrate_to is None}, synchronize_session=False)

    flagged = db.query(models.DeviceFlaggedBook).filter(
        models.DeviceFlaggedBook.candidate_library == library,
        models.DeviceFlaggedBook.candidate_calibre_book_id == calibre_book_id,
    )
    if migrate_to:
        flagged.update(
            {"candidate_library": migrate_to[0], "candidate_calibre_book_id": migrate_to[1]},
            synchronize_session=False,
        )
    else:
        flagged.update({
            "candidate_library": None,
            "candidate_calibre_book_id": None,
            "candidate_title": None,
            "candidate_author": None,
        }, synchronize_session=False)
    return summary
