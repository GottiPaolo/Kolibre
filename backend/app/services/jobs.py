"""
La coda unica dei lavori in sottofondo (tappa 1 del piano API, sezione 5).

**Da zero.** Il server fa molte cose fuori dalla richiesta: contare le pagine
di un file appena arrivato nell'ingest, misurarne la qualita', cercare un
ISBN nelle fonti esterne. Fino alla tappa 1a ognuna aveva il suo thread,
nato e morto in memoria: non si vedeva, si perdeva a ogni riavvio, e non
aveva tetto — trecento file copiati nell'ingest facevano partire seicento
thread e trecento processi della qualita' insieme.

Qui ogni lavoro e' una riga della tabella `jobs` (models.Job). Pochi
lavoratori, divisi per **corsia**, le prendono una alla volta:

  * `fast` (2 lavoratori): un libro o una voce dell'ingest sola;
  * `bulk` (1 lavoratore, a bassa priorita' dove il sistema lo consente):
    le biblioteche intere;
  * `network` (1 lavoratore): le fonti esterne, una richiesta alla volta.

**Un lavoro lungo non fa aspettare uno breve**: un lavoratore `fast` non
prende mai un lavoro `bulk`, e un lavoro `bulk` lavora un libro alla volta
e fra un libro e l'altro guarda se deve fermarsi (`ctx.should_stop()`).

**Le regole del motore:**
  * `dedupe_key`: un lavoro ancora in attesa con la stessa chiave non si
    raddoppia; si sposta il suo `run_after` (il rinvio: cinque modifiche
    in due secondi fanno un lavoro solo) e se ne aggiorna il payload;
  * `resource_lock`: due lavori con la stessa chiave (`book:12`) non
    girano mai insieme;
  * `depends_on_job_id`: un lavoro parte solo dopo che quello da cui
    dipende e' riuscito; se quello fallisce, fallisce anche lui;
  * tentativi: un errore riprova fino a `max_attempts`, con un'attesa che
    raddoppia;
  * annullare: un lavoro in attesa si annulla subito; uno in corso riceve
    la richiesta e si ferma al prossimo controllo;
  * riavvio: all'avvio del server un lavoro rimasto «in corso» torna in
    coda se si puo' rifare da capo (`idempotent`), altrimenti fallisce con
    `server_restarted`; niente resta appeso;
  * storico: un lavoro automatico riuscito (hook, watcher, manutenzione)
    resta 7 giorni, tutto il resto 30, poi la riga si toglie.

**Come si usa.** Un modulo registra i suoi tipi di lavoro (`register`) e li
mette in coda (`enqueue`). Il gestore riceve un `Context` con il payload,
`progress()` e `should_stop()`; quello che restituisce finisce in
`result_json`.

I lavoratori partono con il server (`start`, da main.py) e, se nessuno li
ha avviati, al primo lavoro messo in coda: una prova o un comando che non
passa dall'avvio del server non deve restare con la coda ferma.
"""

import importlib
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Optional

from .. import database, models
from ..logging_utils import log_message

#: Quanti lavoratori per corsia.
LANES = {"fast": 2, "bulk": 1, "network": 1}

WAITING = ("scheduled", "queued")
ACTIVE = ("scheduled", "queued", "running", "cancelling")
FINAL = ("succeeded", "failed", "cancelled")

#: Per quanto si tiene una riga finita: un hook riuscito una settimana,
#: tutto il resto (lavori chiesti, falliti, annullati) un mese.
HOOK_KEEP_DAYS = 7
KEEP_DAYS = 30

#: Le origini «automatiche»: un lavoro che nessuno ha chiesto a mano. Se
#: riesce, resta solo una settimana.
AUTOMATIC_SOURCES = ("hook", "watcher", "schedule")

#: I moduli che registrano i tipi di lavoro. Si caricano prima di avviare i
#: lavoratori: la ripresa dopo un riavvio deve sapere di ogni tipo se si puo'
#: rifare da capo, anche quando nessuno ha ancora importato il suo modulo.
KIND_MODULES = ("app.services.ingest_jobs", "app.services.epub_aligner", "app.services.rewrite_hooks",
                "app.services.placements", "app.services.network_jobs", "app.services.system_jobs",
                "app.services.library_jobs", "app.services.library_maintenance", "app.services.stats_jobs",
                "app.services.intervention_jobs")

#: Ogni quanto un lavoratore senza niente da fare riguarda la coda (per i
#: lavori rinviati, che nessuno sveglia quando scadono).
POLL_SECONDS = 0.5


@dataclass
class Kind:
    name: str
    lane: str
    handler: Callable
    #: Si puo' rifare da capo dopo un riavvio a meta'.
    idempotent: bool = True
    max_attempts: int = 1
    priority: int = 100
    #: L'attesa fra i tentativi: `retry_base` secondi per il numero del
    #: tentativo (60, 120, 180...). Senza, raddoppia: 2, 4, 8 secondi.
    retry_base: Optional[float] = None


class Cancelled(Exception):
    """Il gestore la solleva (o la fa sollevare da `ctx.check()`) per
    fermarsi su richiesta: il lavoro diventa `cancelled`."""


class Postpone(Exception):
    """Il gestore la solleva quando non e' il momento (per esempio un libro
    che si sta ancora creando): il lavoro torna in coda fra `seconds`
    secondi, e il tentativo non conta."""

    def __init__(self, seconds: float = 1.0):
        super().__init__(f"postponed by {seconds} s")
        self.seconds = float(seconds)


_kinds: dict = {}
_lock = threading.Lock()
_wake = {lane: threading.Event() for lane in LANES}
_stop = threading.Event()
_threads: list = []
_started = False
#: Un processo che non e' il server (un comando da riga di comando) mette in
#: coda e basta: `only_enqueue()` spegne l'avvio dei lavoratori qui.
_enqueue_only = False
#: I tipi che i lavoratori non prendono (`pause`): le prove che vogliono
#: eseguirli a mano con `run_due`.
_paused: set = set()


def register(name: str, lane: str, handler: Callable, *, idempotent: bool = True,
             max_attempts: int = 1, priority: int = 100, retry_base: Optional[float] = None) -> None:
    """Un tipo di lavoro. Registrarlo due volte lo sostituisce."""
    if lane not in LANES:
        raise ValueError(f"Unknown lane: {lane}")
    _kinds[name] = Kind(name, lane, handler, idempotent, max_attempts, priority, retry_base)


def pause(kind: str) -> None:
    """I lavoratori non prendono piu' i lavori di questo tipo: restano in
    coda finche' qualcuno non li esegue con `run_due` o chiama `resume`."""
    _paused.add(kind)


def resume(kind: str) -> None:
    _paused.discard(kind)
    tipo = _kinds.get(kind)
    if tipo is not None:
        _sveglia(tipo.lane)


def _now() -> datetime:
    return datetime.utcnow()


# ── Mettere in coda ───────────────────────────────────────────────────────


def enqueue(kind: str, payload: Optional[dict] = None, *, book_id=None, ingest_id=None,
            library_id=None, resource_lock=None, dedupe_key=None, delay: float = 0.0,
            priority=None, trigger_source: str = "hook", user_id=None, depends_on=None,
            db=None, now: Optional[datetime] = None, merge: Optional[Callable] = None) -> int:
    """
    Mette in coda un lavoro e ne torna l'id. Con `dedupe_key`, se c'e' gia'
    un lavoro in attesa con quella chiave, torna quello (spostato a
    `adesso + delay`, col payload nuovo).

    Con `db` la riga entra nella transazione di chi chiama, che la conferma
    lui: serve a chi sta gia' scrivendo in app.db (una seconda connessione
    aspetterebbe il suo lucchetto). Senza, il motore usa una sessione sua.

    Un lavoro accorpato riparte da zero: tentativi azzerati, errore
    dimenticato. `merge(vecchio, nuovo)` decide il payload che resta (senza,
    vince il nuovo). `now` serve alle prove e ai comandi che ragionano su un
    istante dato.
    """
    tipo = _kinds.get(kind)
    if tipo is None:
        raise ValueError(f"Unknown job kind: {kind}")
    adesso = now or _now()
    run_after = adesso + timedelta(seconds=max(0.0, float(delay)))
    propria = db is None
    sessione = database.SessionLocal() if propria else db
    try:
        with _lock if propria else _nessun_lucchetto():
            if dedupe_key:
                gia = sessione.query(models.Job).filter(
                    models.Job.dedupe_key == dedupe_key, models.Job.status.in_(WAITING),
                ).order_by(models.Job.id).first()
                if gia is not None:
                    gia.run_after = run_after
                    gia.status = "scheduled" if delay > 0 else "queued"
                    gia.attempts = 0
                    gia.error_code = gia.error_message = None
                    if payload is not None:
                        nuovo = payload
                        if merge is not None:
                            nuovo = merge(json.loads(gia.payload_json or "{}"), payload)
                        gia.payload_json = json.dumps(nuovo, ensure_ascii=False)
                    if propria:
                        sessione.commit()
                    else:
                        sessione.flush()
                    job_id = gia.id
                    _sveglia(tipo.lane)
                    return job_id
            riga = models.Job(
                kind=kind, lane=tipo.lane,
                priority=tipo.priority if priority is None else int(priority),
                trigger_source=trigger_source, created_by_user_id=user_id,
                library_id=library_id, book_id=book_id, ingest_id=ingest_id,
                resource_lock=resource_lock, dedupe_key=dedupe_key, run_after=run_after,
                depends_on_job_id=depends_on, status="scheduled" if delay > 0 else "queued",
                max_attempts=tipo.max_attempts,
                payload_json=json.dumps(payload or {}, ensure_ascii=False), created_at=adesso,
            )
            sessione.add(riga)
            if propria:
                sessione.commit()
            else:
                sessione.flush()
            job_id = riga.id
    finally:
        if propria:
            sessione.close()
    _ensure_workers()
    _sveglia(tipo.lane)
    return job_id


class _nessun_lucchetto:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _sveglia(lane: str) -> None:
    _wake[lane].set()


def wake(lane: str) -> None:
    """Sveglia i lavoratori di una corsia, senza aspettare il loro giro."""
    _sveglia(lane)


# ── Prendere un lavoro ────────────────────────────────────────────────────


#: La presa di un lavoro, in un'istruzione sola: riesce solo se il lavoro e'
#: ancora in attesa e nessun altro lavoro in corso tiene il suo lucchetto.
#: SQLite esegue le scritture una alla volta, quindi due lavoratori non
#: possono prendere lo stesso lavoro, ne' due lavori con lo stesso lucchetto.
_PRENDI = (
    "UPDATE jobs SET status = 'running', started_at = :adesso, attempts = attempts + 1 "
    "WHERE id = :id AND status IN ('scheduled', 'queued') AND cancel_requested = 0 "
    "AND (resource_lock IS NULL OR NOT EXISTS ("
    "  SELECT 1 FROM jobs altro WHERE altro.resource_lock = jobs.resource_lock "
    "  AND altro.status IN ('running', 'cancelling')))"
)


def _claim(lane: Optional[str], kind: Optional[str] = None, now: Optional[datetime] = None,
           skip: Callable = None):
    """
    Il prossimo lavoro di questa corsia, gia' segnato `running`, o None.

    **Senza lucchetti Python attorno alle scritture** (trovato al banco della
    sosta 1). Prima la presa teneva il lucchetto del motore mentre aspettava
    quello di scrittura di SQLite; il watcher, che teneva quello di SQLite,
    aspettava il lucchetto del motore: ognuno aspettava l'altro fino al
    timeout (30 s), e una raffica di file nell'ingest si perdeva. Ora la
    presa e' un `UPDATE` condizionato (`_PRENDI`), e l'esclusione la fa
    SQLite.
    """
    from sqlalchemy import text

    db = database.SessionLocal()
    try:
        adesso = now or _now()
        q = db.query(models.Job.id, models.Job.depends_on_job_id, models.Job.book_id).filter(
            models.Job.status.in_(WAITING), models.Job.run_after <= adesso)
        if kind is not None:
            # A mano (`run_due`): un tipo solo, anche se e' in pausa.
            q = q.filter(models.Job.kind == kind)
        else:
            q = q.filter(models.Job.lane == lane)
            if _paused:
                q = q.filter(models.Job.kind.notin_(list(_paused)))
        candidati = q.order_by(models.Job.priority.desc(), models.Job.id).limit(50).all()
        for job_id, dipende, book_id in candidati:
            if skip is not None and skip(job_id, book_id):
                continue
            if dipende:
                prima = db.get(models.Job, dipende)
                if prima is not None and prima.status in ("failed", "cancelled"):
                    job = db.get(models.Job, job_id)
                    if job is not None and job.status in WAITING:
                        job.error_code = "dependency_failed"
                        job.error_message = f"Job {prima.id} ended as {prima.status}"
                        _chiudi(job, "failed", adesso)
                        db.commit()
                    continue
                if prima is not None and prima.status != "succeeded":
                    continue
            preso = db.execute(text(_PRENDI), {"id": job_id, "adesso": adesso}).rowcount
            db.commit()
            if preso:
                job = db.get(models.Job, job_id)
                db.refresh(job)
                return job.id, job.kind, json.loads(job.payload_json or "{}"), job.book_id, job.ingest_id
        return None
    finally:
        db.close()


def _chiudi(job, status: str, adesso: datetime) -> None:
    job.status = status
    job.finished_at = adesso
    giorni = HOOK_KEEP_DAYS if (status == "succeeded" and job.trigger_source in AUTOMATIC_SOURCES) \
        else KEEP_DAYS
    job.expires_at = adesso + timedelta(days=giorni)


# ── Eseguire ──────────────────────────────────────────────────────────────


class Context:
    """Quello che il gestore riceve: il payload e i due modi di parlare col
    motore mentre lavora."""

    def __init__(self, job_id: int, payload: dict, book_id=None, ingest_id=None):
        self.job_id = job_id
        self.payload = payload
        self.book_id = book_id
        self.ingest_id = ingest_id

    def progress(self, current: int, total: Optional[int] = None, message: Optional[str] = None) -> None:
        """L'avanzamento, in una transazione di pochi millisecondi."""
        db = database.SessionLocal()
        try:
            job = db.get(models.Job, self.job_id)
            if job is not None:
                job.progress_current = int(current)
                if total is not None:
                    job.progress_total = int(total)
                if message is not None:
                    job.progress_message = str(message)[:200]
                db.commit()
        finally:
            db.close()

    def should_stop(self) -> bool:
        """Vero se qualcuno ha chiesto di annullare, o il server si ferma."""
        if _stop.is_set():
            return True
        db = database.SessionLocal()
        try:
            job = db.get(models.Job, self.job_id)
            return bool(job is None or job.cancel_requested)
        finally:
            db.close()

    def save_state(self, state) -> None:
        """Lo stato parziale del lavoro, nella sua riga (`result_json`), per
        chi lo guarda mentre gira: alla fine lo sostituisce cio' che il
        gestore restituisce; se il lavoro si annulla, resta."""
        db = database.SessionLocal()
        try:
            job = db.get(models.Job, self.job_id)
            if job is not None:
                job.result_json = json.dumps(state, ensure_ascii=False, default=str)
                db.commit()
        finally:
            db.close()

    def check(self) -> None:
        """`should_stop()` che solleva `Cancelled`."""
        if self.should_stop():
            raise Cancelled()


def _run(job_id: int, kind: str, payload: dict, book_id, ingest_id, now: Optional[datetime] = None):
    """Esegue un lavoro gia' preso e ne scrive l'esito. Torna lo stato
    finale (o `queued` se riprovera')."""
    tipo = _kinds.get(kind)
    risultato, errore, annullato, rinvio = None, None, False, None
    if tipo is None:
        errore = ("unknown_kind", f"No handler for job kind '{kind}'")
    else:
        try:
            risultato = tipo.handler(Context(job_id, payload, book_id, ingest_id))
        except Cancelled:
            annullato = True
        except Postpone as p:
            rinvio = p.seconds
        except Exception as e:
            errore = (type(e).__name__, str(e)[:500])
    db = database.SessionLocal()
    try:
        # La chiusura tocca solo la riga di questo lavoro: niente lucchetto.
        job = db.get(models.Job, job_id)
        if job is None:
            return None
        adesso = now or _now()
        if rinvio is not None:
            job.status = "queued"
            job.run_after = adesso + timedelta(seconds=rinvio)
            job.attempts = max(0, (job.attempts or 1) - 1)
        elif annullato:
            # Lo stato parziale che il gestore aveva salvato resta
            # (`ctx.save_state`): ci si aggiunge quanto era arrivato.
            try:
                parziale = json.loads(job.result_json) if job.result_json else {}
            except ValueError:
                parziale = {}
            if not isinstance(parziale, dict):
                parziale = {"state": parziale}
            parziale.update({"done": job.progress_current, "total": job.progress_total})
            job.result_json = json.dumps(parziale, ensure_ascii=False, default=str)
            _chiudi(job, "cancelled", adesso)
        elif errore is not None:
            job.error_code, job.error_message = errore
            if _stop.is_set() and tipo is not None and tipo.idempotent:
                # Il server si sta fermando: si rifara' al prossimo avvio.
                job.status = "queued"
                job.run_after = adesso
            elif tipo is not None and job.attempts < job.max_attempts and not job.cancel_requested:
                job.status = "queued"
                attesa = (tipo.retry_base * job.attempts) if tipo.retry_base else 2 ** job.attempts
                job.run_after = adesso + timedelta(seconds=attesa)
            else:
                _chiudi(job, "failed", adesso)
                log_message("warning", "jobs",
                            f"Job {job_id} ({kind}) failed: {errore[0]}: {errore[1]}")
        else:
            job.result_json = json.dumps(risultato, ensure_ascii=False, default=str) \
                if risultato is not None else None
            job.error_code = job.error_message = None
            _chiudi(job, "succeeded", adesso)
        db.commit()
        stato = job.status
    finally:
        db.close()
    # Chi dipendeva da questo lavoro puo' partire adesso.
    for lane in LANES:
        _sveglia(lane)
    return stato


def _dovuti(kind: str, now: Optional[datetime], salta: Callable) -> bool:
    """Ci sono lavori dovuti di questo tipo che `salta` non esclude?"""
    db = database.SessionLocal()
    try:
        righe = db.query(models.Job.id, models.Job.book_id).filter(
            models.Job.kind == kind, models.Job.status.in_(WAITING),
            models.Job.run_after <= (now or _now())).all()
        return any(not salta(j, b) for j, b in righe)
    finally:
        db.close()


def run_due(kind: str, now: Optional[datetime] = None, limit: Optional[int] = None,
            skip: Callable = None, once_per_book: bool = False, lock_wait: float = 10.0) -> list:
    """
    Esegue qui, nel thread di chi chiama, i lavori dovuti di un tipo (anche
    se in pausa): per le prove e per i comandi che girano senza server.
    `now` e' l'istante con cui si decide che cosa e' dovuto e quanto
    aspettare prima di riprovare; `skip(job_id, book_id)` salta un lavoro.
    Con `once_per_book`, un libro si lavora una volta sola per giro: una
    richiesta arrivata mentre lo si lavorava resta per il giro dopo.
    Torna, per ognuno, `(job_id, book_id, stato)`.
    """
    fatti, visti, libri = [], set(), set()
    scadenza = time.monotonic() + lock_wait
    while limit is None or len(fatti) < limit:
        def salta(job_id, book_id):
            if once_per_book and book_id is not None and book_id in libri:
                return True
            return job_id in visti or (skip is not None and skip(job_id, book_id))
        preso = _claim(None, kind=kind, now=now, skip=salta)
        if preso is None:
            # Un lavoro dovuto puo' essere fermo solo perche' un altro lavoro
            # breve tiene il suo lucchetto (per esempio l'indice di ricerca
            # del libro appena riscritto): a mano si aspetta che lo lasci,
            # invece di saltarlo. Non piu' di `lock_wait` secondi.
            if _dovuti(kind, now, salta) and time.monotonic() < scadenza:
                time.sleep(0.05)
                continue
            break
        visti.add(preso[0])
        libri.add(preso[3])
        stato = _run(*preso, now=now)
        fatti.append((preso[0], preso[3], stato))
    return fatti


def _abbassa_la_priorita() -> None:
    """Il lavoratore `bulk` a bassa priorita', dove il sistema lo fa per un
    thread solo (Linux: la priorita' e' del thread). Altrove non si tocca:
    su macOS `os.nice` abbasserebbe tutto il server."""
    if not sys.platform.startswith("linux"):
        return
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
    except Exception:
        pass


def _worker(lane: str) -> None:
    if lane == "bulk":
        _abbassa_la_priorita()
    while not _stop.is_set():
        try:
            preso = _claim(lane)
        except Exception as e:
            log_message("error", "jobs", f"Claiming a job on lane '{lane}' failed: {e}")
            preso = None
        if preso is None:
            _wake[lane].wait(POLL_SECONDS)
            _wake[lane].clear()
            continue
        try:
            _run(*preso)
        except Exception as e:
            log_message("error", "jobs", f"Running job {preso[0]} ({preso[1]}) failed in the engine: {e}")


def _manutenzione() -> None:
    """Toglie lo storico scaduto, ora e poi una volta all'ora."""
    while not _stop.is_set():
        try:
            prune()
        except Exception as e:
            log_message("warning", "jobs", f"Pruning old jobs failed: {e}")
        _stop.wait(3600)


def _load_kinds() -> None:
    pacchetto = __name__.rsplit(".", 2)[0]  # «app» o «backend.app»
    for nome in KIND_MODULES:
        importlib.import_module(pacchetto + nome[len("app"):])


def only_enqueue() -> None:
    """
    Per un processo che non e' il server, per esempio il comando di
    allineamento: i lavori che mette in coda li esegue il server, che li
    vede nella stessa tabella entro un giro dei suoi lavoratori. Un secondo
    gruppo di lavoratori qui dentro potrebbe riscrivere un file mentre il
    server riscrive lo stesso, e morirebbe a meta' all'uscita del comando.
    """
    global _enqueue_only
    _enqueue_only = True


def _ensure_workers() -> None:
    global _started
    if _started or _enqueue_only:
        # Il caso di ogni giorno, senza lucchetto: chi mette in coda puo'
        # tenere quello di scrittura di SQLite (vedi `_claim`).
        return
    _load_kinds()
    with _lock:
        if _started:
            return
        _started = True
        _stop.clear()
        for lane, quanti in LANES.items():
            for i in range(quanti):
                t = threading.Thread(target=_worker, args=(lane,), daemon=True, name=f"jobs-{lane}-{i + 1}")
                t.start()
                _threads.append(t)
        t = threading.Thread(target=_manutenzione, daemon=True, name="jobs-maintenance")
        t.start()
        _threads.append(t)


# ── Avvio e arresto ───────────────────────────────────────────────────────


def recover() -> dict:
    """
    All'avvio: i lavori rimasti «in corso» da un server spento a meta'.
    Tornano in coda se si possono rifare da capo, altrimenti falliscono con
    `server_restarted`.
    """
    rapporto = {"requeued": 0, "failed": 0, "cancelled": 0}
    db = database.SessionLocal()
    try:
        adesso = _now()
        for job in db.query(models.Job).filter(models.Job.status.in_(("running", "cancelling"))).all():
            tipo = _kinds.get(job.kind)
            if job.status == "cancelling" or job.cancel_requested:
                _chiudi(job, "cancelled", adesso)
                rapporto["cancelled"] += 1
            elif tipo is not None and tipo.idempotent:
                job.status = "queued"
                job.run_after = adesso
                rapporto["requeued"] += 1
            else:
                job.error_code = "server_restarted"
                job.error_message = "The server restarted while the job was running"
                _chiudi(job, "failed", adesso)
                rapporto["failed"] += 1
        db.commit()
    finally:
        db.close()
    if any(rapporto.values()):
        log_message("info", "jobs", f"Jobs left running by the last shutdown: {rapporto}")
    return rapporto


def prune() -> int:
    """Toglie le righe finite il cui tempo nello storico e' passato."""
    db = database.SessionLocal()
    try:
        quante = db.query(models.Job).filter(
            models.Job.expires_at.isnot(None), models.Job.expires_at < _now(),
            models.Job.status.in_(FINAL),
        ).delete(synchronize_session=False)
        db.commit()
        return quante
    finally:
        db.close()


def start() -> None:
    """Dall'avvio del server: la ripresa, poi i lavoratori."""
    _load_kinds()
    recover()
    _ensure_workers()
    for lane in LANES:
        _sveglia(lane)


def stop(timeout: float = 5.0) -> None:
    """Dall'arresto del server: i lavoratori finiscono il lavoro in corso
    (o si fermano al prossimo `should_stop`) ed escono."""
    global _started
    _stop.set()
    for lane in LANES:
        _sveglia(lane)
    fine = time.monotonic() + timeout
    for t in list(_threads):
        t.join(max(0.0, fine - time.monotonic()))
    _threads.clear()
    with _lock:
        _started = False


# ── Domande e comandi ─────────────────────────────────────────────────────


def cancel(job_id: int) -> Optional[str]:
    """Annulla: un lavoro in attesa subito, uno in corso al prossimo
    controllo. Torna lo stato dopo, o None se il lavoro non c'e'."""
    db = database.SessionLocal()
    try:
        with _lock:
            job = db.get(models.Job, job_id)
            if job is None:
                return None
            if job.status in WAITING:
                job.cancel_requested = True
                _chiudi(job, "cancelled", _now())
            elif job.status == "running":
                job.cancel_requested = True
                job.status = "cancelling"
            db.commit()
            return job.status
    finally:
        db.close()


def retry(job_id: int) -> Optional[str]:
    """Rimette in coda un lavoro fallito o annullato, da capo."""
    db = database.SessionLocal()
    try:
        with _lock:
            job = db.get(models.Job, job_id)
            if job is None:
                return None
            if job.status not in ("failed", "cancelled"):
                return job.status
            job.status = "queued"
            job.run_after = _now()
            job.attempts = 0
            job.cancel_requested = False
            job.error_code = job.error_message = None
            job.started_at = job.finished_at = job.expires_at = None
            job.progress_current = job.progress_total = None
            job.progress_message = None
            job.result_json = None
            db.commit()
            lane = job.lane
    finally:
        db.close()
    _ensure_workers()
    _sveglia(lane)
    return "queued"


def active(kind: str, *, ingest_id=None, book_id=None) -> bool:
    """C'e' un lavoro di questo tipo non ancora finito (per una voce o un
    libro)?"""
    db = database.SessionLocal()
    try:
        q = db.query(models.Job.id).filter(models.Job.kind == kind, models.Job.status.in_(ACTIVE))
        if ingest_id is not None:
            q = q.filter(models.Job.ingest_id == ingest_id)
        if book_id is not None:
            q = q.filter(models.Job.book_id == book_id)
        return q.first() is not None
    finally:
        db.close()


def ever(kind: str, *, ingest_id=None, book_id=None) -> bool:
    """C'e' mai stato un lavoro di questo tipo (anche finito)?"""
    db = database.SessionLocal()
    try:
        q = db.query(models.Job.id).filter(models.Job.kind == kind)
        if ingest_id is not None:
            q = q.filter(models.Job.ingest_id == ingest_id)
        if book_id is not None:
            q = q.filter(models.Job.book_id == book_id)
        return q.first() is not None
    finally:
        db.close()


def wait_idle(timeout: float = 30.0, kinds=None) -> bool:
    """Per le prove e i comandi: aspetta che non ci sia piu' niente da fare
    (dei tipi dati, o di tutti). Torna False se scade il tempo."""
    fine = time.monotonic() + timeout
    while time.monotonic() < fine:
        db = database.SessionLocal()
        try:
            q = db.query(models.Job.id).filter(models.Job.status.in_(ACTIVE))
            if kinds:
                q = q.filter(models.Job.kind.in_(list(kinds)))
            if q.first() is None:
                return True
        finally:
            db.close()
        time.sleep(0.05)
    return False


def serialize(job) -> dict:
    """La riga come la vedono le rotte /api/v1/jobs."""
    from ..istanti import istante_z

    def _json(testo):
        if not testo:
            return None
        try:
            return json.loads(testo)
        except ValueError:
            return None

    return {
        "id": job.id, "kind": job.kind, "lane": job.lane, "priority": job.priority,
        "trigger_source": job.trigger_source, "created_by_user_id": job.created_by_user_id,
        "library_id": job.library_id, "book_id": job.book_id, "ingest_id": job.ingest_id,
        "status": job.status, "cancel_requested": bool(job.cancel_requested),
        "attempts": job.attempts, "max_attempts": job.max_attempts,
        "progress_current": job.progress_current, "progress_total": job.progress_total,
        "progress_message": job.progress_message,
        "payload": _json(job.payload_json) or {}, "result": _json(job.result_json),
        "error_code": job.error_code, "error_message": job.error_message,
        "run_after_at": istante_z(job.run_after), "created_at": istante_z(job.created_at),
        "started_at": istante_z(job.started_at), "finished_at": istante_z(job.finished_at),
        "expires_at": istante_z(job.expires_at),
    }
