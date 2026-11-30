"""
«Converti formato» per piu' libri insieme, in sottofondo sul server.

**Perche' sul server e non nel browser** (26/11/2026, E6). Una conversione
con ebook-convert dura da qualche secondo a qualche minuto: su venti libri
e' un lavoro da un quarto d'ora, che un ciclo nella pagina perderebbe al
primo cambio di scheda. Qui il giro vive sul server, si interroga da
qualunque pagina e sopravvive alla chiusura del browser — come
l'importazione in blocco (ingest_import_job.py), da cui prende la tecnica:
task asyncio e non thread, perche' le scritture su metadata.db passano dalla
coda di scrittura (CalibreWriteQueue), che e' asincrona e vive sul loop
dell'applicazione.

**La forma dello stato e' quella comune** di background_jobs.py, la prima a
usarla: e' cio' che un futuro pannello dei lavori leggera'.

**Le regole del giro:**

  * un libro alla volta, nell'ordine dato;
  * un libro che ha GIA' il formato di destinazione si salta e si dice
    perche': non si sovrascrive mai un formato esistente;
  * un libro che fallisce si registra col motivo e il giro va avanti;
  * «Ferma» si rispetta dopo il libro in corso: ebook-convert non si
    interrompe a meta', e un formato mezzo scritto sarebbe peggio di niente;
  * il formato d'origine e' quello preferito dal libro (EPUB prima, vedi
    page_counter.pick_preferred_format), come nella conversione singola.

La conversione di un libro ripete i passi di `convert_book_format` in
api/books.py col ramo `add_as_format`: stesso nome del file, stessa
cartella, stessa scrittura `add_format` sulla coda.
"""

import asyncio
import os
import shutil
from typing import Optional

from starlette.concurrency import run_in_threadpool

from .. import config
from ..calibre.library import CalibreLibrary
from ..logging_utils import log_message
from . import background_jobs, converter, page_counter

KIND = "bulk_convert"


class _BookFailed(Exception):
    """Un libro che non si converte, col motivo leggibile."""


class _BookSkipped(Exception):
    """Un libro che non va convertito, col motivo leggibile."""


def status(viewer=None) -> dict:
    return background_jobs.snapshot_of(KIND, viewer)


def stop() -> bool:
    return background_jobs.request_stop(KIND)


def start(book_ids: list, library: str, target_format: str, started_by, write_queue) -> Optional[background_jobs.BackgroundJob]:
    """Avvia il giro. None se ce n'e' gia' uno in corso. `target_format`
    deve essere una chiave di converter.TARGET_EXTENSIONS (lo controlla la
    rotta, che sa rispondere 400)."""
    # Un id ripetuto si converte una volta sola: l'ordine e' quello della
    # prima comparsa.
    ids = list(dict.fromkeys(int(i) for i in book_ids))
    job = background_jobs.start(
        KIND, total=len(ids), started_by=started_by,
        params={"library": library, "target_format": target_format},
    )
    if job is None:
        return None
    try:
        job.task = asyncio.create_task(_run(job, ids, library, target_format, write_queue))
    except RuntimeError:
        # Nessun event loop: senza chiudere il giro, ogni avvio successivo
        # risponderebbe 409 per un lavoro che non esiste (stesso caso di
        # ingest_import_job.start).
        job.finish()
        raise
    return job


async def convert_one(library: str, book_id: int, target_format: str, write_queue) -> None:
    """Converte un libro e registra il nuovo formato. Solleva _BookSkipped
    se il libro ha gia' quel formato, _BookFailed col motivo se non riesce."""
    target_ext = converter.TARGET_EXTENSIONS[target_format]
    library_path = config.library_path(library)
    lib = CalibreLibrary(library_path)
    formats = [(f.get("format") or "").upper() for f in lib.get_formats(book_id)]
    if not formats:
        raise _BookFailed("This book has no available formats")
    if target_ext.upper() in formats:
        raise _BookSkipped(f"The book already has the {target_ext.upper()} format")
    source_format = page_counter.pick_preferred_format(formats)
    source_path = lib.get_format_file_path(book_id, source_format)
    if not source_path:
        raise _BookFailed(f"Format {source_format} was not found on disk")
    try:
        output_path = await run_in_threadpool(converter.convert_file, source_path, target_format)
    except converter.ConversionError as exc:
        raise _BookFailed(str(exc))
    tmp_dir = os.path.dirname(output_path)
    try:
        base_name = os.path.splitext(os.path.basename(source_path))[0]
        dest_path = os.path.join(os.path.dirname(source_path), f"{base_name}.{target_ext}")
        shutil.copyfile(output_path, dest_path)
        await write_queue.submit(
            "add_format",
            {"book_id": book_id, "fmt": target_ext.upper(),
             "size_bytes": os.path.getsize(dest_path), "name": base_name},
            library_path,
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


async def _run(job: background_jobs.BackgroundJob, ids: list, library: str, target_format: str, write_queue) -> None:
    lib = CalibreLibrary(config.library_path(library))
    try:
        for book_id in ids:
            if job.should_stop():
                break
            title = None
            try:
                row = lib.get_book(book_id)
                if row is None:
                    raise _BookFailed("Book not found")
                title = row.get("title")
                job.set_current(book_id, title)
                await convert_one(library, book_id, target_format, write_queue)
                job.record_success()
            except _BookSkipped as exc:
                job.record_skip(book_id, title, str(exc))
            except Exception as exc:
                # Qualunque errore resta di QUEL libro: il giro continua.
                job.record_failure(book_id, title, getattr(exc, "detail", None) or str(exc) or type(exc).__name__)
            # Un respiro fra un libro e l'altro: la coda di scrittura e'
            # condivisa con le richieste normali.
            await asyncio.sleep(0)
    finally:
        job.finish()
        s = job.snapshot()
        log_message(
            "info", "books",
            f"Bulk conversion to {target_format.upper()} in library '{library}' "
            f"{'interrupted' if s['interrupted'] else 'finished'}: "
            f"{s['succeeded']} converted, {s['skipped']} skipped, {s['failed']} failed",
        )
