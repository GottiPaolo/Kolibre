"""
La sala d'attesa dei file della nuova API: `/api/v1/ingest` (tappa 3 del
piano API, gruppo 2, sezione 4.5).

    elenco             GET    ""                      (la busta {items, pagination})
                       GET    /pagination-hint
                       GET    /duplicates?library_slug=...
    arrivi             POST   /upload                 (multipart, campo `files`)
                       POST   /from-isbn
    una voce           GET    /{ingest_id}/file, /{ingest_id}/cover
                       PATCH  /{ingest_id}            (i metadati, prima di importare)
                       DELETE /{ingest_id}
                       POST   /{ingest_id}/import
    in blocco          POST   /bulk-delete
                       POST   /bulk-import            (202, un lavoro della coda)

**Da zero.** Un file che arriva nella cartella di ingest (o che si carica
dal sito, o una scheda senza file nata da un ISBN) diventa una «voce in
attesa» (`ingested_books`): si guarda, si correggono i metadati, poi si
importa in una biblioteca o si scarta. Le voci sono di chi le ha portate:
un utente vede solo le sue, l'amministratore tutte (anche quelle «di
nessuno», messe a mano nella radice della cartella).

**La logica non sta qui.** Ogni rotta chiama le stesse funzioni delle rotte
vecchie (services/operations/ingest.py, services/ingest_import_job.py); le
rotte vecchie sono state tolte con lo stacco della 7a. Qui ci sono il permesso, i nomi inglesi, gli
istanti con la Z e la busta degli errori.

**I permessi.** Una voce che chi chiede non vede risponde 404
`ingest_item_not_found`, come una voce che non c'e'. Per importare serve
anche il permesso di modificare la biblioteca di arrivo: una biblioteca che
non c'e' o non si vede risponde 404 `library_not_found`, una che si vede ma
non si puo' modificare 403 `library_permission_denied`. I doppioni e
l'avviso «ce l'hai gia'» delle voci da ISBN chiedono di poter leggere la
biblioteca.

**L'importazione in blocco** e' un lavoro `ingest.bulk_import` della coda
unica (corsia `bulk`): la rotta risponde 202 col lavoro, e lo stato e
l'arresto passano da `/api/v1/jobs`. Un giro alla volta: se ce n'e' gia' uno,
409 `job_already_running`, col suo `job_id` solo per chi lo puo' vedere in
`/api/v1/jobs`.
"""

from typing import List, Optional

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from .. import auth, database, models, schemas
from ..calibre.functions import authors_to_string, string_to_authors
from ..calibre.write_queue import CatalogWriter
from ..catalog import book_list
from ..deps import get_write_queue
from ..istanti import istante_z
from ..schemas_v1_actions import ApplyMetadataRequest, MetadataFetchRequest
from ..schemas_v1_ingest import (
    BulkDeleteRequest, BulkDeleteResult, BulkImportRequest, FromIsbnRequest, FromIsbnResult,
    IngestBulkImportAccepted, IngestDiscarded, IngestDuplicates, IngestImported, IngestImportRequest, IngestItem,
    IngestItemUpdate, IngestMetadataApplied, IngestMetadataCandidates, IngestMetadataDismissed, IngestPage, IngestPaginationHint,
    IngestUploaded,
)
from ..services import ingest_import_job, jobs, library_jobs, metadata_scraper, permessi
from ..services.html_sanitizer import sanitize_description
from ..services.library_scanner import formato_ammesso
from ..services.operations import ingest as old_ingest
from ..services.operations.libraries import resolve_default_library_folder
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/ingest", tags=["ingest"], responses=V1_ERROR_RESPONSES)

_BINARY = {"schema": {"type": "string", "format": "binary"}}


# ── Gli aiuti: la voce, la biblioteca, la forma ──────────────────────────

def _voce(db: Session, utente: models.User, ingest_id: int) -> models.IngestedBook:
    """La voce, se chi chiede la vede; altrimenti 404 `ingest_item_not_found`
    (senza dire se c'e')."""
    item = old_ingest.voce_visibile(db, utente, ingest_id)
    if item is None:
        raise ApiError(404, "ingest_item_not_found", f"Staged item {ingest_id} not found",
                       {"ingest_id": ingest_id})
    return item


def _in_attesa(item: models.IngestedBook) -> None:
    """409 `ingest_item_not_pending` per una voce che si sta importando."""
    if item.status != "pending":
        raise ApiError(409, "ingest_item_not_pending", old_ingest.NON_IN_ATTESA, {"ingest_id": item.id})


def _biblioteca(db: Session, utente: models.User, library_slug: str, scrivere: bool = False) -> models.LiveLibrary:
    """
    Una biblioteca per cartella (`library_slug`), letta dalla vista delle
    biblioteche vive. 404 `library_not_found` se non c'e' o chi chiede non la
    vede; con `scrivere`, 403 `library_permission_denied` se la vede ma non
    la puo' modificare.
    """
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library_slug).first()
    if riga is None or not permessi.puo_leggere(db, utente, riga):
        raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                       {"library_slug": library_slug})
    if scrivere and not permessi.puo_modificare(db, utente, riga):
        raise ApiError(403, "library_permission_denied",
                       f"You do not have permission to add books to library '{library_slug}'",
                       {"library_slug": library_slug, "required_permission": "can_edit"})
    return riga


def ingest_item(item: models.IngestedBook, nomi: dict) -> dict:
    """
    Una voce nella forma di v1 (`IngestItem`). Le regole (i formati di una
    scheda senza file, «si puo' importare», «le fonti stanno ancora
    cercando») sono quelle di services/operations/ingest.py: si parte dalla forma
    che aveva la rotta vecchia e si cambiano solo i nomi.
    """
    v = old_ingest._serialize_ingest_item(item, nomi)
    descrizione = sanitize_description(item.description) if item.description else None
    return {
        "id": v["id"],
        "owner_user_id": v["owner_user_id"],
        "owner_username": v["owner_username"],
        "title": v["title"],
        "authors": string_to_authors(item.author or ""),
        "filename": None if item.record_only else item.filename,
        "format": v["formats"][0] if v["formats"] else None,
        "size_bytes": v["size"],
        "description": descrizione or None,
        "tags": v["tags"],
        "series": v["series"],
        "series_index": v["series_index"],
        "language": v["language"],
        "isbn": v["isbn"],
        "page_count": v["pages"],
        "quality_score": v["qualita_punteggio"],
        "quality": v["qualita"],
        "record_only": bool(v["record_only"]),
        "supported": v["supported"],
        "lookup_in_progress": v["in_ricerca"],
        "metadata_proposal": v.get("proposta"),
        "has_cover": bool(item.cover_path),
        "cover_url": f"/api/v1/ingest/{item.id}/cover" if item.cover_path else None,
        "created_at": istante_z(item.detected_at),
    }


def _intero(valore):
    """Le pagine della colonna personalizzata: un numero, o None."""
    try:
        return int(valore) if valore is not None else None
    except (TypeError, ValueError):
        return None


#: I motivi dei doppioni: dalla funzione comune (italiano) a v1 (inglese).
_MOTIVI = {"stesso_file": "exact_file", "stesso_isbn": "same_isbn", "simili": "similar_metadata"}

#: Gli esiti delle voci da ISBN: dalla funzione comune a v1.
_ESITI_ISBN = {"in_ricerca": "staged", "non_valido": "invalid", "ripetuto": "repeated"}


# ── L'elenco ─────────────────────────────────────────────────────────────

@router.get("", responses={200: {"model": IngestPage}})
def list_ingest_items(
    limit: int = Query(100, ge=1, le=book_list.MAX_LIMIT),
    offset: int = Query(0, ge=0),
    include_total: bool = True,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user_flexible),
):
    """
    Le voci in attesa che chi chiede vede, in ordine d'arrivo, nella busta
    di sempre. Prima di rispondere si mettono in attesa i file arrivati
    nella cartella che la sorveglianza non ha ancora visto.
    """
    old_ingest._scan_ingest_folder(db)
    q = old_ingest.voci_in_attesa(db, utente).order_by(models.IngestedBook.id)
    totale = q.count() if include_total else None
    righe = q.limit(limit).offset(offset).all()
    nomi = old_ingest._owner_usernames(db, righe)
    ancora = offset + len(righe) < totale if totale is not None else len(righe) == limit
    return {"items": [ingest_item(r, nomi) for r in righe],
            "pagination": {"total": totale, "limit": limit, "offset": offset, "has_more": ancora}}


@router.get("/pagination-hint", responses={200: {"model": IngestPaginationHint}})
def pagination_hint(db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible)):
    """Se la pagina Ingest va chiesta a pagine, e quante voci per pagina."""
    return old_ingest.indicazione_di_paginazione(db, utente)


@router.get("/duplicates", responses={200: {"model": IngestDuplicates}})
def duplicates(library_slug: str, db: Session = Depends(database.get_db),
               utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Quali voci in attesa somigliano a un libro che la biblioteca ha gia'
    (lo stesso file, lo stesso ISBN, o titolo e autore simili). Avvisa, non
    blocca. Solo le voci con almeno un libro simile, in ordine d'arrivo.
    """
    biblioteca = _biblioteca(db, utente, library_slug)
    trovati = old_ingest.trova_doppioni(db, utente, biblioteca.folder_name)
    voci = []
    for chiave in sorted(trovati, key=int):
        voci.append({"ingest_id": int(chiave), "matches": [
            {"book_id": s["id"], "title": s["title"], "authors": string_to_authors(s.get("author") or ""),
             "formats": list(s.get("formats") or []), "page_count": _intero(s.get("pages")),
             "quality_score": s.get("qualita_punteggio"), "reason": _MOTIVI[s["motivo"]]}
            for s in trovati[chiave]]})
    return {"library_slug": biblioteca.folder_name, "items": voci}


# ── Gli arrivi ───────────────────────────────────────────────────────────

@router.post("/upload", responses={200: {"model": IngestUploaded}})
async def upload(files: List[UploadFile] = File(...), db: Session = Depends(database.get_db),
                 utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Carica uno o piu' file (multipart, campo `files`) nella cartella di
    ingest di chi li carica, e li mette subito in attesa. Un file con
    un'estensione che Kolibre non riconosce, o troppo grande, si rifiuta col
    suo motivo; gli altri passano. Pagine e qualita' si misurano poi in un
    lavoro della coda.
    """
    righe, rifiutati = await old_ingest.salva_i_caricamenti(files, db, utente)
    nomi = {utente.id: utente.username}
    return {"staged": [ingest_item(r, nomi) for r in righe], "rejected": rifiutati}


@router.post("/from-isbn", responses={200: {"model": FromIsbnResult}})
def from_isbn(body: FromIsbnRequest, db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Una voce senza file per ogni ISBN valido, subito col titolo uguale
    all'ISBN; metadati e copertina li cercano le fonti in un lavoro
    `ingest.from_isbn` (corsia `network`) per voce. Un ISBN con la cifra di
    controllo sbagliata non crea niente (`invalid`); uno ripetuto nella
    richiesta, nemmeno (`repeated`). La biblioteca serve all'avviso
    «ce l'hai gia'»: senza `library_slug`, la prima che chi chiede vede.
    """
    if body.library_slug:
        cartella = _biblioteca(db, utente, body.library_slug).folder_name
    else:
        cartella = resolve_default_library_folder(db, utente)
        if not cartella:
            raise ApiError(404, "library_not_found", "There is no library you can see")
    righe, lavori = old_ingest.metti_in_attesa_da_isbn(db, utente, body.isbns, cartella)
    return {"library_slug": cartella, "items": [
        {"isbn": r["isbn"], "status": _ESITI_ISBN[r["esito"]], "ingest_id": r["staged_id"],
         "job_id": lavori.get(r["isbn"]) if r["staged_id"] is not None else None,
         "existing_book_id": r["existing_book_id"], "existing_title": r["existing_title"]}
        for r in righe]}


# ── In blocco ────────────────────────────────────────────────────────────
#
# Prima delle rotte con `{ingest_id}`: sono percorsi con un nome, e
# `{ingest_id:int}` non li prenderebbe comunque.

@router.post("/bulk-delete", responses={200: {"model": BulkDeleteResult}})
def bulk_delete(body: BulkDeleteRequest, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Scarta piu' voci: ognuna come `DELETE /{ingest_id}`, per conto suo. Una
    voce che non c'e', che non si vede o che si sta importando finisce in
    `failed` col suo codice; le altre si scartano comunque.
    """
    scartate, fallite = [], []
    for ingest_id in dict.fromkeys(body.ingest_ids):
        try:
            old_ingest.scarta_voce(db, utente, ingest_id)
            scartate.append(ingest_id)
        except ApiError as e:
            fallite.append({"ingest_id": ingest_id, "code": e.code, "message": e.message})
    return {"deleted": scartate, "failed": fallite}


@router.post("/bulk-import", status_code=202, responses={202: {"model": IngestBulkImportAccepted}})
async def bulk_import(body: BulkImportRequest, request: Request, db: Session = Depends(database.get_db),
                      utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Importa piu' voci in un lavoro della coda (`ingest.bulk_import`, corsia
    `bulk`): risponde 202 col lavoro, che si segue e si ferma da
    `/api/v1/jobs/{job_id}`. Una voce alla volta; una che fallisce si
    registra nel risultato del lavoro e il giro continua.

    Prima di mettere in coda si controlla tutto cio' che si puo' sapere
    subito: le voci nominate devono esserci e vedersi (404
    `ingest_item_not_found`, con gli id in `details`), essere in attesa (409
    `ingest_item_not_pending`) e di un formato importabile (422
    `unsupported_format`); ogni biblioteca di arrivo deve potersi modificare.
    Le voci con candidati da confermare si saltano, e si dicono in
    `skipped_to_confirm` (decisione 9, 23/12/2026). Nessuna voce: 422
    `no_ingest_items` (con `skipped_to_confirm` nei dettagli, se ce n'erano).
    Un giro gia' in coda o in corso:
    409 `job_already_running`, col suo `job_id` solo per chi lo puo' vedere.
    """
    from ..services import ingest_metadata
    da_confermare = []
    if body.ingest_ids is None:
        # voci_importabili salta da se' quelle da confermare: qui si contano.
        ids = old_ingest.voci_importabili(db, utente)
        da_confermare = [r.id for r in db.query(models.IngestedBook.id).filter(
            models.IngestedBook.status == "pending") if ingest_metadata.da_confermare(db, r.id)
            and old_ingest.voce_visibile(db, utente, r.id) is not None]
    else:
        ids = list(dict.fromkeys(body.ingest_ids))
        righe = {r.id: r for r in (old_ingest.voce_visibile(db, utente, i) for i in ids) if r is not None}
        mancanti = [i for i in ids if i not in righe]
        if mancanti:
            raise ApiError(404, "ingest_item_not_found", "Some staged items were not found",
                           {"ingest_ids": mancanti})
        non_in_attesa = [i for i in ids if righe[i].status != "pending"]
        if non_in_attesa:
            raise ApiError(409, "ingest_item_not_pending", old_ingest.NON_IN_ATTESA,
                           {"ingest_ids": non_in_attesa})
        fuori_lista = [i for i in ids if not righe[i].record_only and not formato_ammesso(righe[i].file_format)]
        if fuori_lista:
            raise ApiError(422, "unsupported_format", "Some staged items are not in an accepted format",
                           {"ingest_ids": fuori_lista})
        # Le voci con candidati da confermare si saltano (decisione 9).
        da_confermare = [i for i in ids if ingest_metadata.da_confermare(db, i)]
        ids = [i for i in ids if i not in da_confermare]
    if not ids:
        raise ApiError(422, "no_ingest_items", "No staged items to import",
                       {"skipped_to_confirm": da_confermare} if da_confermare else None)
    voci = [(i, body.item_library_slugs.get(i) or body.library_slug) for i in ids]
    for slug in sorted({slug for _, slug in voci}):
        _biblioteca(db, utente, slug, scrivere=True)
    job_id = ingest_import_job.start(voci, request.app.state.write_queue, utente.id)
    if job_id is None:
        # Il `job_id` solo a chi puo' vedere quel giro (api/jobs.py).
        from .jobs import job_already_running
        raise job_already_running(db, utente, library_jobs.active_job(library_jobs.BULK_IMPORT),
                                  "A bulk import is already running")
    # Il lavoro l'ha scritto un'altra sessione: si legge con una nuova, che
    # lo vede di sicuro.
    sessione = database.SessionLocal()
    try:
        return {"job": jobs.serialize(sessione.get(models.Job, job_id)), "skipped_to_confirm": da_confermare}
    finally:
        sessione.close()


# ── Una voce ─────────────────────────────────────────────────────────────

@router.get("/{ingest_id:int}/file", response_class=FileResponse,
            responses={200: {"content": {"*/*": _BINARY}}})
def get_file(ingest_id: int, db: Session = Depends(database.get_db),
             utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Il file in attesa, per l'anteprima (il lettore web): col tipo vero del
    formato (`application/epub+zip`, `application/pdf`, ...), per questo lo
    schema dice `*/*`. 409 `record_only_item` per una scheda senza file, 404
    `ingest_file_not_found` se il file non e' piu' nella cartella.
    """
    return old_ingest.file_della_voce(_voce(db, utente, ingest_id))


@router.get("/{ingest_id:int}/cover", response_class=FileResponse,
            responses={200: {"content": {"image/*": _BINARY}}})
def get_cover(ingest_id: int, db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user_flexible)):
    """La copertina trovata all'arrivo (o dalle fonti, per una voce da
    ISBN). 404 `cover_not_found` se non ce n'e'."""
    return old_ingest.copertina_della_voce(_voce(db, utente, ingest_id))


@router.patch("/{ingest_id:int}", responses={200: {"model": IngestItem}})
def update_item(ingest_id: int, body: IngestItemUpdate, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Corregge i metadati di una voce prima di importarla: l'importazione li
    usa cosi' come sono. Un campo omesso non si tocca; `null` (o `[]`)
    svuota; `series` a `null` svuota anche `series_index`. Il titolo non si
    svuota (422 `validation_error`); un ISBN con la cifra di controllo
    sbagliata e' un 422 `invalid_isbn`; un tag con la virgola, un 422
    `validation_error` (le voci tengono i tag separati da virgole). Solo una
    voce in attesa: 409 `ingest_item_not_pending`.
    """
    item = _voce(db, utente, ingest_id)
    _in_attesa(item)
    campi = body.model_fields_set
    if "title" in campi:
        titolo = (body.title or "").strip()
        if not titolo:
            raise ApiError(422, "validation_error", "The title cannot be empty", {"field": "title"})
        item.title = titolo
    if "authors" in campi:
        item.author = authors_to_string([a.strip() for a in body.authors or [] if a and a.strip()]) or None
    if "description" in campi:
        item.description = body.description or None
    if "tags" in campi:
        tags = [t.strip() for t in body.tags or [] if t and t.strip()]
        if any("," in t for t in tags):
            raise ApiError(422, "validation_error", "A tag cannot contain a comma", {"field": "tags"})
        item.tags = ",".join(tags) or None
    if "series" in campi:
        item.series = (body.series or "").strip() or None
        if item.series is None:
            item.series_index = None
    if "series_index" in campi and item.series is not None:
        item.series_index = body.series_index
    if "language" in campi:
        item.language = (body.language or "").strip() or None
    if "isbn" in campi:
        if body.isbn:
            isbn = metadata_scraper.valid_isbn(body.isbn)
            if not isbn:
                raise ApiError(422, "invalid_isbn", "The ISBN check digit is wrong", {"isbn": body.isbn})
            item.isbn = isbn
        else:
            item.isbn = None
    db.commit()
    db.refresh(item)
    return ingest_item(item, old_ingest._owner_usernames(db, [item]))


@router.delete("/{ingest_id:int}", responses={200: {"model": IngestDiscarded}})
def discard(ingest_id: int, db: Session = Depends(database.get_db),
            utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Scarta la voce: la riga e il suo file (e la copertina) si cancellano
    davvero, senza cestino. 404 `ingest_item_not_found`, 409
    `ingest_item_not_pending` per una voce che si sta importando.
    """
    old_ingest.scarta_voce(db, utente, ingest_id)
    return {"ingest_id": ingest_id}


# ── I metadati della voce (piano dei metadati, tappa M5, D7) ─────────────

def _candidati_della_voce(item: models.IngestedBook, riga, cached: bool) -> dict:
    from .books_v1_actions import _candidate, _SOURCE_STATUS
    from ..services import ingest_metadata
    dati = ingest_metadata.risultato(riga)
    trovata = riga is not None and riga.fetched_at is not None
    return {
        "ingest_id": item.id, "found": trovata, "cached": cached and trovata,
        "query_title": riga.query_title if trovata else None,
        "query_author": riga.query_author if trovata else None,
        "fetched_at": istante_z(riga.fetched_at) if trovata else None,
        "candidates": [_candidate(c, i) for i, c in enumerate(dati.get("candidates") or [])],
        "sources": [{"name": f.get("nome") or "", "status": _SOURCE_STATUS.get(f.get("stato"), f.get("stato") or ""),
                     "detail": f.get("dettaglio"), "fields_found": int(f.get("campi") or 0),
                     "candidates_found": int(f.get("risultati") or 0)} for f in (dati.get("fonti") or [])],
        "confidence": dati.get("confidence") if dati.get("confidence") in ("sure", "doubtful") else "doubtful",
    }


@router.post("/{ingest_id:int}/metadata-candidates/fetch", responses={200: {"model": IngestMetadataCandidates}})
def fetch_ingest_metadata_candidates(ingest_id: int, body: Optional[MetadataFetchRequest] = Body(None),
                                     db: Session = Depends(database.get_db),
                                     utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Cerca i metadati della voce nelle fonti esterne, come per un libro
    (titolo, autore, ISBN, lingua della voce). La ricerca si tiene finche'
    la voce resta in ingest; con gli stessi titolo, autore e ISBN torna
    quella (`cached`), a meno di `{"refresh": true}`. 404
    `ingest_item_not_found`; 409 `ingest_item_not_pending`.
    """
    from ..services import ingest_metadata
    item = _voce(db, utente, ingest_id)
    _in_attesa(item)
    riga, cached = ingest_metadata.cerca(db, item, refresh=bool(body and body.refresh))
    return _candidati_della_voce(item, riga, cached)


@router.get("/{ingest_id:int}/metadata-candidates", responses={200: {"model": IngestMetadataCandidates}})
def get_ingest_metadata_candidates(ingest_id: int, db: Session = Depends(database.get_db),
                                   utente: models.User = Depends(auth.get_current_user_flexible)):
    """L'ultima ricerca dei metadati della voce (`found` falso se non c'e')."""
    from ..services import ingest_metadata
    item = _voce(db, utente, ingest_id)
    return _candidati_della_voce(item, ingest_metadata.riga(db, ingest_id), cached=True)


@router.post("/{ingest_id:int}/metadata-candidates/dismiss", responses={200: {"model": IngestMetadataDismissed}})
def dismiss_ingest_metadata_candidates(ingest_id: int, db: Session = Depends(database.get_db),
                                       utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    «Nessuno di questi»: nessuno dei candidati trovati va bene. La voce non
    ha piu' niente da confermare e si importa coi dati che ha, quelli del
    suo file (decisione 9, 23/12/2026). 404 `ingest_item_not_found`; 409
    `ingest_item_not_pending`; 409 `no_metadata_to_confirm` se la voce non
    aveva candidati da confermare.
    """
    from ..services import ingest_metadata
    item = _voce(db, utente, ingest_id)
    _in_attesa(item)
    if not ingest_metadata.nessuno_di_questi(db, ingest_id):
        raise ApiError(409, "no_metadata_to_confirm", "This entry has no metadata candidates to confirm",
                       {"ingest_id": ingest_id})
    return {"ingest_id": ingest_id,
            "metadata_proposal": ingest_metadata.proposta(ingest_metadata.riga(db, ingest_id))}


@router.post("/{ingest_id:int}/apply-metadata", responses={200: {"model": IngestMetadataApplied}})
def apply_ingest_metadata(ingest_id: int, body: ApplyMetadataRequest, db: Session = Depends(database.get_db),
                          utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Applica alla voce un candidato della sua ricerca (o i valori scritti nel
    corpo), come `apply-metadata` di un libro. I campi che la voce ha
    (titolo, autori, descrizione, etichette, lingua, data, ISBN, copertina)
    cambiano subito; gli altri (editore, identificatori delle fonti, campi
    dell'edizione) aspettano l'importazione e vanno sul libro, con la loro
    provenienza (`pending_fields`). 404 `ingest_item_not_found` o
    `metadata_candidate_not_found`; 409 `ingest_item_not_pending`; 422 per un
    valore sbagliato, e niente si scrive.
    """
    from .books_v1_actions import valori_scelti
    from ..services import ingest_metadata
    if body.cover_in_file:
        # La copertina nel file e' una domanda per un libro con un EPUB:
        # una voce in ingest non ha ancora un file nella biblioteca. Prima di
        # tutto: e' il corpo a essere sbagliato, qualunque sia la voce.
        raise ApiError(422, "validation_error", "'cover_in_file' is for a book, not an ingest entry",
                       {"field": "cover_in_file"})
    item = _voce(db, utente, ingest_id)
    _in_attesa(item)
    riga = ingest_metadata.riga(db, ingest_id)
    candidati = (ingest_metadata.risultato(riga).get("candidates") or []) if body.candidate_id is not None else None
    pieni = ingest_metadata.campi_pieni_della_voce(item, riga) if body.only_empty else None
    scelta = valori_scelti(body, candidati, pieni, {"ingest_id": ingest_id})
    esito = ingest_metadata.applica_alla_voce(db, item, scelta["valori"], scelta["applicati"], scelta["fonti"])
    return {"ingest_id": ingest_id, "applied_fields": esito["applied"], "pending_fields": esito["pending"]}


@router.post("/{ingest_id:int}/import", responses={200: {"model": IngestImported}})
async def import_item(ingest_id: int, body: IngestImportRequest, db: Session = Depends(database.get_db),
                      write_queue: CatalogWriter = Depends(get_write_queue),
                      utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Importa la voce nella biblioteca `library_slug`, coi metadati che ha
    (correggerli prima e' `PATCH /{ingest_id}`). Il file si copia nella
    biblioteca, pagine, impronte e qualita' seguono il libro, e la voce
    esce dall'attesa. Se qualcosa fallisce a meta', si disfa tutto e la voce
    torna in attesa.

    Errori: 404 `ingest_item_not_found`; 409 `ingest_item_not_pending`; 422
    `unsupported_format` (una voce di un formato fuori lista si puo' solo
    scartare); 404 `ingest_file_not_found` se il file non e' piu' nella
    cartella; 404 `library_not_found`; 403 `library_permission_denied`.
    """
    item = _voce(db, utente, ingest_id)
    _in_attesa(item)
    from ..services import ingest_isbn
    if ingest_isbn.in_ricerca(item.id):
        # ROADMAP 2.9 (tappa M6 dei metadati): importata durante la ricerca,
        # la voce da ISBN entrava in biblioteca con l'ISBN come titolo.
        raise ApiError(409, "ingest_item_searching",
                       "The metadata of this entry are still being looked up: import it when the search is done",
                       {"ingest_id": ingest_id})
    from ..services import ingest_metadata
    if ingest_metadata.da_confermare(db, item.id):
        # Decisione 9 (23/12/2026): i candidati trovati si confermano prima.
        raise ApiError(409, "ingest_item_to_confirm",
                       "Choose one of the metadata candidates found for this entry, or none of them, "
                       "before importing it", {"ingest_id": ingest_id})
    if not item.record_only and not formato_ammesso(item.file_format):
        raise ApiError(422, "unsupported_format",
                       f"Format '{item.file_format or '(none)'}' is not an accepted format: "
                       f"this entry can only be discarded", {"ingest_id": ingest_id, "format": item.file_format})
    biblioteca = _biblioteca(db, utente, body.library_slug, scrivere=True)
    try:
        esito = await old_ingest.import_book_from_ingest(
            schemas.IngestImportRequest(id=ingest_id, library=biblioteca.folder_name),
            db=db, write_queue=write_queue, current_user=utente)
    except HTTPException as e:
        # I cancelli della funzione comune, dopo i controlli qui sopra: una
        # voce presa da un'altra importazione nel frattempo, o un file
        # sparito dalla cartella.
        if e.status_code == 409:
            raise ApiError(409, "ingest_item_not_pending", str(e.detail), {"ingest_id": ingest_id}) from None
        if e.status_code == 404:
            raise ApiError(404, "ingest_file_not_found", str(e.detail), {"ingest_id": ingest_id}) from None
        raise
    return {"ingest_id": ingest_id, "book_id": esito["book_id"], "library_slug": biblioteca.folder_name}
