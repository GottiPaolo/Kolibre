"""
Kolibre-side bookkeeping for a book that is about to stop existing — either
deleted outright, or moved to another library by "copia ed elimina
l'originale", or merged into its duplicate.

Calibre's own metadata.db knows nothing about reading positions, sessions,
highlights, per-device state or hashes: those live only in app.db, keyed by
the book. Whoever removes a book from Calibre therefore has
to say what happens to that half, and there is exactly one right answer per
case — which is why this lives here and not inlined at each call site. It used
to be inlined in books.py's delete_book only, and library_transfer.py (the
move) simply didn't do it: the moved book kept its progress, sessions and
highlights pinned to a source id that no longer resolved, every device holding
it was never told to drop its copy, and the endpoint answered 200.

**La regola, dal 30/11/2026 (F1 e F2).** Eliminare un libro toglie
tutto quello che gli appartiene; traslocarlo o accorparlo sposta tutto.
L'eliminazione: le note nel cestino (recuperabili, non vedove), sessioni,
posizioni e letture di pagina via, le impronte del libro nell'elenco di
quelle da ignorare (cosi' un lettore che rimanda il file non lo fa
rinascere: ne' come sessioni orfane, ne' come libro nuovo), e via anche i
dati di servizio (caratteri, copertura, qualita', coppie «sono diversi»,
decisioni sugli appunti di Obsidian). Il trasloco e l'accorpamento: la
copia sul lettore resta se il file di arrivo e' lo stesso (services/
device_moves.py).

**Il libro e' `books.id`** (cambio dell'id, blocco D-base, 03/12/2026).
Fino alla migrazione 30 ogni funzione qui riceveva (biblioteca, numero di
Calibre) e il trasloco diceva dove andava con un'altra coppia; ora
ricevono l'id del libro, e il trasloco l'id del libro di arrivo. Qui sta
anche `library_of`: la cartella della biblioteca di un libro, per chi ne ha
ancora bisogno (aprire la porta del catalogo, il nome di una copia sul
lettore), cosi' nessuno rifa' la join per conto suo.
"""

from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import models
from ..catalog.models import Book, LiveBook
from . import fingerprints


def library_of(db: Session, book_id, anche_nel_cestino: bool = False) -> Optional[str]:
    """La cartella della biblioteca del libro, o None se il libro non c'e'.
    Un libro nel cestino vale «non c'e'», salvo con `anche_nel_cestino`
    (il cestino stesso, gli ordini della cancellazione vera)."""
    if book_id is None:
        return None
    libro = Book if anche_nel_cestino else LiveBook  # anche-nel-cestino: solo se chi chiama lo chiede
    # Con `anche_nel_cestino` anche la biblioteca puo' essere nel cestino (Q16).
    biblioteca = models.Library if anche_nel_cestino else models.LiveLibrary  # anche-nel-cestino: solo se chi chiama lo chiede
    return (db.query(biblioteca.folder_name)
            .join(libro, libro.library_id == biblioteca.id)
            .filter(libro.id == book_id).scalar())


def libraries_of(db: Session, book_ids: Iterable[int], anche_nel_cestino: bool = False) -> dict:
    """{id del libro: cartella della sua biblioteca}, per tanti libri in una
    query (a blocchi di 500). I libri che non ci sono mancano dal risultato,
    e cosi' quelli nel cestino, salvo con `anche_nel_cestino`."""
    ids = sorted({int(b) for b in book_ids if b is not None})
    libro = Book if anche_nel_cestino else LiveBook  # anche-nel-cestino: solo se chi chiama lo chiede
    biblioteca = models.Library if anche_nel_cestino else models.LiveLibrary  # anche-nel-cestino: solo se chi chiama lo chiede
    out = {}
    for i in range(0, len(ids), 500):
        out.update(db.query(libro.id, biblioteca.folder_name)
                   .join(biblioteca, biblioteca.id == libro.library_id)
                   .filter(libro.id.in_(ids[i:i + 500])).all())
    return out


def schede_brevi(db: Session, book_ids: Iterable[int]) -> dict:
    """
    {id del libro: {"library", "title", "author", "formats"}} letti dal
    CATALOGO, per tanti libri insieme (a blocchi di 500). I libri che non ci
    sono, o nel cestino, mancano.

    **Perche' esiste** (04/12/2026, trovato dalle fotografie). Le note, la loro
    esportazione per Obsidian e le copie sui lettori prendevano titolo,
    autore, formati E biblioteca aprendo la cartella di Calibre di ogni
    biblioteca (`CalibreLibrary(...).list_books()`): se la cartella non si
    apriva, il libro restava senza biblioteca, e la chiave del frontmatter di
    Obsidian diventava «/<id>». Dalla 2.0 tutti questi dati stanno nel
    catalogo: si leggono da li', e la cartella non serve.
    """
    from ..calibre.functions import authors_to_string
    from ..catalog.models import Author, BookAuthor, BookFile
    ids = sorted({int(b) for b in book_ids if b is not None})
    out = {}
    for i in range(0, len(ids), 500):
        pezzo = ids[i:i + 500]
        for book_id, titolo, cartella in (db.query(LiveBook.id, LiveBook.title, models.LiveLibrary.folder_name)
                                          .join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
                                          .filter(LiveBook.id.in_(pezzo)).all()):
            out[book_id] = {"library": cartella, "title": titolo, "author": None, "formats": []}
        autori = {}
        for book_id, nome in (db.query(BookAuthor.book_id, Author.name)
                              .join(Author, Author.id == BookAuthor.author_id)
                              .filter(BookAuthor.book_id.in_(pezzo))
                              .order_by(BookAuthor.book_id, BookAuthor.position).all()):
            autori.setdefault(book_id, []).append(nome)
        for book_id, nomi in autori.items():
            if book_id in out:
                out[book_id]["author"] = authors_to_string(nomi)
        # Gli stessi valori e lo stesso ordine della porta (door_reads,
        # `formats`): per id del file.
        for book_id, fmt in (db.query(BookFile.book_id, BookFile.format)
                             .filter(BookFile.book_id.in_(pezzo)).order_by(BookFile.id).all()):
            if book_id in out:
                out[book_id]["formats"].append(fmt)
    return out


# Rows keyed by the book that represent work the USER did —
# they follow the book on a move, and are dropped on a real delete.
_READING_MODELS = (
    models.ReadingPosition,
    models.ReadingSession,
    # Qui c'era `StatsHashPairing` (l'accoppiamento a mano di un'impronta):
    # tolto col blocco C6 (N2). Gli accoppiamenti sono impronte storiche
    # del libro, e su un trasloco le porta `_archive_hashes_on_target`.
    # Le righe di lettura (19/11/2026; dalla T1 delle statistiche
    # `righe_di_lettura`). Stanno qui per la stessa ragione delle sessioni:
    # se accorpando due doppioni le sessioni si spostano e queste no, il
    # libro che resta avrebbe un tempo di lettura e nessuna posizione, e la
    # tabella resterebbe piena di righe che puntano a un libro che non c'e'
    # piu'. Le loro chiavi uniche non contengono il libro — (fonte, n), e
    # (fonte, origine, tipo, istante, pagina) senza n — quindi uno
    # spostamento non puo' scontrarsi, al contrario di `ReadingPosition`.
    models.RigaDiLettura,
)


def _risolvi_le_posizioni_che_si_scontrano(db: Session, book_id: int, migrate_to: int) -> int:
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
    risolte = 0

    in_arrivo = db.query(models.ReadingPosition).filter(
        models.ReadingPosition.book_id == book_id,
        models.ReadingPosition.user_id.isnot(None),
    ).all()

    for riga in in_arrivo:
        gia_la = db.query(models.ReadingPosition).filter(
            models.ReadingPosition.book_id == migrate_to,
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

        # Quella che perde non si butta piu' (tappa 1b del piano API): si
        # conserva in `superseded_reading_positions`, sul libro che resta.
        if arriva_piu_nuova:
            # La riga che era sul libro da tenere si toglie, e quella in
            # arrivo le prende il posto con lo spostamento di `release_book`.
            _conserva(db, gia_la, migrate_to)
            db.delete(gia_la)
        else:
            _conserva(db, riga, migrate_to)
            db.delete(riga)
        risolte += 1

    if risolte:
        db.flush()
    return risolte


def _conserva(db: Session, posizione, migrate_to: int) -> None:
    """La posizione che perde lo scontro, com'era, nel posto delle
    conservate (models.SupersededReadingPosition)."""
    db.add(models.SupersededReadingPosition(
        user_id=posizione.user_id, book_id=migrate_to, from_book_id=posizione.book_id,
        device_id=posizione.device_id, device_name=posizione.device_name,
        percentage=posizione.percentage, progress=posizione.progress,
        coverage_percent=posizione.coverage_percent, stato_lettura=posizione.stato_lettura,
        stato_dichiarato_il=posizione.stato_dichiarato_il, updated_at=posizione.updated_at,
    ))


def _hashes_of(db: Session, book_id: int, fmt: Optional[str] = None) -> set:
    """Tutte le impronte che hanno descritto questo libro (o questo suo
    formato): la viva, lo storico, e quelle misurate sui lettori alla
    consegna — un lettore manda le sue statistiche con l'impronta della SUA
    copia, che puo' essere una di quelle vecchie."""
    out = fingerprints.hashes_of(db, book_id, fmt)
    q = db.query(models.DeviceBook.delivery_hash).filter(models.DeviceBook.book_id == book_id)
    if fmt:
        q = q.filter(models.DeviceBook.format == fmt)
    out |= {h for (h,) in q.all() if h}
    return out


def ignore_hashes_of_deleted_book(db: Session, hashes: Iterable[str], book_id: int,
                                  title: Optional[str] = None, fmt: Optional[str] = None) -> int:
    """
    Le impronte di un libro eliminato: le sue statistiche si tolgono dai
    lettori. Torna quante impronte sono entrate negli ordini.

    Fino al 30/11/2026 andavano in `stats_hash_discards` (ragione
    `DISCARD_BOOK_DELETED`), per sempre. Dal 01/12 (D3, strada d4) nasce un
    ordine per ogni lettore, che dura finche' il lettore non ha tolto quelle
    righe o per 60 giorni: vedi services/stats_purges.py. La regola di prima
    resta: **mai un'impronta che descrive anche un altro libro**.
    """
    from . import stats_purges
    return stats_purges.queue_for_deleted_book(db, hashes, book_id, title, fmt)


def _archive_hashes_on_target(db: Session, book_id: int, migrate_to: int) -> None:
    """
    Le impronte del libro che se ne va (vive e storiche) diventano storiche
    del libro che resta, e il libro di partenza non ne ha piu'. Un lettore
    che ha la copia di partenza (tenuta col trasloco, F2, o semplicemente
    mai rimossa) continua a mandare statistiche, posizioni e note con
    quell'impronta: senza questo non risolverebbe piu' a niente, e il
    conflitto «capitoli uguali» non saprebbe di che capitoli e' la copia.
    Il lavoro sta in services/fingerprints.py (`hand_over`).
    """
    fingerprints.hand_over(db, book_id, migrate_to)


def _drop_service_rows(db: Session, book_id: int) -> dict:
    """
    I dati di servizio di un libro eliminato (F1): niente che una persona
    abbia scritto, tutto ricalcolabile o privo di senso senza il libro. Con
    un id che Calibre riassegna, resterebbero numeri di un altro libro.
    (Dalla 2.0 la cascata li toglierebbe comunque con il libro; qui si
    tolgono prima, per contarli.)
    """
    counts = {}
    for name, model in (("text_stats", models.BookTextStats),
                        ("coverage", models.BookReadingCoverage),
                        ("quality", models.QualitaLibro),
                        ("alignment_queue", models.EpubDaAllineare),
                        ("rejected_suggestions", models.SuggerimentoRifiutato),
                        ("notes_decisions_book", models.DecisioneDiAppunti)):
        counts[name] = db.query(model).filter(model.book_id == book_id).delete(synchronize_session=False)
    counts["distinct_pairs"] = db.query(models.DuplicatiDistinti).filter(or_(
        models.DuplicatiDistinti.book_a == book_id, models.DuplicatiDistinti.book_b == book_id,
    )).delete(synchronize_session=False)
    # Le decisioni sulle singole note (i conflitti con Obsidian): le note
    # vanno nel cestino, e una decisione su una nota cestinata non ha piu'
    # niente da decidere. Se la nota torna dal cestino, il conflitto si
    # ripresenta e si decide di nuovo.
    durevoli = [d for (d,) in db.query(models.Highlight.id_durevole).filter(
        models.Highlight.book_id == book_id,
        models.Highlight.id_durevole.isnot(None),
    ).all()]
    counts["notes_decisions"] = db.query(models.DecisioneDiNota).filter(
        models.DecisioneDiNota.id_durevole.in_(durevoli),
    ).delete(synchronize_session=False) if durevoli else 0
    return counts


#: Gli stati in cui il file e' sul lettore (per i conti dell'avviso).
_ON_DEVICE = ("synced", "pending_delete", "delete_declined", "pending_move")


#: I conti del riepilogo, nell'ordine in cui escono.
IMPACT_KEYS = ("notes", "sessions", "positions", "coverage", "page_reads", "devices")

#: I due momenti dell'eliminazione (cestino dei libri, D10, piano 8.9).
IMPACT_MODES = ("trash", "forever")


def _impact_explanation(mode: str, totals: dict, books: int) -> str:
    """La frase del riepilogo: che cosa succede, che cambia fra i due momenti.
    In inglese come ogni testo del server; la finestra la puo' rifare dai conti."""
    if mode == "trash":
        return ("Moved to the trash for 30 days. It is removed from devices right away; "
                "reading data and notes stay, and come back if you restore it.")
    pezzi = [f"{totals['notes']} notes", f"{totals['sessions']} reading sessions",
             f"{totals['positions']} reading positions", f"{totals['coverage']} coverage maps",
             f"{totals['page_reads']} page reads"]
    chi = "These books are" if books != 1 else "This book is"
    return (f"{chi} deleted for good, with the files: {', '.join(pezzi)}. "
            "Devices that had it are told to remove its reading statistics.")


def deletion_impact(db: Session, ids: Iterable[int], mode: str = "trash") -> dict:
    """
    Che cosa sparisce eliminando questi libri, per la finestra di conferma
    (F1; due versioni col cestino dei libri, D10). Un conto per libro e il
    totale: note (quelle non nel cestino delle note), sessioni, posizioni,
    mappe di copertura, letture di pagina, dispositivi; i dispositivi nel
    totale sono distinti (un lettore con tre dei libri conta uno), e sono
    quelli che hanno il file a bordo o lo avevano quando il libro e' andato
    nel cestino. Gli `ids` sono `books.id`.

    `mode`: "trash" (mettere nel cestino: niente si perde, i conti dicono
    che cosa si nasconde) o "forever" (la cancellazione vera: i conti dicono
    che cosa sparisce). `explanation` e' la frase che lo dice. I conti non
    leggono il catalogo: valgono anche per un libro nel cestino.
    """
    if mode not in IMPACT_MODES:
        raise ValueError(f"Unknown deletion mode: {mode!r}")
    ids = sorted({int(i) for i in ids})
    per_book = {i: {k: 0 for k in IMPACT_KEYS} for i in ids}
    if not ids:
        vuoti = {k: 0 for k in IMPACT_KEYS}
        return {"mode": mode, "books": {}, "totals": vuoti,
                "explanation": _impact_explanation(mode, vuoti, 0)}
    from sqlalchemy import func

    for key, model, extra in (
        ("notes", models.Highlight, models.Highlight.deleted_at.is_(None)),
        ("sessions", models.ReadingSession, None),
        ("positions", models.ReadingPosition, None),
        ("coverage", models.BookReadingCoverage, None),
        ("page_reads", models.RigaDiLettura, None),
    ):
        q = db.query(model.book_id, func.count()).filter(model.book_id.in_(ids))
        if extra is not None:
            q = q.filter(extra)
        for book_id, n in q.group_by(model.book_id).all():
            per_book[book_id][key] = n
    per_device = {i: set() for i in ids}
    for book_id, device_id in db.query(models.DeviceBook.book_id, models.DeviceBook.device_id).filter(
        models.DeviceBook.book_id.in_(ids),
        models.DeviceBook.status.in_(_ON_DEVICE),
    ).distinct().all():
        per_device[book_id].add(device_id)
    for book_id, device_id in db.query(models.TrashedBookCopy.book_id, models.TrashedBookCopy.device_id).filter(
            models.TrashedBookCopy.book_id.in_(ids)).distinct().all():
        per_device[book_id].add(device_id)
    for book_id, devs in per_device.items():
        per_book[book_id]["devices"] = len(devs)
    totals = {k: sum(b[k] for b in per_book.values()) for k in IMPACT_KEYS if k != "devices"}
    totals["devices"] = len(set().union(*per_device.values()))
    return {"mode": mode, "books": {str(i): v for i, v in per_book.items()}, "totals": totals,
            "explanation": _impact_explanation(mode, totals, len(ids))}


def release_format(db: Session, book_id: int, fmt: str, title: Optional[str] = None) -> dict:
    """
    Un formato tolto dal libro (F1): la sua impronta (viva e storico) va
    fra quelle da ignorare, e le copie di quel formato sui lettori si
    tolgono, forzate come per l'eliminazione del libro intero — il file non
    esiste piu' sul server. Le letture restano: sono del libro, non del
    formato. Non fa commit.
    """
    fmt = (fmt or "").upper()
    hashes = _hashes_of(db, book_id, fmt)
    fingerprints.drop(db, book_id, fmt)
    ignored = ignore_hashes_of_deleted_book(db, hashes, book_id, title, fmt)
    devices = db.query(models.DeviceBook).filter(
        models.DeviceBook.book_id == book_id,
        models.DeviceBook.format == fmt,
    ).update({"status": "pending_delete", "last_error": None, "removal_forced": True},
             synchronize_session=False)
    return {"hashes_purged": ignored, "device_copies": devices}


def release_book(
    db: Session,
    book_id: int,
    migrate_to: Optional[int] = None,
    title: Optional[str] = None,
) -> dict:
    """
    Detaches every app.db row from the book (`books.id`). Does NOT commit —
    the caller decides when, so this can join an existing transaction.

    Torna i conti di quello che ha fatto (per il registro, e per sapere se
    le statistiche vanno rifatte). `title` e' il titolo del libro, letto da
    chi chiama PRIMA di cancellarlo da Calibre: finisce accanto alle
    impronte ignorate, per dire a un lettore che rimanda il file di quale
    libro si tratta.

    migrate_to=target_book_id (`books.id` of the book that stays): the book
    still exists, just somewhere else, so reading data is repointed instead
    of dropped.

    **Lo scontro di due posizioni di lettura, e perche' non era un'ipotesi.**
    Fino al 19/11/2026 qui c'era scritto che lo spostamento era al sicuro
    dagli scontri «perche' l'id di arrivo e' appena stato creato dalla copia
    che precede la cancellazione». Vero per lo spostamento di un libro fra
    biblioteche — falso per l'**accorpamento dei doppioni**
    (`duplicates.accorpa`), dove il libro da tenere esiste da sempre e puo'
    essere stato letto. `ReadingPosition` ha una UNIQUE su
    `(user_id, book_id)`: due libri letti dallo stesso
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
    una persona). Dal 30/11 (F1) vanno nel CESTINO (`deleted_at`), da dove si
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
        conservate = _risolvi_le_posizioni_che_si_scontrano(db, book_id, migrate_to)
        # La verifica di note e letture sul libro che resta (tappa 1b):
        # un lavoro della coda, nella transazione di chi accorpa o sposta.
        from . import placements
        placements.verify_later(db, migrate_to, from_book_id=book_id, positions_kept=conservate)
        # «Letto» per persona (6.9) segue il libro che resta.
        from . import user_books
        user_books.hand_over(db, book_id, migrate_to)
        # Prima di tutto il resto: le impronte del libro di partenza servono
        # a riconoscere i capitoli delle copie sui lettori.
        from . import device_moves
        summary["moved_device_copies"] = len(
            device_moves.plan_for_release(db, book_id, migrate_to))
        _archive_hashes_on_target(db, book_id, migrate_to)
    else:
        deleted_hashes = _hashes_of(db, book_id)

    for model in _READING_MODELS:
        q = db.query(model).filter(model.book_id == book_id)
        if migrate_to:
            q.update({"book_id": migrate_to}, synchronize_session=False)
        else:
            summary[model.__tablename__] = q.delete(synchronize_session=False)

    highlights = db.query(models.Highlight).filter(models.Highlight.book_id == book_id)
    if migrate_to:
        highlights.update({"book_id": migrate_to}, synchronize_session=False)
    else:
        # Le decisioni sulle note si leggono PRIMA di cestinarle: dopo,
        # sono ancora li', ma la regola e' una sola (vedi _drop_service_rows).
        summary.update(_drop_service_rows(db, book_id))
        summary["notes_trashed"] = highlights.filter(
            models.Highlight.deleted_at.is_(None),
        ).update({"deleted_at": now}, synchronize_session=False)

    # Le impronte del libro se ne vanno tutte, vive e storiche: descrivono
    # file di un libro che non c'e' piu'. Sul trasloco sono gia' passate al
    # libro di arrivo, come storiche (_archive_hashes_on_target); lasciarle
    # qui farebbe rispondere la stessa impronta per due libri, uno dei quali
    # sparito. Con la chiave esterna se ne andrebbero comunque
    # all'eliminazione del libro dal catalogo; ma chi chiama elimina DOPO
    # (vedi api/books.delete_book), e qui servono ancora sopra.
    fingerprints.drop(db, book_id)
    if not migrate_to:
        # DOPO aver tolto le impronte del libro: il controllo «quest'impronta
        # descrive anche un altro libro?» non deve trovare il libro stesso.
        summary["hashes_purged"] = ignore_hashes_of_deleted_book(
            db, deleted_hashes, book_id, title)

    # 'pending_delete' rather than a row deletion, in both cases: it's what
    # makes _build_removes tell every device holding this book to remove its
    # local copy on the next sync (same status the manual "Elimina da
    # dispositivo" action queues). On a move the device re-downloads the
    # book under its new library, which is the correct end state.
    #
    # Forzata solo quando il libro e' eliminato davvero (26/11/2026):
    # un libro che non esiste piu' non puo' restare su un lettore, qualunque
    # sia la sua regola di rimozione. Il trasloco e l'accorpamento (c'e'
    # `migrate_to`) seguono la regola del dispositivo.
    db.query(models.DeviceBook).filter(
        models.DeviceBook.book_id == book_id,
    ).update({"status": "pending_delete", "last_error": None,
              "removal_forced": migrate_to is None}, synchronize_session=False)
    return summary
