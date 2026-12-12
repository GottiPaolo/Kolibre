"""
La coda dei lavori, vista da fuori (tappa 1a del piano API): `/api/v1/jobs`.

    GET  /api/v1/jobs                 l'elenco, dal piu' recente (anche di una biblioteca)
    GET  /api/v1/jobs/{job_id}        un lavoro
    POST /api/v1/jobs/{job_id}/cancel annullarlo
    POST /api/v1/jobs/{job_id}/retry  rimetterlo in coda, da capo

Il motore sta in services/jobs.py. Queste sono le prime rotte sotto
`/api/v1`, e dalla tappa 2 parlano le convenzioni della nuova API
(api/v1_common.py): gli errori nella busta `{"error": {"code", "message",
"details"}}` coi codici `job_not_found` e `job_not_retryable`, e gli istanti
in UTC con la «Z» (`istanti.istante_z`).

**Chi vede che cosa.** Il fondatore e l'amministratore vedono tutti i
lavori. Gli altri vedono i lavori che hanno chiesto, quelli sulle
biblioteche che possono leggere (anche sui loro libri) e quelli sulle loro
voci dell'ingest. Un lavoro che non si vede risponde 404, come un lavoro
che non c'e'. Annullare e rimettere in coda: chi lo vede.
"""

from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..catalog.models import LiveBook
from ..logging_utils import log_message
from ..schemas_risposte import Lavoro, PaginaDiLavori
from ..services import jobs, permessi, salute_dei_lettori
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"], responses=V1_ERROR_RESPONSES)


def _visibili(db: Session, utente: models.User):
    q = db.query(models.Job)
    if utente.is_founder or utente.is_admin:
        return q
    biblioteche = [b.id for b in permessi.biblioteche_visibili(db, utente)]
    libri = db.query(LiveBook.id).filter(LiveBook.library_id.in_(biblioteche))
    voci = db.query(models.IngestedBook.id).filter(models.IngestedBook.user_id == utente.id)
    return q.filter(or_(
        models.Job.created_by_user_id == utente.id,
        models.Job.library_id.in_(biblioteche),
        models.Job.book_id.in_(libri),
        models.Job.ingest_id.in_(voci),
    ))


def job_already_running(db: Session, utente: models.User, job, message: str) -> ApiError:
    """
    Il 409 `job_already_running` di una rotta che non avvia un secondo
    lavoro uguale. Dice sempre che un giro e' gia' in corso; il suo `job_id`
    lo dice solo a chi quel lavoro lo puo' vedere con le regole di
    `/api/v1/jobs` (`_visibili`): agli altri non serve, e direbbe che
    qualcun altro sta lavorando su qualcosa che non vedono.
    """
    dettagli = {}
    if job is not None and _visibili(db, utente).filter(models.Job.id == job.id).first() is not None:
        dettagli["job_id"] = job.id
    return ApiError(409, "job_already_running", message, dettagli)


def _per_chi(db: Session, utente: models.User, job) -> dict:
    """Il lavoro serializzato, con quello che chi chiede puo' vedere: il
    controllo della salute dei lettori porta i dati di tutte le biblioteche
    e di tutti i lettori, e si filtra (salute_dei_lettori.lavoro_per_chi)."""
    return salute_dei_lettori.lavoro_per_chi(db, utente, jobs.serialize(job))


def _uno(db: Session, utente: models.User, job_id: int):
    job = _visibili(db, utente).filter(models.Job.id == job_id).first()
    if job is None:
        raise ApiError(404, "job_not_found", "Job not found", {"job_id": job_id})
    return job


@router.get("", responses={200: {"model": PaginaDiLavori}})
def list_jobs(
    status: Optional[str] = None,
    kind: Optional[str] = None,
    library_slug: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    """I lavori che questa persona vede, dal piu' recente. `status` e `kind`
    accettano piu' valori separati da virgola.

    `library_slug` tiene i lavori di quella biblioteca (`Job.library_id`):
    manutenzione, qualita', indice della ricerca nel testo, importazione.
    Non quelli dei singoli libri, che sarebbero centinaia. Serve al sito
    per ritrovare il lavoro in corso tornando sulla pagina, e alla CLI.
    Una biblioteca che non c'e' o che non si vede: 404 `library_not_found`.
    """
    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))
    q = _visibili(db, utente)
    if library_slug is not None:
        from .libraries_v1 import _visibile  # qui: libraries_v1 tira dentro mezzo backend
        q = q.filter(models.Job.library_id == _visibile(db, utente, library_slug).id)
    if status:
        q = q.filter(models.Job.status.in_([s.strip() for s in status.split(",") if s.strip()]))
    if kind:
        q = q.filter(models.Job.kind.in_([k.strip() for k in kind.split(",") if k.strip()]))
    totale = q.count()
    righe = q.order_by(models.Job.id.desc()).offset(offset).limit(limit).all()
    return {"items": [_per_chi(db, utente, j) for j in righe], "total": totale, "offset": offset, "limit": limit}


@router.get("/{job_id}", responses={200: {"model": Lavoro}})
def get_job(job_id: int, db: Session = Depends(database.get_db),
            utente: models.User = Depends(auth.get_current_user)):
    return _per_chi(db, utente, _uno(db, utente, job_id))


@router.post("/{job_id}/cancel", responses={200: {"model": Lavoro}})
def cancel_job(job_id: int, db: Session = Depends(database.get_db),
               utente: models.User = Depends(auth.get_current_user)):
    """Un lavoro in attesa si annulla subito; uno in corso si ferma al suo
    prossimo controllo (`cancelling`, poi `cancelled`). Un lavoro finito
    resta com'e'."""
    _uno(db, utente, job_id)
    jobs.cancel(job_id)
    log_message("info", "jobs", f"Job {job_id}: cancellation requested by '{utente.username}'")
    db.expire_all()
    return _per_chi(db, utente, _uno(db, utente, job_id))


@router.post("/{job_id}/retry", responses={200: {"model": Lavoro}})
def retry_job(job_id: int, db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user)):
    """Un lavoro fallito o annullato torna in coda, da capo. Un lavoro che non
    e' finito male: 409."""
    job = _uno(db, utente, job_id)
    if job.status not in ("failed", "cancelled"):
        raise ApiError(409, "job_not_retryable",
                       f"Only a failed or cancelled job can be retried (this one is {job.status})",
                       {"job_id": job_id, "status": job.status})
    jobs.retry(job_id)
    log_message("info", "jobs", f"Job {job_id}: retried by '{utente.username}'")
    db.expire_all()
    return _per_chi(db, utente, _uno(db, utente, job_id))
