"""
Importazione in blocco che vive sul SERVER, non nel browser.

Prima il pulsante "Importa tutti" era un ciclo nella pagina: una richiesta
HTTP per libro, e se si cambiava scheda l'operazione moriva a meta'. Su
dieci libri non si nota; su tremila e' un lavoro di minuti che nessuno puo'
stare a guardare, e interromperlo a meta' lascia la cartella in uno stato
che poi bisogna capire.

**Un lavoro della coda unica** (tappa 1b del piano API). Fino alla 1b il
giro era un task asyncio con lo stato in un dizionario di questo modulo.
Ora e' un lavoro `ingest.bulk_import` sulla corsia `bulk` (services/jobs.py,
services/library_jobs.py): si vede in `/api/v1/jobs`, si ferma anche da li',
e lo stato che `GET /api/kolibre/ingest/import-job` serve al sito ha la
forma di prima, letta dalla riga del lavoro.

**Le regole del giro:**

  * un giro alla volta: un secondo avvio mentre il primo e' in coda o gira
    risponde 409;
  * una voce alla volta; una voce che fallisce si registra col suo errore
    (errore per errore, non solo il conteggio: un'importazione che fallisce
    su trenta libri su tremila deve poter dire QUALI) e il giro continua;
  * «Ferma» si rispetta dopo la voce in corso: quelle gia' importate
    restano importate;
  * **un riavvio del server lo interrompe**: una voce importata a meta' (il
    file gia' copiato, la scheda non ancora scritta) non si riprende alla
    cieca, quindi il lavoro fallisce con `server_restarted` (come prevede il
    motore per i lavori che non si possono rifare da capo) e chi l'aveva
    chiesto lo rilancia sulle voci rimaste in attesa.

L'importazione di una voce passa per la coda di scrittura su metadata.db
(CatalogWriter), che e' asincrona e vive sul loop dell'applicazione:
ogni voce si importa su quel loop (`library_jobs.on_app_loop`), e il
lavoratore della coda ne aspetta l'esito.
"""

import asyncio
import json
from typing import Optional

from .. import database, models
from ..istanti import quando
from ..logging_utils import log_message
from . import jobs, library_jobs


def _vuoto() -> dict:
    """Lo stato di un'importazione mai avviata."""
    return {"running": False, "total": 0, "processed": 0, "imported": 0, "failed": [],
            "current": None, "started_at": None, "finished_at": None, "cancelled": False}


def status() -> dict:
    """
    Lo stato dell'ultima importazione in blocco, nella forma di sempre:
    `running`, `total`, `processed`, `imported`, `failed` (voce per voce),
    `current` (l'id della voce in lavorazione), `started_at`,
    `finished_at`, `cancelled`.

    Conteggi ed elenco dei falliti vengono dai dettagli in memoria mentre il
    giro gira, e dal risultato salvato quando e' finito. Di un giro fermato
    a meta' prima dell'ultimo riavvio resta solo quante voci erano passate.
    """
    job = library_jobs.latest_job(library_jobs.BULK_IMPORT)
    if job is None:
        return _vuoto()
    try:
        payload = json.loads(job.payload_json or "{}")
    except ValueError:
        payload = {}
    try:
        risultato = json.loads(job.result_json or "null") or {}
    except ValueError:
        risultato = {}
    dettagli = library_jobs.live_get(job.id) or risultato
    running = library_jobs.is_running(job)
    imported = int(dettagli.get("imported", 0))
    failed = list(dettagli.get("failed") or [])
    processed = imported + len(failed) if dettagli else int(risultato.get("done") or job.progress_current or 0)
    total = job.progress_total if job.progress_total is not None else len(payload.get("items") or [])
    return {
        "running": running,
        "total": int(total),
        "processed": processed,
        "imported": imported,
        "failed": failed,
        "current": dettagli.get("current") if running else None,
        "started_at": quando(job.started_at or job.created_at),
        "finished_at": quando(job.finished_at) if not running else None,
        "cancelled": bool(job.cancel_requested),
    }


def start(voci: list, write_queue, user_id: int) -> Optional[int]:
    """
    Mette in coda il giro (un lavoro `ingest.bulk_import`).

    `voci`: lista di (ingest_id, folder_name_destinazione); `user_id`: chi
    ha avviato il lavoro, per i controlli di visibilita' della cartella di
    ingest (che e' per utente dal 21/11/2026).
    Torna l'id del lavoro messo in coda, o None se un'importazione e' gia'
    in coda o in corso (la rotta vecchia guarda solo se e' vero o falso).

    Va chiamata dal loop dell'applicazione (la rotta e' `async`): qui si
    installa il ponte verso la coda di scrittura. Senza loop solleva
    RuntimeError prima di mettere in coda niente.
    """
    loop = asyncio.get_running_loop()
    if library_jobs.active_job(library_jobs.BULK_IMPORT) is not None:
        return None
    library_jobs.install_write_queue(write_queue, loop)
    voci = [[int(i), libreria] for i, libreria in voci]
    destinazioni = sorted({libreria for _, libreria in voci if libreria})
    library = destinazioni[0] if len(destinazioni) == 1 else None
    return jobs.enqueue(
        library_jobs.BULK_IMPORT, {"items": voci, "user_id": user_id},
        library_id=library_jobs.library_id_of(library) if library else None,
        resource_lock="bulk_import", priority=library_jobs.PRIORITY_USER,
        trigger_source="api", user_id=user_id,
    )


def stop() -> bool:
    """Chiede di fermarsi dopo il libro in corso. Quelli gia' importati restano."""
    job = library_jobs.active_job(library_jobs.BULK_IMPORT)
    if job is None:
        return False
    return jobs.cancel(job.id) in ("cancelling", "cancelled")


async def _importa_una(ingest_id: int, libreria: Optional[str], user_id: int, write_queue) -> None:
    """Una voce, sul loop dell'applicazione. Solleva l'errore della voce."""
    # Import differito: api/ingest.py importa questo modulo per avviare il
    # lavoro, e importarlo qui in cima farebbe un giro chiuso. La funzione
    # dell'endpoint e' async e accetta argomenti espliciti, quindi si puo'
    # chiamare direttamente passandole sessione e coda — nessuna copia della
    # logica di importazione, che e' lunga e delicata (compensazione in caso
    # di fallimento a meta').
    from ..api.ingest import import_book_from_ingest
    from .. import schemas

    db = database.SessionLocal()
    try:
        payload = schemas.IngestImportRequest(id=ingest_id, library=libreria)
        # L'utente va passato: chiamata da qui, la funzione dell'endpoint
        # non ha FastAPI che risolve i Depends, e senza riceveva il
        # segnaposto `Depends(...)` al posto dell'utente («'Depends'
        # object has no attribute 'is_admin'», ogni libro fallito, dal
        # 21/11 al 01/12/2026).
        utente = db.query(models.User).filter(models.User.id == user_id).first()
        if utente is None:
            raise RuntimeError("the user who started the import no longer exists")
        await import_book_from_ingest(payload, db=db, write_queue=write_queue, current_user=utente)
    finally:
        db.close()


def _titolo(ingest_id: int) -> str:
    db = database.SessionLocal()
    try:
        riga = db.query(models.IngestedBook.title).filter(models.IngestedBook.id == ingest_id).first()
        return riga[0] if riga else str(ingest_id)
    finally:
        db.close()


def run(ctx) -> dict:
    """Il lavoro `ingest.bulk_import` della coda unica: una voce alla volta,
    e fra una e l'altra il controllo di chi chiede di fermarsi."""
    voci = ctx.payload.get("items") or []
    user_id = ctx.payload.get("user_id")
    library_jobs.live_set(ctx.job_id, {"imported": 0, "failed": [], "current": None})
    ctx.progress(0, len(voci))
    fermato = False
    passate = 0
    for ingest_id, libreria in voci:
        if ctx.should_stop():
            fermato = True
            break
        library_jobs.live_update(ctx.job_id, lambda s: s.update(current=ingest_id))
        titolo = _titolo(ingest_id)
        try:
            library_jobs.on_app_loop(lambda wq: _importa_una(ingest_id, libreria, user_id, wq))
            library_jobs.live_update(ctx.job_id, lambda s: s.update(imported=s["imported"] + 1))
        except Exception as exc:
            dettaglio = getattr(exc, "detail", None) or str(exc)
            voce = {"id": ingest_id, "title": titolo, "error": str(dettaglio)[:200]}
            library_jobs.live_update(ctx.job_id, lambda s: s["failed"].append(voce))
        passate += 1
        ctx.progress(passate, len(voci))

    library_jobs.live_update(ctx.job_id, lambda s: s.update(current=None))
    finale = library_jobs.live_get(ctx.job_id) or {}
    log_message(
        "info", "ingest",
        f"Bulk import {'stopped' if fermato else 'finished'}: "
        f"{finale.get('imported', 0)} imported, {len(finale.get('failed') or [])} failed",
    )
    if fermato:
        raise jobs.Cancelled()
    return finale
