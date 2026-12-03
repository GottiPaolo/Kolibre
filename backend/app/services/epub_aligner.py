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
quali). La usa la rotta amministrativa in api/libraries.py, e la usera' il
comando di allineamento (fase 7).

**Il libro e' il suo id** (`books.id`, dal cambio dell'id, migrazione 30):
la coda, le prese e il lavoratore parlano col solo id; la cartella della
biblioteca si ricava dal libro quando serve il percorso del file
(book_records.library_of) e resta solo nei messaggi del registro e nelle
righe di `pending`, come informazione.
"""

import asyncio
import os
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Iterable, List, Optional

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .. import config, database, models
from ..calibre import file_metadata_ops
from ..calibre.connection import LibraryMissingError
from ..calibre.library import CalibreLibrary
from ..calibre.write_queue import add_write_observer
from ..catalog.models import LiveBook
from ..logging_utils import log_message
from . import book_hash_service, book_records, file_rewrites, opf_writer

FORMAT = "EPUB"

# Quanto aspetta una richiesta prima di essere servita (vedi il docstring).
SETTLE_SECONDS = 3.0
# Quante volte si tenta un libro la cui scrittura fallisce.
MAX_ATTEMPTS = 5
# L'attesa prima del tentativo n+1 e' n volte questa.
RETRY_BASE_SECONDS = 60.0
# Ogni quanto il lavoratore si sveglia comunque, senza che nessuno lo chiami.
IDLE_WAKE_SECONDS = 300.0
# Quanto si aspetta la coda di scrittura di metadata.db per il peso del file.
WRITE_QUEUE_TIMEOUT = 120.0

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

def enqueue(book_ids: Iterable[int], *, now: Optional[datetime] = None,
            forced: Iterable[str] = ()) -> int:
    """
    Mette (o rimette) dei libri in coda. Un libro gia' in coda riparte da
    zero: nuova richiesta, tentativi azzerati, errore dimenticato. Torna
    quanti id ha accodato. Sveglia il lavoratore.

    `forced`: i campi che una persona ha cambiato (A1-h). Si aggiungono a
    quelli gia' segnati sulla riga e non si perdono quando lo stesso libro
    si riaccoda senza (l'osservatore della coda di scrittura non sa chi ha
    fatto la modifica): restano finche' il file non e' scritto.

    Un id che non e' (piu') nel catalogo si salta: la riga avrebbe una
    chiave esterna verso un libro che non c'e'.
    """
    ids = sorted({int(b) for b in book_ids if b is not None})
    if not ids:
        return 0
    now = now or datetime.utcnow()
    not_before = now + timedelta(seconds=SETTLE_SECONDS)
    forced = sorted({f for f in forced if f})
    queued = 0
    with database.engine.begin() as conn:
        for start in range(0, len(ids), 400):
            chunk = [b for (b,) in conn.execute(
                select(LiveBook.id).where(LiveBook.id.in_(ids[start:start + 400])).order_by(LiveBook.id))]
            if not chunk:
                continue
            already = {}
            if forced:
                already = {r[0]: r[1] for r in conn.execute(
                    select(_TABLE.c.book_id, _TABLE.c.forced_fields).where(
                        _TABLE.c.book_id.in_(chunk)))}
            rows = [{"book_id": b, "requested_at": now,
                     "not_before": not_before, "attempts": 0, "last_error": None,
                     "forced_fields": _merge_forced(already.get(b), forced)}
                    for b in chunk]
            stmt = sqlite_insert(_TABLE).values(rows)
            set_ = {"requested_at": stmt.excluded.requested_at, "not_before": stmt.excluded.not_before,
                    "attempts": 0, "last_error": None}
            if forced:
                set_["forced_fields"] = stmt.excluded.forced_fields
            stmt = stmt.on_conflict_do_update(index_elements=["book_id"], set_=set_)
            conn.execute(stmt)
            queued += len(chunk)
    kick()
    return queued


def _merge_forced(existing: Optional[str], forced: List[str]) -> Optional[str]:
    fields = {f for f in (existing or "").split(",") if f} | set(forced)
    return ",".join(sorted(fields)) or None


def _forced_of(row: dict) -> frozenset:
    return frozenset(f for f in (row.get("forced_fields") or "").split(",") if f)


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
    """Le righe in coda (per le prove e per chi vuole guardare), con la
    cartella del libro in `library` come informazione; con `library`, solo
    i libri di quella biblioteca."""
    q = (select(_TABLE, models.LiveLibrary.folder_name.label("library"))
         .join(LiveBook, LiveBook.id == _TABLE.c.book_id)
         .join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
         .order_by(_TABLE.c.book_id))
    if library:
        q = q.where(models.LiveLibrary.folder_name == library)
    with database.engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(q)]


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

def install(write_queue, loop: asyncio.AbstractEventLoop, *, start_thread: bool = True) -> None:
    """
    All'avvio del server (main.py), dopo la coda di scrittura: aggancia
    l'osservatore e avvia il lavoratore, che smaltisce subito le righe
    rimaste da prima di un riavvio. `start_thread=False` serve alle prove,
    che chiamano process_due a mano.
    """
    global _write_queue, _loop
    _write_queue, _loop = write_queue, loop
    add_write_observer(OBSERVER)
    if start_thread:
        _start_thread()
        kick()


def _start_thread() -> None:
    global _thread
    with _state_lock:
        if _thread is not None and _thread.is_alive():
            return
        _thread = threading.Thread(target=_worker, daemon=True, name="epub-aligner")
        _thread.start()


def kick() -> None:
    """Sveglia il lavoratore (se c'e')."""
    _wake.set()


def _worker() -> None:
    while True:
        _wake.clear()
        try:
            process_due()
        except Exception as e:  # il lavoratore non deve morire
            log_message("error", "metadata", f"EPUB alignment worker: unexpected error: {e}")
        _wake.wait(timeout=_seconds_to_next_due())


def _seconds_to_next_due(now: Optional[datetime] = None) -> float:
    now = now or datetime.utcnow()
    q = select(_TABLE.c.not_before).where(_TABLE.c.attempts < MAX_ATTEMPTS).order_by(
        _TABLE.c.not_before).limit(1)
    try:
        with database.engine.connect() as conn:
            row = conn.execute(q).first()
    except Exception:
        return IDLE_WAKE_SECONDS
    if row is None:
        return IDLE_WAKE_SECONDS
    if row[0] is None:
        return 0.5
    # Un libro tenuto fermo resta «dovuto»: si riguarda fra poco invece di
    # girare a vuoto.
    return min(IDLE_WAKE_SECONDS, max(1.0, (row[0] - now).total_seconds()))


def process_due(now: Optional[datetime] = None, limit: Optional[int] = None) -> List[dict]:
    """
    Serve le righe dovute (not_before passato, tentativi sotto il massimo,
    libro non tenuto fermo). Torna, per ognuna, il libro e l'esito.
    """
    results = []
    with _process_lock:
        while limit is None or len(results) < limit:
            row = _next_due(now or datetime.utcnow(), skip={r["book_id"] for r in results})
            if row is None:
                break
            outcome = align_book(row["book_id"], forced=_forced_of(row))
            _finish(row, outcome, now or datetime.utcnow())
            results.append({"book_id": row["book_id"], **outcome})
    return results


def _next_due(now: datetime, skip: set) -> Optional[dict]:
    q = select(_TABLE).where(and_(
        _TABLE.c.attempts < MAX_ATTEMPTS,
        or_(_TABLE.c.not_before.is_(None), _TABLE.c.not_before <= now),
    )).order_by(_TABLE.c.not_before, _TABLE.c.id)
    with database.engine.connect() as conn:
        for r in conn.execute(q):
            row = dict(r._mapping)
            key = row["book_id"]
            if key in skip or _is_held(key):
                continue
            return row
    return None


def _finish(row: dict, outcome: dict, now: datetime) -> None:
    """
    Chiude una riga secondo l'esito. Solo se nessuno l'ha richiesta di nuovo
    mentre si scriveva (`requested_at` invariato): una richiesta arrivata a
    meta' resta in coda, perche' i metadati letti potevano essere gia'
    vecchi.
    """
    same = and_(_TABLE.c.id == row["id"], _TABLE.c.requested_at == row["requested_at"])
    with database.engine.begin() as conn:
        if outcome["status"] == "failed":
            attempts = row["attempts"] + 1
            conn.execute(update(_TABLE).where(same).values(
                attempts=attempts,
                last_error=(outcome.get("reason") or "unknown error")[:1000],
                not_before=now + timedelta(seconds=RETRY_BASE_SECONDS * attempts),
            ))
            if attempts >= MAX_ATTEMPTS:
                log_message("error", "metadata",
                            f"EPUB metadata of book {row['book_id']} not written "
                            f"after {attempts} attempts, giving up: {outcome.get('reason')}")
        else:
            conn.execute(delete(_TABLE).where(same))


def _submit_write(op_type: str, payload: dict, library_path: str):
    """Una scrittura su metadata.db dal thread del lavoratore, attraverso la
    coda di scrittura che vive nel ciclo asyncio del server."""
    if _write_queue is None or _loop is None:
        raise RuntimeError("the metadata.db write queue is not installed")
    fut = asyncio.run_coroutine_threadsafe(_write_queue.submit(op_type, payload, library_path), _loop)
    return fut.result(timeout=WRITE_QUEUE_TIMEOUT)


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
        metadata = lib.get_file_metadata(book_id)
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
    return {"status": status, "reason": result.get("reason"), "changed": result.get("changed") or []}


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
