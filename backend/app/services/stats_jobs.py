"""
Il ricalcolo delle statistiche di lettura come lavoro della coda unica
(tappa 3 del piano API, gruppo 3, parte 3c; sezione 4.9, riga 198).

**Da zero.** Le statistiche di lettura nascono dai depositi dei lettori
KOReader: ogni lettore manda il suo `statistics.sqlite3`, il server ne tiene
una copia (il «deposito») e lo trasforma in sessioni di lettura
(`stats_service.process_statistics_db`). Le pagine Statistiche poi non
ricalcolano a ogni apertura: leggono una cache per persona e biblioteca
(`StatsCache`, rifatta da `stats_service.refresh_stats_cache`).

Il giro completo (rileggere i depositi, rifare la cache) lo fa da solo la
manutenzione del giorno (services/system_jobs.py). Il comando «Ricalcola»
serve quando non si vuole aspettare: per esempio dopo aver ricalcolato le
impronte di una biblioteca, che fa riconoscere libri che prima erano
estranei. La rotta vecchia (`POST /api/kolibre/stats/recompute`, fino alla 7a) lo
faceva dentro la richiesta, per tutto il server, chiunque la chiamasse.

**I due tipi registrati qui:**

  * `stats.recompute_user` (corsia `fast`; lucchetto `readings:processing`;
    chiave `stats:recompute:user:{persona}`) — i depositi dei lettori di
    una persona e le sue cache. E' quello che chiede chiunque per se'.
  * `stats.recompute_all` (corsia `bulk`; stesso lucchetto; chiave
    `stats:recompute:all`) — tutti i depositi e tutte le cache: quello che
    faceva la rotta vecchia. Lo chiede solo un amministratore, e solo
    esplicitamente (`scope: "all"`).

Il lucchetto e' quello dell'elaborazione dopo una Sync
(services/system_jobs.py): tutti e due scrivono le stesse sessioni, e non
girano insieme. Tutti e due si possono rifare da capo dopo un riavvio: la
rilettura di un deposito salta le sessioni gia' scritte.

Il risultato del lavoro ha la forma che aveva la rotta vecchia:
`devices_processed`, `sessions_added`, `sessions_skipped_unresolved`,
`libraries_refreshed`.
"""

from typing import Optional

from .. import database, models
from ..logging_utils import log_message
from . import jobs

RECOMPUTE_USER = "stats.recompute_user"
RECOMPUTE_ALL = "stats.recompute_all"

_LOCK = "readings:processing"


def recompute(db, user_id: Optional[int] = None) -> dict:
    """
    Il ricalcolo: rilegge i depositi dei lettori e rifa' le cache. Con
    `user_id` solo quelli di quella persona, senza tutto il server (cio'
    che faceva la rotta vecchia).
    """
    from . import stats_service
    riletti = stats_service.reprocess_all_device_backups(db, user_id=user_id)
    rifatte = stats_service.refresh_stats_cache(db, user_ids=[user_id] if user_id is not None else None)
    return {**riletti, "libraries_refreshed": rifatte}


def _run(ctx, user_id: Optional[int]) -> dict:
    db = database.SessionLocal()
    try:
        esito = recompute(db, user_id)
    finally:
        db.close()
    ambito = f"user {user_id}" if user_id is not None else "the whole server"
    log_message("info", "stats", f"Job {ctx.job_id}: statistics recomputed for {ambito}: {esito}.")
    return esito


def _recompute_user(ctx) -> dict:
    return _run(ctx, int(ctx.payload["user_id"]))


def _recompute_all(ctx) -> dict:
    return _run(ctx, None)


jobs.register(RECOMPUTE_USER, "fast", _recompute_user)
jobs.register(RECOMPUTE_ALL, "bulk", _recompute_all)


def _dedupe_key(user_id: Optional[int]) -> str:
    return f"stats:recompute:user:{user_id}" if user_id is not None else "stats:recompute:all"


def enqueue(user_id: Optional[int], *, requested_by: int) -> int:
    """Mette in coda il ricalcolo: di una persona (`user_id`) o di tutto il
    server (`None`). `requested_by` e' chi l'ha chiesto. Un lavoro uguale in
    attesa non si raddoppia (`dedupe_key`); il 409 di chi ne trova uno
    attivo lo da' la rotta (`active_job`)."""
    if user_id is None:
        return jobs.enqueue(RECOMPUTE_ALL, {}, user_id=requested_by, resource_lock=_LOCK,
                            dedupe_key=_dedupe_key(None), trigger_source="api")
    return jobs.enqueue(RECOMPUTE_USER, {"user_id": user_id}, user_id=requested_by, resource_lock=_LOCK,
                        dedupe_key=_dedupe_key(user_id), trigger_source="api")


def active_job(user_id: Optional[int]):
    """Il ricalcolo di questa persona (o di tutto il server, con `None`)
    non ancora finito, staccato dalla sessione, o None."""
    db = database.SessionLocal()
    try:
        riga = (db.query(models.Job)
                .filter(models.Job.dedupe_key == _dedupe_key(user_id), models.Job.status.in_(jobs.ACTIVE))
                .order_by(models.Job.id).first())
        if riga is not None:
            db.expunge(riga)
        return riga
    finally:
        db.close()
