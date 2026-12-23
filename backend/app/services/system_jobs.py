"""
I lavori di sistema nella coda unica, e il pianificatore che li mette in
coda a orario (tappa 1b del piano API, voce 4).

**Da zero.** Oltre all'ingest (services/ingest_jobs.py) il server faceva
altre cose in sottofondo, ognuna a modo suo:

  * il controllo del legame coi lettori (services/salute_dei_lettori.py)
    era un thread con lo stato in memoria;
  * l'elaborazione delle letture mandate da un lettore
    (services/reading_processing.py) aveva un thread suo con una coda in
    memoria;
  * dopo l'importazione di una biblioteca il ricalcolo di pagine e impronte
    era un `BackgroundTasks` di FastAPI, e lo stesso la conversione delle
    posizioni delle note appena arrivate da un lettore;
  * tre cicli `asyncio` in main.py: le statistiche e il cestino dei libri
    una volta al giorno, le posizioni delle note ogni cinque minuti.

Nessuno di questi si vedeva, e un riavvio li perdeva. Qui diventano lavori
della coda (services/jobs.py): si vedono in `/api/v1/jobs`, hanno una
corsia, e quelli rimasti a meta' da un arresto ripartono.

**I tipi registrati qui** (corsia; lucchetto; chiave di accorpamento):

  * `interventions.check_device_health` (bulk; nessuno;
    `interventions:device_health`) — il controllo del legame coi lettori.
    Legge ogni file di ogni biblioteca: e' un lavoro sulle biblioteche
    intere.
  * `readings.process_statistics` e `readings.process_readings` (fast,
    priorita' alta; `readings:processing`; `readings:{tipo}:{lettore}`) —
    l'elaborazione dopo una Sync. Vedi la testa di reading_processing.py
    per la scelta della corsia.
  * `library.recompute_after_import` (bulk; `library:{cartella}`;
    `library:{cartella}:recompute_after_import`) — pagine e impronte di
    tutti i libri di una biblioteca appena importata.
  * `annotations.convert_new_positions` (fast; `annotations:positions`;
    `annotations:convert_new_positions`) — il punto nel libro delle note
    appena arrivate da un lettore.
  * `system.backfill_highlight_positions` (fast; `annotations:positions`;
    `system:backfill_highlight_positions`) — il giro periodico delle
    posizioni, con la pulizia delle cache in memoria.
  * `annotations.recompute_positions` (fast; `annotations:positions`;
    `annotations:recompute_positions:{persona}`) — le posizioni fallite
    delle note di una persona, rimesse in coda e ritentate subito
    (`POST /api/v1/highlights/recompute-positions`).
  * `system.daily_maintenance` (bulk, priorita' alta; nessuno;
    `system:daily_maintenance`) — statistiche, conflitti coi lettori,
    impronte storiche, cestino dei libri, cache dei metadati, storico
    della coda.

I lavori di rete (gli autori da Wikipedia) stanno in network_jobs.py.

**Il pianificatore.** Un thread leggero che non lavora: ogni
`SCHEDULER_POLL_SECONDS` guarda l'orologio e mette in coda i lavori periodici
la cui cadenza e' scaduta. Il lavoro lo fanno i lavoratori della coda, e
cosi' anche i lavori periodici si vedono e hanno uno storico. La cadenza e'
quella di prima: subito all'avvio, poi ogni 24 ore la manutenzione e ogni 5
minuti le posizioni delle note. L'istante si passa a `Scheduler.tick`, cosi'
le prove non aspettano 24 ore vere.

**Lo stato dei giri lunghi.** Il controllo del legame coi lettori e il giro
degli autori hanno una rotta di stato che il sito interroga, con elenchi
(i libri da rifare, gli autori non trovati). Mentre il lavoro gira, il
gestore scrive il suo stato parziale in `result_json` della sua riga
(`save_state`); alla fine il motore ci scrive quello che il gestore
restituisce, cioe' lo stato finale. La rotta legge l'ultima riga di quel
tipo (`latest`): lo stato sopravvive al riavvio.
"""

import asyncio
import json
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from .. import database, models
from ..logging_utils import log_message
from . import jobs

DEVICE_HEALTH = "interventions.check_device_health"
READINGS_STATISTICS = "readings.process_statistics"
READINGS_CHARACTERS = "readings.process_readings"
LIBRARY_RECOMPUTE = "library.recompute_after_import"
CONVERT_NEW_POSITIONS = "annotations.convert_new_positions"
BACKFILL_POSITIONS = "system.backfill_highlight_positions"
RECOMPUTE_POSITIONS = "annotations.recompute_positions"
DAILY_MAINTENANCE = "system.daily_maintenance"

#: La cadenza dei lavori periodici, come i cicli di main.py che sostituiscono.
DAILY_MAINTENANCE_INTERVAL_SECONDS = 86400  # un giorno
# Breve di proposito (non giornaliero come le statistiche): una nota appena
# arrivata da un lettore deve avere il suo punto nel libro entro pochi
# minuti. Le note di una Sync hanno comunque il loro lavoro subito
# (`convert_new_positions`): questo giro e' la rete per le altre strade.
BACKFILL_POSITIONS_INTERVAL_SECONDS = 300  # cinque minuti

#: Ogni quanto il pianificatore guarda l'orologio.
SCHEDULER_POLL_SECONDS = 30.0

#: Priorita' piu' alta del normale (100): l'elaborazione di una Sync non
#: deve aspettare in fila dietro a una raffica di file nell'ingest, e la
#: manutenzione del giorno non dietro alla qualita' di tutte le biblioteche.
HIGH_PRIORITY = 150


# ── Lo stato dei giri lunghi, nella loro riga ─────────────────────────────


def latest(kind: str):
    """L'ultima riga di questo tipo (staccata dalla sessione), o None."""
    db = database.SessionLocal()
    try:
        job = db.query(models.Job).filter(models.Job.kind == kind).order_by(models.Job.id.desc()).first()
        if job is not None:
            db.expunge(job)
        return job
    finally:
        db.close()


def read_state(job) -> dict:
    """Lo stato scritto dal gestore nella riga (parziale o finale), o {}."""
    if job is None or not job.result_json:
        return {}
    try:
        stato = json.loads(job.result_json)
    except ValueError:
        return {}
    return stato if isinstance(stato, dict) else {}


def save_state(job_id: int, state: dict) -> None:
    """Lo stato parziale di un lavoro in corso, nella sua riga. Una
    transazione di pochi millisecondi, che tocca solo `result_json`: il
    motore e una richiesta d'annullamento scrivono altre colonne."""
    db = database.SessionLocal()
    try:
        job = db.get(models.Job, job_id)
        if job is not None:
            job.result_json = json.dumps(state, ensure_ascii=False, default=str)
            db.commit()
    finally:
        db.close()


def created_at(job_id: int):
    """Quando il lavoro e' stato chiesto (UTC ingenuo), o None."""
    db = database.SessionLocal()
    try:
        job = db.get(models.Job, job_id)
        return job.created_at if job is not None else None
    finally:
        db.close()


# ── Il controllo del legame coi lettori ───────────────────────────────────


def _device_health(ctx) -> dict:
    from . import salute_dei_lettori
    return salute_dei_lettori.run_job(ctx)


def check_device_health(libraries: list, user_id=None) -> int:
    return jobs.enqueue(DEVICE_HEALTH, {"libraries": list(libraries)}, user_id=user_id,
                        dedupe_key="interventions:device_health", trigger_source="api")


# ── L'elaborazione delle letture ──────────────────────────────────────────


def _readings_statistics(ctx) -> dict:
    from . import reading_processing
    return reading_processing.run_statistics(ctx)


def _readings_characters(ctx) -> dict:
    from . import reading_processing
    return reading_processing.run_readings(ctx)


def process_statistics(device_id: int, payload: dict) -> int:
    return jobs.enqueue(READINGS_STATISTICS, payload, resource_lock="readings:processing",
                        dedupe_key=f"readings:statistics:{device_id}")


def process_readings(device_id: int, payload: dict) -> int:
    return jobs.enqueue(READINGS_CHARACTERS, payload, resource_lock="readings:processing",
                        dedupe_key=f"readings:characters:{device_id}")


# ── Dopo l'importazione di una biblioteca ─────────────────────────────────

#: La coda di scrittura di metadata.db e il ciclo asyncio dove vive: il
#: ricalcolo delle pagine scrive la colonna `pages` attraverso di lei.
#: Li consegna main.py all'avvio (`install`). Spariranno con la coda di
#: scrittura (tappa 1c).
_write_queue = None
_loop: Optional[asyncio.AbstractEventLoop] = None


def install(write_queue, loop: asyncio.AbstractEventLoop) -> None:
    global _write_queue, _loop
    _write_queue, _loop = write_queue, loop


def _library_recompute(ctx) -> dict:
    from .operations import libraries
    if _write_queue is None or _loop is None:
        raise RuntimeError("the metadata.db write queue is not installed")
    return libraries.recompute_after_import(ctx.payload["folder_name"], _write_queue, _loop)


def recompute_after_import(folder_name: str, library_id=None, user_id=None) -> int:
    return jobs.enqueue(LIBRARY_RECOMPUTE, {"folder_name": folder_name}, library_id=library_id,
                        user_id=user_id, resource_lock=f"library:{folder_name}",
                        dedupe_key=f"library:{folder_name}:recompute_after_import", trigger_source="api")


# ── Le posizioni delle note ───────────────────────────────────────────────


def _convert_new_positions(ctx) -> dict:
    from . import highlight_position
    return {"converted": highlight_position.converti_subito_le_nuove()}


def convert_new_positions() -> int:
    return jobs.enqueue(CONVERT_NEW_POSITIONS, {}, resource_lock="annotations:positions",
                        dedupe_key="annotations:convert_new_positions")


def backfill_highlight_positions_once() -> int:
    """Un giro: libera le cache in memoria e converte un lotto di posizioni.
    Era `_backfill_highlight_positions_once` di main.py."""
    from ..calibre.library import purge_expired_book_lists
    from . import highlight_position, stardict_service

    db = database.SessionLocal()
    try:
        # La cache delle liste libri si libera anche quando il server e'
        # fermo: senza, una biblioteca aperta una volta e mai piu' resta
        # in memoria finche' il processo vive.
        purge_expired_book_lists()
        stardict_service.purge_idle_dictionaries()
        return highlight_position.backfill_pending_device_positions(db)
    finally:
        db.close()


def _backfill_positions(ctx) -> dict:
    return {"attempted": backfill_highlight_positions_once()}


def enqueue_backfill_positions() -> int:
    return jobs.enqueue(BACKFILL_POSITIONS, {}, resource_lock="annotations:positions",
                        dedupe_key="system:backfill_highlight_positions", trigger_source="schedule")


#: Il tetto delle note tentate in un giro di `annotations.recompute_positions`
#: oltre a quelle rimesse in coda: il giro converte anche le note di altre
#: strade rimaste senza punto, e senza tetto una nota che restasse senza
#: stato lo farebbe girare per sempre. Quelle che restano le prende il giro
#: periodico.
RECOMPUTE_POSITIONS_EXTRA = 400


def _recompute_positions(ctx) -> dict:
    """
    Le posizioni fallite delle note di una persona, ritentate adesso.

    Prima rimette in coda le note `failed` e `libro_assente` (di una sola
    biblioteca se il payload ha `library_slug`), come faceva la rotta
    vecchia `retry-failed-positions` fino alla 7a; poi le converte a lotti,
    invece di lasciarle al
    giro periodico di cinque minuti. Fra un lotto e l'altro guarda se deve
    fermarsi. Il risultato: `reset` (quante rimesse in coda) e `attempted`
    (quante tentate: una che fallisce di nuovo conta, e resta `failed`).
    """
    from . import highlight_position

    payload = ctx.payload
    db = database.SessionLocal()
    try:
        rimesse = highlight_position.rimetti_in_coda_le_fallite(db, int(payload["user_id"]),
                                                                payload.get("library_slug"))
        db.commit()
        tetto = rimesse + RECOMPUTE_POSITIONS_EXTRA
        tentate = 0
        ctx.progress(0, rimesse)
        while tentate < tetto and not ctx.should_stop():
            n = highlight_position.backfill_pending_device_positions(db)
            if not n:
                break
            tentate += n
            ctx.progress(min(tentate, rimesse) if rimesse else tentate)
    finally:
        db.close()
    log_message("info", "annotations",
                f"Recompute positions (job {ctx.job_id}): {rimesse} failed position(s) put back, "
                f"{tentate} attempted.")
    return {"reset": rimesse, "attempted": tentate}


def recompute_positions(user_id: int, library_slug: Optional[str] = None,
                        library_id: Optional[int] = None) -> int:
    """Mette in coda `annotations.recompute_positions` per una persona. Un
    lavoro in attesa della stessa persona non si raddoppia (`dedupe_key`);
    il 409 di chi ne trova uno attivo lo da' la rotta (`active_recompute`)."""
    return jobs.enqueue(RECOMPUTE_POSITIONS, {"user_id": user_id, "library_slug": library_slug},
                        library_id=library_id, user_id=user_id, resource_lock="annotations:positions",
                        dedupe_key=f"annotations:recompute_positions:{user_id}", trigger_source="api")


def active_recompute(user_id: int):
    """Il lavoro `annotations.recompute_positions` di questa persona non
    ancora finito, o None."""
    db = database.SessionLocal()
    try:
        riga = (db.query(models.Job)
                .filter(models.Job.kind == RECOMPUTE_POSITIONS, models.Job.status.in_(jobs.ACTIVE),
                        models.Job.created_by_user_id == user_id)
                .order_by(models.Job.id).first())
        if riga is not None:
            db.expunge(riga)
        return riga
    finally:
        db.close()


# ── La manutenzione del giorno ────────────────────────────────────────────


def refresh_statistics_once() -> None:
    """Le statistiche: conversioni rimaste indietro, depositi dei lettori,
    soglie, sessioni, cache. Era la prima parte di `_refresh_stats_once` di
    main.py; solleva se qualcosa non va, e chi chiama lo registra."""
    from . import letture_service, reading_thresholds, stats_service

    db = database.SessionLocal()
    try:
        # Le conversioni in caratteri rimaste indietro ripartono da sole
        # (D8 + il caso delle 89 righe ferme, 23/11/2026): prima si
        # rimettono in coda le `failed` vecchie di un giorno, poi si
        # smaltisce TUTTO l'arretrato, e solo dopo si rielabora e si
        # deriva — cosi' le righe appena risolte arricchiscono le
        # sessioni nello stesso giro invece che al prossimo.
        letture_service.ritenta_fallite(db)
        letture_service.smaltisci_conversioni(db)
        stats_service.reprocess_all_device_backups(db)
        # Le soglie si rivedono PRIMA della derivazione, che le usa.
        reading_thresholds.refresh(db)
        letture_service.derive_reading_sessions(db)
        stats_service.refresh_stats_cache(db)
    finally:
        db.close()


def check_device_conflicts_once() -> None:
    """I conflitti fra i file del server e le copie sui lettori
    (services/device_conflicts.py): ricalcola i capitoli e chiude quello che
    si e' risolto da se'."""
    from . import device_conflicts

    db = database.SessionLocal()
    try:
        device_conflicts.check_all(db)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def prune_fingerprint_history_once() -> None:
    """Le impronte storiche che nessuno cita piu' se ne vanno (voce 1.4,
    08/12/2026). La regola e' `fingerprints.prune_history`: si tiene
    un'impronta finche' la cita una copia su un lettore, l'inventario, un
    file «da rivedere», un conflitto aperto o il deposito delle statistiche
    di un lettore; se un deposito non si legge non si pota niente. Va DOPO
    i depositi e i conflitti: un deposito appena ricaricato o un conflitto
    appena chiuso non devono trattenere un'impronta che non serve piu'."""
    from . import fingerprints

    db = database.SessionLocal()
    try:
        fingerprints.prune_history(db)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def book_trash_once() -> dict:
    """Il cestino dei libri (D10, piano 8.11): la cancellazione vera dei
    libri nel cestino da piu' di 30 giorni, e le cartelle rimaste."""
    from . import book_trash

    db = database.SessionLocal()
    try:
        return book_trash.daily_maintenance(db)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def prune_metadata_cache_once() -> int:
    """La cache dei candidati dei metadati (D6, services/metadata_cache.py):
    le ricerche piu' vecchie di 30 giorni se ne vanno. Torna quante."""
    from . import metadata_cache

    db = database.SessionLocal()
    try:
        tolte = metadata_cache.prune(db)
        db.commit()
        return tolte
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _metadata_sources_daily() -> dict:
    """Le fonti dei metadati (tappa M2): la loro cache scaduta, e il caso di
    prova di quelle usate (services/metadata_sources.py)."""
    from . import metadata_sources
    return metadata_sources.manutenzione_del_giorno()


def prune_jobs_once() -> int:
    """Lo storico della coda: le righe finite il cui tempo e' passato. Il
    motore lo fa gia' ogni ora; qui resta tracciato nel giro del giorno."""
    return jobs.prune()


#: I passi della manutenzione, in ordine. Ognuno nel suo `try`: il primo
#: che fallisce non deve far saltare gli altri (la regola dei cicli di
#: main.py, che erano separati). Il messaggio del registro e' quello di
#: prima, per chi lo cerca.
DAILY_STEPS = (
    ("statistics", "stats", "Periodic statistics refresh failed", refresh_statistics_once),
    ("device_conflicts", "devices", "Periodic device-conflict check failed", check_device_conflicts_once),
    ("fingerprint_history", "devices", "Periodic fingerprint history pruning failed",
     prune_fingerprint_history_once),
    ("book_trash", "books", "Daily book trash maintenance failed", book_trash_once),
    ("metadata_cache", "metadata", "Pruning the metadata search cache failed", prune_metadata_cache_once),
    ("metadata_sources", "metadata", "Daily metadata sources maintenance failed", _metadata_sources_daily),
    ("jobs_history", "jobs", "Pruning old jobs failed", prune_jobs_once),
)


def run_daily_maintenance(ctx=None) -> dict:
    """
    I passi della manutenzione del giorno, uno dopo l'altro. Torna l'esito
    di ciascuno; se uno o piu' sono falliti solleva alla fine, cosi' il
    lavoro risulta fallito nella coda e il motivo si legge nella riga.
    Fra un passo e l'altro guarda se deve fermarsi.
    """
    esiti, falliti = {}, []
    for i, (nome, categoria, messaggio, passo) in enumerate(DAILY_STEPS):
        if ctx is not None:
            ctx.check()
            ctx.progress(i, len(DAILY_STEPS), nome)
        try:
            risultato = passo()
            esiti[nome] = risultato if isinstance(risultato, (dict, int)) else "ok"
        except Exception as exc:
            log_message("warning", categoria, f"{messaggio}: {exc}")
            esiti[nome] = f"failed: {exc}"
            falliti.append(nome)
    if ctx is not None:
        ctx.progress(len(DAILY_STEPS), len(DAILY_STEPS), "done")
    if falliti:
        raise RuntimeError(f"Daily maintenance steps failed: {', '.join(falliti)}")
    return esiti


def _daily_maintenance(ctx) -> dict:
    return run_daily_maintenance(ctx)


def enqueue_daily_maintenance() -> int:
    return jobs.enqueue(DAILY_MAINTENANCE, {}, dedupe_key="system:daily_maintenance",
                        trigger_source="schedule")


# ── Registrazione ─────────────────────────────────────────────────────────

jobs.register(DEVICE_HEALTH, "bulk", _device_health)
jobs.register(READINGS_STATISTICS, "fast", _readings_statistics, priority=HIGH_PRIORITY)
jobs.register(READINGS_CHARACTERS, "fast", _readings_characters, priority=HIGH_PRIORITY)
jobs.register(LIBRARY_RECOMPUTE, "bulk", _library_recompute)
jobs.register(CONVERT_NEW_POSITIONS, "fast", _convert_new_positions)
jobs.register(BACKFILL_POSITIONS, "fast", _backfill_positions)
jobs.register(RECOMPUTE_POSITIONS, "fast", _recompute_positions)
jobs.register(DAILY_MAINTENANCE, "bulk", _daily_maintenance, priority=HIGH_PRIORITY)


# ── Il pianificatore ──────────────────────────────────────────────────────


@dataclass
class Periodic:
    kind: str
    interval_seconds: float
    enqueue: Callable[[], int]


def default_schedule() -> list:
    """I lavori periodici, con la cadenza letta adesso dalle costanti del
    modulo (una prova le puo' cambiare)."""
    return [
        Periodic(DAILY_MAINTENANCE, DAILY_MAINTENANCE_INTERVAL_SECONDS, enqueue_daily_maintenance),
        Periodic(BACKFILL_POSITIONS, BACKFILL_POSITIONS_INTERVAL_SECONDS, enqueue_backfill_positions),
    ]


class Scheduler:
    """
    Mette in coda i lavori periodici quando scade la loro cadenza. Non fa
    il lavoro: lo fanno i lavoratori della coda.

    `tick(now)` riceve l'istante (secondi, un orologio che solo cresce): il
    thread gli passa `time.monotonic()`, una prova un numero qualunque. Al
    primo `tick` tutti i lavori sono scaduti, come i cicli di prima che
    lavoravano subito all'avvio e poi dormivano. Un lavoro ancora in attesa
    non si raddoppia (la chiave di accorpamento lo sposta e basta).
    """

    def __init__(self, schedule: Optional[list] = None):
        self.schedule = schedule if schedule is not None else default_schedule()
        self._due: dict = {}

    def tick(self, now: float) -> list:
        """Mette in coda i lavori scaduti; torna i loro tipi."""
        messi = []
        for voce in self.schedule:
            scade = self._due.get(voce.kind)
            if scade is not None and now < scade:
                continue
            try:
                voce.enqueue()
                messi.append(voce.kind)
            except Exception as exc:
                log_message("warning", "jobs", f"Scheduling the periodic job '{voce.kind}' failed: {exc}")
            self._due[voce.kind] = now + voce.interval_seconds
        return messi


_scheduler_stop = threading.Event()
_scheduler_thread: Optional[threading.Thread] = None


def _scheduler_loop(scheduler: Scheduler) -> None:
    while not _scheduler_stop.is_set():
        try:
            scheduler.tick(time.monotonic())
        except Exception as exc:  # il pianificatore non deve morire
            log_message("warning", "jobs", f"The job scheduler failed a round: {exc}")
        _scheduler_stop.wait(SCHEDULER_POLL_SECONDS)


def start_scheduler(scheduler: Optional[Scheduler] = None) -> None:
    """Dall'avvio del server (main.py), dopo la coda."""
    global _scheduler_thread
    if _scheduler_thread is not None and _scheduler_thread.is_alive():
        return
    _scheduler_stop.clear()
    _scheduler_thread = threading.Thread(target=_scheduler_loop, args=(scheduler or Scheduler(),),
                                         daemon=True, name="jobs-scheduler")
    _scheduler_thread.start()


def stop_scheduler(timeout: float = 2.0) -> None:
    global _scheduler_thread
    _scheduler_stop.set()
    if _scheduler_thread is not None:
        _scheduler_thread.join(timeout)
    _scheduler_thread = None
