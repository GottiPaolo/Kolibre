"""
Le rotte del cestino dei libri (cambio dell'id, blocco D10; piano 8.9 e
8.11). Il lavoro sta in services/book_trash.py; la pagina del cestino nel
sito e' del blocco D7.

  GET    /api/kolibre/books/trash                  i libri nel cestino che chi chiede vede
  GET    /api/kolibre/books/trash/count            quanti sono (la voce della barra laterale)
  POST   /api/kolibre/books/trash/{book_id}/restore il ripristino
  DELETE /api/kolibre/books/trash/{book_id}        «Elimina definitivamente»
  DELETE /api/kolibre/books/trash                  «Svuota il cestino» (?library= per una sola)

Mettere un libro nel cestino e' la rotta di sempre, `DELETE
/api/kolibre/books/{id}` (services/operations/books.py); il riepilogo prima di farlo e'
`POST /api/kolibre/books/deletion-impact` con `mode` "trash" o "forever".

**Sta in un modulo a parte, montato PRIMA di services/operations/books.py**: le rotte di
books.py con `/{id}` prenderebbero `/trash` e risponderebbero 422 (l'id non
e' un numero) invece di passare oltre.
"""


from typing import Optional

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from ... import auth, database, models
from ...logging_utils import log_message
from ...services import author_stats_service, book_trash, permessi, stats_service
from .libraries import cartelle_dei_libri


def _visibili(db: Session, utente, scrivere: bool = False) -> Optional[set]:
    """Le cartelle delle biblioteche che chi chiede vede (o modifica); None =
    tutte (nessun utente: le chiamate interne)."""
    if utente is None:
        return None
    righe = permessi.biblioteche_visibili(db, utente)
    if scrivere:
        righe = [r for r in righe if permessi.puo_modificare(db, utente, r)]
    return {r.folder_name for r in righe}


def _nel_cestino(db: Session, utente, book_id: int) -> str:
    """La cartella del libro, se e' nel cestino e chi chiede puo' modificarla;
    altrimenti 404 (403 se la vede e non la puo' modificare)."""
    cartelle_dei_libri(db, utente, [book_id], scrivere=True, anche_nel_cestino=True)
    cartella = book_trash.library_of_trashed(db, book_id)
    if cartella is None:
        raise HTTPException(status_code=404, detail="This book is not in the trash")
    return cartella


def count_book_trash(
    library: Optional[str] = None,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """Quanti libri nel cestino delle biblioteche che chi chiede vede, con lo
    stesso filtro dell'elenco ma in una query sola: la barra laterale del
    sito lo chiede per mostrare la voce del cestino solo se non e' vuoto."""
    visibili = _visibili(db, utente)
    if library is not None:
        visibili = {library} if visibili is None or library in visibili else set()
    return {"count": book_trash.count_trash(db, visibili)}


def restore_book(
    book_id: int,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """
    Il libro esce dal cestino, con letture, note e posizioni. Le copie che i
    lettori non avevano ancora tolto restano; per quelle gia' tolte la
    risposta elenca i lettori (`devices_that_had_it`), perche' la finestra
    proponga di rimandarle: la copia non torna da sola.
    """
    cartella = _nel_cestino(db, utente, book_id)
    esito = book_trash.restore(db, book_id)
    db.commit()
    stats_service.schedule_refresh([cartella])
    author_stats_service.safe_mark_author_pages_dirty(db)
    log_message("info", "books", f"Book {book_id} of library '{cartella}' restored from the trash "
                f"({esito['copies_kept']} device copies kept, "
                f"{len(esito['devices_that_had_it'])} devices had removed it)")
    return {"status": "ok", **esito}


def delete_book_forever(
    book_id: int,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """«Elimina definitivamente»: la cancellazione vera di un libro nel
    cestino, database e disco insieme (services/book_trash.hard_delete)."""
    _nel_cestino(db, utente, book_id)
    db.commit()  # la cancellazione vera e' una transazione a se'
    esito = book_trash.hard_delete(db, book_id)
    author_stats_service.safe_mark_author_pages_dirty(db)
    return {"status": "ok", **esito}


def empty_book_trash(
    library: Optional[str] = None,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """«Svuota il cestino»: la cancellazione vera di tutti i libri nel
    cestino delle biblioteche che chi chiede puo' modificare (`library`: di
    una sola). Un libro che fallisce non ferma gli altri."""
    modificabili = _visibili(db, utente, scrivere=True)
    if library is not None:
        modificabili = {library} if modificabili is None or library in modificabili else set()
    cancellati, falliti = [], []
    for riga in book_trash.list_trash(db, modificabili):
        try:
            book_trash.hard_delete(db, riga["book_id"])
            cancellati.append(riga["book_id"])
        except Exception as exc:  # noqa: BLE001 — si dice, e si va avanti
            falliti.append({"id": riga["book_id"], "title": riga["title"], "reason": str(exc)[:300]})
    if cancellati:
        author_stats_service.safe_mark_author_pages_dirty(db)
    log_message("info", "books", f"Book trash emptied: {len(cancellati)} deleted, {len(falliti)} failed")
    return {"status": "ok", "deleted": cancellati, "failed": falliti}
