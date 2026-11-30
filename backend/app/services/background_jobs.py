"""
La forma comune dei lavori in sottofondo, e il registro dove stanno.

**Perche' esiste** (26/11/2026). I lavori lunghi che vivono sul server sono
gia' tre — l'importazione in blocco (`ingest_import_job.py`), la misura
della qualita' (`qualita_job.py`), il giro sugli autori
(`author_scrape_job.py`) — e ognuno racconta il proprio stato a modo suo:
`running`/`processed`/`failed` il primo, `in_corso`/`fatti`/`errori` il
secondo. Va bene finche' ogni lavoro ha la sua pagina; non va piu' bene il
giorno in cui ci sara' un pannello che li mostra tutti insieme («un lavoro
importante per il futuro sara' un pannello dei lavori in background»,
Paolo). Questo modulo e' quella forma, scritta una volta.

**Chi la usa oggi: SOLO la conversione in blocco** (`bulk_convert_job.py`).
I tre lavori di prima NON sono stati riscritti, di proposito: funzionano,
hanno le loro prove e i loro client, e spostarli e' un lavoro a se' da fare
quando il pannello esistera' davvero.

────────────────────────────────────────────────────────────────────────
LA FORMA DELLO STATO (`BackgroundJob.snapshot()`)
────────────────────────────────────────────────────────────────────────

    job_id           identificativo di questo giro (cambia a ogni avvio);
                     None solo nello stato «mai avviato» di `idle_snapshot`
    kind             il tipo di lavoro, es. "bulk_convert"
    running          vero finche' il giro lavora
    started_by       {"id", "username"} di chi l'ha avviato, o None
    started_by_you   vero se chi legge e' chi l'ha avviato
    started_at       ISO 8601 col fuso; finished_at idem, None finche' gira
    total            quanti elementi in tutto
    processed        quanti ne sono passati: succeeded + failed + skipped
    succeeded        riusciti
    failed           falliti (il conteggio; il dettaglio e' in `errors`)
    skipped          saltati (il dettaglio e' in `skips`)
    current          {"id", "title"} dell'elemento in lavorazione, o None
    errors           [{"id", "title", "reason"}], uno per fallito
    skips            [{"id", "title", "reason"}], uno per saltato
    stop_requested   qualcuno ha chiesto di fermarlo
    interrupted      si e' fermato PRIMA della fine perche' gliel'hanno
                     chiesto: distingue «finito» da «interrotto», che davanti
                     a un elenco incompleto sono due cose diverse
    params           i parametri del giro, propri del tipo di lavoro (per la
                     conversione: biblioteca e formato di destinazione)

**Privacy fra persone.** Il registro e' uno per tutto il server, ma i libri
di un giro sono di chi l'ha avviato. A chi NON l'ha avviato (e non e'
amministratore) lo stato arriva senza titoli: `current`, `errors`, `skips`
vuoti e `params` vuoto. Restano i conteggi e chi l'ha avviato — quanto
basta a capire perche' un secondo avvio risponde 409.

────────────────────────────────────────────────────────────────────────
COME LO LEGGERA' IL PANNELLO FUTURO
────────────────────────────────────────────────────────────────────────

Il pannello non dovra' conoscere i lavori uno per uno: bastera' una rotta
(es. `GET /api/kolibre/jobs`) che restituisca `all_snapshots(viewer)` — una
riga per tipo di lavoro, l'ultimo giro di ciascuno, in corso o finito — e
per fermarne uno `request_stop(kind)`. Ogni riga ha la stessa forma, quindi
il pannello disegna una barra (`processed`/`total`), un'etichetta per
`kind`, il «chi e quando» da `started_by`/`started_at`, e sotto l'elenco di
`errors` e `skips`. I parametri propri di un tipo (`params`) li interpreta
solo chi sa di quel tipo. Un lavoro esistente entrera' nel pannello quando
sara' portato su questo registro.

**Un giro alla volta per tipo**: `start()` rifiuta (torna None) se un
lavoro dello stesso tipo sta gia' girando; lo stato si tiene in memoria,
quindi un riavvio del server perde il giro in corso (come per gli altri
lavori: vedi salute_dei_lettori.py).
"""

import threading
import uuid
from datetime import datetime
from typing import Optional

from ..istanti import quando

_registry_lock = threading.Lock()
# Un solo giro per tipo: l'ultimo avviato, in corso o finito. Tenere quello
# finito e' cio' che permette di mostrare il riepilogo a chi torna dopo.
_registry: dict = {}


def _user_ref(user) -> Optional[dict]:
    if user is None:
        return None
    return {"id": user.id, "username": user.username}


def idle_snapshot(kind: str) -> dict:
    """Lo stato di un tipo di lavoro mai avviato da quando il server e' su:
    stessa forma di uno vero, cosi' chi legge non ha casi a parte."""
    return {
        "job_id": None, "kind": kind, "running": False,
        "started_by": None, "started_by_you": False,
        "started_at": None, "finished_at": None,
        "total": 0, "processed": 0, "succeeded": 0, "failed": 0, "skipped": 0,
        "current": None, "errors": [], "skips": [],
        "stop_requested": False, "interrupted": False, "params": {},
    }


class BackgroundJob:
    """Un giro di un lavoro in sottofondo. Tutti i metodi sono sicuri da
    chiamare da thread diversi: lo stato sta dietro un lucchetto suo."""

    def __init__(self, kind: str, total: int, started_by=None, params: Optional[dict] = None):
        self._lock = threading.Lock()
        self.kind = kind
        self.task = None  # il task asyncio, tenuto qui perche' non lo raccolga il GC
        self._state = idle_snapshot(kind)
        self._state.update(
            job_id=uuid.uuid4().hex[:12], running=True, total=int(total),
            started_by=_user_ref(started_by),
            started_at=quando(datetime.utcnow()), params=dict(params or {}),
        )

    # ── chi lavora ────────────────────────────────────────────────────
    def set_current(self, item_id, title: Optional[str]) -> None:
        with self._lock:
            self._state["current"] = {"id": item_id, "title": title}

    def record_success(self) -> None:
        with self._lock:
            self._state["succeeded"] += 1
            self._state["processed"] += 1

    def record_failure(self, item_id, title: Optional[str], reason: str) -> None:
        with self._lock:
            self._state["failed"] += 1
            self._state["processed"] += 1
            self._state["errors"].append({"id": item_id, "title": title, "reason": str(reason)[:300]})

    def record_skip(self, item_id, title: Optional[str], reason: str) -> None:
        with self._lock:
            self._state["skipped"] += 1
            self._state["processed"] += 1
            self._state["skips"].append({"id": item_id, "title": title, "reason": str(reason)[:300]})

    def should_stop(self) -> bool:
        with self._lock:
            return self._state["stop_requested"]

    def finish(self) -> None:
        with self._lock:
            s = self._state
            s["running"] = False
            s["current"] = None
            s["finished_at"] = quando(datetime.utcnow())
            s["interrupted"] = s["stop_requested"] and s["processed"] < s["total"]

    # ── chi guarda ────────────────────────────────────────────────────
    def request_stop(self) -> bool:
        """Chiede di fermarsi dopo l'elemento in corso. False se non gira."""
        with self._lock:
            if not self._state["running"]:
                return False
            self._state["stop_requested"] = True
            return True

    @property
    def running(self) -> bool:
        with self._lock:
            return self._state["running"]

    def snapshot(self, viewer=None) -> dict:
        """Una copia dello stato per `viewer` (un models.User, o None per chi
        legge dall'interno del server: vede tutto)."""
        with self._lock:
            s = dict(self._state)
            s["errors"] = [dict(e) for e in self._state["errors"]]
            s["skips"] = [dict(e) for e in self._state["skips"]]
            s["current"] = dict(self._state["current"]) if self._state["current"] else None
            s["params"] = dict(self._state["params"])
        starter = (s["started_by"] or {}).get("id")
        s["started_by_you"] = viewer is not None and starter is not None and viewer.id == starter
        if viewer is not None and not s["started_by_you"] and not getattr(viewer, "is_admin", False):
            s.update(current=None, errors=[], skips=[], params={})
        return s


def start(kind: str, total: int, started_by=None, params: Optional[dict] = None) -> Optional[BackgroundJob]:
    """Registra un giro nuovo di `kind` e lo restituisce; None se uno dello
    stesso tipo sta gia' girando. Chi lo avvia ci appende poi il suo task."""
    with _registry_lock:
        attuale = _registry.get(kind)
        if attuale is not None and attuale.running:
            return None
        job = BackgroundJob(kind, total, started_by, params)
        _registry[kind] = job
        return job


def latest(kind: str) -> Optional[BackgroundJob]:
    with _registry_lock:
        return _registry.get(kind)


def snapshot_of(kind: str, viewer=None) -> dict:
    job = latest(kind)
    return job.snapshot(viewer) if job else idle_snapshot(kind)


def request_stop(kind: str) -> bool:
    job = latest(kind)
    return job.request_stop() if job else False


def all_snapshots(viewer=None) -> list:
    """Una riga per tipo di lavoro registrato: cio' che il pannello leggera'."""
    with _registry_lock:
        jobs = list(_registry.values())
    return [j.snapshot(viewer) for j in jobs]

