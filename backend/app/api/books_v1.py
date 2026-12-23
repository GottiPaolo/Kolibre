"""
L'elenco dei libri della nuova API: `GET /api/v1/books` (tappa 2 del piano
API, sezione 3.5).

    GET /api/v1/books?library_slug=saggistica&sort=author:asc,series:asc,series_index:asc,title:asc
                     &limit=100&offset=0&q=tags:"=filosofia"&include_total=true

Il lavoro lo fa catalog/book_list.py (due fasi: gli id della pagina, poi i
libri). Qui ci sono il permesso, i parametri e la busta della risposta:
`{"items": [Book, ...], "pagination": {total, limit, offset, has_more}}`
(schemas_v1.py), sempre la stessa, qualunque sia `limit`.

**`library_slug` e' obbligatorio** in questa tappa: e' la cartella della
biblioteca. Un elenco su tutte le biblioteche
insieme arriva quando un client lo chiede.

Una biblioteca che non c'e', o che chi chiede non puo' leggere, risponde 404
(senza dire quale dei due); un ordinamento su un campo che non c'e', 422.

**L'ETag** (dal 14/12/2026, Q69): ogni risposta porta un `ETag` e
`Cache-Control: no-cache`; chi rimanda l'ETag in `If-None-Match` e trova la
biblioteca uguale prende un 304 senza corpo, deciso prima di leggere il
catalogo (`services/operations/books.py::gettone_elenco_v1`). Il browser lo
fa da solo: il frontend non scrive niente per averlo.
Il dettaglio di un libro, le modifiche e il resto arrivano con la tappa 3.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..catalog import book_list
from ..catalog.direct_access import catalog_connection
from ..schemas_v1 import BookPage
from ..services import permessi
from ..services.operations.books import _etag_matches, gettone_elenco_v1
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/books", tags=["books"], responses=V1_ERROR_RESPONSES)


@router.get("", responses={200: {"model": BookPage}})
def list_books(
    request: Request,
    response: Response,
    library_slug: str,
    q: str = "",
    sort: Optional[str] = None,
    limit: int = Query(100, ge=1, le=book_list.MAX_LIMIT),
    offset: int = Query(0, ge=0),
    include_total: bool = True,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    """
    Una pagina dei libri di una biblioteca, filtrata (`q`, il linguaggio di
    ricerca di sempre) e ordinata (`sort`, una lista `campo:direzione`; i
    campi sono in catalog/book_list.py, piu' `custom:<etichetta>`). Senza
    `sort`, i piu' recenti per primi.
    """
    biblioteca = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library_slug).first()
    if biblioteca is None or not permessi.puo_leggere(db, utente, biblioteca):
        raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                       {"library_slug": library_slug})
    # «Non e' cambiato niente» (Q69, 14/12/2026): l'ETag e il 304 che la
    # rotta vecchia aveva. Si decide qui, dopo il permesso e PRIMA di leggere
    # il catalogo: il risparmio e' il lavoro, non solo la rete. Il browser
    # rimanda da solo l'ETag in `If-None-Match` e, al 304, da' al frontend
    # la copia che ha gia'. `no-cache` vuol dire «tienila, ma chiedi ogni
    # volta»: un tempo di scadenza mostrerebbe libri vecchi senza chiedere.
    gettone = gettone_elenco_v1(db, biblioteca, q=q, sort=sort, limit=limit, offset=offset,
                                include_total=include_total, user_id=utente.id)
    if gettone:
        etichetta = f'"{gettone}"'
        if _etag_matches(request, etichetta):
            return Response(status_code=304, headers={"ETag": etichetta, "Cache-Control": "no-cache"})
        response.headers["ETag"] = etichetta
        response.headers["Cache-Control"] = "no-cache"
    try:
        with catalog_connection() as conn:
            ids, totale = book_list.list_book_ids(
                conn, biblioteca.id, user_id=utente.id, q=q, sort=sort, limit=limit, offset=offset,
                include_total=include_total)
            libri = book_list.hydrate(conn, ids, library_slug=biblioteca.folder_name,
                                      library_name=biblioteca.name, user_id=utente.id)
    except book_list.SortError as e:
        raise ApiError(422, "unsupported_sort_field", str(e), {"sort": sort})
    if totale is not None:
        ancora = offset + len(ids) < totale
    else:
        ancora = len(ids) == limit
    return {"items": libri,
            "pagination": {"total": totale, "limit": limit, "offset": offset, "has_more": ancora}}


# ── Il dettaglio, le modifiche e il cestino (tappa 3, gruppo 1) ──────────
#
# Le rotte qui sotto chiamano le stesse funzioni delle rotte vecchie
# (services/operations/books.py e book_trash.py; le rotte vecchie sono
# state tolte con lo stacco della 7a): qui
# cambiano solo i nomi, la busta degli errori e gli istanti. I percorsi con
# l'id dicono `{book_id:int}`: cosi' `/api/v1/books/reading-progress` e gli
# altri percorsi con un nome non vengono mai presi per un libro.

from ..calibre.write_queue import WRITER  # noqa: E402
from ..istanti import istante_z  # noqa: E402
from ..schemas_v1 import (BookDetail, BookPurged, BookRestored, BookTrashed, BulkUpdateResult,  # noqa: E402
                          FieldValues, PaginationHint, TrashCount, TrashEmptied, TrashPage)
from ..services import user_books  # noqa: E402
from ..services.html_sanitizer import sanitize_description  # noqa: E402
from ..services.operations import book_trash as trash_v0  # noqa: E402
from ..services.operations import books as books_v0  # noqa: E402
from ..services.operations.libraries import esigi_libro_leggibile, esigi_libro_scrivibile  # noqa: E402


def _biblioteca_leggibile(db: Session, utente, library_slug: str):
    biblioteca = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library_slug).first()
    if biblioteca is None or not permessi.puo_leggere(db, utente, biblioteca):
        raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                       {"library_slug": library_slug})
    return biblioteca


def _libro_leggibile(db: Session, utente, book_id: int):
    """La riga della biblioteca del libro, se chi chiede lo legge; 404 se no
    (senza dire se il libro c'e')."""
    try:
        cartella = esigi_libro_leggibile(db, utente, book_id)
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, "book_not_found", f"Book {book_id} not found", {"book_id": book_id})
        raise
    return db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == cartella).first()


def _libro_scrivibile(db: Session, utente, book_id: int) -> str:
    _libro_leggibile(db, utente, book_id)
    try:
        return esigi_libro_scrivibile(db, utente, book_id)
    except HTTPException as e:
        if e.status_code == 403:
            raise ApiError(403, "library_permission_denied", str(e.detail), {"book_id": book_id})
        raise


def book_detail(db: Session, utente, book_id: int) -> dict:
    biblioteca = _libro_leggibile(db, utente, book_id)
    with catalog_connection() as conn:
        righe = book_list.hydrate(conn, [book_id], library_slug=biblioteca.folder_name,
                                  library_name=biblioteca.name, user_id=utente.id, with_description=True)
    if not righe:
        raise ApiError(404, "book_not_found", f"Book {book_id} not found", {"book_id": book_id})
    libro = righe[0]
    libro["description"] = sanitize_description(libro["description"]) if libro["description"] else None
    # I dati dell'edizione e la provenienza (metadati M1): tabelle di app.db
    # che l'elenco non legge.
    from ..services import book_edition
    edizione = book_edition.leggi(db, book_id)
    for prov in edizione["field_sources"].values():
        prov["set_at"] = istante_z(prov["set_at"])
    libro.update(edizione)
    libro["cover_in_file"] = book_edition.copertina_nel_file(db, book_id)
    return libro


@router.get("/field-values", responses={200: {"model": FieldValues}})
def field_values(
    library_slug: str,
    q: str = "",
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    """I valori distinti di ogni campo, coi conteggi, sui libri che
    corrispondono a `q` (il Navigatore). «Letto» si conta per chi chiede."""
    biblioteca = _biblioteca_leggibile(db, utente, library_slug)
    from ..calibre.library import CalibreLibrary
    from .. import config
    campi = CalibreLibrary(config.library_path(biblioteca.folder_name)).valori_dei_campi(q=q, user_id=utente.id)
    return {"fields": {k: [{"value": v["valore"], "count": v["libri"]} for v in valori]
                       for k, valori in campi.items()}}


@router.get("/pagination-hint", responses={200: {"model": PaginationHint}})
def pagination_hint(
    library_slug: str,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    """Se per questa biblioteca il sito chiede i libri a pagine o tutti
    insieme (l'impostazione «library_pagination» e il numero dei libri)."""
    biblioteca = _biblioteca_leggibile(db, utente, library_slug)
    return books_v0.get_pagination_mode(library=biblioteca.folder_name, db=db)


# I campi di PATCH e di bulk-update, coi nomi di v1, e la chiave di
# services/operations/books.update_book a cui corrispondono.
_CAMPI = {
    "title": "title", "series": "series", "series_index": "series_index", "tags": "tags",
    "publisher": "publisher", "pub_date": "pubdate", "rating": "rating", "description": "description",
    "identifiers": "identifiers", "page_count": "#pages", "read": "#letto",
}
#: I campi dell'edizione (metadati M1): non passano da update_book, stanno
#: nelle tabelle di services/book_edition.py.
_CAMPI_EDIZIONE = {"subtitle", "collection", "collection_number", "original_title", "original_language",
                   "first_published", "contributors"}
_AMMESSI = set(_CAMPI) | {"authors", "languages", "custom_fields"} | _CAMPI_EDIZIONE


def _campi_vecchi(campi: dict) -> dict:
    """I campi di v1 nella forma di services/operations/books.update_book.
    Un campo che non c'e': 422."""
    if not isinstance(campi, dict):
        raise ApiError(422, "validation_error", "The body must be an object of fields to change")
    sconosciuti = sorted(set(campi) - _AMMESSI)
    if sconosciuti:
        raise ApiError(422, "validation_error", f"Unknown fields: {', '.join(sconosciuti)}",
                       {"unknown_fields": sconosciuti, "allowed_fields": sorted(_AMMESSI)})
    vecchi = {_CAMPI[k]: v for k, v in campi.items() if k in _CAMPI and k not in _CAMPI_EDIZIONE}
    if "authors" in campi:
        autori = campi["authors"] or []
        if not isinstance(autori, list):
            raise ApiError(422, "validation_error", "'authors' must be a list of names")
        # La forma di Calibre: un «&» dentro un nome si raddoppia, cosi'
        # «Simon & Schuster» resta un autore solo.
        from ..calibre.functions import authors_to_string
        vecchi["author"] = authors_to_string(autori)
    for etichetta, valore in (campi.get("custom_fields") or {}).items():
        vecchi[f"#{etichetta}"] = valore
    return vecchi


@router.get("/{book_id:int}", responses={200: {"model": BookDetail}})
def get_book(book_id: int, db: Session = Depends(database.get_db),
             utente: models.User = Depends(auth.get_current_user)):
    """Un libro, col dettaglio (la descrizione)."""
    return book_detail(db, utente, book_id)


def _identificatori(db: Session, book_id: int) -> dict:
    from sqlalchemy import text
    return {str(t).lower(): v for t, v in db.execute(
        text("SELECT type, value FROM book_identifiers WHERE book_id = :b"), {"b": book_id})}


@router.patch("/{book_id:int}", responses={200: {"model": BookDetail}})
async def patch_book(book_id: int, payload: dict, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """
    Cambia solo i campi mandati: un campo omesso non si tocca, un campo a
    `null` (o `[]`) si svuota. I campi: `title`, `authors` (elenco),
    `series`, `series_index`, `tags`, `publisher`, `languages` (elenco),
    `pub_date`, `rating` (stelle), `description`, `identifiers`,
    `page_count`, `read` (di chi chiede), `custom_fields` ({etichetta:
    valore}), e i dati dell'edizione: `subtitle`, `contributors`
    ([{name, role}], l'elenco intero), `collection`, `collection_number`,
    `original_title`, `original_language`, `first_published` (un anno).
    Ogni campo cambiato si segna come scritto a mano (`field_sources`).
    `cover_in_file` (vero o falso, tappa M7b) e' la casella «Scrivi la
    copertina anche nel file EPUB» del libro: accesa, la copertina va anche
    nell'EPUB, ora e a ogni cambio; spenta, il file tiene quella che ha. Solo
    per un libro con un EPUB (422 altrimenti). Risponde col libro aggiornato.

    Per cambiare solo `read` e `rating` basta poter leggere il libro: «Letto»
    (6.9) e la valutazione (10.4) sono di chi chiede. Per tutto il resto
    serve poter scrivere.
    """
    # La casella della copertina nel file (tappa M7b): non e' un campo del
    # libro, e non ha provenienza. Solo qui, non in bulk-update.
    copertina_nel_file = None
    if isinstance(payload, dict) and "cover_in_file" in payload:
        payload = dict(payload)
        copertina_nel_file = payload.pop("cover_in_file")
        if not isinstance(copertina_nel_file, bool):
            raise ApiError(422, "validation_error", "'cover_in_file' must be true or false", {"field": "cover_in_file"})
    vecchi = _campi_vecchi(payload)
    lingue = payload.get("languages") if "languages" in payload else None
    solo_di_chi_chiede = set(payload) <= {"read", "rating"} and copertina_nel_file is None
    if solo_di_chi_chiede:
        _libro_leggibile(db, utente, book_id)
        if "rating" in payload:
            try:
                user_books.set_rating_by_hand(db, utente.id, [book_id], payload["rating"])
            except (TypeError, ValueError):
                db.rollback()
                raise ApiError(422, "validation_error", "'rating' must be between 0 and 5 stars",
                               {"field": "rating"})
        if "read" in payload:
            user_books.set_read_by_hand(db, utente.id, [book_id], bool(payload["read"]))
        db.commit()
        return book_detail(db, utente, book_id)
    cartella = _libro_scrivibile(db, utente, book_id)
    from ..services import book_edition
    # I dati dell'edizione si controllano prima di scrivere qualunque cosa:
    # un 422 non deve lasciare a meta' il resto.
    try:
        edizione = book_edition.normalizza_edizione(payload)
        contributori = (book_edition.normalizza_contributori(payload["contributors"])
                        if "contributors" in payload else None)
    except book_edition.ErroreDiCampo as e:
        raise ApiError(422, "validation_error", str(e), {"field": e.campo})
    identificatori_prima = _identificatori(db, book_id) if "identifiers" in payload else None
    if copertina_nel_file is not None:
        accesa = copertina_nel_file
        if accesa and not any((f.get("format") or "").upper() == "EPUB"
                              for f in (book_detail(db, utente, book_id).get("formats") or [])):
            raise ApiError(422, "validation_error", "'cover_in_file' needs an EPUB format: the cover of a PDF, "
                           "or of a book without a file, stays in Kolibre", {"field": "cover_in_file"})
        copertina_accesa = book_edition.imposta_copertina_nel_file(db, book_id, accesa) and accesa
    else:
        copertina_accesa = False
    if vecchi:
        await books_v0.update_book(book_id, vecchi, library=cartella, write_queue=WRITER, db=db, utente=utente)
    if "languages" in payload:
        from .. import config
        await WRITER.submit("set_languages", {"book_id": book_id, "lang_codes": list(lingue or [])},
                            config.library_path(cartella))
    db.expire_all()
    cambiati = book_edition.scrivi(db, book_id, edizione, contributori)
    # La provenienza: ogni campo mandato (tranne quelli di chi chiede) ora
    # e' scritto a mano. Le colonne personalizzate restano fuori.
    a_mano = [k for k in payload if k not in {"read", "rating", "custom_fields"}]
    book_edition.segna_provenienza(db, book_id, a_mano, book_edition.FONTE_A_MANO, by_hand=True)
    if identificatori_prima is not None:
        # Un identificatore cambiato a mano non e' piu' quello trovato da una
        # fonte: non va nel file (tappa M7, decisione 2). Quelli mandati
        # uguali a prima tengono la loro provenienza.
        dopo = _identificatori(db, book_id)
        book_edition.segna_identificatori(db, book_id, [t for t, v in dopo.items() if identificatori_prima.get(t) != v],
                                          book_edition.FONTE_A_MANO, by_hand=True)
    db.commit()
    if cambiati or copertina_accesa:
        # Dalla tappa M7 i campi dell'edizione vanno anche nel file. Le
        # scritture del catalogo accodano il libro da sole (l'osservatore
        # della coda di scrittura); queste passano da qui, e si accoda qui.
        from ..services import epub_aligner
        epub_aligner.enqueue([book_id])
    return book_detail(db, utente, book_id)


@router.post("/bulk-update", responses={200: {"model": BulkUpdateResult}})
async def bulk_update(payload: dict, db: Session = Depends(database.get_db),
                      utente: models.User = Depends(auth.get_current_user)):
    """
    Gli stessi campi su molti libri: `{"book_ids": [...], "fields": {...},
    "tags_add": [...], "tags_remove": [...]}`. I campi sono quelli di PATCH
    (tranne `languages`: in blocco si scrive la prima; `[]` o
    `null` le svuota). Il lavoro sui file (riscrivere gli EPUB) va nella coda.
    """
    ids = payload.get("book_ids") or []
    campi = dict(payload.get("fields") or {})
    svuota_lingue = "languages" in campi
    lingue = campi.pop("languages", None)
    in_blocco_no = sorted(set(campi) & _CAMPI_EDIZIONE)
    if in_blocco_no:
        # I dati dell'edizione sono di un libro alla volta (metadati M1): la
        # modifica di tanti libri insieme arriva dopo le fondamenta (D13).
        raise ApiError(422, "validation_error", f"Not available in bulk: {', '.join(in_blocco_no)}",
                       {"unknown_fields": in_blocco_no})
    vecchi = _campi_vecchi(campi)
    if svuota_lingue:
        # `[]` o `null` svuota, come in PATCH.
        vecchi["language"] = lingue[0] if lingue else None
    vecchio = {"ids": ids, "fields": vecchi, "tags_add": payload.get("tags_add") or [],
               "tags_remove": payload.get("tags_remove") or []}
    esito = await books_v0.bulk_update_books(vecchio, write_queue=WRITER, db=db, utente=utente)
    return {"updated": esito["updated"], "requested": esito["requested"]}


@router.delete("/{book_id:int}", responses={200: {"model": BookTrashed}})
def delete_book(book_id: int, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user)):
    """Il libro va nel cestino dei libri (30 giorni): sparisce dagli elenchi
    e dai lettori, letture e note restano e tornano col ripristino."""
    cartella = _libro_scrivibile(db, utente, book_id)
    esito = books_v0.delete_book(book_id, library=cartella, db=db)
    from ..catalog.models import Book
    eliminato = db.query(Book.deleted_at).filter(Book.id == book_id).scalar()  # anche-nel-cestino: appena eliminato
    from datetime import timedelta
    from ..services import book_trash as servizio_cestino
    return {"book_id": book_id, "library_slug": cartella, "device_copies": esito["device_copies"],
            "expires_at": istante_z(eliminato + timedelta(days=servizio_cestino.TRASH_DAYS)) if eliminato else None}


# ── Il cestino dei libri ──────────────────────────────────────────────

trash_router = APIRouter(prefix="/api/v1/books/trash", tags=["books"], responses=V1_ERROR_RESPONSES)


def _autori(testo) -> list:
    from ..calibre.functions import string_to_authors
    return string_to_authors(testo) if testo else []


@trash_router.get("", responses={200: {"model": TrashPage}})
def list_trash(
    library_slug: Optional[str] = None,
    limit: int = Query(100, ge=1, le=book_list.MAX_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    """I libri nel cestino delle biblioteche che chi chiede vede, i piu'
    recenti prima (`library_slug`: di una sola)."""
    from ..services import book_trash as servizio_cestino
    visibili = trash_v0._visibili(db, utente)
    if library_slug is not None:
        visibili = {library_slug} if visibili is None or library_slug in visibili else set()
    righe = servizio_cestino.list_trash(db, visibili)
    pagina = righe[offset:offset + limit]
    return {"items": [{"book_id": r["book_id"], "library_slug": r["library"], "library_name": r.get("library_name"),
                       "title": r["title"], "authors": _autori(r.get("author")),
                       "deleted_at": istante_z(r["deleted_at"]), "expires_at": istante_z(r["expires_at"])}
                      for r in pagina],
            "pagination": {"total": len(righe), "limit": limit, "offset": offset,
                           "has_more": offset + len(pagina) < len(righe)}}


@trash_router.get("/count", responses={200: {"model": TrashCount}})
def count_trash(library_slug: Optional[str] = None, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user)):
    return trash_v0.count_book_trash(library=library_slug, db=db, utente=utente)


@trash_router.post("/{book_id:int}/restore", responses={200: {"model": BookRestored}})
def restore_from_trash(book_id: int, db: Session = Depends(database.get_db),
                       utente: models.User = Depends(auth.get_current_user)):
    """Il libro esce dal cestino, con letture, note e posizioni."""
    try:
        esito = trash_v0.restore_book(book_id, db=db, utente=utente)
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, "book_not_in_trash", f"Book {book_id} is not in the trash", {"book_id": book_id})
        raise
    return {"book_id": esito["book_id"], "library_slug": esito["library"], "copies_kept": esito["copies_kept"],
            "devices_that_had_it": esito["devices_that_had_it"]}


@trash_router.delete("/{book_id:int}", responses={200: {"model": BookPurged}})
def purge_from_trash(book_id: int, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """La cancellazione vera di un libro nel cestino: database e file."""
    try:
        esito = trash_v0.delete_book_forever(book_id, db=db, utente=utente)
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, "book_not_in_trash", f"Book {book_id} is not in the trash", {"book_id": book_id})
        raise
    esito = {k: v for k, v in esito.items() if k not in ("status", "book_id")}
    return {"book_id": book_id, "details": esito}


@trash_router.delete("", responses={200: {"model": TrashEmptied}})
def empty_trash(library_slug: Optional[str] = None, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user)):
    """«Svuota il cestino»: la cancellazione vera di tutti i libri nel
    cestino delle biblioteche che chi chiede puo' modificare."""
    esito = trash_v0.empty_book_trash(library=library_slug, db=db, utente=utente)
    return {"deleted": esito["deleted"], "failed": esito["failed"]}
