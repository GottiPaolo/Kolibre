"""
Gli autori nella nuova API (tappa 3 del piano API, sezione 4.7).

    GET    /api/v1/authors                                 l'elenco, nella busta
    POST   /api/v1/authors/scrape-missing                  202: il giro Wikipedia
    GET    /api/v1/authors/image-search?q=                 foto candidate da Commons
    GET    /api/v1/authors/{author_id}                     la scheda
    PATCH  /api/v1/authors/{author_id}                     correggerla a mano
    GET    /api/v1/authors/{author_id}/books               i suoi libri
    GET    /api/v1/authors/{author_id}/reading-stats       quanto se n'e' letto
    POST   /api/v1/authors/{author_id}/refresh-wikipedia   rifare la scheda da Wikipedia
    POST   /api/v1/authors/{author_id}/refresh-from-url    da un indirizzo Wikipedia dato
    GET    /api/v1/authors/{author_id}/photo               (anche i lettori)
    GET    /api/v1/authors/{author_id}/photo/thumbnail     (anche i lettori)
    PUT    /api/v1/authors/{author_id}/photo               caricarla
    POST   /api/v1/authors/{author_id}/photo-from-url      scaricarla da un indirizzo
    DELETE /api/v1/authors/{author_id}/photo
    DELETE /api/v1/authors/{author_id}/metadata            azzerare la scheda

**Da zero.** Nel catalogo della 2.0 un autore e' una riga della tabella
globale `authors` (catalog/models.py, `Author`): una persona in tutte le
biblioteche, con un id che non si ricicla e che resta lo stesso se il nome
si corregge. Le rotte vecchie (`/api/kolibre/authors/{nome}`, fino alla 7a) indicavano
l'autore col NOME nell'indirizzo, e lo risolvevano senza badare alle
maiuscole (services/author_cards.find_author). Qui l'autore si indica con
`author_id`, e il nome sta nel corpo. Un id che non c'e' (anche quello di un
autore assorbito in un'unione: il catalogo non ricorda in chi) risponde 404
`author_not_found`.

**La logica non sta qui.** Ogni rotta risolve l'id nel nome del catalogo e
chiama la funzione della rotta vecchia (in services/operations; la rotta e'
stata tolta con lo stacco della 7a). Qui ci sono l'id, i nomi inglesi, le forme di v1 e la
busta degli errori.

**I permessi** sono quelli di prima della 7a: guardare chiede solo di
essere dentro (i libri e le pagine contano solo le biblioteche che chi
chiede puo' leggere); modificare la scheda chiede il permesso d'account
`can_edit_authors` (403 `author_permission_denied`). Le due foto in lettura
accettano anche il token in query e quello di un lettore, perche' le carica
un `<img src>` o KOReader: stanno in `photo_router`, fuori dalla dipendenza
di main.py che quei token li rifiuta. Col token di un lettore valgono solo
per gli autori che chi lo possiede vede (`_author_for_reader`): il plugin
1.1.0 chiede la foto della cartella d'autore solo per id.
"""

from contextlib import contextmanager
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from sqlalchemy import text

from .. import auth, config, database, models
from ..calibre.write_queue import CatalogWriter
from ..deps import get_write_queue
from ..logging_utils import log_message
from ..istanti import istante_z
from ..schemas_v1_actions import JobAccepted
from ..schemas_v1_authors import (
    AuthorBookPage, AuthorDetail, AuthorMetadataReset, AuthorPage, AuthorPatch, AuthorReadingStats,
    ImageCandidatePage, NothingToScrape, ScrapeMissingRequest, UrlRequest,
)
from ..services import author_cards, author_scrape_job, author_stats_service, jobs, network_jobs, permessi
from ..services.operations import authors as authors_v0
from ..services.operations.devices_shared import autore_del_lettore
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/authors", tags=["authors"], responses=V1_ERROR_RESPONSES)

#: Le due foto in lettura: le scarica il frontend col token della persona, o
#: il lettore KOReader col token del dispositivo, sempre nell'intestazione
#: (`auth.utente_o_dispositivo`; `?token=` non vale, da S5). Fuori dalla dipendenza `_AUTH` di main.py;
#: non e' pubblica: senza credenziale risponde 401.
photo_router = APIRouter(prefix="/api/v1/authors", tags=["authors"], responses=V1_ERROR_RESPONSES)

Author = models.CATALOG_MODELS.Author

_BINARY = {"schema": {"type": "string", "format": "binary"}}


# ── Gli errori delle funzioni vecchie, nella busta di v1 ─────────────────

#: I messaggi delle funzioni di services/operations che hanno un codice
#: loro: (stato v1, codice).
_CODICI = {
    "Author not found": (404, "author_not_found"),
    "Photo not available": (404, "photo_not_found"),
    "There is no photo to delete": (404, "photo_not_found"),
    "Unsupported image format (use jpg, png, webp or gif)": (422, "unsupported_image_format"),
    "The file is larger than the 5MB limit": (413, "photo_too_large"),
    "Missing URL": (422, "validation_error"),
    "Invalid Wikipedia URL, or page not found": (422, "wikipedia_page_not_found"),
    "Could not generate the thumbnail": (500, "thumbnail_failed"),
}


@contextmanager
def _v1_errors():
    """
    Intorno a una chiamata alle funzioni di services/operations: un
    `HTTPException` diventa un `ApiError` col suo codice. Gli altri 400
    (vengono dallo scaricamento di un'immagine, services/immagini_remote.py:
    indirizzo non https, rete locale, non e' un'immagine) diventano 422
    `invalid_image_url`; i 502 dello stesso scaricamento `image_download_failed`.
    """
    try:
        yield
    except HTTPException as e:
        dettaglio = str(e.detail)
        if dettaglio in _CODICI:
            stato, codice = _CODICI[dettaglio]
            raise ApiError(stato, codice, dettaglio) from None
        if e.status_code == 400:
            raise ApiError(422, "invalid_image_url", dettaglio) from None
        if e.status_code == 502:
            raise ApiError(502, "image_download_failed", dettaglio) from None
        raise


def _can_edit_authors(current_user: models.User = Depends(auth.get_current_user),
                      db: Session = Depends(database.get_db)) -> models.User:
    """Il permesso d'account `can_edit_authors`, col
    403 nella forma di v1. Si chiama la dipendenza vecchia: la regola resta
    una."""
    try:
        return permessi.richiede_modificare_autori(current_user=current_user, db=db)
    except HTTPException as e:
        raise ApiError(403, "author_permission_denied", str(e.detail),
                       {"required_permission": "can_edit_authors"}) from None


def _author(db: Session, author_id: int, utente: Optional[models.User] = None):
    """L'autore del catalogo con questo id, o 404 `author_not_found`.

    **Con `utente`, solo se lo vede** (`permessi.autore_visibile`, pm
    12/12/2026): un autore senza libri nelle biblioteche che la persona
    legge risponde come uno che non c'e'. L'amministratore e il fondatore
    vedono tutto.

    **Un autore assorbito in un'unione** risponde come uno che non c'e': il
    catalogo, quando una grafia confluisce in un'altra, cancella la riga e
    non conserva in quale autore e' andata (debito scritto nel rapporto
    della tappa 3b: servirebbe una tabella delle unioni per dire
    `details.merged_into`)."""
    autore = db.get(Author, author_id)
    if autore is None or (utente is not None and not permessi.autore_visibile(db, utente, author_id)):
        raise ApiError(404, "author_not_found", "Author not found", {"author_id": author_id})
    return autore


def _author_for_reader(db: Session, request: Request, author_id: int, chi: models.User):
    """
    L'autore per la foto, che chiede chi ha `auth.utente_o_dispositivo`.
    Col token di un lettore: un lettore vede quello che vede chi lo
    possiede, quindi un autore senza libri in una biblioteca che il
    proprietario legge (cestino compreso) risponde 404 `author_not_found`,
    come uno che non c'e' (stessa regola di
    `POST /api/v1/device-sync/authors/resolve`). Con le credenziali di una
    persona vale la regola delle persone (`_author` con `utente`).
    """
    lettore = getattr(request.state, "lettore", None)
    if lettore is None:
        return _author(db, author_id, chi)
    autore = _author(db, author_id)
    if not autore_del_lettore(db, lettore, author_id):
        raise ApiError(404, "author_not_found", "Author not found", {"author_id": author_id})
    return autore


def _z(testo: Optional[str]) -> Optional[str]:
    """Un istante dei servizi (ISO col fuso, `quando`) nella forma v1."""
    return istante_z(datetime.fromisoformat(testo)) if testo else None


def _photo_url(author_id: int, ha_foto: bool) -> Optional[str]:
    return f"/api/v1/authors/{author_id}/photo" if ha_foto else None


def _library_readable(db: Session, utente: models.User, slug: str) -> None:
    """404 `library_not_found` se la biblioteca non c'e' o chi chiede non la
    legge (le due cose si confondono di proposito, come nelle altre v1)."""
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == slug).first()
    if riga is None or not permessi.puo_leggere(db, utente, riga):
        raise ApiError(404, "library_not_found", f"Library '{slug}' not found", {"library_slug": slug})


_FACTS_EMPTY = {"gender": None, "nationality": [], "birth_date": None, "death_date": None,
                "occupations": [], "wikidata_qid": None}


def _detail(autore, db: Session) -> dict:
    """La scheda nella forma v1, sempre con tutte le chiavi: per un autore
    senza scheda i campi sono vuoti."""
    row = db.query(models.AuthorMetadata).filter(models.AuthorMetadata.author_id == autore.id).first()
    if row is None:
        return {"author_id": autore.id, "name": autore.name, "bio_it": None, "bio_en": None,
                "wikipedia_url_it": None, "wikipedia_url_en": None, "bios": [], "photo_url": None,
                "last_scraped_at": None, **_FACTS_EMPTY}
    vecchia = authors_v0._serialize(row)
    return {
        "author_id": autore.id, "name": autore.name,
        "bio_it": vecchia["bio_it"], "bio_en": vecchia["bio_en"],
        "wikipedia_url_it": vecchia["wikipedia_url_it"], "wikipedia_url_en": vecchia["wikipedia_url_en"],
        "bios": vecchia["bios"],
        "photo_url": _photo_url(autore.id, bool(row.image_cached)),
        "last_scraped_at": istante_z(row.last_scraped_at),
        **authors_v0._anagrafica(row),
    }


def _all(items: list) -> dict:
    """Un elenco intero nella busta (le rotte che non paginano)."""
    n = len(items)
    return {"items": items, "pagination": {"total": n, "limit": max(n, 1), "offset": 0, "has_more": False}}


# ── L'elenco e il giro Wikipedia (prima delle rotte con l'id) ────────────

@router.get("", responses={200: {"model": AuthorPage}})
def list_authors(
    library_slug: Optional[str] = None,
    name: Optional[str] = None,
    limit: int = Query(200, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user_flexible),
):
    """
    Gli autori delle biblioteche che chi chiede puo' leggere (o della sola
    `library_slug`), in ordine di nome, con quanti libri e quante pagine
    in quelle biblioteche e la loro foto (la funzione di
    services/operations/authors.py).

    `name` tiene l'autore con quel nome, senza badare alle maiuscole e agli
    spazi in piu' (come il catalogo, dove il nome e' unico senza maiuscole):
    zero o un elemento. Serve a chi ha un nome e cerca l'id (il sito), senza
    scaricare l'elenco intero.
    """
    if library_slug is not None:
        _library_readable(db, utente, library_slug)
    tutti = authors_v0.list_authors(library=library_slug, db=db, utente=utente)
    if name is not None:
        cercato = " ".join(name.split()).casefold()
        tutti = [a for a in tutti if " ".join((a["name"] or "").split()).casefold() == cercato]
    pagina = tutti[offset:offset + limit]
    items = [{
        "author_id": a["id"], "name": a["name"], "book_count": a["book_count"],
        "total_pages": a["total_pages"], "photo_url": _photo_url(a["id"], bool(a["photo_url"])),
        **{k: a[k] for k in _FACTS_EMPTY},
    } for a in pagina]
    return {"items": items, "pagination": {"total": len(tutti), "limit": limit, "offset": offset,
                                           "has_more": offset + len(pagina) < len(tutti)}}


@router.post("/scrape-missing", status_code=202,
             responses={202: {"model": JobAccepted}, 200: {"model": NothingToScrape}})
def scrape_missing(
    response: Response,
    body: Optional[ScrapeMissingRequest] = Body(None),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user_flexible),
):
    """
    Il giro Wikipedia sugli autori che ne hanno bisogno: il lavoro
    `author.scrape_missing` (corsia `network`), 202 col lavoro, da seguire
    in `/api/v1/jobs`. Gli autori li sceglie il server, con le attese di
    `authors.scrape_targets`; `force` le ignora.

    200 `nothing_to_do` (nessun lavoro) se non c'e' nessuno da provare;
    409 `job_already_running` se un giro c'e' gia'.
    """
    force = bool(body and body.force)
    names, skipped, anagrafica_mancante = authors_v0.scrape_targets(db, force)
    if not names and not anagrafica_mancante:
        response.status_code = 200
        return {"status": "nothing_to_do", "skipped_count": skipped}
    job_id = author_scrape_job.start_job(names, skipped=skipped, user_id=utente.id)
    if job_id is None:
        from .jobs import job_already_running
        gia = (db.query(models.Job).filter(models.Job.kind == network_jobs.SCRAPE_MISSING,
                                           models.Job.status.in_(jobs.ACTIVE))
               .order_by(models.Job.id.desc()).first())
        errore = job_already_running(db, utente, gia, "A Wikipedia fetch for the authors is already running")
        errore.details.update(kind=network_jobs.SCRAPE_MISSING)
        raise errore
    return {"job": jobs.serialize(db.get(models.Job, int(job_id)))}


@router.get("/image-search", responses={200: {"model": ImageCandidatePage}})
def image_search(q: str, utente: models.User = Depends(auth.get_current_user_flexible)):
    """Foto candidate da Wikimedia Commons (al piu' dodici). Una ricerca che
    Commons non ha potuto fare torna vuota, non in errore."""
    return _all(authors_v0.search_author_images(q))


# ── Un autore ────────────────────────────────────────────────────────────

@router.get("/{author_id:int}", responses={200: {"model": AuthorDetail}})
def get_author(author_id: int, db: Session = Depends(database.get_db),
               utente: models.User = Depends(auth.get_current_user_flexible)):
    """La scheda dell'autore: biografie, indirizzi Wikipedia, foto,
    anagrafica Wikidata. Per un autore senza scheda i campi sono vuoti."""
    return _detail(_author(db, author_id, utente), db)


def _rinomina(db: Session, chi: models.User, autore, nuovo: str, write_queue: CatalogWriter) -> None:
    """
    Rinomina l'autore tenendo il suo id (piano API, riga 154; 11/12/2026).

    Passa dalla stessa operazione della porta che usa il sito
    (`rinomina_entita`): un UPDATE della riga, le cartelle dei libri che
    seguono il nome, e i file (OPF ed EPUB) riscritti dopo
    (calibre/file_metadata_ops). Le regole:
      * un altro autore ha gia' quel nome (senza badare alle maiuscole):
        409 `author_name_taken` con `existing_author_id`: e' un'unione, si
        fa con `POST /api/v1/entities/authors/merge`;
      * l'autore ha libri in piu' biblioteche: 409
        `author_in_several_libraries`. La porta rinomina una biblioteca
        alla volta (S6): nella prima i libri passerebbero a un autore
        nuovo, con un altro id. Tenerlo chiede di spostare cartelle e
        riscrivere file in tutte insieme (debito scritto nel resoconto
        della 3b);
      * chi chiede deve poter modificare quella biblioteca (403).
    """
    gemella = db.query(Author).filter(Author.name == nuovo, Author.id != autore.id).first()
    if gemella is not None:
        raise ApiError(409, "author_name_taken",
                       "Another author already has this name: merge them with POST /api/v1/entities/authors/merge",
                       {"author_id": autore.id, "existing_author_id": gemella.id})
    sue = [r[0] for r in db.execute(text(  # anche-nel-cestino: come la rinomina della porta
        "SELECT DISTINCT l.folder_name FROM book_authors ba JOIN books b ON b.id = ba.book_id "
        "JOIN libraries l ON l.id = b.library_id WHERE ba.author_id = :a ORDER BY l.folder_name"),
        {"a": autore.id}).fetchall()]
    if len(sue) > 1:
        raise ApiError(409, "author_in_several_libraries",
                       "This author has books in several libraries: rename them library by library "
                       "with POST /api/v1/entities/authors/merge",
                       {"author_id": autore.id, "library_slugs": sue})
    if sue:
        riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == sue[0]).first()
        if riga is None or not permessi.puo_modificare(db, chi, riga):
            raise ApiError(403, "library_permission_denied", "You cannot edit this author's library",
                           {"library_slug": sue[0]})
        vecchio = autore.name
        write_queue.run("rinomina_entita", {"tipo": "autori", "da": [vecchio], "a": nuovo,
                                            "scrivibili": [riga.id]}, config.library_path(sue[0]))
        author_stats_service.safe_mark_author_pages_dirty(db)
        log_message("info", "entita", f"'{chi.username}' renamed author {autore.id}: '{vecchio}' -> '{nuovo}'.")
    else:
        # Un autore senza libri: solo la riga.
        autore.name = nuovo
        db.commit()
    db.expire_all()


@router.patch("/{author_id:int}", responses={200: {"model": AuthorDetail}})
def patch_author(author_id: int, body: AuthorPatch, db: Session = Depends(database.get_db),
                 chi: models.User = Depends(_can_edit_authors),
                 write_queue: CatalogWriter = Depends(get_write_queue)):
    """
    Correggere a mano la scheda (`can_edit_authors`). Un campo assente non
    si tocca; presente e vuoto si azzera (e Wikidata lo potra' riprendere).
    Chiama la funzione di services/operations/authors.py (quella del PUT
    vecchio).

    **`name` rinomina l'autore e tiene il suo id** (`_rinomina`: 409 se il
    nome e' di un altro autore o se l'autore e' in piu' biblioteche, 403 se
    chi chiede non ne puo' modificare la biblioteca).
    """
    autore = _author(db, author_id, chi)
    campi = body.model_dump(exclude_unset=True)
    nome = (campi.pop("name", None) or "").strip()
    if "name" in body.model_fields_set and not nome:
        raise ApiError(422, "validation_error", "name cannot be empty", {"field": "name"})
    if nome and nome != autore.name:
        _rinomina(db, chi, autore, nome, write_queue)
        autore = _author(db, author_id, chi)
    if campi:
        with _v1_errors():
            authors_v0.update_author_bio(autore.name, campi, db=db, _chi=chi)
    return _detail(autore, db)


@router.get("/{author_id:int}/books", responses={200: {"model": AuthorBookPage}})
def author_books(author_id: int, db: Session = Depends(database.get_db),
                 utente: models.User = Depends(auth.get_current_user_flexible)):
    """I libri dell'autore in ogni biblioteca che chi chiede puo' leggere,
    raggruppati per biblioteca (nell'ordine delle Impostazioni) e per titolo."""
    autore = _author(db, author_id, utente)
    libri = authors_v0.get_author_books(autore.name, db=db, utente=utente)
    return _all([{"book_id": b["id"], "title": b["title"], "cover_url": f"/api/v1/books/{b['id']}/cover",
                  "library_slug": b["library"], "library_name": b["library_name"]} for b in libri])


@router.get("/{author_id:int}/reading-stats", responses={200: {"model": AuthorReadingStats}})
def author_reading_stats(author_id: int, library_slug: Optional[str] = None,
                         db: Session = Depends(database.get_db),
                         utente: models.User = Depends(auth.get_current_user_flexible)):
    """Quanto chi chiede ha letto di questo autore, in tutte le biblioteche
    che legge o in `library_slug`."""
    autore = _author(db, author_id, utente)
    if library_slug is not None:
        _library_readable(db, utente, library_slug)
    s = authors_v0.get_author_reading_stats(autore.name, library=library_slug, db=db, utente=utente)
    return {"books_owned": s["books_owned"], "books_read": s["books_read"],
            "books_marked_read": s["books_marked_read"], "total_time_seconds": s["total_time_seconds"],
            "chars_read": s["chars_read"], "sessions_count": s["sessions"],
            "first_read_at": _z(s["first_read"]), "last_read_at": _z(s["last_read"]),
            "highlights_count": s["highlights"]}


@router.post("/{author_id:int}/refresh-wikipedia", responses={200: {"model": AuthorDetail}})
def refresh_wikipedia(author_id: int, db: Session = Depends(database.get_db),
                      chi: models.User = Depends(_can_edit_authors)):
    """Rifa' la scheda da Wikipedia (nelle lingue impostate) e Wikidata,
    cercando per nome. Dentro la richiesta: e' un
    autore solo."""
    autore = _author(db, author_id, chi)
    with _v1_errors():
        authors_v0.refresh_author_from_wikipedia(autore.name, db=db, _chi=chi)
    return _detail(autore, db)


@router.post("/{author_id:int}/refresh-from-url", responses={200: {"model": AuthorDetail}})
def refresh_from_url(author_id: int, body: UrlRequest, db: Session = Depends(database.get_db),
                     chi: models.User = Depends(_can_edit_authors)):
    """La scheda da un indirizzo Wikipedia dato a mano (la lingua la dice
    l'indirizzo). 422 `wikipedia_page_not_found` se la pagina non c'e'."""
    autore = _author(db, author_id, chi)
    with _v1_errors():
        authors_v0.refresh_author_from_wikipedia_url(autore.name, {"url": body.url}, db=db, _chi=chi)
    return _detail(autore, db)


# ── La foto ──────────────────────────────────────────────────────────────

@photo_router.get("/{author_id:int}/photo", response_class=FileResponse,
                  responses={200: {"content": {"image/*": _BINARY}}})
def get_photo(author_id: int, request: Request, db: Session = Depends(database.get_db),
              _chi=Depends(auth.utente_o_dispositivo)):
    """La foto: col token di una persona o di un lettore, nell'intestazione
    (`?token=` non vale, da S5). 404 `photo_not_found` se non c'e'."""
    autore = _author_for_reader(db, request, author_id, _chi)
    with _v1_errors():
        return authors_v0.get_author_photo(autore.name, db=db)


@photo_router.get("/{author_id:int}/photo/thumbnail", response_class=Response,
                  responses={200: {"content": {"image/jpeg": _BINARY}}})
def get_photo_thumbnail(author_id: int, request: Request, db: Session = Depends(database.get_db),
                        _chi=Depends(auth.utente_o_dispositivo)):
    """La miniatura JPEG (200 px) per l'icona della cartella dell'autore sul
    lettore, con l'ETag. Stesse credenziali della foto."""
    autore = _author_for_reader(db, request, author_id, _chi)
    with _v1_errors():
        return authors_v0.get_author_photo_thumbnail(autore.name, request, db=db)


@router.put("/{author_id:int}/photo", responses={200: {"model": AuthorDetail}})
async def put_photo(author_id: int, file: UploadFile = File(...), db: Session = Depends(database.get_db),
                    chi: models.User = Depends(_can_edit_authors)):
    """Sostituisce la foto con un file (jpg, png, webp o gif, al piu' 5 MB).
    422 `unsupported_image_format`, 413 `photo_too_large`."""
    autore = _author(db, author_id, chi)
    with _v1_errors():
        await authors_v0.upload_author_photo(autore.name, file=file, db=db, _chi=chi)
    return _detail(autore, db)


@router.post("/{author_id:int}/photo-from-url", responses={200: {"model": AuthorDetail}})
def photo_from_url(author_id: int, body: UrlRequest, db: Session = Depends(database.get_db),
                   chi: models.User = Depends(_can_edit_authors)):
    """Scarica la foto da un indirizzo https (per esempio uno della ricerca
    immagini). 422 `invalid_image_url`, 502 `image_download_failed`."""
    autore = _author(db, author_id, chi)
    with _v1_errors():
        authors_v0.set_author_photo_from_url(autore.name, {"url": body.url}, db=db, _chi=chi)
    return _detail(autore, db)


@router.delete("/{author_id:int}/photo", responses={200: {"model": AuthorDetail}})
def delete_photo(author_id: int, db: Session = Depends(database.get_db),
                 chi: models.User = Depends(_can_edit_authors)):
    """Toglie la foto. 404 `photo_not_found` se non ce n'e' una."""
    autore = _author(db, author_id, chi)
    with _v1_errors():
        authors_v0.delete_author_photo(autore.name, db=db, _chi=chi)
    return _detail(autore, db)


@router.delete("/{author_id:int}/metadata", responses={200: {"model": AuthorMetadataReset}})
def delete_metadata(author_id: int, db: Session = Depends(database.get_db),
                    chi: models.User = Depends(_can_edit_authors)):
    """Azzera la scheda (biografie, indirizzi, anagrafica, foto): per quando
    Wikipedia ha preso la persona sbagliata. L'autore e i suoi libri restano."""
    autore = _author(db, author_id, chi)
    c_era = author_cards.card_of(db, autore.name) is not None
    authors_v0.reset_author_data(autore.name, db=db, _chi=chi)
    return {"author_id": autore.id, "had_metadata": c_era}
