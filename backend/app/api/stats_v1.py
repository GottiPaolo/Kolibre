"""
Le statistiche di lettura nella nuova API (tappa 3 del piano API, gruppo 3,
parte 3c; sezione 4.9, righe 192-206).

    GET    /api/v1/stats/reading-rows                  le righe di lettura per stato (amministratore)
    GET    /api/v1/stats/library-overview              le statistiche di catalogo di una biblioteca
    GET    /api/v1/stats/completed-books               i libri spuntati come letti
    GET    /api/v1/stats/foreign-readings              le letture fuori biblioteca
    POST   /api/v1/stats/foreign-readings/assign       «questo e' il libro X»
    POST   /api/v1/stats/foreign-readings/hide         nasconderne una
    POST   /api/v1/stats/foreign-readings/unhide       rimetterla

Il costruttore di grafici (`/api/v1/stats/charts`) e' stato tolto il
23/12/2026 (A7d); il riassunto, le sessioni, la linea del tempo e le note
ogni 100.000 caratteri (`/summary`, `/sessions`, `/timeline`,
`/highlight-intensity`), che leggevano le sessioni, il 26/12/2026 (A7h);
il ricalcolo (`POST /recompute`), che rifaceva le sessioni e la loro cache,
lo stesso giorno (A7j): rispondono 410 da old_routes.py. Le statistiche di
lettura il frontend le calcola dalle righe di lettura (GET /api/v1/readings).

**Da zero.** I lettori KOReader mandano al server le loro statistiche
(quando, quanto e che cosa si e' letto), che restano nel deposito del
lettore e diventano righe di lettura. Qui ci sono le statistiche di
catalogo, i libri spuntati come letti e le letture fuori biblioteca. Le
rotte vecchie (`/api/kolibre/stats/...`) sono state tolte con lo stacco
della 7a.

**La logica non sta qui.** Ogni rotta chiama la funzione di
services/operations (o il servizio che quella chiama) e traduce: le chiavi in inglese
(quelle dei servizi sono in parte italiane, `libri`, `totale`, `senza_anagrafica`),
gli istanti con la Z, i giorni nei campi `*_day`, le collezioni in
`{items}` o nella busta di paginazione.

**L'ambito.** Le statistiche si guardano su una biblioteca
(`library_slug`) o su tutte insieme (`library_slug=*`); senza, sulla prima
biblioteca che chi chiede vede. Una biblioteca che non c'e' o che chi chiede
non legge: 404 `library_not_found`, senza dire quale dei due.

**Chi vede che cosa.** Ognuno vede solo le sue letture: libri letti e
letture fuori biblioteca sono di chi chiede, e quelli di un altro non
esistono per lui. Le statistiche di catalogo
(`library-overview`) sono della biblioteca, e le vede chi la legge. «Questo
e' il libro X» scrive un'impronta nel catalogo, e chiede di poter
modificare la biblioteca del libro (403 `library_permission_denied`).
"""

from contextlib import contextmanager
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..istanti import istante_z
from ..schemas_v1_stats import (
    ReadingRowsStatus,
    CompletedBooks, ForeignReadingAssign,
    ForeignReadingAssigned, ForeignReadingRef, ForeignReadings, ForeignReadingVisibility,
    LibraryOverview,
)
from ..services import permessi, stats_service
from ..services.operations import stats as stats_v0
from ..services.operations.libraries import resolve_default_library_folder
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/stats", tags=["stats"], responses=V1_ERROR_RESPONSES)

#: L'ambito «tutte le biblioteche» nel parametro `library_slug`.
ALL_LIBRARIES = stats_service.AMBITO_TUTTE


def _who(utente) -> str:
    return getattr(utente, "username", None) or "?"


def _z(testo) -> Optional[str]:
    """Un istante scritto da una funzione vecchia (`+00:00`, o senza fuso,
    che nel nostro database vuol dire UTC) nella forma di v1, con la Z."""
    if not testo:
        return None
    try:
        return istante_z(datetime.fromisoformat(str(testo).replace("Z", "+00:00")))
    except ValueError:
        return None


@contextmanager
def _v1_errors(codes: dict):
    """
    Intorno a una funzione vecchia che solleva `HTTPException`: lo stesso
    errore col codice di v1. `codes` va dallo stato HTTP alla coppia
    (stato v1, codice); uno stato che non c'e' passa com'e' (la busta lo
    scrive col codice generico dello stato).
    """
    try:
        yield
    except HTTPException as e:
        if e.status_code in codes:
            stato, codice = codes[e.status_code]
            raise ApiError(stato, codice, str(e.detail), {}) from None
        raise


# ── L'ambito ─────────────────────────────────────────────────────────────

def _scope(db: Session, utente: models.User, library_slug: Optional[str], *, allow_all: bool = True) -> str:
    """
    La cartella su cui guardare: quella chiesta, se chi chiede la legge;
    `*` per tutte le biblioteche (dove ha senso); senza, la prima che chi
    chiede vede. 404 `library_not_found` se non c'e' o non si vede, 422
    `invalid_library_scope` per `*` dove non vale.
    """
    if not library_slug:
        cartella = resolve_default_library_folder(db, utente)
        if not cartella:
            raise ApiError(404, "library_not_found", "There is no library you can see", {})
        return cartella
    if library_slug == ALL_LIBRARIES:
        if not allow_all:
            raise ApiError(422, "invalid_library_scope", "This statistic is about one library: name it",
                           {"library_slug": library_slug})
        return ALL_LIBRARIES
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library_slug).first()
    if riga is None or not permessi.puo_leggere(db, utente, riga):
        raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                       {"library_slug": library_slug})
    return library_slug


_SCOPE_QUERY = Query(None, description="A library slug, or `*` for all the libraries. "
                                        "Default: the first library you can see.")


# ── Le righe di lettura ──────────────────────────────────────────────────

@router.get("/reading-rows", responses={200: {"model": ReadingRowsStatus}})
def reading_rows(db: Session = Depends(database.get_db),
                 _admin: models.User = Depends(auth.get_current_active_admin)):
    """Le righe di lettura per stato della conversione, e quelle senza libro
    per ritento (statistiche T1). Solo l'amministratore: conta le righe di
    tutti."""
    from ..services import letture_service
    return letture_service.conteggio_delle_righe(db)


# Il riassunto, le sessioni, la linea del tempo e le note ogni 100.000
# caratteri leggevano le sessioni: tolte il 26/12/2026 (A7h), rispondono 410
# (old_routes.REMOVED_V1).


# ── La biblioteca, le note, i libri letti ────────────────────────────────

#: Le fasce di lunghezza di `panoramica_biblioteca`, nel loro ordine.
_PAGE_BUCKETS = ("short", "medium", "long")


def _ranked(voci, etichetta="label", nomi=None) -> list:
    nomi = nomi or {}
    return [{"label": nomi.get(v[etichetta], v[etichetta]), "count": v["count"], "percent": v["percent"]}
            for v in voci or []]


@router.get("/library-overview", responses={200: {"model": LibraryOverview}})
def library_overview(library_slug: Optional[str] = _SCOPE_QUERY, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """
    Le statistiche di catalogo di una biblioteca: libri, autori, serie,
    formati e spazio, lunghezze, voti, lingue, etichette. Sono della
    biblioteca, non di chi chiede: le vede chi la legge. Tranne i voti, che
    sono di chi chiede (10.4). Solo su una
    biblioteca (`*` non vale: 422 `invalid_library_scope`). 500
    `library_unreadable` se il catalogo non si riesce a leggere.
    """
    cartella = _scope(db, utente, library_slug, allow_all=False)
    p = stats_service.panoramica_biblioteca(cartella, byte_grezzi=True, user_id=utente.id, db=db)
    if set(p) == {"total_books"}:
        raise ApiError(500, "library_unreadable", "The library catalog could not be read",
                       {"library_slug": cartella})
    lingue = dict([("Sconosciuta", "unknown")])
    voti = dict([("Unrated", "unrated")])
    return {
        "library_slug": cartella,
        "total_books": p["total_books"],
        "unique_authors": p["unique_authors"],
        "unique_series": p["unique_series"],
        "metadata_percent": p["metadata_percent"],
        "formats": p["formats"],
        "format_storage": p["format_storage"],
        "top_authors": _ranked(p["top_authors"], "name"),
        "top_series": _ranked(p["top_series"], "name"),
        "page_buckets": [{"label": _PAGE_BUCKETS[i], "count": v["count"], "percent": v["percent"]}
                         for i, v in enumerate(p["page_buckets"])],
        "author_pages": p["author_pages"],
        "author_storage": p["author_storage"],
        "ratings": _ranked(p["ratings"], nomi=voti),
        "languages": _ranked(p["languages"], nomi=lingue),
        "tags": _ranked(p["tags"]),
    }


@router.get("/completed-books", responses={200: {"model": CompletedBooks}})
def completed_books(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """I libri che chi chiede ha spuntato come letti, in tutte le
    biblioteche che legge (senza ambito: quanti libri ho letto non e' una
    proprieta' di una biblioteca), con l'anagrafica del primo autore."""
    esito = stats_v0.get_libri_letti(db=db, current_user=utente)
    return {
        "items": [{
            "library_slug": b["library"], "book_id": b["book_id"], "title": b["title"], "author": b["author"],
            "authors": b["autori"], "pages": b["pages"], "decade": b["decade"], "language": b["language"],
            "rating": b["rating"], "author_birth_year": b["author_birth_year"],
            "author_death_year": b["author_death_year"], "author_gender": b["author_gender"],
            "author_nationality": b["author_nationality"], "author_occupations": b["author_occupations"],
        } for b in esito["libri"]],
        "total": esito["totale"],
        "authors_without_profile": esito["senza_anagrafica"],
    }


# ── Le letture fuori biblioteca ──────────────────────────────────────────

@router.get("/foreign-readings", responses={200: {"model": ForeignReadings}})
def foreign_readings(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """
    I libri letti sui lettori di chi chiede che Kolibre non riconosce,
    ricalcolati adesso dai depositi dei lettori. Una voce per impronta del
    file (`file_hash`), coi lettori che l'hanno letta. Quelle nascoste ci
    sono con `hidden` vero; `visible_count` conta le altre.
    """
    esito = stats_v0.list_foreign_readings(current_user=utente, db=db)
    return {
        "visible_count": esito["count"],
        "items": [{
            "file_hash": v["md5"], "title": v["title"], "authors": v["authors"],
            "last_opened_at": _z(v["last_open"]), "hidden": bool(v["hidden"]),
            "devices": [{"device_id": r["device_id"], "device_name": r["device_name"],
                         "duration_seconds": r["seconds"], "pages": r["pages"],
                         "last_opened_at": _z(r["last_open"])} for r in v["readers"]],
        } for v in esito["items"]],
    }


@router.post("/foreign-readings/assign", responses={200: {"model": ForeignReadingAssigned}})
def assign_foreign_reading(body: ForeignReadingAssign, db: Session = Depends(database.get_db),
                           utente: models.User = Depends(auth.get_current_user)):
    """
    «Questo e' il libro X»: l'impronta diventa un'impronta storica del libro
    `book_id`, per tutti: le righe di lettura gia' arrivate con quell'impronta
    prendono il libro, e lo storico di KOReader di quel file entra nelle
    righe (ci sono quando la risposta arriva).
    Chiede di poter modificare la biblioteca del libro: un libro che chi
    chiede non vede, 404 `book_not_found`; che legge soltanto, 403
    `library_permission_denied`. 404 `foreign_reading_not_found` se
    l'impronta non e' nei depositi dei lettori di chi chiede; 409
    `fingerprint_already_in_library` se e' gia' di un libro.
    """
    codici = {403: (403, "library_permission_denied"), 409: (409, "fingerprint_already_in_library")}
    try:
        with _v1_errors(codici):
            esito = stats_v0.assign_foreign_reading(payload={"md5": body.file_hash, "book_id": body.book_id},
                                                    current_user=utente, db=db)
    except HTTPException as e:
        # Due 404 diversi dalla funzione di services/operations: il libro, e la lettura.
        if e.status_code == 404 and "reading" in str(e.detail):
            raise ApiError(404, "foreign_reading_not_found", str(e.detail), {"file_hash": body.file_hash}) from None
        if e.status_code == 404:
            raise ApiError(404, "book_not_found", f"Book {body.book_id} not found", {"book_id": body.book_id}) from None
        raise
    return {"file_hash": body.file_hash, "book_id": body.book_id, "rows_added": esito["rows_added"], "pages_added": esito["pages_added"],
            "device_ids": list(esito["devices"])}


def _visibility(db: Session, utente: models.User, file_hash: str) -> bool:
    return db.query(models.HiddenForeignReading).filter(
        models.HiddenForeignReading.user_id == utente.id,
        models.HiddenForeignReading.md5 == file_hash).first() is not None


@router.post("/foreign-readings/hide", responses={200: {"model": ForeignReadingVisibility}})
def hide_foreign_reading(body: ForeignReadingRef, db: Session = Depends(database.get_db),
                         utente: models.User = Depends(auth.get_current_user)):
    """«Nascondi»: la lettura non si vede piu' fra quelle di chi chiede (resta
    nell'elenco con `hidden` vero). Solo per chi chiede."""
    prima = _visibility(db, utente, body.file_hash)
    stats_v0.hide_foreign_reading(payload={"md5": body.file_hash}, current_user=utente, db=db)
    return {"file_hash": body.file_hash, "hidden": True, "changed": not prima}


@router.post("/foreign-readings/unhide", responses={200: {"model": ForeignReadingVisibility}})
def unhide_foreign_reading(body: ForeignReadingRef, db: Session = Depends(database.get_db),
                           utente: models.User = Depends(auth.get_current_user)):
    """«Rimetti»: il contrario di `hide`."""
    prima = _visibility(db, utente, body.file_hash)
    stats_v0.unhide_foreign_reading(payload={"md5": body.file_hash}, current_user=utente, db=db)
    return {"file_hash": body.file_hash, "hidden": False, "changed": prima}
