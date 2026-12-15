"""
«Converti formato» per piu' libri insieme, in sottofondo sul server.

**Perche' sul server e non nel browser** (26/11/2026, E6). Una conversione
con ebook-convert dura da qualche secondo a qualche minuto: su venti libri
e' un lavoro da un quarto d'ora, che un ciclo nella pagina perderebbe al
primo cambio di scheda. Qui il giro vive sul server, si interroga da
qualunque pagina e sopravvive alla chiusura del browser.

**Un lavoro della coda unica** (tappa 1b del piano API). Fino alla 1b il
giro era un task asyncio con lo stato in un registro in memoria
(`background_jobs.py`, tolto). Ora e' un lavoro `book.bulk_convert` sulla
corsia `bulk` (services/jobs.py, services/library_jobs.py): si vede in
`/api/v1/jobs` e si ferma anche da li'. Le scritture su metadata.db passano
ancora dalla coda di scrittura (CatalogWriter), che e' asincrona e vive
sul loop dell'applicazione: ogni libro si converte su quel loop, e il
lavoratore della coda aspetta il suo esito (`library_jobs.on_app_loop`).

**La forma dello stato e' quella comune** dei lavori in sottofondo, che
`GET /api/kolibre/books/convert-job` serve al sito come prima:

    job_id           l'id del lavoro nella coda, come stringa; None solo
                     nello stato «mai avviato» di `idle_snapshot`
    kind             "bulk_convert"
    running          vero finche' il giro non e' finito (anche in attesa)
    started_by       {"id", "username"} di chi l'ha avviato, o None
    started_by_you   vero se chi legge e' chi l'ha avviato
    started_at       ISO 8601 col fuso; finished_at idem, None finche' gira
    total            quanti libri in tutto
    processed        quanti ne sono passati: succeeded + failed + skipped
    succeeded        riusciti
    failed           falliti (il conteggio; il dettaglio e' in `errors`)
    skipped          saltati (il dettaglio e' in `skips`)
    current          {"id", "title"} del libro in lavorazione, o None
    errors           [{"id", "title", "reason"}], uno per fallito
    skips            [{"id", "title", "reason"}], uno per saltato
    stop_requested   qualcuno ha chiesto di fermarlo
    interrupted      si e' fermato PRIMA della fine perche' gliel'hanno
                     chiesto: distingue «finito» da «interrotto»
    params           biblioteca e formato di destinazione

**Privacy fra persone.** I libri di un giro sono di chi l'ha avviato. A chi
NON l'ha avviato (e non e' amministratore) lo stato arriva senza titoli:
`current`, `errors`, `skips` vuoti e `params` vuoto. Restano i conteggi e chi
l'ha avviato — quanto basta a capire perche' un secondo avvio risponde 409.

**Le regole del giro:**

  * un giro alla volta: un secondo avvio mentre il primo e' in coda o gira
    risponde 409;
  * un libro alla volta, nell'ordine dato;
  * un libro che ha GIA' il formato di destinazione si salta e si dice
    perche': non si sovrascrive mai un formato esistente;
  * un libro che fallisce si registra col motivo e il giro va avanti;
  * «Ferma» (o l'annullamento da `/api/v1/jobs/{id}/cancel`) si rispetta
    dopo il libro in corso: ebook-convert non si interrompe a meta', e un
    formato mezzo scritto sarebbe peggio di niente;
  * il formato d'origine e' quello preferito dal libro (EPUB prima, vedi
    page_counter.pick_preferred_format), come nella conversione singola;
  * un riavvio del server interrompe il giro (fallisce con
    `server_restarted`), come prima: vedi library_jobs.py.

La conversione di un libro ripete i passi di `convert_book_format` in
services/operations/books.py col ramo `add_as_format`: stesso nome del file, stessa
cartella, stessa scrittura `add_format` sulla coda.

**I libri sono i loro id** (`books.id`, dal cambio dell'id): la biblioteca
di ognuno si ricava dal libro, e una selezione puo' anche venire da piu'
biblioteche.
"""

import asyncio
import json
import os
import shutil
from typing import Optional

from starlette.concurrency import run_in_threadpool

from .. import config, database, models
from ..calibre.library import CalibreLibrary
from ..istanti import quando
from ..logging_utils import log_message
from . import book_records, converter, jobs, library_jobs, page_counter

#: Il nome del tipo nella forma dello stato (`kind`), quello di prima: il sito
#: lo riceve cosi'. Il tipo nella coda unica e' `library_jobs.BULK_CONVERT`.
KIND = "bulk_convert"


class _BookFailed(Exception):
    """Un libro che non si converte, col motivo leggibile."""


class _BookSkipped(Exception):
    """Un libro che non va convertito, col motivo leggibile."""


def _libraries_of(ids: list) -> dict:
    """{id: cartella} dei libri, con una sessione sua."""
    db = database.SessionLocal()
    try:
        return book_records.libraries_of(db, ids)
    finally:
        db.close()


# ── Avviare, fermare, guardare ───────────────────────────────────────────


def start(book_ids: list, target_format: str, started_by, write_queue) -> Optional[dict]:
    """
    Mette in coda il giro (un lavoro `book.bulk_convert`) e torna
    `{"job_id", "total"}`; None se un giro e' gia' in coda o in corso.
    `target_format` deve essere una chiave di converter.TARGET_EXTENSIONS
    (lo controlla la rotta, che sa rispondere 400; e controlla anche che chi
    chiede possa modificare i libri).

    Va chiamata dal loop dell'applicazione (la rotta e' `async`): il giro
    scrive su metadata.db attraverso la coda di scrittura, che vive su quel
    loop, e qui se ne installa il ponte (library_jobs.install_write_queue).
    Senza loop solleva RuntimeError prima di mettere in coda, come faceva
    `asyncio.create_task` quando il giro era un task.
    """
    loop = asyncio.get_running_loop()
    if library_jobs.active_job(library_jobs.BULK_CONVERT) is not None:
        return None
    library_jobs.install_write_queue(write_queue, loop)
    # Un id ripetuto si converte una volta sola: l'ordine e' quello della
    # prima comparsa.
    ids = list(dict.fromkeys(int(i) for i in book_ids))
    cartelle = _libraries_of(ids)
    diverse = sorted(set(cartelle.values()))
    # `library` e' la biblioteca dei libri se e' una sola (il caso della
    # tabella dei libri), altrimenti None.
    library = diverse[0] if len(diverse) == 1 else None
    job_id = jobs.enqueue(
        library_jobs.BULK_CONVERT,
        {"book_ids": ids, "target_format": target_format, "library": library},
        library_id=library_jobs.library_id_of(library) if library else None,
        # Un giro alla volta, come prima: il secondo aspetterebbe il primo.
        resource_lock="bulk_convert", priority=library_jobs.PRIORITY_USER,
        trigger_source="api", user_id=getattr(started_by, "id", None),
    )
    return {"job_id": str(job_id), "total": len(ids)}


def stop() -> bool:
    """Chiede di fermarsi dopo il libro in corso. False se non gira niente."""
    job = library_jobs.active_job(library_jobs.BULK_CONVERT)
    if job is None:
        return False
    return jobs.cancel(job.id) in ("cancelling", "cancelled")


def status(viewer=None) -> dict:
    """Lo stato dell'ultimo giro, nella forma comune (vedi in cima)."""
    return snapshot(library_jobs.latest_job(library_jobs.BULK_CONVERT), viewer)


def idle_snapshot() -> dict:
    """Lo stato di un giro mai avviato: stessa forma di uno vero, cosi' chi
    legge non ha casi a parte."""
    return {
        "job_id": None, "kind": KIND, "running": False,
        "started_by": None, "started_by_you": False,
        "started_at": None, "finished_at": None,
        "total": 0, "processed": 0, "succeeded": 0, "failed": 0, "skipped": 0,
        "current": None, "errors": [], "skips": [],
        "stop_requested": False, "interrupted": False, "params": {},
    }


def _username(user_id) -> Optional[dict]:
    if user_id is None:
        return None
    db = database.SessionLocal()
    try:
        utente = db.get(models.User, user_id)
        return {"id": utente.id, "username": utente.username} if utente is not None else None
    finally:
        db.close()


def snapshot(job, viewer=None) -> dict:
    """
    La riga del lavoro, nella forma comune. I conteggi e gli elenchi vengono
    dai dettagli in memoria mentre il giro gira, e dal risultato salvato
    quando e' finito; il resto dalla riga.

    `viewer` e' un models.User, o None per chi legge dall'interno del
    server (vede tutto). A chi non ha avviato il giro, e non e'
    amministratore, arriva senza titoli.
    """
    if job is None:
        return idle_snapshot()
    try:
        payload = json.loads(job.payload_json or "{}")
    except ValueError:
        payload = {}
    try:
        risultato = json.loads(job.result_json or "null") or {}
    except ValueError:
        risultato = {}
    dettagli = library_jobs.live_get(job.id) or risultato
    total = job.progress_total if job.progress_total is not None else len(payload.get("book_ids") or [])
    succeeded = int(dettagli.get("succeeded", 0))
    failed = int(dettagli.get("failed", 0))
    skipped = int(dettagli.get("skipped", 0))
    processed = succeeded + failed + skipped
    if not dettagli:
        # Fermato o caduto dopo un riavvio: della riga resta l'avanzamento.
        processed = int(risultato.get("done") or job.progress_current or 0)
    running = library_jobs.is_running(job)
    s = {
        "job_id": str(job.id), "kind": KIND, "running": running,
        "started_by": _username(job.created_by_user_id), "started_by_you": False,
        "started_at": quando(job.started_at or job.created_at),
        "finished_at": quando(job.finished_at) if not running else None,
        "total": int(total), "processed": processed,
        "succeeded": succeeded, "failed": failed, "skipped": skipped,
        "current": (dettagli.get("current") if running else None),
        "errors": list(dettagli.get("errors") or []),
        "skips": list(dettagli.get("skips") or []),
        "stop_requested": bool(job.cancel_requested),
        "interrupted": job.status == "cancelled" and processed < int(total),
        "params": {"library": payload.get("library"), "target_format": payload.get("target_format")},
    }
    starter = job.created_by_user_id
    s["started_by_you"] = viewer is not None and starter is not None and viewer.id == starter
    if viewer is not None and not s["started_by_you"] and not getattr(viewer, "is_admin", False):
        s.update(current=None, errors=[], skips=[], params={})
    return s


# ── Il giro ──────────────────────────────────────────────────────────────


async def convert_one(book_id: int, target_format: str, write_queue) -> None:
    """Converte un libro e registra il nuovo formato. Solleva _BookSkipped
    se il libro ha gia' quel formato, _BookFailed col motivo se non riesce."""
    target_ext = converter.TARGET_EXTENSIONS[target_format]
    library = _libraries_of([book_id]).get(int(book_id))
    if library is None:
        raise _BookFailed("Book not found")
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


def run(ctx) -> dict:
    """
    Il lavoro `book.bulk_convert` della coda unica: un libro alla volta,
    nell'ordine dato. Ogni libro si converte sul loop dell'applicazione
    (`convert_one`, che aspetta la coda di scrittura); il lavoratore aspetta
    il suo esito e poi guarda se deve fermarsi.
    """
    ids = [int(i) for i in ctx.payload.get("book_ids") or []]
    target_format = ctx.payload["target_format"]
    cartelle = _libraries_of(ids)
    dettagli = {"succeeded": 0, "failed": 0, "skipped": 0, "current": None, "errors": [], "skips": []}
    library_jobs.live_set(ctx.job_id, dettagli)
    ctx.progress(0, len(ids))
    fatti = 0
    fermato = False
    try:
        for book_id in ids:
            if ctx.should_stop():
                fermato = True
                break
            title = None
            try:
                row = (CalibreLibrary(config.library_path(cartelle[book_id])).get_book(book_id)
                       if book_id in cartelle else None)
                if row is None:
                    raise _BookFailed("Book not found")
                title = row.get("title")
                library_jobs.live_update(ctx.job_id, lambda s: s.update(current={"id": book_id, "title": title}))
                library_jobs.on_app_loop(lambda wq: convert_one(book_id, target_format, wq))
                library_jobs.live_update(ctx.job_id, lambda s: s.update(succeeded=s["succeeded"] + 1))
            except _BookSkipped as exc:
                voce = {"id": book_id, "title": title, "reason": str(exc)[:300]}
                library_jobs.live_update(ctx.job_id, lambda s: (s["skips"].append(voce),
                                                                s.update(skipped=s["skipped"] + 1)))
            except Exception as exc:
                # Qualunque errore resta di QUEL libro: il giro continua.
                motivo = getattr(exc, "detail", None) or str(exc) or type(exc).__name__
                voce = {"id": book_id, "title": title, "reason": str(motivo)[:300]}
                library_jobs.live_update(ctx.job_id, lambda s: (s["errors"].append(voce),
                                                                s.update(failed=s["failed"] + 1)))
            fatti += 1
            ctx.progress(fatti, len(ids))
    finally:
        library_jobs.live_update(ctx.job_id, lambda s: s.update(current=None))
        finale = library_jobs.live_get(ctx.job_id) or {}
        log_message(
            "info", "books",
            f"Bulk conversion to {target_format.upper()} in {', '.join(sorted(set(cartelle.values()))) or '-'} "
            f"{'interrupted' if fermato else 'finished'}: "
            f"{finale.get('succeeded', 0)} converted, {finale.get('skipped', 0)} skipped, "
            f"{finale.get('failed', 0)} failed",
        )
    if fermato:
        raise jobs.Cancelled()
    return finale
