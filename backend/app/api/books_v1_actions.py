"""
Le azioni sui libri della nuova API (tappa 3 del piano API, gruppo 1,
sezione 4.4): tutto `/api/v1/books` tranne l'elenco, il dettaglio, le
modifiche e il cestino (api/books_v1.py).

    copertine e file   GET  /{book_id}/cover, /{book_id}/cover/thumbnail
                       GET  /{book_id}/download?format=EPUB
                       POST /{book_id}/convert, /bulk-convert (202, un lavoro)
    lettura            GET  e PUT /{book_id}/reading-position
                       GET  /reading-progress?library_slug=...
                       POST /{book_id}/recompute-pages
    indice             GET  /{book_id}/toc, /{book_id}/toc/destinations,
                            /{book_id}/toc/destination-preview?href=...
                       POST /{book_id}/toc/anchors, /{book_id}/toc/generate-preview
                       PUT  /{book_id}/toc
    metadati da fuori  POST /{book_id}/metadata-candidates/fetch
                       GET  /{book_id}/metadata-candidates, /{book_id}/cover-candidates
                       POST /{book_id}/apply-metadata
    sui lettori        POST /device-presence, /deletion-impact, /move-impact
    azioni             POST /{book_id}/recompute-fingerprints
                       POST /{book_id}/recompute-quality, /{book_id}/index-fulltext (202)
                       POST /{book_id}/copy, /{book_id}/move

**La logica non sta qui.** Ogni rotta chiama le funzioni
di services/operations (books.py, library_transfer.py, libraries.py) e dei
servizi:
qui ci sono il permesso, i nomi inglesi, gli istanti con la Z e la busta
degli errori. (Le rotte vecchie sono state tolte con lo stacco della 7a: le
loro funzioni stanno in services/operations.)

**I permessi** sono quelli di prima della 7a: leggere la biblioteca del
libro per guardare, modificarla per cambiare. Un libro che chi chiede non
vede risponde 404 `book_not_found`, come un libro che non c'e'; chi lo vede
ma non lo puo' modificare riceve 403 `library_permission_denied`. La
posizione di lettura chiede solo di leggere: e' un dato di chi legge.

**L'accesso** e' quello di tutte le rotte v1 (main.py): la credenziale di
una persona, nell'intestazione o in `?token=` (le immagini e i file aperti
dal browser). Il token di un lettore KOReader non vale qui (i lettori parlano con
`/api/v1/device-sync`), tranne che per la copertina, la miniatura e lo
scaricamento: vedi `readable_book_for_reader`.
"""

import os
from contextlib import contextmanager
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from .. import auth, config, database, models
from ..calibre.functions import authors_to_string, string_to_authors
from ..calibre.library import CalibreLibrary
from ..calibre.write_queue import CatalogWriter
from ..deps import get_write_queue
from ..istanti import istante_z
from ..logging_utils import log_message
from ..schemas_v1 import BookDetail
from ..schemas_v1_actions import (
    AppliedMetadata, ApplyMetadataRequest, BookIdsRequest, BookTitles, BookToc, TocCharacters,
    BulkConvertRequest, BulkConvertStatus, ConvertedFormat, ConvertInfo, ConvertRequest, FormatRemoved,
    RawDescription, CoverCandidates, DeletionImpact,
    DeletionImpactRequest, DevicePresence, JobAccepted, MetadataCandidates, MetadataFetchRequest,
    MoveImpact, MoveImpactRequest, ReadingPosition, ReadingPositionUpdate, ReadingPositionWritten,
    ReadingProgressPage, RecomputedFingerprints, RecomputedPages, TocAnchor, TocAnchorRequest,
    TocDestinationPreview, TocDestinations, TocGenerateRequest, TocReplaceRequest, TocSaved,
    TransferredBook, TransferRequest,
)
from ..services import app_settings, book_records, fulltext_index, ingest_jobs, jobs, metadata_cache
from ..services import book_edition, immagini_remote, metadata_scraper, permessi
from ..services.operations import books as old_books
from ..services.operations import library_transfer
from ..services.library_maintenance import rifai_le_impronte_del_libro
from ..services.operations.libraries import cartelle_dei_libri, esigi_libro_leggibile, esigi_libro_scrivibile
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/books", tags=["books"], responses=V1_ERROR_RESPONSES)


# ── La busta: codici veri e stati di v1 ──────────────────────────────────
#
# Le funzioni di services/operations sollevano `ApiError` col codice vero e
# con lo **stato che aveva la rotta vecchia** (fino alla 7a non doveva
# cambiare, e lo tengono). Per
# alcuni codici v1 usa uno stato diverso, quello della tabella 3.4 del piano:
# un formato che l'azione non accetta o un ISBN sbagliato sono un 422
# (validazione), non un 400. Lo stato si cambia qui, in un posto solo.
_V1_STATUS = {
    "format_not_removable": 422,
    "epub_required": 422,
    "toc_format_unsupported": 422,
    "unsupported_target_format": 422,
    "same_format": 422,
    "invalid_isbn": 422,
    "invalid_toc_mode": 422,
    "invalid_book_ids": 422,
    "no_books": 422,
    "same_library": 422,
}


@contextmanager
def _v1_errors():
    """
    Intorno a una chiamata alle funzioni di services/operations:
      * un `ApiError` prende lo stato di v1 del suo codice (`_V1_STATUS`);
      * un `HTTPException` dei cancelli di services/operations/libraries.py e di
        `library_transfer._require_library` (scritti per le rotte vecchie, e
        usati cosi' come sono) diventa il suo codice vero: 404 «Book not found»
        -> `book_not_found`, 404 «Library ...» -> `library_not_found`, 403
        -> `library_permission_denied`.
    Il resto passa com'e': la busta la scrive comunque api/v1_common.py.
    """
    try:
        yield
    except ApiError as e:
        e.status_code = _V1_STATUS.get(e.code, e.status_code)
        raise
    except HTTPException as e:
        if e.status_code == 404 and e.detail == "Book not found":
            raise ApiError(404, "book_not_found", "Book not found") from None
        if e.status_code == 404 and str(e.detail).startswith("Library "):
            raise ApiError(404, "library_not_found", str(e.detail)) from None
        if e.status_code == 403:
            raise ApiError(403, "library_permission_denied", str(e.detail)) from None
        raise


def readable_book(book_id: int, db: Session = Depends(database.get_db),
                  utente: models.User = Depends(auth.get_current_user_flexible)) -> str:
    """La cartella della biblioteca del libro, se chi chiede lo puo' leggere;
    altrimenti 404 `book_not_found`."""
    with _v1_errors():
        return esigi_libro_leggibile(db, utente, book_id)


def writable_book(book_id: int, db: Session = Depends(database.get_db),
                  utente: models.User = Depends(auth.get_current_user_flexible)) -> str:
    """Come `readable_book`, e in piu' il permesso di modificare la sua
    biblioteca (403 `library_permission_denied`)."""
    with _v1_errors():
        return esigi_libro_scrivibile(db, utente, book_id)


def _readable_library(db: Session, utente: models.User, library_slug: str) -> models.LiveLibrary:
    """Una biblioteca che chi chiede puo' leggere; altrimenti 404
    `library_not_found`, senza dire se non c'e' o non si vede (come
    `GET /api/v1/books`)."""
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library_slug).first()
    if riga is None or not permessi.puo_leggere(db, utente, riga):
        raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                       {"library_slug": library_slug})
    return riga


def _job(db: Session, job_id) -> dict:
    """Il lavoro appena messo in coda, nella forma di /api/v1/jobs."""
    riga = db.get(models.Job, int(job_id))
    return {"job": jobs.serialize(riga)}


_BINARY = {"schema": {"type": "string", "format": "binary"}}


# ── Copertine e file ─────────────────────────────────────────────────────

def readable_book_for_reader(book_id: int, request: Request,
                             db: Session = Depends(database.get_db),
                             chi: models.User = Depends(auth.utente_o_dispositivo)) -> str:
    """
    Come `readable_book`, ma accetta anche il token di un lettore
    (`kolibre_tok_...`), come facevano le rotte vecchie di copertina e
    scaricamento fino alla 7a:
    il lettore legge quello che legge il suo proprietario (tappa 4 del piano
    API). Per un lettore vale in piu' la regola M3: se lo chiede con un nome
    che per lui vuol dire un altro libro, 409 `device_sync_required` («fai
    prima una Sync»), come la vecchia.
    """
    with _v1_errors():
        cartella = esigi_libro_leggibile(db, chi, book_id)
    grezzo = (request.headers.get("authorization") or request.query_params.get("token") or "").strip()
    if grezzo.lower().startswith("bearer "):
        grezzo = grezzo[7:].strip()
    if grezzo.startswith(auth.DEVICE_TOKEN_PREFIX):
        from ..services.operations import devices_shared
        library = (request.query_params.get("library") or "").strip() or None
        try:
            devices_shared.require_current_key(db, auth.find_device_by_token(db, grezzo), book_id, library)
        except HTTPException as e:
            raise ApiError(409, "device_sync_required", str(e.detail), {"book_id": book_id}) from None
    return cartella


#: Le rotte che rispondono sia a una persona sia a un lettore (copertina,
#: miniatura, scaricamento): montate SENZA `_AUTH`, che rifiuta il token di
#: un lettore. L'accesso lo decide `readable_book_for_reader`.
device_or_user_router = APIRouter(prefix="/api/v1/books", tags=["books"], responses=V1_ERROR_RESPONSES)


@device_or_user_router.get("/{book_id}/cover", response_class=Response,
                           responses={200: {"content": {"image/*": _BINARY}}})
def get_cover(book_id: int, library: str = Depends(readable_book_for_reader)):
    """La copertina originale; per un libro senza copertina, una costruita
    da titolo e autore (intestazione `X-Kolibre-Cover: costruita`)."""
    with _v1_errors():
        return old_books.risposta_copertina(library, book_id)


@device_or_user_router.get("/{book_id}/cover/thumbnail", response_class=Response,
                           responses={200: {"content": {"image/jpeg": _BINARY}}, 304: {"description": "Not modified"}})
def get_cover_thumbnail(book_id: int, request: Request, library: str = Depends(readable_book_for_reader)):
    """La miniatura (al massimo 400x600), con l'`ETag` del file della
    copertina: con `If-None-Match` uguale risponde 304 senza corpo."""
    with _v1_errors():
        return old_books.risposta_miniatura(library, book_id, request)


@device_or_user_router.get("/{book_id}/download", response_class=FileResponse,
                           responses={200: {"content": {"application/octet-stream": _BINARY}}})
def download(book_id: int, format: Optional[str] = None, library: str = Depends(readable_book_for_reader)):
    """Il file di un formato del libro (`format=EPUB`); senza `format`, il
    primo formato del libro."""
    with _v1_errors():
        percorso = old_books.file_da_scaricare(library, book_id, format)
    return FileResponse(percorso, filename=os.path.basename(percorso), media_type="application/octet-stream")


@router.get("/convert-info", responses={200: {"model": ConvertInfo}})
def convert_info():
    """Se il server sa convertire, e verso quali formati (per abilitare il
    dialogo «Converti»)."""
    from ..services import converter
    info = converter.converter_info()
    return {"available": info["available"], "version": info.get("version"),
            "supported_targets": info["supported_targets"]}


@router.get("/bulk-convert", responses={200: {"model": BulkConvertStatus}})
def bulk_convert_status(utente: models.User = Depends(auth.get_current_user)):
    """L'ultima conversione in blocco, libro per libro: vedi `BulkConvertStatus`."""
    from ..services import bulk_convert_job
    return _stato_della_conversione(bulk_convert_job.status(utente))


def _z_da_testo(testo):
    from datetime import datetime
    return istante_z(datetime.fromisoformat(testo)) if testo else None


def _stato_della_conversione(s: dict) -> dict:
    """Lo stato di services/bulk_convert_job nella forma di v1: id intero,
    istanti con la Z, `library_slug`."""
    parametri = s.get("params") or {}
    return {
        "job_id": int(s["job_id"]) if s.get("job_id") else None,
        "running": s["running"], "started_by": s["started_by"], "started_by_you": s["started_by_you"],
        # services/bulk_convert_job li da' gia' come testo (`quando`).
        "started_at": _z_da_testo(s["started_at"]), "finished_at": _z_da_testo(s["finished_at"]),
        "total": s["total"], "processed": s["processed"], "succeeded": s["succeeded"],
        "failed": s["failed"], "skipped": s["skipped"], "current": s["current"],
        "errors": s["errors"], "skips": s["skips"],
        "stop_requested": s["stop_requested"], "interrupted": s["interrupted"],
        "params": {"library_slug": parametri.get("library"), "target_format": parametri.get("target_format")},
    }


@router.post("/{book_id}/convert", responses={200: {"model": ConvertedFormat}})
async def convert(book_id: int, body: ConvertRequest, library: str = Depends(writable_book),
                  write_queue: CatalogWriter = Depends(get_write_queue)):
    """
    Converte il libro con `ebook-convert` e aggiunge il risultato come
    formato nuovo. **Solo JSON**: il file convertito si scarica poi con
    `/download?format=...`. 501 `feature_unavailable` se il convertitore non
    c'e', 422 `unsupported_target_format` o `same_format`, 404
    `format_not_found`.
    """
    with _v1_errors():
        _lib, source_format, source_path, target_ext, output_path = await old_books.converti_il_libro(
            library, book_id, body.target_format, body.source_format)
        size = await old_books.aggiungi_il_formato_convertito(
            library, book_id, source_format, source_path, target_ext, output_path, write_queue)
    return {"book_id": book_id, "format": target_ext.upper(), "size_bytes": size}


@router.post("/{book_id}/convert/file", response_class=FileResponse,
             responses={200: {"content": {"application/octet-stream": _BINARY}}})
async def convert_to_file(book_id: int, body: ConvertRequest, library: str = Depends(writable_book)):
    """
    Converte il libro e manda il file convertito, **senza** aggiungerlo al
    libro («Converti e scarica»). Gli errori sono quelli di `/convert`. Il
    permesso e' poter modificare il libro, come nella rotta vecchia fino
    alla 7a.
    """
    import shutil
    from starlette.background import BackgroundTask
    with _v1_errors():
        lib, source_format, source_path, target_ext, output_path = await old_books.converti_il_libro(
            library, book_id, body.target_format, body.source_format)
    titolo = (lib.get_book(book_id) or {}).get("title") or os.path.splitext(os.path.basename(source_path))[0]
    log_message("info", "books", f"Converted book ID {book_id} ({source_format} -> {target_ext.upper()}) for download")
    return FileResponse(output_path, filename=f"{titolo}.{target_ext}", media_type="application/octet-stream",
                        background=BackgroundTask(shutil.rmtree, os.path.dirname(output_path), ignore_errors=True))


@router.delete("/{book_id}/formats/{format}", responses={200: {"model": FormatRemoved}})
async def remove_format(book_id: int, format: str, library: str = Depends(writable_book),
                        write_queue: CatalogWriter = Depends(get_write_queue),
                        db: Session = Depends(database.get_db)):
    """Toglie un formato dal libro; le sue copie sui lettori si tolgono al
    prossimo Sync. 422 `format_not_removable` se il catalogo lo rifiuta."""
    with _v1_errors():
        esito = await old_books.togli_il_formato(library, book_id, format, write_queue, db)
    return {"book_id": book_id, "format": format.upper(), "device_copies": int(esito.get("device_copies") or 0)}


@router.get("/{book_id}/description/raw", responses={200: {"model": RawDescription}})
def raw_description(book_id: int, library: str = Depends(readable_book)):
    """La descrizione com'e' nel catalogo, non ripulita: per l'editor dei
    metadati, che la modifica e la rimanda con PATCH (ripulita, ogni
    salvataggio la impoverirebbe)."""
    return {"book_id": book_id, "html": CalibreLibrary(config.library_path(library)).get_description(book_id)}


@router.post("/bulk-convert", status_code=202, responses={202: {"model": JobAccepted}})
async def bulk_convert(body: BulkConvertRequest, request: Request, db: Session = Depends(database.get_db),
                       utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Converte piu' libri, uno alla volta, in un lavoro della coda
    (`book.bulk_convert`, corsia `bulk`): risponde subito, 202, col lavoro.
    Ogni libro deve essere modificabile da chi chiede. 409
    `job_already_running` se un giro e' gia' in corso.
    """
    with _v1_errors():
        avvio = old_books.avvia_conversione_in_blocco(
            {"book_ids": body.book_ids, "target_format": body.target_format}, db, utente,
            request.app.state.write_queue)
    return _job(db, avvio["job_id"])


# ── Lettura ──────────────────────────────────────────────────────────────

@router.get("/reading-progress", responses={200: {"model": ReadingProgressPage}})
def reading_progress(library_slug: str, limit: int = Query(1000, ge=1, le=5000), offset: int = Query(0, ge=0),
                     db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user_flexible)):
    """Le posizioni di chi chiede sui libri di una biblioteca, per id del
    libro, a pagine."""
    _readable_library(db, utente, library_slug)
    domanda = old_books.posizioni_della_biblioteca(db, utente.id, library_slug)
    totale = domanda.count()
    righe = domanda.order_by(models.ReadingPosition.book_id).offset(offset).limit(limit).all()
    return {
        "items": [{"book_id": r.book_id, "progress": r.percentage, "device_name": r.device_name,
                   "updated_at": istante_z(r.updated_at)} for r in righe],
        "pagination": {"total": totale, "limit": limit, "offset": offset,
                       "has_more": offset + len(righe) < totale},
    }


@router.get("/{book_id}/reading-position", responses={200: {"model": ReadingPosition}})
def get_reading_position(book_id: int, library: str = Depends(readable_book),
                         db: Session = Depends(database.get_db),
                         utente: models.User = Depends(auth.get_current_user_flexible)):
    """Dove chi chiede e' arrivato nel libro (`progress` da 0 a 1)."""
    p = old_books.posizione_di_lettura(db, utente.id, book_id)
    return {"progress": p["percentage"], "cfi": p["cfi"], "device_name": p["device_name"],
            "updated_at": istante_z(p["updated_at"])}


@router.put("/{book_id}/reading-position", responses={200: {"model": ReadingPositionWritten}})
def put_reading_position(book_id: int, body: ReadingPositionUpdate, library: str = Depends(readable_book),
                         db: Session = Depends(database.get_db),
                         utente: models.User = Depends(auth.get_current_user_flexible)):
    """La posizione del lettore web. Basta poter leggere il libro: la
    posizione e' di chi legge, non della biblioteca."""
    esito = old_books.scrivi_posizione_di_lettura(db, utente.id, book_id, body.progress, body.cfi)
    return {"recorded": esito.get("status") == "ok", "reason": esito.get("reason")}


# GET /{book_id}/reading-stats (le letture di chi chiede su questo libro,
# dalle sessioni e dalla copertura) e' stata tolta il 26/12/2026 (A7h): il sito
# calcola le statistiche del libro dalle righe di lettura dalla A7c. Risponde
# 410 da old_routes.py.


@router.post("/{book_id}/recompute-pages", responses={200: {"model": RecomputedPages}})
async def recompute_pages(book_id: int, library: str = Depends(writable_book),
                          db: Session = Depends(database.get_db),
                          write_queue: CatalogWriter = Depends(get_write_queue)):
    """Ricalcola le pagine stimate del libro, subito. 422
    `page_count_unavailable` per un formato che non si sa contare."""
    with _v1_errors():
        pagine = await old_books.ricalcola_le_pagine_del_libro(db, library, book_id, write_queue)
    return {"book_id": book_id, "page_count": pagine}


# ── Indice ───────────────────────────────────────────────────────────────

_TocFormat = Optional[Literal["EPUB", "PDF"]]


def _entries(voci) -> list:
    """Le voci dell'indice con le quattro chiavi di `TocEntry`, sempre."""
    return [{"title": v.get("title", ""), "dest": str(v.get("dest", "")), "level": int(v.get("level", 0) or 0),
             "valid": v.get("valid")} for v in voci]


@router.get("/{book_id}/toc", responses={200: {"model": BookToc}})
def get_toc(book_id: int, format: _TocFormat = None, library: str = Depends(readable_book)):
    """L'indice del libro com'e' nel file (EPUB o PDF)."""
    with _v1_errors():
        indice = old_books.leggi_indice(library, book_id, format)
    return {"format": indice["format"], "entries": _entries(indice["entries"])}


@router.get("/{book_id}/toc/characters", responses={200: {"model": TocCharacters}})
def get_toc_characters(book_id: int, library: str = Depends(readable_book), db: Session = Depends(database.get_db)):
    """
    L'indice dell'EPUB in caratteri dal principio del libro, nella stessa
    misura di `char_start` e `char_end` delle righe di lettura (statistiche
    A2): per la Book Map e il tempo per capitolo. Si calcola al volo dalla
    mappa dei caratteri (services/indice_in_caratteri.py). Un libro senza
    EPUB, o col file mancante, risponde 200 con lo stato e niente voci: per
    la pagina delle statistiche non e' un errore, e' un libro senza mappa.
    """
    from ..services import indice_in_caratteri
    esito = indice_in_caratteri.indice_del_libro(db, book_id)
    return {"status": esito["status"], "book_chars": esito["book_chars"],
            "entries": [{k: v[k] for k in ("order", "title", "level", "char_start", "char_end", "exact")}
                        for v in esito["entries"]]}


@router.get("/{book_id}/toc/destinations", responses={200: {"model": TocDestinations}})
def get_toc_destinations(book_id: int, format: _TocFormat = None, library: str = Depends(readable_book)):
    """Dove l'indice puo' puntare: i file e le ancore di un EPUB, o le
    pagine di un PDF (per l'editor dell'indice)."""
    with _v1_errors():
        d = old_books.destinazioni_indice(library, book_id, format)
    return {"format": d["format"], "files": d.get("files"), "page_count": d.get("page_count")}


@router.get("/{book_id}/toc/destination-preview", responses={200: {"model": TocDestinationPreview}})
def get_toc_destination_preview(book_id: int, href: str, format: _TocFormat = None,
                                library: str = Depends(readable_book)):
    """L'HTML grezzo di un file dell'EPUB, dentro un JSON (`html`). Solo
    EPUB: 422 `epub_required`."""
    with _v1_errors():
        html = old_books.contenuto_destinazione(library, book_id, href, format)
    return {"format": "EPUB", "href": href, "html": html}


@router.post("/{book_id}/toc/anchors", responses={200: {"model": TocAnchor}})
def create_toc_anchor(book_id: int, body: TocAnchorRequest, format: _TocFormat = None,
                      library: str = Depends(writable_book), db: Session = Depends(database.get_db)):
    """L'ancora nel punto cliccato: quella che l'elemento ha, o una nuova
    scritta nel file (con le impronte e i lavori che seguono ogni
    riscrittura). 422 `anchor_unresolved` se il punto non si trova."""
    with _v1_errors():
        anchor_id = old_books.crea_ancora(db, library, book_id, body.href, body.path, format)
    return {"anchor_id": anchor_id}


@router.post("/{book_id}/toc/generate-preview", responses={200: {"model": BookToc}})
def generate_toc_preview(book_id: int, body: TocGenerateRequest, format: _TocFormat = None,
                         library: str = Depends(writable_book), db: Session = Depends(database.get_db)):
    """Un indice costruito dalla struttura del libro, da rivedere: non si
    salva (lo salva `PUT .../toc`). Le intestazioni senza `id` ne ricevono
    uno nel file."""
    with _v1_errors():
        indice = old_books.genera_indice(db, library, book_id, body.mode, format)
    return {"format": indice["format"], "entries": _entries(indice["entries"])}


@router.put("/{book_id}/toc", responses={200: {"model": TocSaved}})
def replace_toc(book_id: int, body: TocReplaceRequest, library: str = Depends(writable_book),
                db: Session = Depends(database.get_db)):
    """Scrive l'indice intero nel file, al posto di quello che c'e'."""
    with _v1_errors():
        fmt = old_books.salva_indice(db, library, book_id, [e.model_dump() for e in body.entries], body.format)
    return {"book_id": book_id, "format": fmt}


# ── Metadati da fuori ────────────────────────────────────────────────────

_SOURCE_STATUS = {"ok": "ok", "errore": "error", "quota": "quota", "lenta": "slow", "pausa": "paused",
                  "non_configurata": "not_configured"}


def _candidate(c: dict, candidate_id: int) -> dict:
    """Un candidato delle fonti (services/metadata_scraper.py) nella forma
    di v1."""
    identificatori = {str(k): str(v) for k, v in (c.get("identifiers") or {}).items() if k and v}
    if c.get("isbn") and "isbn" not in identificatori:
        identificatori["isbn"] = str(c["isbn"])
    return {
        "candidate_id": candidate_id,
        "source": c.get("source") or "",
        "title": c.get("title"),
        "authors": string_to_authors(c.get("author") or ""),
        "identifiers": identificatori,
        "description": c.get("description"),
        "tags": list(c.get("tags") or []),
        "publisher": c.get("publisher"),
        "language": c.get("language"),
        "pub_date": c.get("pubdate"),
        "cover_url": c.get("cover_url"),
        "level": "work" if c.get("livello") == "opera" else "edition",
        # I campi dell'edizione (tappa M3): li danno i cataloghi delle
        # biblioteche; per le fonti che non li conoscono restano vuoti.
        "subtitle": c.get("subtitle"),
        "contributors": [{"name": x["name"], "role": x["role"]} for x in (c.get("contributors") or [])
                         if isinstance(x, dict) and x.get("name") and x.get("role")],
        "collection": c.get("collection"),
        "collection_number": c.get("collection_number"),
        "original_title": c.get("original_title"),
        "original_language": c.get("original_language"),
        "first_published": c.get("first_published"),
        "field_sources": {str(k): str(v) for k, v in (c.get("field_sources") or {}).items() if v},
        "page_url": _pagina_sulla_fonte(c),
    }


def _pagina_sulla_fonte(c: dict) -> Optional[str]:
    """La pagina del candidato sulla prima delle sue fonti che ne ha una."""
    from ..services import metadata_sources
    identificatori = c.get("identifiers") or {}
    for nome in (s.strip() for s in (c.get("source") or "").split("+")):
        fonte = next((f for f in metadata_sources.FONTI if f.name == nome), None)
        if fonte is not None and fonte.pagina is not None:
            try:
                indirizzo = fonte.pagina(identificatori)
            except Exception:
                indirizzo = None
            if indirizzo:
                return indirizzo
    return None


def _candidates_response(book_id: int, riga, cached: bool) -> dict:
    if riga is None:
        return {"book_id": book_id, "found": False, "cached": False, "query_title": None, "query_author": None,
                "fetched_at": None, "expires_at": None, "candidates": [], "sources": [], "confidence": "doubtful"}
    dati = metadata_cache.result(riga)
    return {
        "book_id": book_id, "found": True, "cached": cached,
        "query_title": riga.query_title, "query_author": riga.query_author,
        "fetched_at": istante_z(riga.fetched_at), "expires_at": istante_z(riga.expires_at),
        "candidates": [_candidate(c, i) for i, c in enumerate(dati.get("candidates") or [])],
        "sources": [{"name": f.get("nome") or "", "status": _SOURCE_STATUS.get(f.get("stato"), f.get("stato") or ""),
                     "detail": f.get("dettaglio"), "fields_found": int(f.get("campi") or 0),
                     "candidates_found": int(f.get("risultati") or 0)} for f in (dati.get("fonti") or [])],
        # Le ricerche tenute da prima della tappa M4 non l'hanno: dubbie.
        "confidence": dati.get("confidence") if dati.get("confidence") in ("sure", "doubtful") else "doubtful",
    }


@router.post("/{book_id}/metadata-candidates/fetch", responses={200: {"model": MetadataCandidates}})
def fetch_metadata_candidates(book_id: int, body: Optional[MetadataFetchRequest] = Body(None),
                              library: str = Depends(readable_book), db: Session = Depends(database.get_db)):
    """
    Cerca i metadati del libro nelle fonti esterne (Open Library, Google
    Books, Wikidata) dal titolo e dall'autore che ha adesso, e per il suo
    ISBN se ne ha uno: il candidato con lo stesso ISBN viene per primo.
    Tiene il risultato per 30 giorni (D6). Se c'e' gia' una ricerca valida
    fatta con lo stesso titolo, lo stesso autore e lo stesso ISBN la
    rimanda senza interrogare le fonti (`cached: true`), a meno di
    `{"refresh": true}`. Non cambia il
    libro: si applica con `apply-metadata`.
    """
    with _v1_errors():
        title, author, isbn, lingua = old_books.dati_per_la_ricerca(library, book_id)
    riga = metadata_cache.read(db, book_id)
    if not (body and body.refresh) and metadata_cache.matches(riga, title, author, isbn):
        return _candidates_response(book_id, riga, cached=True)
    risultato = metadata_scraper.cerca_metadati_con_esito(title, author, rif=f"book {book_id}", isbn=isbn,
                                                          lingua=lingua)
    risultato["query_isbn"] = isbn
    riga = metadata_cache.store(db, book_id, title, author, risultato)
    db.commit()
    log_message("info", "metadata", f"Metadata candidates fetched for book {book_id}: "
                f"{len(risultato.get('candidates') or [])} found")
    return _candidates_response(book_id, riga, cached=False)


@router.get("/{book_id}/metadata-candidates", responses={200: {"model": MetadataCandidates}})
def get_metadata_candidates(book_id: int, library: str = Depends(readable_book),
                            db: Session = Depends(database.get_db)):
    """L'ultima ricerca dei metadati del libro, se non e' scaduta (`found`
    falso altrimenti). Non interroga le fonti."""
    # Rileggerli e' un utilizzo: i 30 giorni ripartono (D6).
    riga = metadata_cache.read(db, book_id, touch=True)
    db.commit()
    return _candidates_response(book_id, riga, cached=True)


@router.get("/{book_id}/cover-candidates", responses={200: {"model": CoverCandidates}})
def get_cover_candidates(book_id: int, isbn: str, library: str = Depends(readable_book)):
    """Le copertine che le fonti hanno per un ISBN (quello del dialogo,
    anche non ancora salvato). 422 `invalid_isbn` se la cifra di controllo
    non torna. Non salva niente."""
    with _v1_errors():
        normalizzato, trovata = old_books.copertina_per_isbn(library, book_id, isbn)
    candidati = [{"cover_url": trovata["cover_url"], "source": trovata.get("source")}] if trovata else []
    return {"book_id": book_id, "isbn": normalizzato, "candidates": candidati}


#: I campi di un candidato che si possono applicare, e il nome che hanno
#: nella funzione di services/operations (`applica_metadati`).
_APPLICABLE = {
    "title": "title", "authors": "author", "pub_date": "pubdate", "identifiers": "identifiers",
    "description": "description", "publisher": "publisher", "language": "language", "tags": "tags",
    "cover_url": "cover_url",
}


@router.post("/{book_id}/apply-metadata", responses={200: {"model": AppliedMetadata}})
async def apply_metadata(book_id: int, body: ApplyMetadataRequest, library: str = Depends(writable_book),
                         db: Session = Depends(database.get_db),
                         write_queue: CatalogWriter = Depends(get_write_queue)):
    """
    Applica al libro i valori di un candidato della ricerca in cache
    (`candidate_id`, tutti o solo `fields`), o quelli scritti nel corpo.
    Identificatori e tag si aggiungono a quelli che il libro ha. Una
    copertina (`cover_url`) che non si scarica non ferma il resto. 404
    `metadata_candidate_not_found` se il candidato non c'e' (ricerca mai
    fatta, scaduta, o numero fuori elenco).

    `cover_in_file` (M7b, corretta il 23/12/2026): la copertina applicata
    adesso va anche nel file EPUB, per questa volta. Si accoda il campo
    `cover` nel lavoro di allineamento solo se la copertina e' stata messa
    davvero: se non si scarica, nel file andrebbe quella vecchia. 422 senza
    una copertina nella richiesta o senza un EPUB.
    """
    candidati = None
    if body.candidate_id is not None:
        riga = metadata_cache.read(db, book_id, touch=True)
        # Il rinnovo si conferma subito: le scritture sul libro passano dallo
        # scrittore del catalogo, su un'altra connessione, che troverebbe il
        # database bloccato da questa.
        db.commit()
        candidati = (metadata_cache.result(riga).get("candidates") or []) if riga else []
    pieni = _campi_pieni_del_libro(db, library, book_id) if body.only_empty else None
    scelta = valori_scelti(body, candidati, pieni, {"book_id": book_id})
    valori, applicati = scelta["valori"], scelta["applicati"]
    copertina_nel_file = bool(body.cover_in_file)
    if copertina_nel_file:
        # Prima di scrivere qualunque cosa: un 422 non lascia a meta' il resto.
        if "cover_url" not in applicati:
            raise ApiError(422, "validation_error", "'cover_in_file' needs a cover in the same request "
                           "('cover_url', or a candidate's cover among 'fields')", {"field": "cover_in_file"})
        if not _ha_un_epub(library, book_id):
            raise ApiError(422, "validation_error", "'cover_in_file' needs an EPUB format: the cover of a PDF, "
                           "or of a book without a file, stays in Kolibre", {"field": "cover_in_file"})
    edizione, contributori = scelta["edizione"], scelta["contributori"]
    payload = {_APPLICABLE[k]: valori[k] for k in applicati if k in _APPLICABLE}
    if "author" in payload:
        payload["author"] = authors_to_string(payload["author"])
    esito = {}
    with _v1_errors():
        if payload:
            esito = await old_books.applica_metadati(book_id, library, payload, write_queue) or {}
    db.expire_all()
    cambiati_edizione = book_edition.scrivi(db, book_id, edizione, contributori)
    # La provenienza (metadati M1): i valori del candidato vengono dalla sua
    # fonte, quelli scritti nel corpo sono a mano; tutti scelti da una
    # persona. I nomi sono quelli dei campi del libro.
    per_fonte: dict = {}
    for campo, fonte in scelta["fonti"].items():
        per_fonte.setdefault(fonte, []).append(_CAMPO_DEL_LIBRO.get(campo, campo))
    for fonte, campi in per_fonte.items():
        book_edition.segna_provenienza(db, book_id, campi, fonte, by_hand=True)
    if "identifiers" in applicati and "identifiers" in scelta["fonti"]:
        book_edition.segna_identificatori(db, book_id, valori["identifiers"] or {}, scelta["fonti"]["identifiers"],
                                          by_hand=True)
    db.commit()
    if cambiati_edizione or "identifiers" in applicati:
        # I campi dell'edizione nel file (tappa M7): vedi patch_book. Anche
        # gli identificatori delle fonti: l'osservatore della coda accoda un
        # set_identifier solo per l'ISBN, e la provenienza che li porta nel
        # file si scrive qui, dopo.
        from ..services import epub_aligner
        epub_aligner.enqueue([book_id])
    if copertina_nel_file and esito.get("cover_set"):
        from ..services import epub_aligner
        epub_aligner.enqueue([book_id], forced=[epub_aligner.COVER])
    con_copertina = "cover_url" in applicati
    return {"book_id": book_id, "applied_fields": applicati,
            "cover_applied": bool(esito.get("cover_set")) if con_copertina else None,
            "cover_error": esito.get("cover_error") if con_copertina else None}


# ── La copertina caricata a mano (M8, 27/12/2026) ─────────────────────
#
# **Il limite dei 5 MB si impone mentre il corpo arriva**, non dopo: FastAPI
# legge tutto il multipart prima di chiamare la rotta (il file finisce in un
# temporaneo), quindi un controllo dentro la rotta arriverebbe tardi. La
# classe della rotta guarda prima il Content-Length dichiarato, poi conta i
# byte ricevuti e si ferma appena superano il limite.
#
# Perche' non il `max_body_size` di FastAPI, che c'e' (0.165): quando il
# Content-Length dichiarato supera il limite, il suo middleware sostituisce
# QUALUNQUE risposta con un 413 in testo semplice, quindi senza la busta di
# v1 e senza il codice `cover_too_large`.

#: I 5 MB dell'immagine piu' il margine del multipart (i confini, le
#: intestazioni delle parti, la casella `cover_in_file`). Un file fra 5 MB e
#: il margine arriva alla rotta e lo ferma `check_image`, con lo stesso codice.
_COVER_BODY_LIMIT = immagini_remote.MAX_IMAGE_BYTES + 64 * 1024


def _cover_too_large() -> ApiError:
    return ApiError(413, "cover_too_large", "The image is larger than the 5MB limit",
                    {"max_bytes": immagini_remote.MAX_IMAGE_BYTES})


class _CoverBodyTooLarge(HTTPException):
    """Il corpo ha superato il limite mentre arrivava. E' un HTTPException
    perche' FastAPI lo rilanci com'e' dalla lettura del form (gli altri
    errori li trasforma in un 400 «error parsing the body»)."""

    def __init__(self):
        super().__init__(status_code=413, detail="The image is larger than the 5MB limit")


class _CoverUploadRoute(APIRoute):
    """La rotta del caricamento: il corpo si legge contando i byte (vedi
    sopra), e il superamento diventa 413 `cover_too_large` nella busta."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def con_il_limite(request: Request):
            dichiarata = request.headers.get("content-length") or ""
            if dichiarata.isdigit() and int(dichiarata) > _COVER_BODY_LIMIT:
                raise _cover_too_large()
            ricevuti = 0
            receive = request.receive

            async def receive_con_il_conto():
                nonlocal ricevuti
                messaggio = await receive()
                if messaggio["type"] == "http.request":
                    ricevuti += len(messaggio.get("body", b""))
                    if ricevuti > _COVER_BODY_LIMIT:
                        raise _CoverBodyTooLarge()
                return messaggio

            try:
                return await handler(Request(request.scope, receive_con_il_conto))
            except _CoverBodyTooLarge:
                raise _cover_too_large() from None

        return con_il_limite


async def put_cover(book_id: int, file: UploadFile = File(...), cover_in_file: Optional[bool] = Form(None),
                    library: str = Depends(writable_book), db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible),
                    write_queue: CatalogWriter = Depends(get_write_queue)):
    """
    Sostituisce la copertina con un file (jpg, png, webp o gif, al piu' 5 MB
    e 40 milioni di pixel; il tipo lo decide il contenuto, non il nome). Si
    scrive come in Calibre (calibre/cover_image: un JPEG, entro 1650x2200).
    Torna il
    dettaglio del libro, con l'indirizzo nuovo della copertina.

    `cover_in_file`: la copertina va anche nel file EPUB, per questa volta
    (la casella di M7b). 422 `validation_error` senza un EPUB, prima di
    scrivere. 413 `cover_too_large`, 422 `image_too_many_pixels`, 422
    `unsupported_image_format`: niente si scrive.
    """
    if cover_in_file and not _ha_un_epub(library, book_id):
        raise ApiError(422, "validation_error", "'cover_in_file' needs an EPUB format: the cover of a PDF, "
                       "or of a book without a file, stays in Kolibre", {"field": "cover_in_file"})
    contenuto = await file.read()
    try:
        with _v1_errors():
            await old_books.set_cover_from_file(book_id, library, contenuto, write_queue)
    except immagini_remote.ImageRejected as e:
        if e.reason == "too_large":
            raise _cover_too_large() from None
        codice = "image_too_many_pixels" if e.reason == "too_many_pixels" else "unsupported_image_format"
        raise ApiError(422, codice, e.message) from None
    db.expire_all()
    book_edition.segna_provenienza(db, book_id, ["cover"], book_edition.FONTE_A_MANO, by_hand=True)
    db.commit()
    if cover_in_file:
        from ..services import epub_aligner
        epub_aligner.enqueue([book_id], forced=[epub_aligner.COVER])
    from .books_v1 import book_detail
    return book_detail(db, utente, book_id)


router.add_api_route("/{book_id}/cover", put_cover, methods=["PUT"], route_class_override=_CoverUploadRoute,
                     responses={200: {"model": BookDetail}})


def _ha_un_epub(library: str, book_id: int) -> bool:
    from .. import config
    from ..calibre.library import CalibreLibrary
    return bool(CalibreLibrary(config.library_path(library)).get_format_file_path(book_id, "EPUB"))


#: Il nome del campo del libro per un campo del candidato, dove e' diverso.
_CAMPO_DEL_LIBRO = {"language": "languages", "cover_url": "cover"}

#: Il nome interno (dello scraper) di un campo dell'API, dove e' diverso:
#: `field_sources` dei candidati usa quelli interni.
_CAMPO_DEL_CANDIDATO = {"authors": "author", "pub_date": "pubdate"}


def valori_scelti(body, candidati: Optional[list], pieni: Optional[dict], dettagli: dict) -> dict:
    """
    Quello che un `apply-metadata` applica, per un libro o per una voce in
    ingest (M5): i valori (del candidato `candidate_id` fra `candidati`,
    tutti o solo `fields`, piu' quelli scritti nel corpo, che vincono), i
    campi applicati, la fonte di ognuno, e i campi dell'edizione gia'
    controllati. Con `pieni` (i campi che il bersaglio ha gia') restano
    solo i vuoti (`only_empty`, D9 (c)). 404
    `metadata_candidate_not_found` e 422 `validation_error` prima di
    scrivere qualunque cosa. `dettagli` va nei dettagli dell'errore.
    """
    valori: dict = {}
    candidato = None
    if body.candidate_id is not None:
        if not 0 <= body.candidate_id < len(candidati or []):
            raise ApiError(404, "metadata_candidate_not_found", "Metadata candidate not found",
                           {**dettagli, "candidate_id": body.candidate_id})
        candidato = _candidate(candidati[body.candidate_id], body.candidate_id)
        for campo in (body.fields or list(_APPLICABLE) + list(_EDIZIONE_APPLICABILE)):
            valori[campo] = candidato.get(campo)
    scritti = body.model_dump(exclude_unset=True, exclude={"candidate_id", "fields", "only_empty", "cover_in_file"})
    valori.update({k: v for k, v in scritti.items() if v is not None})
    applicati = [k for k in list(_APPLICABLE) + list(_EDIZIONE_APPLICABILE) if valori.get(k)]
    if pieni is not None:
        applicati = [k for k in applicati if k not in pieni]
        if "identifiers" in applicati:
            gia = pieni.get("_identifiers") or set()
            valori["identifiers"] = {t: v for t, v in (valori["identifiers"] or {}).items() if t not in gia}
            if not valori["identifiers"]:
                applicati.remove("identifiers")
    try:
        edizione = book_edition.normalizza_edizione({k: valori[k] for k in applicati if k in _EDIZIONE_APPLICABILE
                                                     and k != "contributors"})
        contributori = (book_edition.normalizza_contributori(valori["contributors"])
                        if "contributors" in applicati else None)
    except book_edition.ErroreDiCampo as e:
        raise ApiError(422, "validation_error", str(e), {"field": e.campo})
    if contributori is not None:
        valori["contributors"] = contributori
    fonti = {}
    fonte_del_candidato = (candidato.get("source") or "unknown") if candidato else None
    fonti_dei_campi = (candidato.get("field_sources") or {}) if candidato else {}
    for campo in applicati:
        if candidato and scritti.get(campo) is None:
            # Il candidato unito dice campo per campo da dove viene (M4).
            fonti[campo] = fonti_dei_campi.get(_CAMPO_DEL_CANDIDATO.get(campo, campo)) or fonte_del_candidato
        else:
            fonti[campo] = book_edition.FONTE_A_MANO
    return {"valori": valori, "applicati": applicati, "fonti": fonti, "edizione": edizione,
            "contributori": contributori}


def _campi_pieni_del_libro(db: Session, library: str, book_id: int) -> dict:
    """I campi che il libro ha gia' pieni, coi nomi di apply-metadata;
    `_identifiers` sono i tipi di identificatore che ha."""
    from ..catalog import book_list
    from ..catalog.direct_access import catalog_connection
    with catalog_connection() as conn:
        righe = book_list.hydrate(conn, [book_id], library_slug=library, library_name=library, user_id=None,
                                  with_description=True)
    libro = righe[0] if righe else {}
    edizione = book_edition.leggi(db, book_id)
    valori = {
        "title": libro.get("title"), "authors": libro.get("authors"), "pub_date": libro.get("pub_date"),
        "description": libro.get("description"), "publisher": libro.get("publisher"),
        "language": libro.get("languages"), "tags": libro.get("tags"), "cover_url": libro.get("has_cover"),
        **{k: edizione.get(k) for k in _EDIZIONE_APPLICABILE},
    }
    pieni = {k: True for k, v in valori.items() if v}
    pieni["_identifiers"] = set((libro.get("identifiers") or {}).keys())
    return pieni

#: I campi dell'edizione che un candidato puo' dare (tappa M3): si scrivono
#: con services/book_edition.py, non con applica_metadati.
_EDIZIONE_APPLICABILE = ("subtitle", "contributors", "collection", "collection_number", "original_title",
                         "original_language", "first_published")


# ── Titoli di piu' libri ─────────────────────────────────────────────────

#: Il tetto degli id in una richiesta di titoli: i libri dell'anno sono decine.
MASSIMO_TITOLI = 500


@router.post("/titles", responses={200: {"model": BookTitles}})
def book_titles(body: BookIdsRequest, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user)):
    """
    Titolo, biblioteca e autori di piu' libri in una richiesta (statistiche
    A6: le strisce dei libri dell'anno, che prima chiedevano un libro alla
    volta, una GET per striscia; P4: i dieci autori con piu' tempo, che
    vogliono gli autori dei libri letti, in ordine). Solo i libri che chi chiede puo' leggere; gli altri
    in `missing`. Oltre MASSIMO_TITOLI id, 422.
    """
    from ..catalog.models import Author, BookAuthor, LiveBook

    ids = sorted({int(i) for i in body.book_ids})
    if len(ids) > MASSIMO_TITOLI:
        raise ApiError(422, "validation_error", f"At most {MASSIMO_TITOLI} book ids in one request",
                       {"field": "book_ids", "max": MASSIMO_TITOLI})
    cartelle = book_records.libraries_of(db, ids)
    leggibili: dict = {}
    for cartella in set(cartelle.values()):
        riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == cartella).first()
        leggibili[cartella] = bool(riga is not None and permessi.puo_leggere(db, utente, riga))
    visibili = [i for i in ids if i in cartelle and leggibili.get(cartelle[i])]
    titoli: dict = {}
    autori: dict = {}
    pagine_del_libro: dict = {}
    for start in range(0, len(visibili), 500):
        pezzo = visibili[start:start + 500]
        for book_id, titolo, pagine in db.query(LiveBook.id, LiveBook.title, LiveBook.page_count).filter(
                LiveBook.id.in_(pezzo)):
            titoli[book_id] = titolo
            pagine_del_libro[book_id] = pagine
        for book_id, author_id, nome in (db.query(BookAuthor.book_id, Author.id, Author.name)
                                         .join(Author, Author.id == BookAuthor.author_id)
                                         .filter(BookAuthor.book_id.in_(pezzo))
                                         .order_by(BookAuthor.book_id, BookAuthor.position)):
            autori.setdefault(book_id, []).append({"author_id": author_id, "name": nome})
    libri = [{"book_id": i, "title": titoli.get(i) or "", "library_slug": cartelle[i], "authors": autori.get(i, []),
               "page_count": pagine_del_libro.get(i)}
             for i in visibili]
    return {"books": libri, "missing": [i for i in ids if i not in set(visibili)]}


# ── Sui lettori ──────────────────────────────────────────────────────────

@router.post("/device-presence", responses={200: {"model": DevicePresence}})
def device_presence(body: BookIdsRequest, db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible)):
    """Su quali lettori sta ogni libro (tutti i lettori: eliminarlo li tocca
    tutti). Ogni libro deve essere leggibile da chi chiede."""
    ids = sorted({int(i) for i in body.book_ids})
    if not ids:
        return {"books": []}
    with _v1_errors():
        cartelle_dei_libri(db, utente, ids)
    presenza = old_books.dispositivi_dei_libri(db, ids)
    return {"books": [{"book_id": i, "devices": presenza.get(str(i), [])} for i in ids]}


@router.post("/deletion-impact", responses={200: {"model": DeletionImpact}})
def deletion_impact(body: DeletionImpactRequest, db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible)):
    """Che cosa si nasconde (`trash`) o sparisce (`forever`) eliminando
    questi libri, prima di farlo (book_records.deletion_impact)."""
    if body.book_ids:
        with _v1_errors():
            cartelle_dei_libri(db, utente, body.book_ids, anche_nel_cestino=body.mode == "forever")
    esito = book_records.deletion_impact(db, body.book_ids, mode=body.mode)
    libri = sorted(({"book_id": int(k), **v} for k, v in esito["books"].items()), key=lambda b: b["book_id"])
    return {"mode": esito["mode"], "explanation": esito["explanation"], "books": libri, "totals": esito["totals"]}


@router.post("/move-impact", responses={200: {"model": MoveImpact}})
def move_impact(body: MoveImpactRequest, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user_flexible)):
    """Che cosa succede sui lettori se questi libri si traslocano o si
    accorpano (services/device_moves.preview). Non cambia niente. Al
    massimo 500 operazioni."""
    libri = {o.book_id for o in body.operations} | {
        o.target_book_id for o in body.operations if o.target_book_id is not None}
    cartelle = book_records.libraries_of(db, libri)
    if libri:
        with _v1_errors():
            cartelle_dei_libri(db, utente, libri)
    for slug in {o.target_library_slug for o in body.operations}:
        _readable_library(db, utente, slug)
    previsti = old_books.traslochi_previsti(
        db, [(o.book_id, o.target_library_slug, o.target_book_id) for o in body.operations], cartelle)
    return {"operations": [
        {"library_slug": p["library"], "book_id": p["book_id"],
         "target": {"kind": p["target"]["kind"], "library_slug": p["target"]["library"],
                    "book_id": p["target"]["book_id"]},
         "devices": p["devices"]}
        for p in previsti]}


# ── Azioni ───────────────────────────────────────────────────────────────

@router.post("/{book_id}/recompute-fingerprints", responses={200: {"model": RecomputedFingerprints}})
def recompute_fingerprints(book_id: int, library: str = Depends(writable_book),
                           db: Session = Depends(database.get_db)):
    """Ricalcola le impronte dei file del libro dai file come sono sul
    disco (le stesse del ricalcolo di una biblioteca intera). 404
    `book_has_no_formats` se il libro non ha file."""
    impronte = rifai_le_impronte_del_libro(db, CalibreLibrary(config.library_path(library)), book_id)
    if impronte is None:
        raise ApiError(404, "book_has_no_formats", "This book has no available formats", {"book_id": book_id})
    db.commit()
    log_message("info", "books", f"Recompute fingerprints: book {book_id} in library '{library}' "
                f"-> {len(impronte)} format(s)")
    return {"book_id": book_id,
            "fingerprints": [{"format": f, "file_hash": h} for f, h in sorted(impronte.items())]}


@router.post("/{book_id}/recompute-quality", status_code=202, responses={202: {"model": JobAccepted}})
def recompute_quality(book_id: int, library: str = Depends(writable_book), db: Session = Depends(database.get_db),
                      utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Rimisura la qualita' dell'EPUB del libro, in un lavoro della coda
    (`book.analyze_quality`): 202 col lavoro. 422 `epub_required` se il
    libro non ha un EPUB, 409 `quality_disabled` se la misura della
    qualita' e' spenta per la sua biblioteca (le stesse regole della misura
    dopo una riscrittura, services/rewrite_hooks.py).
    """
    percorso = CalibreLibrary(config.library_path(library)).get_format_file_path(book_id, "EPUB")
    if not percorso:
        raise ApiError(422, "epub_required", "This action needs an EPUB file", {"book_id": book_id})
    if not app_settings.is_qualita_enabled(db, library):
        raise ApiError(409, "quality_disabled", "Quality analysis is switched off for this library",
                       {"library_slug": library})
    job_id = ingest_jobs.analyze_book_quality(book_id, percorso, trigger_source="api", user_id=utente.id)
    return _job(db, job_id)


@router.post("/{book_id}/index-fulltext", status_code=202, responses={202: {"model": JobAccepted}})
def index_fulltext(book_id: int, library: str = Depends(writable_book), db: Session = Depends(database.get_db),
                   utente: models.User = Depends(auth.get_current_user_flexible)):
    """Rifa' la riga del libro nell'indice della ricerca nel testo, in un
    lavoro della coda (`book.index_fulltext`): 202 col lavoro. 409
    `fulltext_disabled` se la ricerca nel testo e' spenta per la sua
    biblioteca."""
    if not app_settings.is_fulltext_enabled(db, library):
        raise ApiError(409, "fulltext_disabled", "Full-text search is switched off for this library",
                       {"library_slug": library})
    job_id = fulltext_index.index_book_later(book_id, trigger_source="api", user_id=utente.id)
    return _job(db, job_id)


async def _transfer(book_id: int, body: TransferRequest, db: Session, utente: models.User,
                    write_queue, delete_source: bool) -> dict:
    """La copia e lo spostamento (library_transfer.copia_il_libro), con gli
    errori di v1: prima il libro (404 se non si vede), poi la biblioteca
    d'arrivo (404 se non si vede)."""
    with _v1_errors():
        esigi_libro_leggibile(db, utente, book_id)
    _readable_library(db, utente, body.target_library_slug)
    try:
        with _v1_errors():
            esito = await library_transfer.copia_il_libro(
                db, write_queue, utente, book_id, body.target_library_slug, delete_source)
    except library_transfer.GiaNellaDestinazione as gia:
        g = gia.gia_li
        raise ApiError(409, "book_already_in_library",
                       f"This book is already in the target library: '{g['title']}' has the same {g['format']} file",
                       {"existing_book_id": g["book_id"], "existing_title": g["title"], "format": g["format"],
                        "library_slug": body.target_library_slug})
    return {"source_book_id": book_id, "book_id": esito["book_id"], "library_slug": body.target_library_slug,
            "formats": list(esito.get("formats") or []), "merged": bool(esito.get("merged")),
            "notes_migrated": esito.get("notes_migrated")}


@router.post("/{book_id}/copy", responses={200: {"model": TransferredBook}})
async def copy_book(book_id: int, body: TransferRequest, db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible),
                    write_queue: CatalogWriter = Depends(get_write_queue)):
    """
    Copia il libro in un'altra biblioteca: file, metadati, copertina, dati
    ricavati dal file. Bisogna poter leggere il libro e modificare la
    biblioteca d'arrivo. 409 `book_already_in_library` se la biblioteca
    d'arrivo ha gia' lo stesso file.
    """
    return await _transfer(book_id, body, db, utente, write_queue, delete_source=False)


@router.post("/{book_id}/move", responses={200: {"model": TransferredBook}})
async def move_book(book_id: int, body: TransferRequest, db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible),
                    write_queue: CatalogWriter = Depends(get_write_queue)):
    """
    Sposta il libro in un'altra biblioteca: la copia, poi note, letture,
    posizioni e copie sui lettori passano al libro nuovo, e l'originale va
    nel cestino. Se la biblioteca d'arrivo ha gia' lo stesso libro, ci si
    accorpa (`merged: true`). Bisogna poter modificare tutte e due le
    biblioteche.
    """
    return await _transfer(book_id, body, db, utente, write_queue, delete_source=True)
