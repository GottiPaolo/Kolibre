
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from ... import models, database, auth
from ...logging_utils import log_message
from ...services import book_records, foreign_readings, permessi, stats_service


def _chi(utente) -> str:
    """Il nome dell'account che ha fatto la richiesta, o un segnaposto."""
    return getattr(utente, "username", None) or "?"


def _impronta(md5) -> str:
    """
    Un'impronta accorciata, perche' in un registro serve a riconoscere e non
    a ricalcolare.

    Dodici caratteri su trentadue bastano a ritrovare la riga giusta in
    mezzo a mille e non bastano a nessun altro uso: e' la stessa prudenza con
    cui qui non si scrive il titolo di un libro quando basta il suo id.
    """
    testo = str(md5 or "")
    return (testo[:12] + "…") if len(testo) > 12 else (testo or "?")


# get_stats_summary, get_stats_raw, get_stats_timeline e
# get_annotation_intensity (le rotte /stats/summary, /sessions, /timeline e
# /highlight-intensity, dalle sessioni e dalla loro cache) sono state tolte
# il 26/12/2026 (A7h): le rotte rispondono 410 (old_routes.REMOVED_V1).


def get_libri_letti(
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    I libri spuntati come letti, con l'anagrafica di chi li ha scritti.

    **Senza parametro `library`**, e non per dimenticanza: "quanti libri ho
    letto" non e' una proprieta' di una cartella. Vedi
    stats_service.libri_letti per il resto, incluso perche' questo non puo'
    venire dalle sessioni di lettura.
    """
    return stats_service.libri_letti(db, current_user)


# ── Le letture fuori biblioteca (N8; F3, blocchi C3 e C6) ────────────────
#
# Al posto delle sessioni orfane (`/orphan-sessions`, con «Accoppia» e
# «Scarta»): i libri letti sui lettori che Kolibre non riconosce, ricalcolati
# a ogni richiesta dai depositi dei lettori (services/foreign_readings.py).


def _md5_dal_corpo(payload: dict) -> str:
    md5 = payload.get("md5")
    if not md5 or not isinstance(md5, str):
        raise HTTPException(status_code=400, detail="md5 is required")
    return md5


def list_foreign_readings(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    The books read on this person's devices that Kolibre does not
    recognise (no live or historical fingerprint), recomputed from the
    devices' statistics deposits. Hidden ones are included with
    `hidden: true`, so the page can offer to bring them back; `count` is
    the visible ones.
    """
    items = foreign_readings.list_for_user(db, current_user)
    return {"count": sum(1 for i in items if not i["hidden"]), "items": items}


def assign_foreign_reading(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    «Questo e' il libro X». Body: {md5, book_id}. The
    fingerprint becomes a historical fingerprint of that book, and this
    person's deposits are re-read right away, so the sessions are there
    when the call returns. The person must be able to EDIT the library
    (decision C6b, 02/12/2026): the fingerprint is a fact about the book,
    valid for every person and every reader, so writing it is a change to
    the catalog. Without read access the book does not exist (404); with
    read access only, 403.
    """
    md5 = _md5_dal_corpo(payload)
    try:
        book_id = int(payload.get("book_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="book_id is required")
    # La biblioteca la dice il libro (cambio dell'id, D2): il permesso si
    # controlla sulla biblioteca del libro, non su una mandata dal sito.
    library = book_records.library_of(db, book_id)
    biblioteca = (db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library).first()
                  if library else None)
    if biblioteca is None or not permessi.puo_leggere(db, current_user, biblioteca):
        raise HTTPException(status_code=404, detail="Book not found")
    if not permessi.puo_modificare(db, current_user, biblioteca):
        raise HTTPException(status_code=403, detail=f"You cannot edit the '{biblioteca.name}' library.")
    try:
        result = foreign_readings.assign(db, current_user, md5, book_id)
    except foreign_readings.AlreadyInTheLibrary:
        raise HTTPException(status_code=409, detail="This fingerprint already belongs to a book of the library")
    except foreign_readings.NotAForeignReading:
        raise HTTPException(status_code=404, detail="No reading with this fingerprint on your devices")
    except foreign_readings.BookNotFound:
        raise HTTPException(status_code=404, detail="Book not found")
    # **Una decisione a mano che nessun automatismo rifara'**: da qui in poi
    # quel file e' quel libro, per tutti i lettori. Chi fra sei mesi trovera'
    # delle ore attaccate al libro sbagliato deve poter risalire a quando e
    # da chi.
    log_message("info", "stats",
                f"'{_chi(current_user)}' said that the foreign reading with md5 "
                f"{_impronta(md5)} is book {book_id} of library '{library}': "
                f"{result['rows_added']} reading rows given the book "
                f"({len(result['devices'])} of their devices read it).")
    return {"status": "ok", "rows_added": result["rows_added"],
            "pages_added": result["pages_added"], "devices": result["devices"]}


def hide_foreign_reading(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """«Nascondi»: the book no longer shows on this person's page. Body: {md5}."""
    md5 = _md5_dal_corpo(payload)
    if foreign_readings.hide(db, current_user, md5):
        db.commit()
        log_message("info", "stats",
                    f"'{_chi(current_user)}' hid the foreign reading with md5 {_impronta(md5)}.")
    return {"status": "ok"}


def unhide_foreign_reading(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """«Rimetti»: the opposite of hide. Body: {md5}."""
    md5 = _md5_dal_corpo(payload)
    if foreign_readings.unhide(db, current_user, md5):
        db.commit()
        log_message("info", "stats",
                    f"'{_chi(current_user)}' brought back the foreign reading with md5 {_impronta(md5)}.")
    return {"status": "ok"}
