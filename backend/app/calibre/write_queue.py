import asyncio
import json
import logging
import threading
import time
from typing import Callable, Dict, List

logger = logging.getLogger("kolibre.calibre.write_queue")

# Registry mapping op_type -> handler(library_path, payload) -> result.
# CalibreLibrary registers its own mutating methods here (see calibre/library.py)
# so that a failed write can be persisted as (op_type, payload) and rebuilt/retried
# later without needing to serialize a Python closure.
_OP_REGISTRY: Dict[str, Callable[[str, dict], object]] = {}


def register_op(op_type: str):
    def decorator(fn: Callable[[str, dict], object]):
        _OP_REGISTRY[op_type] = fn
        return fn
    return decorator


def get_registered_op(op_type: str) -> Callable[[str, dict], object]:
    if op_type not in _OP_REGISTRY:
        raise KeyError(f"No operator registered for op_type={op_type!r}")
    return _OP_REGISTRY[op_type]


# ── Chi osserva le scritture riuscite ───────────────────────────────────
# Un osservatore e' un oggetto con due metodi:
#   * `before(library_path, op_type, payload)` -> qualunque cosa: gira
#     PRIMA dell'operazione, nello stesso giro del lavoratore, ed e' il
#     momento di leggere da metadata.db quello che l'operazione sta per
#     cambiare (i libri di un autore prima che lo si rinomini);
#   * `after(library_path, op_type, payload, result, before_state)`: gira
#     DOPO che l'operazione e' riuscita, ancora dentro il giro del
#     lavoratore, quindi prima che chi ha chiesto la scrittura riceva la
#     risposta.
# Serve all'allineamento dei metadati negli EPUB (services/epub_aligner.py):
# ogni scrittura su metadata.db passa da qui, ed e' l'unico posto dove
# «questa modifica tocca i metadati che stanno anche nel file» si vede per
# tutte le rotte insieme, invece di ricordarselo in ognuna.
# Un osservatore che solleva non fa mai fallire la scrittura: si annota e
# si va avanti — la scrittura su metadata.db e' gia' avvenuta.
_OBSERVERS: List[object] = []


def add_write_observer(observer) -> None:
    """Registra un osservatore (idempotente: lo stesso oggetto una volta sola)."""
    if observer not in _OBSERVERS:
        _OBSERVERS.append(observer)


def remove_write_observer(observer) -> None:
    if observer in _OBSERVERS:
        _OBSERVERS.remove(observer)


def _run_observed(handler: Callable[[str, dict], object], library_path: str, op_type: str,
                  payload: dict) -> object:
    """L'operazione, con gli osservatori prima e dopo."""
    states = []
    for obs in list(_OBSERVERS):
        try:
            states.append((obs, obs.before(library_path, op_type, payload)))
        except Exception:
            logger.exception("Write observer failed before %s", op_type)
            states.append((obs, None))
    result = handler(library_path, payload)
    for obs, state in states:
        try:
            obs.after(library_path, op_type, payload, result, state)
        except Exception:
            logger.exception("Write observer failed after %s", op_type)
    return result


# Una scrittura alla volta in tutto il processo, come faceva la coda: le
# operazioni della porta del catalogo spostano anche cartelle e file (un
# titolo cambiato rinomina la cartella del libro), e due insieme sullo
# stesso libro si pesterebbero i piedi. Rientrante: un osservatore puo'
# chiedere una scrittura dentro un'altra.
_WRITE_LOCK = threading.RLock()


class CatalogWriter:
    """
    Lo scrittore del catalogo (tappa 1c del piano API, 11/12/2026).

    **Da zero.** Ogni scrittura sui metadati dei libri (titolo, autori, tag,
    formati, copertina...) passa da un'operazione registrata qui sopra
    (`register_op`), con gli osservatori prima e dopo. Fino alla 1c le
    eseguiva `CatalogWriter`: una coda asincrona con un lavoratore solo,
    nata nella 1.x per i `database is locked` del `metadata.db` di ogni
    biblioteca, che dopo cinque tentativi salvava la scrittura fallita in
    `pending_calibre_writes` e la riprovava ogni minuto. Dalla 2.0 il
    catalogo sta in `app.db` (SQLite in WAL, con 30 secondi di attesa per
    chi scrive): la coda non serviva piu' a evitare i lucchetti, e la
    scrittura «riprovata piu' tardi» lasciava chi l'aveva chiesta con un
    errore e il dato scritto, magari, un minuto dopo.

    **Adesso** la scrittura si fa subito, nel thread di chi la chiede (le
    rotte asincrone la mandano in un thread con `submit`), una alla volta
    nel processo (`_WRITE_LOCK`). Se il database e' occupato si riprova,
    come prima, fino a `max_attempts` volte; se fallisce, l'errore arriva a
    chi ha chiesto, subito. Niente piu' scritture in sospeso: il lavoro
    lungo che ne segue (riscrivere l'EPUB, le impronte, la qualita')
    sta nella coda unica dei lavori (services/jobs.py).

    `submit` e `run` hanno la stessa forma di prima, cosi' le rotte non
    cambiano; `start` e `stop` non fanno niente, e restano per chi le chiama.
    """

    def __init__(self, max_attempts: int = 5, retry_delay_seconds: float = 1.0, **_ignored):
        self._max_attempts = max_attempts
        self._retry_delay_seconds = retry_delay_seconds

    def start(self) -> None:
        """Niente da avviare: resta per chi la chiamava."""

    async def stop(self) -> None:
        """Niente da fermare: resta per chi la chiamava."""

    def run(self, op_type: str, payload: dict, library_path: str):
        """La scrittura, subito, in questo thread. Torna il valore
        dell'operazione o solleva."""
        handler = get_registered_op(op_type)
        attempts = 0
        while True:
            attempts += 1
            try:
                with _WRITE_LOCK:
                    return _run_observed(handler, library_path, op_type, payload)
            except ValueError:
                # Un rifiuto dell'operazione stessa (per esempio «non si
                # toglie l'unico formato»): non e' il database occupato, non
                # si riprova.
                raise
            except Exception as exc:
                if attempts >= self._max_attempts or "locked" not in str(exc).lower():
                    logger.error("Catalog write failed (%s/%s): %s", op_type, library_path, exc)
                    raise
                logger.warning("Catalog database locked, retrying (%s/%s) op=%s lib=%s",
                               attempts, self._max_attempts, op_type, library_path)
                time.sleep(self._retry_delay_seconds * attempts)

    async def submit(self, op_type: str, payload: dict, library_path: str, **_ignored):
        """La stessa scrittura da una rotta asincrona: in un thread, cosi'
        il ciclo degli eventi non si ferma ad aspettarla."""
        return await asyncio.to_thread(self.run, op_type, payload, library_path)


#: Lo scrittore del processo: lo prende chi non e' una rotta (i lavori della
#: coda, i comandi).
WRITER = CatalogWriter()


def replay_pending_writes() -> dict:
    """
    All'avvio, una volta sola: le scritture rimaste in `pending_calibre_writes`
    dalla coda di prima (tappa 1c). Ognuna si riprova adesso; quella che
    riesce si toglie, quella che fallisce resta, col suo errore, e si
    riprovera' all'avvio successivo (e si vede nel registro). Cosi' il giorno
    del deploy niente si perde fra la coda vecchia e la scrittura diretta.
    Debito: la tabella si togliera' con le altre tabelle vecchie (tappa 4b).
    """
    from .. import database, models
    rapporto = {"replayed": 0, "failed": 0}
    db = database.SessionLocal()
    try:
        righe = (db.query(models.PendingCalibreWrite)
                 .filter(models.PendingCalibreWrite.resolved_at.is_(None))
                 .order_by(models.PendingCalibreWrite.id).all())
        for riga in righe:
            try:
                WRITER.run(riga.op_type, json.loads(riga.payload_json), riga.library_path)
            except Exception as exc:
                riga.attempts = (riga.attempts or 0) + 1
                riga.last_error = str(exc)[:1000]
                rapporto["failed"] += 1
                continue
            db.delete(riga)
            rapporto["replayed"] += 1
        db.commit()
    finally:
        db.close()
    return rapporto
