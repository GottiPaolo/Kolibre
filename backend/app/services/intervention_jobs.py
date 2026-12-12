"""
I lavori della coda chiesti dalla pagina Interventi (tappa 3 del piano API,
parte 3c, sezione 4.10).

**Da zero.** La pagina Interventi raccoglie le cose che aspettano una
decisione umana: i doppioni di una biblioteca, le impronte dei file che non
descrivono piu' il file, i conflitti fra il file del server e la copia su un
lettore. Tre di queste si scoprono con un giro lungo, che legge molti file o
molte righe:

  * la ricerca dei doppioni di una biblioteca (`interventions.scan_duplicates`):
    legge ogni file per calcolarne lo SHA-256;
  * il ricalcolo delle impronte indicate dal controllo del legame coi lettori
    (`interventions.recompute_fingerprints`): riapre ogni file;
  * il controllo di tutti i conflitti coi lettori
    (`interventions.scan_device_conflicts`): rivaluta ogni copia consegnata.

Le rotte vecchie (`/api/kolibre/interventions/...`) li fanno dentro la
richiesta, e restano cosi'. Le rotte `/api/v1/interventions/...` invece
mettono in coda uno di questi lavori sulla corsia `bulk` e rispondono subito
202: l'avanzamento e il risultato si leggono da `/api/v1/jobs`.

**La logica non sta qui.** Ogni gestore chiama la stessa funzione che chiama
la rotta vecchia (services/duplicates.py, services/salute_dei_lettori.py,
services/device_conflicts.py): qui ci sono la sessione del database, il nome
del lavoro e il risultato in inglese che finisce nella riga.

Il quarto giro della pagina, il controllo del legame coi lettori, era gia' un
lavoro della coda (`interventions.check_device_health`, services/system_jobs.py)
e resta li'.

**Tutti e tre si possono rifare da capo dopo un riavvio**: la ricerca dei
doppioni sostituisce quella conservata, un'impronta gia' rifatta risulta a
posto, e il controllo dei conflitti rivaluta tutto da capo.
"""

from typing import Optional

from .. import database
from ..logging_utils import log_message
from . import jobs, library_jobs

SCAN_DUPLICATES = "interventions.scan_duplicates"
RECOMPUTE_FINGERPRINTS = "interventions.recompute_fingerprints"
SCAN_DEVICE_CONFLICTS = "interventions.scan_device_conflicts"


def _con_sessione(fn):
    db = database.SessionLocal()
    try:
        return fn(db)
    finally:
        db.close()


# ── I gestori ─────────────────────────────────────────────────────────────


def _scan_duplicates(ctx) -> dict:
    """La ricerca dei doppioni di una biblioteca, conservata come quella della
    rotta vecchia (`duplicates.cerca_e_conserva`). Nella riga restano solo i
    conti: i gruppi si leggono da `GET /api/v1/interventions/duplicates`."""
    from . import duplicates
    cartella = ctx.payload["library"]
    dati = _con_sessione(lambda db: duplicates.cerca_e_conserva(db, cartella))
    return {"library_slug": cartella, "total_groups": int(dati.get("gruppi_totali") or 0),
            "not_shown": int(dati.get("non_mostrati") or 0)}


def _recompute_fingerprints(ctx) -> dict:
    """Le impronte indicate, rifatte come dalla rotta vecchia
    (`salute_dei_lettori.ricalcola`)."""
    from . import salute_dei_lettori
    esito = _con_sessione(lambda db: salute_dei_lettori.ricalcola(db, ctx.payload.get("items") or []))
    return {"recomputed": esito["rifatte"], "already_correct": esito["gia_a_posto"],
            "failed_book_ids": list(esito["non_riuscite"])}


def _scan_device_conflicts(ctx) -> dict:
    """Il controllo di tutti i conflitti coi lettori, come dalla rotta
    vecchia (`device_conflicts.check_all`), con la stessa riga di registro."""
    from . import device_conflicts
    esito = _con_sessione(device_conflicts.check_all)
    log_message("info", "devices",
                f"Device conflicts checked: {esito['checked']} books, {esito['opened']} new, "
                f"{esito['open']} open")
    return esito


jobs.register(SCAN_DUPLICATES, "bulk", _scan_duplicates)
jobs.register(RECOMPUTE_FINGERPRINTS, "bulk", _recompute_fingerprints)
jobs.register(SCAN_DEVICE_CONFLICTS, "bulk", _scan_device_conflicts)


# ── Mettere in coda ───────────────────────────────────────────────────────
#
# Chi chiama ha gia' controllato che non ce ne sia uno uguale in corso
# (`library_jobs.active_job`): la chiave di accorpamento copre la corsa fra
# due richieste quasi insieme (un lavoro ancora in attesa non si raddoppia).


def enqueue_scan_duplicates(folder_name: str, library_id: int, *, user_id=None) -> int:
    """La ricerca dei doppioni di una biblioteca. Il lucchetto e' quello della
    manutenzione (`library:{cartella}`): la ricerca legge i file, e un
    riordino delle cartelle nello stesso momento le farebbe trovare a meta'."""
    return jobs.enqueue(
        SCAN_DUPLICATES, {"library": folder_name}, library_id=library_id,
        resource_lock=f"library:{folder_name}", dedupe_key=f"interventions:duplicates:{folder_name}",
        priority=library_jobs.PRIORITY_USER, trigger_source="api", user_id=user_id)


def enqueue_recompute_fingerprints(items: list, *, user_id=None) -> int:
    """Le impronte da rifare, nella forma di `salute_dei_lettori.ricalcola`
    (`[{book_id, format}]`)."""
    return jobs.enqueue(
        RECOMPUTE_FINGERPRINTS, {"items": list(items)}, dedupe_key=None,
        priority=library_jobs.PRIORITY_USER, trigger_source="api", user_id=user_id)


def enqueue_scan_device_conflicts(*, user_id=None) -> int:
    return jobs.enqueue(
        SCAN_DEVICE_CONFLICTS, {}, dedupe_key="interventions:device_conflicts",
        priority=library_jobs.PRIORITY_USER, trigger_source="api", user_id=user_id)


def active(kind: str, library_id: Optional[int] = None):
    """Il lavoro di questo tipo non ancora finito (di quella biblioteca, se
    data), o None."""
    if library_id is None:
        return library_jobs.active_job(kind)
    return library_jobs.active_job(kind, library_id)
