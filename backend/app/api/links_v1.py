"""
I link condivisibili nella nuova API (tappa 3 del piano API, gruppo 3,
parte 3b; sezione 4.8, righe 187-191).

    GET /api/v1/links/resolve?path=...                      a che cosa porta un indirizzo
    GET /api/v1/links/books/{book_id}                       il link di un libro
    GET /api/v1/links/authors/{author_id}                   il link di un autore
    GET /api/v1/links/libraries/{library_slug}              il link di una biblioteca
    GET /api/v1/links/highlights/{highlight_id}             il link di una nota

**Da zero.** Un link condivisibile e' un indirizzo del sito che si incolla
in un appunto e deve aprirsi anche fra un anno: `/<biblioteca>/<id del
libro>`, `/<biblioteca>/<id del libro>/n/<id della nota>`, `/autori/<id>`,
`/<biblioteca>`. Come si scrivono sta in services/link_condivisibile.py; a
chi corrispondono, e che cosa aprire quando la cosa non c'e' piu', in
services/operations/link.py (le funzioni che usavano le rotte vecchie,
`/api/kolibre/link/...`, fino alla 7a).

Queste rotte chiamano quelle funzioni e rispondono coi nomi di v1:
`path` (la parte che non cambia da un impianto all'altro), `base_url`
(l'indirizzo di questa installazione) e `url` (i due attaccati); per la
risoluzione `found`, `target_path` (che cosa aprire), `fallback` (che cosa
si apre al posto di una cosa sparita) e `reason` (perche' non si e'
trovata).

**I permessi** sono quelli di prima della 7a: un libro, una biblioteca o
una nota che chi chiede non puo' vedere non ha un link (404, come una cosa
che non c'e', senza rivelare che esiste); un autore si vede se ha almeno un
libro in una biblioteca che chi chiede legge. La risoluzione risponde
sempre 200: un link rotto merita una spiegazione e un ripiego, non un
errore; l'unico rifiuto e' un indirizzo che non e' un link di Kolibre (400
`invalid_link_path`).
"""

from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..schemas_v1_highlights import GeneratedLink, ResolvedLink
from ..services.operations import link as link_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/links", tags=["links"], responses=V1_ERROR_RESPONSES)

# I nomi dei servizi (services/link_condivisibile.py) e quelli di v1:
# nomi interni, non frasi, quindi liste di coppie.
KIND = dict([("biblioteca", "library"), ("libro", "book"), ("nota", "highlight"), ("autore", "author")])
FALLBACK = dict([("biblioteca", "library"), ("libro", "book")])
REASON = dict([("nota_sparita", "highlight_missing"), ("libro_sparito", "book_missing"),
               ("biblioteca_sparita", "library_missing"), ("autore_sparito", "author_missing")])


def _generated(esito: dict) -> dict:
    return {"path": esito["percorso"], "base_url": esito["base"], "url": esito["indirizzo"]}


@contextmanager
def _or_404(code: str, message: str, details: dict):
    """Intorno a una funzione vecchia che risponde 404 per «non c'e' o non
    lo vedi»: lo stesso 404 col codice di v1."""
    try:
        yield
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, code, message, details) from None
        raise


@router.get("/resolve", responses={200: {"model": ResolvedLink}})
def resolve(path: str = Query(..., description="The shareable path, e.g. /narrativa/1033"),
            db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """
    A che cosa porta un indirizzo condivisibile, e che cosa aprire.

    `found` dice se la cosa c'e' (e chi chiede la vede). Se c'e',
    `target_path` e' l'indirizzo del sito da aprire e `path` quello giusto
    (diverso da quello chiesto quando la biblioteca nell'indirizzo non e'
    quella del libro: il sito lo sostituisce). Se non c'e', `reason` dice
    che cosa manca e `fallback` che cosa si apre al suo posto (il libro di
    una nota sparita, la biblioteca di un libro sparito), con il suo
    `target_path`.
    """
    try:
        esito = link_v0.risolvi_un_link(percorso=path, db=db, current_user=utente)
    except HTTPException as e:
        if e.status_code == 400:
            raise ApiError(400, "invalid_link_path", "This is not a Kolibre shareable path",
                           {"path": path}) from None
        raise
    return {
        "kind": KIND[esito["tipo"]], "found": esito["trovato"], "target_path": esito["apri"],
        "fallback": FALLBACK.get(esito["ripiego"]), "reason": REASON.get(esito["motivo"]),
        "path": esito["percorso"], "library_slug": esito["biblioteca"], "book_id": esito["book_id"],
        "title": esito["titolo"], "highlight_id": esito["nota_id"], "durable_id": esito["id_durevole"],
        "author_name": esito["autore"], "author_id": esito["author_id"],
    }


@router.get("/books/{book_id:int}", responses={200: {"model": GeneratedLink}})
def book_link(request: Request, book_id: int, db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user)):
    """Il link di un libro. 404 `book_not_found` se non c'e' o chi chiede
    non lo vede."""
    with _or_404("book_not_found", f"Book {book_id} not found", {"book_id": book_id}):
        return _generated(link_v0.link_di_un_libro(request, book_id, db=db, current_user=utente))


@router.get("/authors/{author_id:int}", responses={200: {"model": GeneratedLink}})
def author_link(request: Request, author_id: int, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user)):
    """Il link di un autore (`authors.id` del catalogo). 404
    `author_not_found` se non c'e' o non ha libri in una biblioteca che chi
    chiede legge."""
    with _or_404("author_not_found", f"Author {author_id} not found", {"author_id": author_id}):
        return _generated(link_v0.link_di_un_autore(request, id=author_id, nome=None, db=db,
                                                    current_user=utente))


@router.get("/libraries/{library_slug}", responses={200: {"model": GeneratedLink}})
def library_link(request: Request, library_slug: str, db: Session = Depends(database.get_db),
                 utente: models.User = Depends(auth.get_current_user)):
    """Il link di una biblioteca. 404 `library_not_found` se non c'e' o chi
    chiede non la vede."""
    with _or_404("library_not_found", f"Library '{library_slug}' not found", {"library_slug": library_slug}):
        return _generated(link_v0.link_di_una_biblioteca(request, library_slug, db=db, current_user=utente))


@router.get("/highlights/{highlight_id:int}", responses={200: {"model": GeneratedLink}})
def highlight_link(request: Request, highlight_id: int, db: Session = Depends(database.get_db),
                   utente: models.User = Depends(auth.get_current_user)):
    """Il link di una nota: quello del suo libro piu' `/n/<id della nota>`.
    404 `highlight_not_found` se non c'e', non e' di chi chiede, o il suo
    libro non si vede."""
    with _or_404("highlight_not_found", "Highlight not found", {"highlight_id": highlight_id}):
        return _generated(link_v0.link_di_una_nota(request, highlight_id, db=db, current_user=utente))

