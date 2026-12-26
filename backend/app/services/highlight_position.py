"""
Lazily resolves a KOReader-sourced highlight's crengine xpointer
(koreader_pos0/koreader_pos1) into a real CFI, so it can be opened at the
right spot in Kolibre's own web reader — see services/position_converter/
for the actual xpointer<->CFI algorithm (ported from BookOrbit).

Deliberately mutates the ORM object in place and never raises: originally
called from the hot GET path (annotations.list_annotations) over a bounded
batch — moved to a periodic background job instead (see
services/system_jobs.py, `system.backfill_highlight_positions`) once a large never-converted backlog
turned out to mean EVERY single page load re-opening and re-parsing up to
25 EPUBs, forever, until the backlog cleared (the complaint: "non c'è
bisogno di caricarle tutte all'apertura che la sovraccarica"). One book's
missing/corrupt EPUB still must never break the rest of the batch.
"""


from sqlalchemy.orm import object_session

from .. import config, models
from ..calibre.library import CalibreLibrary
from . import book_records
from .position_converter.core import (LUNGHEZZA_MINIMA_PER_CERCARE, parse_chapter_document,
                                      trova_testo_nel_libro, xpointer_range_to_cfi)
from .position_converter.epub_chapters import get_chapter_xhtml, get_spine_length
from .position_converter.xpointer_utils import parse_xpointer
from ..logging_utils import log_message

# Mirrors BookOrbit's own lazy/bounded batch size for this same conversion —
# an EPUB open + chapter parse is real (if modest) work, so a page load with
# many never-before-seen device highlights shouldn't do it for all of them
# at once.
DEVICE_POSITION_CONVERT_BATCH_LIMIT = 25

# I capitoli gia' analizzati dell'ULTIMO libro toccato.
#
# Il ripiego "cerca il testo in tutto il libro" deve leggere e analizzare
# ogni capitolo dell'EPUB, e in un lotto le note dello stesso libro sono
# tante: senza questo, un libro con quaranta note da ritrovare verrebbe
# analizzato quaranta volte. Una voce sola basta perche' il lotto viene
# ordinato per libro (vedi backfill_pending_device_positions) e le note
# dello stesso libro arrivano quindi una dietro l'altra.
_capitoli_in_cache: dict = {"chiave": None, "capitoli": None}

# L'ULTIMO capitolo analizzato, con il libro da cui viene.
#
# La strada normale — l'xpointer dice il capitolo, il testo verifica —
# riapriva e rianalizzava l'EPUB **una volta per nota**. E analizzare un
# capitolo non e' poco: si estrae dallo zip, si fa il parsing dell'HTML e si
# costruisce l'indice del testo carattere per carattere (vedi
# position_converter/chapter_text_index.py). Un libro con quarantaquattro
# note nello stesso capitolo lo analizzava quarantaquattro volte.
#
# Una voce sola basta perche' il lotto viene ORDINATO per (libro, capitolo)
# prima di lavorarlo — vedi backfill_pending_device_
# positions: le note dello stesso capitolo arrivano quindi una dietro
# l'altra, ed e' lo stesso ragionamento (e lo stesso costo di memoria: un
# capitolo) della cache dei capitoli qui sopra.
_capitolo_in_cache: dict = {"chiave": None, "doc": None}


def _capitolo_della_nota(h) -> int:
    """Il capitolo a cui punta l'indirizzo di KOReader, o 0 se non si legge.

    Fuori dalla funzione che ordina perche' una funzione che si puo'
    chiamare da sola si puo' anche PROVARE da sola — lezione del 03/11, un
    crash su un dispositivo per codice che non si poteva eseguire altrove.
    """
    parsed = parse_xpointer(h.koreader_pos0) if getattr(h, "koreader_pos0", None) else None
    return parsed.doc_fragment_index if parsed else 0


def _ordine_di_lavoro(h):
    """L'ordine in cui lavorare un lotto: per libro e capitolo.

    Tenendo insieme le note dello stesso capitolo, la cache di
    _capitolo_del_libro basta a una voce sola: un capitolo si analizza una
    volta invece di una volta per nota.
    """
    return (h.book_id or 0, _capitolo_della_nota(h))


def _capitolo_del_libro(epub_path: str, indice: int):
    chiave = (epub_path, indice)
    if _capitolo_in_cache["chiave"] == chiave:
        return _capitolo_in_cache["doc"]
    testo = get_chapter_xhtml(epub_path, indice)
    doc = parse_chapter_document(testo) if testo else None
    _capitolo_in_cache["chiave"] = chiave
    _capitolo_in_cache["doc"] = doc
    return doc


def _capitoli_del_libro(epub_path: str):
    if _capitoli_in_cache["chiave"] == epub_path:
        return _capitoli_in_cache["capitoli"]
    quanti = get_spine_length(epub_path) or 0
    capitoli = []
    for i in range(quanti):
        testo_capitolo = get_chapter_xhtml(epub_path, i)
        if testo_capitolo:
            capitoli.append((i, parse_chapter_document(testo_capitolo)))
    _capitoli_in_cache["chiave"] = epub_path
    _capitoli_in_cache["capitoli"] = capitoli
    return capitoli


def _posizione_sul_testo(highlight, epub_path: str):
    """Dove sta la nota sul testo dell'EPUB del server: un ConversionResult
    riuscito, o None. Non scrive niente sulla nota (lo fa chi chiama): serve
    anche al giro che calcola i soli caratteri delle note gia' convertite."""
    # ── Strada normale: l'xpointer dice il capitolo, il testo fa il resto ──
    result = None
    parsed = parse_xpointer(highlight.koreader_pos0)
    if parsed:
        chapter_index = parsed.doc_fragment_index - 1
        doc = _capitolo_del_libro(epub_path, chapter_index)
        if doc is not None:
            esito = xpointer_range_to_cfi(
                doc, chapter_index, highlight.koreader_pos0, highlight.koreader_pos1, highlight.text
            )
            if esito.status != "failed":
                result = esito

    # ── Ripiego: cercare il testo in TUTTO il libro ───────────────────────
    #
    # Prima non esisteva, e qui si falliva. Tutta la conversione era
    # subordinata all'xpointer: se non si sapeva leggere, o puntava a un
    # capitolo che in QUESTO file non esiste — un EPUB reimportato, una
    # versione diversa dello stesso libro — si marcava "failed" senza aver
    # mai guardato il testo. Anche quando il testo stava li', intero, due
    # capitoli piu' in la'.
    #
    # Riscontrato in uso, con un esempio che lo dice meglio di qualunque
    # spiegazione: il testo di una nota — una frase che in quel libro c'e',
    # parola per parola — non veniva cercato da nessuno.
    #
    # Si accetta solo se la frase compare UNA volta sola in tutto il libro:
    # e' la differenza fra ritrovare e indovinare (vedi
    # trova_testo_nel_libro).
    if result is None and highlight.text and len(highlight.text.strip()) >= LUNGHEZZA_MINIMA_PER_CERCARE:
        _, ritrovato = trova_testo_nel_libro(_capitoli_del_libro(epub_path), highlight.text)
        if isinstance(ritrovato, str):
            # Motivo testuale: non trovato, ambiguo, troppo corto.
            return None
        result = ritrovato
    if result is None or result.status == "failed":
        return None
    return result


def _scrivi_i_caratteri(highlight, epub_path: str, result) -> None:
    """
    I caratteri della nota dal principio del libro (statistiche A2): l'inizio
    del suo capitolo nella mappa dei caratteri, piu' il punto nel capitolo
    che la conversione ha trovato. Valgono per `result.cfi_start`
    (`caratteri_dal_cfi`). Non solleva: senza mappa la nota resta senza
    caratteri, `failed`.
    """
    from . import fingerprints
    from .letture_service import _mappa_del_libro

    highlight.caratteri_dal_cfi = result.cfi_start
    try:
        db = object_session(highlight)
        impronta = fingerprints.live(db, highlight.book_id, "EPUB")
        offsets, totale, _documenti = _mappa_del_libro(db, impronta.file_hash if impronta else None, epub_path)
        ci = result.chapter_index
        if not offsets or not totale or ci is None or not 0 <= ci < len(offsets) or result.start_cp is None:
            raise ValueError("no character map for this chapter")
        highlight.carattere_inizio = offsets[ci] + result.start_cp
        highlight.carattere_fine = offsets[ci] + (result.end_cp if result.end_cp is not None else result.start_cp)
        highlight.caratteri_del_libro = totale
        highlight.stato_caratteri = "exact"
    except Exception:
        highlight.carattere_inizio = highlight.carattere_fine = highlight.caratteri_del_libro = None
        highlight.stato_caratteri = "failed"


def try_resolve_device_highlight_position(highlight) -> None:
    """
    Attempts the conversion for one models.Highlight row, setting
    cfi_start/cfi_end/position_status directly on it — the caller commits.
    Sets position_status='failed' (never retried automatically, see
    annotations.py's own filter) on any failure: unparsable position,
    missing/unreadable EPUB, or a structural/text mismatch the converter
    itself couldn't resolve or repair.
    """
    # Il libro PRIMA della posizione: una nota il cui libro non si trova e'
    # 'libro_assente' comunque, anche se il suo xpointer non si sa leggere. Al
    # contrario finiva marcata 'failed' per via del pos0 e non arrivava mai
    # al controllo che conta — visto succedere provando la migrazione.
    # La biblioteca e' quella del libro: la nota sa solo il suo `book_id`, e
    # la sessione e' quella a cui la riga appartiene (chi chiama committa).
    try:
        cartella = book_records.library_of(object_session(highlight), highlight.book_id)
        lib = CalibreLibrary(config.library_path(cartella)) if cartella else None
        libro = lib.get_book(highlight.book_id) if lib else None
    except Exception:
        libro = None
    if not libro:
        # Il libro non si trova: 'libro_assente', non 'failed'. "failed"
        # significa "ci ho provato e il libro non si presta", e nella 1.x
        # finiva per nascondere che il 26% delle note di una biblioteca reale
        # puntava a libri cancellati. Dalla 2.0 (migrazione 30) la nota ha
        # sempre un libro nel catalogo, e qui si arriva quando la biblioteca
        # non si legge (disco staccato, cartella spostata): «Ritenta
        # conversioni fallite» (/annotations/retry-failed-positions) rimette
        # in coda anche queste, una volta tornato il disco.
        highlight.position_status = "libro_assente"
        return

    try:
        epub_path = lib.get_format_file_path(highlight.book_id, "EPUB")
    except Exception:
        epub_path = None
    if not epub_path:
        # Non-EPUB formats (PDF/MOBI/...) have no chapter XHTML to resolve
        # a crengine xpointer against — this converter only ever applies
        # to EPUB, same as the web reader itself.
        highlight.position_status = "failed"
        return

    result = _posizione_sul_testo(highlight, epub_path)
    if result is None:
        highlight.position_status = "failed"
        return

    highlight.cfi_start = result.cfi_start
    highlight.cfi_end = result.cfi_end
    highlight.position_status = result.status
    _scrivi_i_caratteri(highlight, epub_path, result)
    # Il capitolo non si compone piu' qui (Q22, modello (P), 03/12/2026):
    # sulla nota resta solo la posizione, e la voce dell'indice si calcola
    # dal CFI quando serve (services/capitoli_delle_note.py). Fino ad allora
    # qui si riscriveva `chapter` con un percorso «Parte ▸ Capitolo».


def converti_subito_le_nuove(quante_al_massimo: int = 400) -> int:
    """
    Converte adesso le note rimaste senza posizione, invece di aspettare il
    giro periodico.

    **Perche' esiste.** Le note che arrivano da un dispositivo nascono senza
    punto: tradurre l'indirizzo di KOReader vuol dire aprire l'EPUB e
    analizzarne i capitoli, troppo lento per farlo mentre il dispositivo sta
    sincronizzando. Finora ci pensava solo un giro periodico ogni cinque
    minuti, e in quella finestra la nota esisteva senza il suo punto: il
    lettore la dava per non posizionabile e lo diceva pure male. Segnalato
    il 06/10 su una nota presa sul Kindle, con la domanda giusta —
    *«non possiamo usare un trigger invece di un controllo in loop strano?»*.

    Si chiama DOPO aver risposto al dispositivo (BackgroundTasks di FastAPI),
    quindi non rallenta di un millisecondo la sincronizzazione; e apre una
    sessione sua, perche' quella della richiesta a quel punto e' gia' chiusa.

    Il giro periodico resta, e non e' un doppione: e' la rete per le note che
    arrivano da altre strade (l'importazione da Calibre) e per quelle che una
    conversione fallita avesse lasciato indietro. Quello che cambia e' che non
    e' piu' l'unico modo, ne' il primo.

    Lavora a lotti finche' non ha finito, con un tetto: una sincronizzazione
    puo' portare centinaia di note, e fermarsi a 25 come fa il giro periodico
    rimanderebbe il resto esattamente al problema che si sta togliendo.
    """
    from .. import database

    db = database.SessionLocal()
    fatte = 0
    try:
        while fatte < quante_al_massimo:
            n = backfill_pending_device_positions(db)
            if not n:
                break
            fatte += n
    except Exception as exc:
        log_message("warning", "annotations", f"Immediate position conversion failed: {exc}")
    finally:
        db.close()
    return fatte


def backfill_pending_device_positions(db, limit: int = DEVICE_POSITION_CONVERT_BATCH_LIMIT) -> int:
    """
    Background counterpart to the old inline backfill in
    annotations.list_annotations — same selection filter (source='device',
    never attempted), across every user's highlights (not scoped to one
    request), called periodically instead of once per page load. Returns
    how many rows were attempted (not how many succeeded — a 'failed'
    status still counts as attempted and is never retried).
    """
    to_convert = (
        db.query(models.Highlight)
        .filter(
            # Qualunque origine, non solo 'device'.
            #
            # Il filtro era `source == "device"` perche' la conversione
            # nasceva per tradurre gli xpointer di KOReader, che solo i
            # dispositivi mandano. Ma dal 25/09 esiste anche il ripiego sul
            # TESTO, che non ha bisogno di nessun xpointer — e una nota
            # importata da Calibre Desktop senza posizione restava fuori per
            # sempre da un percorso che ormai saprebbe agganciarla.
            #
            # Misurato su un impianto reale: 75 note non erano mai state
            # tentate (71 da Calibre, 4 dal lettore web). Quasi tutte avevano
            # gia' un CFI proprio e quindi non servivano, ma una no — ed era
            # proprio quella segnalata con "riesco facilmente a trovarla
            # nell'ePub".
            models.Highlight.cfi_start.is_(None),
            models.Highlight.position_status.is_(None),
            models.Highlight.deleted_at.is_(None),
        )
        # Ordinato per libro: il ripiego sul testo analizza tutti i capitoli
        # dell'EPUB, e tenendo insieme le note dello stesso libro quel lavoro
        # si fa una volta sola per libro invece che una volta per nota (vedi
        # _capitoli_del_libro).
        .order_by(models.Highlight.book_id)
        .limit(limit)
        .all()
    )
    # Dentro il lotto, le note si lavorano per CAPITOLO.
    #
    # L'ordine dell'interrogazione (il libro) decide QUALI note
    # entrano nel lotto; questo decide in che ORDINE lavorarle, e serve alla
    # cache di _capitolo_del_libro: con le note dello stesso capitolo una
    # dietro l'altra, un capitolo si analizza una volta sola invece di una
    # volta per nota. Senza, venticinque note sparse su cinque capitoli dello
    # stesso libro costavano venticinque analisi invece di cinque.
    #
    # Il capitolo si ricava dall'xpointer, che non e' una colonna del
    # database: per questo l'ordinamento si fa qui e non nell'interrogazione.
    to_convert.sort(key=_ordine_di_lavoro)
    for h in to_convert:
        try:
            try_resolve_device_highlight_position(h)
        except Exception as exc:
            # Una nota per volta, e nessuna puo' fermare le altre: il
            # docstring del modulo lo promette («One book's missing/corrupt
            # EPUB still must never break the rest of the batch») ma il try
            # copriva solo l'apertura della biblioteca, non la conversione.
            #
            # E il danno non era di una volta: la selezione e' deterministica
            # (cfi_start IS NULL AND position_status IS NULL, ordinata, limite
            # 25), quindi lo STESSO lotto veniva ripreso ogni cinque minuti,
            # moriva allo stesso punto, e la conversione non avanzava mai
            # piu'. Un capitolo con duemila div annidati basta: RecursionError.
            #
            # 'failed' e' lo stato giusto: il progetto non lo ritenta da solo,
            # ed esiste «Ritenta conversioni fallite» per quando l'EPUB viene
            # sistemato.
            h.position_status = "failed"
            log_message(
                "warning", "highlights",
                f"Position conversion failed for note {h.id} "
                f"(book {h.book_id}): {type(exc).__name__}: {exc}",
            )
    if to_convert:
        db.commit()
    return len(to_convert)


#: Le posizioni messe dal convertitore (o verificate come le sue): solo per
#: queste il giro dei caratteri rifa' il calcolo e confronta il CFI.
STATI_DEL_CONVERTITORE = ("exact", "repaired", "ritrovata_dal_testo", "importata")


def _epub_della_nota(h):
    try:
        cartella = book_records.library_of(object_session(h), h.book_id)
        if not cartella:
            return None
        return CalibreLibrary(config.library_path(cartella)).get_format_file_path(h.book_id, "EPUB")
    except Exception:
        return None


def backfill_characters(db, limit: int = DEVICE_POSITION_CONVERT_BATCH_LIMIT) -> int:
    """
    I caratteri delle note gia' piazzate (statistiche A2): quelle con un CFI
    messo dal convertitore e senza caratteri per QUEL CFI (mai calcolati, o
    calcolati per un punto di prima). Si rifa' la posizione sul testo senza
    scrivere niente sulla nota, e i caratteri si scrivono solo se il CFI
    ritrovato e' quello della nota: se non lo e' (una posizione messa a
    mano, un'ancora del lettore web) la nota resta senza caratteri,
    `other_point`, e aspetta la strada dal CFI. Una nota tentata non si
    ritenta finche' il suo CFI non cambia. Torna quante.
    """
    from sqlalchemy import or_

    H = models.Highlight
    note = (db.query(H)
            .filter(H.deleted_at.is_(None), H.cfi_start.isnot(None),
                    H.position_status.in_(STATI_DEL_CONVERTITORE),
                    or_(H.caratteri_dal_cfi.is_(None), H.caratteri_dal_cfi != H.cfi_start))
            .order_by(H.book_id).limit(limit).all())
    note.sort(key=_ordine_di_lavoro)
    for h in note:
        try:
            percorso = _epub_della_nota(h)
            result = _posizione_sul_testo(h, percorso) if percorso else None
            if result is not None and result.cfi_start == h.cfi_start:
                _scrivi_i_caratteri(h, percorso, result)
                continue
            h.caratteri_dal_cfi = h.cfi_start
            h.carattere_inizio = h.carattere_fine = h.caratteri_del_libro = None
            h.stato_caratteri = "other_point" if result is not None else "failed"
        except Exception as exc:
            h.caratteri_dal_cfi = h.cfi_start
            h.stato_caratteri = "failed"
            log_message("warning", "highlights",
                        f"Character position failed for note {h.id} (book {h.book_id}): {type(exc).__name__}")
    if note:
        db.commit()
    return len(note)


#: Le posizioni che il giro periodico non ritenta da se': `failed` (la
#: conversione non e' riuscita) e `libro_assente` (il file del libro non si
#: e' letto). Tornano in coda solo con un comando esplicito.
STATI_DA_RITENTARE = ("failed", "libro_assente")


def rimetti_in_coda_le_fallite(db, user_id: int, library_slug=None) -> int:
    """
    Rimette in coda le posizioni fallite delle note di una persona (di una
    sola biblioteca, con `library_slug`): lo stato torna nullo, e il giro di
    conversione (`backfill_pending_device_positions`) le riprende. Torna
    quante. Non conferma: conferma chi chiama.

    E' il corpo di `POST /api/kolibre/annotations/retry-failed-positions`,
    che la usa ancora, ed e' il primo passo del lavoro
    `annotations.recompute_positions` (services/system_jobs.py) della rotta
    v1 `POST /api/v1/highlights/recompute-positions`.
    """
    from ..catalog.models import LiveBook

    query = db.query(models.Highlight).filter(
        models.Highlight.user_id == user_id,
        models.Highlight.position_status.in_(STATI_DA_RITENTARE),
    )
    if library_slug:
        # `library_slug` sceglie una BIBLIOTECA, non un libro: le note dei
        # suoi libri.
        query = query.filter(models.Highlight.book_id.in_(
            db.query(LiveBook.id).join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
            .filter(models.LiveLibrary.folder_name == library_slug)))
    return query.update({"position_status": None}, synchronize_session=False)
