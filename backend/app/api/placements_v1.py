"""
Note e letture al posto giusto, viste da fuori (tappa 3 del piano API,
gruppo 3, parte 3b; voce «ricollocare note e letture» dell'8/12):

    GET  /api/v1/books/{book_id}/placements         lo stato di adesso e l'ultima verifica
    POST /api/v1/books/{book_id}/verify-placements  rifare la verifica: 202, il lavoro

**Da zero.** Quando due libri diventano uno (l'accorpamento dei doppioni, o
uno spostamento verso una biblioteca che il libro lo ha gia'), le note e le
letture passano al libro che resta. Le note pero' portano un punto nel
testo che valeva nel file di prima, e vanno ricollocate nel file che resta.
Lo fa il lavoro `book.verify_placements` (services/placements.py, tappa
1b), che l'accorpamento mette in coda da solo e che scrive un rapporto:
quante note ritrovate, quante senza posto (coi loro id: non si perdono, si
raccolgono li'), quante posizioni di lettura conservate.

Qui quel rapporto si legge, e la verifica si rifa' a mano. La CLI arriva
con la tappa 5, lo strumento MCP per sistemare le note senza posto con la 6.

**Chi.** Chi legge il libro (404 `book_not_found` se no, come le altre rotte
dei libri). Le note sono di chi le ha scritte: degli id delle note senza
posto, chi chiede vede soltanto i suoi (l'amministratore e il fondatore
tutti); i conteggi sono del libro.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..istanti import istante_z
from ..logging_utils import log_message
from ..schemas_v1_actions import JobAccepted
from ..schemas_v1_placements import Placements
from ..services import jobs, placements
from .books_v1_actions import readable_book
from .jobs import job_already_running
from .v1_common import V1_ERROR_RESPONSES

router = APIRouter(prefix="/api/v1/books", tags=["books"], responses=V1_ERROR_RESPONSES)


def _vede_tutte(utente: models.User) -> bool:
    return bool(utente.is_admin or utente.is_founder)


def _solo_mie(db: Session, utente: models.User, ids) -> list:
    """Degli id di note, quelli che chi chiede puo' vedere."""
    ids = list(ids or [])
    if _vede_tutte(utente) or not ids:
        return sorted(ids)
    mie = db.query(models.Highlight.id).filter(models.Highlight.id.in_(ids),
                                               models.Highlight.user_id == utente.id)
    return sorted(i for (i,) in mie)


def _attivo(db: Session, book_id: int):
    return (db.query(models.Job)
            .filter(models.Job.kind == placements.VERIFY, models.Job.book_id == book_id,
                    models.Job.status.in_(jobs.ACTIVE))
            .order_by(models.Job.id.desc()).first())


@router.get("/{book_id:int}/placements", response_model=Placements)
def get_placements(book_id: int, _library: str = Depends(readable_book),
                   db: Session = Depends(database.get_db),
                   utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Lo stato di adesso (le note del libro che oggi non hanno un posto) e il
    rapporto dell'ultima verifica finita, o `null` se il libro non ne ha
    mai avuta una. `active_job_id`: la verifica in corso, se c'e'.
    """
    senza_posto = (db.query(models.Highlight.id)
                   .filter(models.Highlight.book_id == book_id, models.Highlight.deleted_at.is_(None),
                           models.Highlight.position_status.in_(("failed", "libro_assente"))))
    ids_ora = [i for (i,) in senza_posto]
    ultima = (db.query(models.Job)
              .filter(models.Job.kind == placements.VERIFY, models.Job.book_id == book_id,
                      models.Job.status == "succeeded")
              .order_by(models.Job.id.desc()).first())
    rapporto = None
    if ultima is not None:
        r = jobs.serialize(ultima).get("result") or {}
        rapporto = {
            "job_id": ultima.id,
            "verified_at": istante_z(ultima.finished_at),
            "relocated": int(r.get("relocated") or 0),
            "without_place": int(r.get("without_place") or 0),
            "without_place_ids": _solo_mie(db, utente, r.get("without_place_ids")),
            "positions_kept": int(r.get("positions_kept") or 0),
            "from_books": [int(b) for b in (r.get("from_books") or [])],
        }
    attivo = _attivo(db, book_id)
    return {
        "book_id": book_id,
        "without_place_now": len(ids_ora),
        "without_place_ids_now": _solo_mie(db, utente, ids_ora),
        "last_verification": rapporto,
        "active_job_id": attivo.id if attivo is not None else None,
    }


@router.post("/{book_id:int}/verify-placements", status_code=202, responses={202: {"model": JobAccepted}})
def verify_placements(book_id: int, _library: str = Depends(readable_book),
                      db: Session = Depends(database.get_db),
                      utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Rifa' la verifica: ricolloca le note del libro che non hanno ancora un
    posto e scrive un rapporto nuovo. Il lavoro `book.verify_placements`
    (corsia `fast`, lucchetto del libro), 202. Se una verifica sullo stesso
    libro c'e' gia', 409 `job_already_running`.
    """
    gia = _attivo(db, book_id)
    if gia is not None:
        raise job_already_running(db, utente, gia, "A placement check on this book is already running")
    job_id = placements.verify_later(db, book_id)
    db.commit()
    log_message("info", "highlights",
                f"'{getattr(utente, 'username', '?')}' queued a placement check on book {book_id} (job {job_id}).")
    return {"job": jobs.serialize(db.get(models.Job, int(job_id)))}
