"""
L'allineamento dei metadati negli EPUB: la coda dei libri da riallineare e
il lavoratore che riscrive i file.

**Perche' esiste** (30/11/2026, piano «metadati nel file EPUB», fase 3).
Quando in Kolibre cambiano titolo, autori, serie, tag, editore, data,
lingue, ISBN o descrizione di un libro, il suo EPUB deve dire le stesse
cose (services/opf_writer.py scrive l'OPF come Calibre). Riscrivere un file
costa (lo si ricomprime e lo si verifica entrata per entrata), e una sola
modifica puo' toccare centinaia di libri — l'unione di due autori, una
modifica in blocco. Per questo nessuna richiesta HTTP riscrive file: la
richiesta mette i libri in una coda persistente (`epub_da_allineare`) e
risponde subito; un lavoratore in sottofondo li prende uno alla volta.

**Chi accoda.** Un punto solo: un osservatore della coda di scrittura di
metadata.db (calibre/write_queue.add_write_observer). Ogni scrittura su
metadata.db passa di li', e calibre/file_metadata_ops.py dice quali
operazioni toccano i campi del file e su quali libri — compreso il
rinomino di un'entita', dove i libri si leggono PRIMA che cambino nome.
Nessuna rotta deve ricordarsi di chiamare niente.

**Cosa fa il lavoratore, per un libro.**
  1. legge i metadati da metadata.db (CalibreLibrary.get_file_metadata);
  2. chiama opf_writer.write_metadata sull'EPUB, con un `before_replace`
     che, in una transazione e PRIMA che il file nuovo prenda il posto del
     vecchio, registra il nuovo hash vivo con la sua impronta dei capitoli
     (book_hash_service.record_rewritten_file): il vecchio va nello
     storico con la sua. Se il server si fermasse fra le due cose, meglio
     un hash registrato per un file che arriva un istante dopo che un file
     nuovo che nessun hash conosce;
  3. a file scritto: ridichiara il peso del formato e `last_modified` in
     metadata.db, attraverso la coda di scrittura (op `update_format_size`,
     che non riaccoda niente), e avvisa chi ascolta le riscritture
     (services/file_rewrites.on_file_rewritten — il registro dei conflitti
     dei dispositivi si registra li').

**Esiti.** «Scritto» e «gia' uguale» tolgono la riga. «Da saltare» (EPUB
firmato o cifrato, OPF che non si puo' modificare con sicurezza, libro
cancellato, nessun EPUB) la toglie anche lei e lo scrive nel registro: non
e' un errore che un nuovo tentativo possa risolvere. «Fallito» la tiene,
con `attempts` + 1, `last_error` e un `not_before` sempre piu' lontano;
dopo MAX_ATTEMPTS la riga resta li', visibile, ma non si ritenta piu'
finche' qualcuno non accoda di nuovo il libro (che riparte da zero).

**Un libro che si sta creando non si tocca.** L'importazione (ingest, il
plugin Calibre, la copia fra biblioteche, la scansione) crea il libro con
insert_book — che accoda — e poi copia il file, conta le pagine e registra
le impronte (`chiudi_i_formati`). Se il lavoratore riscrivesse il file in
mezzo, `chiudi_i_formati` registrerebbe l'impronta del file vecchio sopra
quella nuova. Chi crea un libro lo tiene fermo con `holding(...)`; quando
lo lascia, il lavoratore riparte. In piu' ogni richiesta aspetta
SETTLE_SECONDS: un salvataggio dal pannello fa fino a otto scritture, e il
file si riscrive una volta sola.

**Se un lettore scarica il libro prima dell'allineamento** riceve il file
non ancora allineato: la consegna non aspetta questa coda, di proposito
(un lettore non deve restare senza il libro perche' un file e' in fila).
Quando poi il file si riscrive, l'hash consegnato finisce nello storico e
la copia sul lettore risulta diversa da quella del server: e' il caso che
il registro dei conflitti (fase 4) mostra. Accettato.

**Le modifiche fatte con Calibre desktop** non passano dalla coda di
scrittura: `enqueue_library` confronta ogni EPUB di una biblioteca con
metadata.db e accoda quelli diversi (con `dry_run` dice solo quanti e
quali). La usa la rotta amministrativa in services/operations/libraries.py, e la usera' il
comando di allineamento (fase 7).

**Il libro e' il suo id** (`books.id`, dal cambio dell'id, migrazione 30):
la coda, le prese e il lavoratore parlano col solo id; la cartella della
biblioteca si ricava dal libro quando serve il percorso del file
(book_records.library_of) e resta solo nei messaggi del registro e nelle
righe di `pending`, come informazione.
"""

import asyncio
import json
import os
import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Iterable, List, Optional

from sqlalchemy import delete, select

from .. import config, database, models
from ..calibre import file_metadata_ops
from ..calibre.connection import LibraryMissingError
from ..calibre.library import CalibreLibrary
from ..calibre.write_queue import WRITER, add_write_observer
from ..catalog.models import LiveBook
from ..logging_utils import log_message
from . import book_hash_service, book_records, file_rewrites, jobs, opf_writer

FORMAT = "EPUB"

# Quanto aspetta una richiesta prima di essere servita (vedi il docstring).
SETTLE_SECONDS = 3.0
# Quante volte si tenta un libro la cui scrittura fallisce.
MAX_ATTEMPTS = 5
# L'attesa prima del tentativo n+1 e' n volte questa.
RETRY_BASE_SECONDS = 60.0
# Ogni quanto il lavoratore si sveglia comunque, senza che nessuno lo chiami.
IDLE_WAKE_SECONDS = 300.0

_TABLE = models.EpubDaAllineare.__table__

_state_lock = threading.Lock()
_process_lock = threading.Lock()
_wake = threading.Event()
_held: dict = {}
_write_queue = None
_loop: Optional[asyncio.AbstractEventLoop] = None
_thread: Optional[threading.Thread] = None


def library_name(library_path: str) -> str:
    """Il nome di cartella di una biblioteca dal suo percorso (config.library_path)."""
    return os.path.basename(os.path.normpath(library_path))


def _library_of(book_id: int) -> Optional[str]:
    """La cartella della biblioteca del libro, con una sessione sua; None se
    il libro non c'e'."""
    db = database.SessionLocal()
    try:
        return book_records.library_of(db, book_id)
    finally:
        db.close()


# ── La coda ──────────────────────────────────────────────────────────────
#
# **Dalla tappa 1b del piano API** la coda e' quella unica (services/jobs.py):
# ogni libro da riallineare e' un lavoro `book.write_opf` sulla corsia fast,
# con il lucchetto del libro e una chiave di accorpamento sua. Le regole di
# prima restano, scritte nei parametri del lavoro:
#   * il rinvio di SETTLE_SECONDS, che sposta in avanti un lavoro ancora in
#     attesa invece di raddoppiarlo (un salvataggio fa fino a otto
#     scritture, il file si riscrive una volta);
#   * un libro riaccodato riparte da zero (tentativi azzerati, errore
#     dimenticato) e i campi «forzati» si sommano a quelli gia' segnati;
#   * MAX_ATTEMPTS tentativi, con RETRY_BASE_SECONDS per il numero del
#     tentativo fra l'uno e l'altro; dopo l'ultimo il lavoro resta `failed`,
#     visibile, finche' qualcuno non riaccoda il libro;
#   * una richiesta arrivata mentre il file si scrive e' un lavoro nuovo, che
#     aspetta il lucchetto del libro e parte dopo.
#
# **Debito:** la tabella `epub_da_allineare` non si scrive piu'. All'avvio
# (`install`) le righe rimaste dal giorno del deploy diventano lavori e la
# tabella si svuota; toglierla e' un passo a parte, con una migrazione.

WRITE_OPF = "book.write_opf"


def _merge_payload(vecchio: dict, nuovo: dict) -> dict:
    """I campi forzati si sommano (vedi `enqueue`)."""
    campi = set(vecchio.get("forced") or []) | set(nuovo.get("forced") or [])
    return {"forced": sorted(campi)}


#: Il campo forzato che chiede di scrivere nel file la copertina di Kolibre,
#: per questa volta sola (correzione di M7b, 23/12/2026). Viaggia coi campi
#: forzati perche' ne ha le stesse regole: si somma quando lo stesso libro si
#: riaccoda, resta nei tentativi, si consuma quando il file e' scritto.
COVER = "cover"


def enqueue(book_ids: Iterable[int], *, now: Optional[datetime] = None,
            forced: Iterable[str] = ()) -> int:
    """
    Mette (o rimette) dei libri in coda. Un libro gia' in coda riparte da
    zero: nuova richiesta, tentativi azzerati, errore dimenticato. Torna
    quanti id ha accodato.

    `forced`: i campi che una persona ha cambiato (A1-h). Si aggiungono a
    quelli gia' segnati e non si perdono quando lo stesso libro si riaccoda
    senza (l'osservatore della coda di scrittura non sa chi ha fatto la
    modifica): restano finche' il file non e' scritto.

    Un id che non e' (piu') nel catalogo si salta.
    """
    ids = sorted({int(b) for b in book_ids if b is not None})
    if not ids:
        return 0
    forced = sorted({f for f in forced if f})
    vivi = []
    with database.engine.connect() as conn:
        for start in range(0, len(ids), 400):
            vivi += [b for (b,) in conn.execute(
                select(LiveBook.id).where(LiveBook.id.in_(ids[start:start + 400])).order_by(LiveBook.id))]
    for book_id in vivi:
        jobs.enqueue(WRITE_OPF, {"forced": forced}, book_id=book_id, resource_lock=f"book:{book_id}",
                     dedupe_key=f"book:{book_id}:write_opf", delay=SETTLE_SECONDS, now=now,
                     merge=_merge_payload)
    return len(vivi)


def enqueue_by_person(book_ids: Iterable[int], fields: Iterable[str]) -> int:
    """
    Una persona ha cambiato `fields` di questi libri (scheda, modifica di
    piu' libri, metadati applicati da una ricerca): A1-h, 01/12/2026.
    Si segnano solo i campi per cui il primo allineamento e' prudente
    (opf_writer.MANUAL_OVERRIDES); gli altri si scrivono comunque.
    """
    forced = [f for f in fields if f in opf_writer.MANUAL_OVERRIDES]
    if not forced:
        return 0
    return enqueue(book_ids, forced=forced)


# Quanto l'osservatore aspetta che la riga sia scritta in app.db.
ENQUEUE_WAIT_SECONDS = 2.0


def _enqueue_logged(library: str, ids: List[int]) -> None:
    try:
        enqueue(ids)
    except Exception as e:
        log_message("error", "metadata",
                    f"Books {ids[:20]} of '{library}' not queued for EPUB alignment: {e}")


class _QueueObserver:
    """L'osservatore della coda di scrittura: vedi il docstring del modulo."""

    def before(self, library_path, op_type, payload):
        return file_metadata_ops.books_before(library_path, op_type, payload)

    def after(self, library_path, op_type, payload, result, before_state):
        ids = file_metadata_ops.books_after(op_type, payload, result, before_state)
        if not ids:
            return
        # In un thread suo, aspettato per poco. Di solito la riga e' scritta
        # prima che la richiesta riceva la risposta. Ma la richiesta che ha
        # chiesto questa scrittura puo' avere una transazione aperta su
        # app.db (SQLite: uno scrittore alla volta): aspettarla qui vorrebbe
        # dire che lei aspetta la coda e la coda aspetta lei, per i 30
        # secondi del busy_timeout. Cosi' la coda va avanti e la riga si
        # scrive appena la richiesta chiude la sua transazione.
        t = threading.Thread(target=_enqueue_logged, args=(library_name(library_path), list(ids)),
                             daemon=True, name="epub-aligner-enqueue")
        t.start()
        t.join(timeout=ENQUEUE_WAIT_SECONDS)


OBSERVER = _QueueObserver()


def pending(library: Optional[str] = None) -> List[dict]:
    """
    I libri in coda (per le prove e per chi vuole guardare): per ogni libro
    il suo lavoro `book.write_opf` piu' recente, se non e' riuscito o
    annullato — cioe' in attesa, in corso, o fallito dopo l'ultimo tentativo.
    Con la cartella della biblioteca in `library` come informazione; con
    `library`, solo i libri di quella biblioteca.

    Le chiavi sono quelle della tabella di prima: `book_id`,
    `requested_at`, `not_before`, `attempts`, `last_error`,
    `forced_fields`, piu' `id` (del lavoro) e `status`.
    """
    q = (select(models.Job, models.LiveLibrary.folder_name.label("library"))
         .join(LiveBook, LiveBook.id == models.Job.book_id)
         .join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
         .where(models.Job.kind == WRITE_OPF)
         .order_by(models.Job.book_id, models.Job.id.desc()))
    if library:
        q = q.where(models.LiveLibrary.folder_name == library)
    righe, visti = [], set()
    db = database.SessionLocal()
    try:
        for job, cartella in db.execute(q):
            if job.book_id in visti:
                continue
            visti.add(job.book_id)
            if job.status in ("succeeded", "cancelled"):
                continue
            forzati = (json.loads(job.payload_json or "{}").get("forced") or [])
            righe.append({"id": job.id, "book_id": job.book_id, "library": cartella,
                          "status": job.status, "requested_at": job.created_at,
                          "not_before": job.run_after, "attempts": job.attempts,
                          "last_error": job.error_message,
                          "forced_fields": ",".join(sorted(forzati)) or None})
    finally:
        db.close()
    return righe


# Una presa dimenticata (una rotta che esce con un'eccezione fra hold e
# release) non deve fermare un libro per sempre: dopo questo tempo non vale
# piu'. Un'importazione vera finisce in molto meno.
HOLD_MAX_SECONDS = 900.0


def hold(book_id: int) -> None:
    """
    Tiene fermo un libro mentre lo si crea (vedi il docstring del modulo):
    le sue righe restano in coda ma il lavoratore le salta. Si annida; va
    chiusa con `release`, o si usa `holding(...)`. Una presa che nessuno
    chiude scade dopo HOLD_MAX_SECONDS.
    """
    key = int(book_id)
    with _state_lock:
        count, since = _held.get(key, (0, None))
        _held[key] = (count + 1, since or datetime.utcnow())


def release(book_id: int) -> None:
    """Lascia un libro tenuto con `hold`, e sveglia il lavoratore."""
    key = int(book_id)
    with _state_lock:
        count, since = _held.get(key, (0, None))
        if count <= 1:
            _held.pop(key, None)
        else:
            _held[key] = (count - 1, since)
    kick()


@contextmanager
def holding(book_id: int):
    """`hold` e `release` intorno a un blocco."""
    hold(book_id)
    try:
        yield
    finally:
        release(book_id)


def _is_held(book_id: int) -> bool:
    key = int(book_id)
    with _state_lock:
        count, since = _held.get(key, (0, None))
        if count <= 0:
            return False
        if (datetime.utcnow() - since).total_seconds() > HOLD_MAX_SECONDS:
            _held.pop(key, None)
            log_message("warning", "metadata",
                        f"Book {book_id} was held for EPUB alignment for more than "
                        f"{int(HOLD_MAX_SECONDS)} s: hold dropped")
            return False
        return True


# ── Il lavoratore ────────────────────────────────────────────────────────

def _write_opf(ctx) -> dict:
    """Il lavoro `book.write_opf`: allinea un libro. Un libro tenuto fermo
    (si sta creando) torna in coda fra un secondo, senza contare il
    tentativo; un esito «failed» solleva, e il motore riprova."""
    if _is_held(ctx.book_id):
        raise jobs.Postpone(1.0)
    esito = align_book(ctx.book_id, forced=frozenset(ctx.payload.get("forced") or []))
    if esito["status"] == "failed":
        raise RuntimeError(esito.get("reason") or "unknown error")
    return esito


jobs.register(WRITE_OPF, "fast", _write_opf, max_attempts=MAX_ATTEMPTS, retry_base=RETRY_BASE_SECONDS)


def install(write_queue, loop: asyncio.AbstractEventLoop, *, start_thread: bool = True) -> None:
    """
    All'avvio del server (main.py), dopo la coda di scrittura: aggancia
    l'osservatore e porta nella coda unica le righe rimaste in
    `epub_da_allineare` (vedi il debito sopra). `start_thread=False` serve
    alle prove, che eseguono i lavori a mano con `process_due`: i
    lavoratori della coda non li prendono.
    """
    global _write_queue, _loop
    _write_queue, _loop = write_queue, loop
    add_write_observer(OBSERVER)
    if start_thread:
        jobs.resume(WRITE_OPF)
    else:
        jobs.pause(WRITE_OPF)
    _porta_le_righe_rimaste()


def _porta_le_righe_rimaste() -> int:
    """Le righe di `epub_da_allineare` diventano lavori, coi loro campi
    forzati, e si tolgono. Una volta sola dopo il deploy: poi la tabella e'
    vuota."""
    with database.engine.connect() as conn:
        righe = [dict(r._mapping) for r in conn.execute(select(_TABLE))]
    if not righe:
        return 0
    for r in righe:
        enqueue([r["book_id"]], forced=_forced_of(r))
    with database.engine.begin() as conn:
        conn.execute(delete(_TABLE).where(_TABLE.c.id.in_([r["id"] for r in righe])))
    log_message("info", "metadata",
                f"EPUB alignment: {len(righe)} rows left in the old queue moved to the job queue")
    return len(righe)


def _forced_of(row: dict) -> List[str]:
    return [f for f in (row.get("forced_fields") or "").split(",") if f]


def kick() -> None:
    """Sveglia i lavoratori della corsia fast (un libro lasciato da `release`
    si riprende subito, non al prossimo giro)."""
    jobs.wake("fast")


def process_due(now: Optional[datetime] = None, limit: Optional[int] = None) -> List[dict]:
    """
    Esegue qui, a mano, i libri dovuti (rinvio scaduto, tentativi sotto il
    massimo, libro non tenuto fermo): per le prove e per il comando di
    allineamento. Torna, per ognuno, il libro e l'esito
    (`status`, `reason`, `changed`).
    """
    risultati = []
    for job_id, book_id, stato in jobs.run_due(
            WRITE_OPF, now=now or datetime.utcnow(), limit=limit, once_per_book=True,
            skip=lambda _job, libro: libro is not None and _is_held(libro)):
        db = database.SessionLocal()
        try:
            job = db.get(models.Job, job_id)
            if stato == "succeeded" and job is not None and job.result_json:
                esito = json.loads(job.result_json)
            else:
                esito = {"status": "failed", "reason": job.error_message if job else None, "changed": []}
        finally:
            db.close()
        risultati.append({"book_id": book_id, **esito})
    return risultati


def _submit_write(op_type: str, payload: dict, library_path: str):
    """Una scrittura sul catalogo dal lavoratore della coda: direttamente,
    con lo scrittore del catalogo (dalla tappa 1c non c'e' piu' una coda di
    scrittura da raggiungere sul ciclo degli eventi del server)."""
    writer = _write_queue if _write_queue is not None else WRITER
    return writer.run(op_type, payload, library_path)


def align_book(book_id: int, forced=frozenset()) -> dict:
    """
    Allinea l'EPUB di un libro a metadata.db. Torna `{"status", "reason",
    "changed"}` con lo status di opf_writer.write_metadata (written,
    unchanged, skipped, failed); un libro che non c'e' piu', o senza EPUB,
    e' «skipped».
    """
    library = _library_of(book_id)
    if library is None:
        return {"status": "skipped", "reason": "the book no longer exists", "changed": []}
    library_path = config.library_path(library)
    try:
        lib = CalibreLibrary(library_path)
        # La copertina va nel file solo se una persona l'ha chiesto per
        # questa volta (M7b): `cover` fra i campi forzati del lavoro.
        metadata = lib.get_file_metadata(book_id, with_cover=COVER in forced)
        epub_path = lib.get_format_file_path(book_id, FORMAT) if metadata is not None else None
    except LibraryMissingError as e:
        # Una biblioteca che non c'e' piu' non tornera' riprovando.
        return {"status": "skipped", "reason": f"the library is gone: {e}", "changed": []}
    except Exception as e:
        return {"status": "failed", "reason": f"metadata.db could not be read: {e}", "changed": []}
    if metadata is None:
        return {"status": "skipped", "reason": "the book no longer exists", "changed": []}
    if not epub_path:
        return {"status": "skipped", "reason": "the book has no EPUB file", "changed": []}

    recorded = {}

    def before_replace(old_info: dict, new_info: dict) -> None:
        # Una transazione: o la riga viva e lo storico cambiano insieme, o
        # niente — e se qualcosa solleva, il file non si sostituisce.
        db = database.SessionLocal()
        try:
            book_hash_service.record_rewritten_file(
                db, book_id, FORMAT, new_info["partial_md5"], new_info["chapter_fingerprint"],
                previous_hash=old_info.get("partial_md5"),
                previous_chapter_fingerprint=old_info.get("chapter_fingerprint"),
            )
            db.commit()
            recorded["old"] = old_info
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    result = opf_writer.write_metadata(epub_path, metadata, before_replace=before_replace, forced=forced)
    status = result["status"]

    if status != "written" and "old" in recorded:
        # Le impronte nuove erano registrate ma il file non e' stato
        # sostituito: si rimettono quelle del file che c'e'.
        _restore_hash(book_id, recorded["old"])

    if status == "written":
        log_message("info", "metadata",
                    f"EPUB metadata written for book {library}/{book_id}: {', '.join(result['changed'])}")
        try:
            _submit_write("update_format_size",
                          {"book_id": book_id, "fmt": FORMAT, "size_bytes": result["new"]["size"]},
                          library_path)
        except Exception as e:
            log_message("warning", "metadata",
                        f"EPUB of book {library}/{book_id} rewritten but its declared size was not "
                        f"refreshed: {e}")
        file_rewrites.on_file_rewritten(book_id, FORMAT)
    elif status == "skipped":
        log_message("info", "metadata",
                    f"EPUB metadata of book {library}/{book_id} not written: {result.get('reason')}")
    elif status == "failed":
        log_message("warning", "metadata",
                    f"EPUB metadata of book {library}/{book_id} not written (will retry): "
                    f"{result.get('reason')}")
    esito = {"status": status, "reason": result.get("reason"), "changed": result.get("changed") or []}
    if result.get("cover_note"):
        # La copertina (tappa M7b): una conversione che ha perso qualcosa, o
        # perche' non si e' scritta.
        log_message("info", "metadata", f"EPUB cover of book {library}/{book_id}: {result['cover_note']}")
        esito["cover_note"] = result["cover_note"]
    return esito


def _restore_hash(book_id: int, old_info: dict) -> None:
    db = database.SessionLocal()
    try:
        book_hash_service.record_rewritten_file(
            db, book_id, FORMAT, old_info["partial_md5"], old_info["chapter_fingerprint"])
        db.commit()
    except Exception as e:
        db.rollback()
        log_message("error", "metadata",
                    f"Book {book_id}: the file was not replaced but its hash could not be "
                    f"put back: {e}")
    finally:
        db.close()


# ── Le modifiche fatte fuori da Kolibre ──────────────────────────────────

def enqueue_library(library: str, *, dry_run: bool = False) -> dict:
    """
    Confronta ogni EPUB della biblioteca con metadata.db (con i valori
    normalizzati dello scrittore, opf_writer.alignment_check) e accoda i
    libri il cui file dice altro. Con `dry_run` non accoda niente: dice
    solo quanti e quali.

    Torna: `checked` (EPUB guardati), `differing` e `book_ids` (quelli da
    riscrivere), `aligned`, `protected` (firmati o cifrati: lo scrittore li
    salterebbe, quindi non si accodano), `unreadable`, `enqueued`, e
    `isbn_conflicts`: i libri in cui scheda e file hanno due ISBN validi e
    diversi, che non si scrivono e vanno guardati a mano (A1-g).
    """
    lib = CalibreLibrary(config.library_path(library))
    counts = {"checked": 0, "aligned": 0, "protected": 0, "unreadable": 0}
    differing, isbn_conflicts = [], []
    for book in lib.list_books():
        if FORMAT not in {(f or "").upper() for f in (book.get("formats") or [])}:
            continue
        path = lib.get_format_file_path(book["id"], FORMAT)
        if not path:
            continue
        metadata = lib.get_file_metadata(book["id"])
        if metadata is None:
            continue
        counts["checked"] += 1
        check = opf_writer.alignment_check(path, metadata)
        if check.get("isbn_conflict"):
            # A1-g: due ISBN validi e diversi non si scrivono; si elencano.
            isbn_conflicts.append({"book_id": book["id"], "title": book.get("title") or "",
                                   **check["isbn_conflict"]})
        if check["status"] == "differs":
            differing.append(book["id"])
        else:
            counts[check["status"]] += 1
    enqueued = 0 if dry_run else enqueue(differing)
    if not dry_run:
        log_message("info", "metadata",
                    f"EPUB alignment of library '{library}': {len(differing)} of {counts['checked']} "
                    f"books queued")
    return {"library": library, "dry_run": bool(dry_run), **counts,
            "differing": len(differing), "book_ids": sorted(differing), "enqueued": enqueued,
            "isbn_conflicts": isbn_conflicts}
