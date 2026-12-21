"""
Il protocollo del lettore nella nuova API (tappa 4 del piano API, parte 4.1;
sezione 4.12 del piano), sotto `/api/v1/device-sync`:

    chi sono          GET  /me
    per scegliere     GET  /libraries, GET /siblings, GET /capabilities
    le copie          POST /pages, POST /books/removed, POST /books/delivered
    la lettura        PUT e GET /progress
                      GET  /reading-chars/state, POST /reading-chars/incremental
    le note           POST /highlights, POST /highlights/auto-pair
    il catalogo       GET  /catalog/sections/{section}, GET /catalog/discover, GET /catalog
    backup e stats    GET  /backups/state, POST /backups
                      GET  /stats/state, POST /stats/incremental
    il ripristino     POST /restore-requests
                      GET  /restore-requests/{source_device_id}/file
                      POST /restore-requests/{request_id}/complete
    l'officina        POST /diagnostics, POST /inventory
    i dizionari       POST /dictionaries/ack
                      GET  /dictionaries/{language}/manifest
                      GET  /dictionaries/{language}/files/{filename}
    i file sconosciuti POST /scan-unmatched, POST /identify-file, POST /books/upload
    gli autori        POST /authors/resolve

L'handshake (`sync`, `sync/ack`, `sync/finish`, `sync/file-actions/ack`) non
sta qui.

**Da zero.** Un lettore e' un e-reader con KOReader e il plugin di Kolibre.
Il server non puo' raggiungerlo: e' il lettore che si fa vivo quando e'
acceso e ha la rete, e a ogni sincronizzazione chiama queste rotte per
mandare quello che ha (note, posizioni, pagine contate, statistiche, backup,
l'inventario della sua cartella) e chiedere quello che gli serve (il
catalogo, i dizionari, i file di un ripristino).

**La logica non sta qui, e non deve starci.** Fino alla 7a un lettore col plugin 1.0.14
chiamava le rotte vecchie (`/api/kolibre/devices/...`, `GET
/api/devices/me`), e uno col plugin nuovo queste: se la v1 avesse scritto
anche solo una riga in modo diverso, due lettori della stessa persona
avrebbero lasciato tracce diverse. Per questo ogni rotta chiama la funzione
di services/operations che usava la rotta vecchia, passandole i valori delle
dipendenze, e cambia solo la forma: chiavi inglesi (`righe_aggiunte` ->
`rows_added`, `stato` -> `reading_status`, `lang` -> `language`...), istanti
con la Z, la busta degli errori, le collezioni nella busta di paginazione.
La prova `il_protocollo_del_lettore_v1.py` lo verifica su lettori gemelli.

**La credenziale e' una sola: il token del lettore** (`kolibre_tok_...`,
`auth.get_current_device`), che il router chiede a ogni rotta. Il JWT di
una sessione o un token d'applicazione rispondono 401: queste rotte sono
del lettore, la persona ha le sue sotto `/api/v1/devices`. Per questo il
router NON si monta con `_AUTH` (che il token del lettore lo rifiuta).

**Le chiavi dei libri sono quelle nuove** (strada A, decisa da pm il
12/12/2026; api/device_sync_v1_keys.py): un libro si dice con `book_id`
(l'id del libro, `books.id`) e `format`, piu' l'impronta `hash` dove la
funzione di services/operations la accetta gia'. Prima di chiamare la
funzione vecchia il server ricava il nome vecchio (`library` = la cartella del libro,
`calibre_book_id` = `book_id`: `KeyTranslator.item`), e la logica resta la
sua. In uscita, `book_id` dove la funzione vecchia dice `library` +
`calibre_book_id`, e `copy_id` per la riga della copia. Una richiesta con
le chiavi vecchie riceve il 409 `key_conversion_required`. Il catalogo
continua a prendere `library` per scegliere che cosa sfogliare, e
`books/upload` per scegliere dove mettere il libro nuovo.

**Una differenza voluta dalle rotte vecchie** (fino alla 7a). Il catalogo (`/catalog`,
`/catalog/sections`, `/catalog/discover`) risponde 404
`library_not_found` per una biblioteca che chi possiede il lettore non
vede, come per una che non esiste: la rotta vecchia apriva qualunque
cartella le si nominasse. Vedi `_biblioteca_visibile`.
"""

import re
from contextlib import contextmanager
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..calibre.write_queue import CatalogWriter
from ..deps import get_write_queue
from ..istanti import istante_z
from ..schemas_v1_device_sync import (
    AuthorsResolved, AuthorsResolveRequest, AutoPairRequest, BackupReceived, BackupState, BookDelivered, BookDeliveredRequest, BookRemoved,
    BookRemovedRequest, DeviceBookUploaded, CatalogPage, CatalogSectionPage, DeviceLibraryPage, DeviceSelf,
    DiagnosticReceived, DictionaryAck, DictionaryManifest, DiscoverBooks, FileIdentification,
    HighlightsPush, HighlightsReceived, InventoryPush, InventoryReceived, Ok, PagesPush, PagesReceived,
    ProgressPush, ReadingCharsPush, ReadingCharsReceived, ReadingCharsState, ReadingProgress,
    ReadingsPush, ReadingsReceived, ReadingsState,
    RestoreRequestComplete, RestoreRequestCreate, RestoreRequestCreated, ScanResult, ScanUnmatchedRequest,
    ServerCapabilities, SiblingDevicePage, StatsPush, StatsReceived, StatsState,
)
from ..logging_utils import log_message
from ..services import book_trash, permessi, reading_processing, righe_di_lettura
from .device_sync_v1_keys import KeyTranslator, no_old_keys
from ..services.operations import devices_annotations as annotations_v0
from ..services.operations import devices_backups_stats as backups_v0
from ..services.operations import devices_catalog as catalog_v0
from ..services.operations import devices_diagnostics as diagnostics_v0
from ..services.operations import devices_dictionaries as dictionaries_v0
from ..services.operations import devices_flagged_books as flagged_v0
from ..services.operations import devices_readings as readings_v0
from ..services.operations import devices_sync as sync_v0
from ..services.operations.devices_shared import autori_del_lettore
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/device-sync", tags=["device-sync"], responses=V1_ERROR_RESPONSES,
                   dependencies=[Depends(auth.get_current_device), Depends(no_old_keys)])

#: Un file nella risposta (un backup, un file di dizionario).
_FILE = {200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}}

#: Il corpo grezzo di una richiesta (un backup, un registro, un libro).
_CORPO_GREZZO = {"requestBody": {"required": True, "content": {
    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}}


# ── Gli errori delle funzioni vecchie, nella busta di v1 ─────────────────

#: I messaggi delle funzioni di services/operations che hanno un codice
#: loro: (stato v1, codice).
_CODICI = {
    "the book's identity or its fingerprint is required": (422, "book_identity_required"),
    "percentage and progress are required": (422, "validation_error"),
    "library, calibre_book_id and format are required": (422, "validation_error"),
    "local_path, file_hash, library and calibre_book_id are required": (422, "validation_error"),
    "source_device_id is required": (422, "validation_error"),
    "Book not recognised": (404, "book_not_recognised"),
    "Book not found": (404, "book_not_found"),
    "The book is not on this device: there is nothing to remove": (404, "book_not_on_device"),
    "Invalid file name": (422, "invalid_file_name"),
    "Empty request body": (422, "empty_body"),
    "Diagnostic log too large": (413, "payload_too_large"),
    "File is too large": (413, "payload_too_large"),
    "The source device cannot be the device itself": (422, "source_is_this_device"),
    "Source device not found": (404, "source_device_not_found"),
    # Nessuna richiesta confermata per quel lettore sorgente: in v1 un 404,
    # come una richiesta che non c'e' (non si dice se c'e' ma non e'
    # confermata, ne' di chi e' il lettore sorgente).
    "No confirmed migration request for this source device": (404, "restore_request_not_found"),
    "Migration request not found": (404, "restore_request_not_found"),
    "That file is not in the source device's backup": (404, "backup_file_not_found"),
    "File not found": (404, "dictionary_file_not_found"),
    "This device has no owner": (403, "device_has_no_owner"),
    "You cannot add books to this library": (403, "library_permission_denied"),
    "Choose the library to add the book to": (422, "library_required"),
    "The file could not be staged": (500, "staging_failed"),
    "section must be 'authors', 'series' or 'tags'": (404, "catalog_section_not_found"),
}

#: I messaggi che cominciano cosi' (portano un valore dentro).
_PREFISSI = (
    ("Dictionary '", 404, "dictionary_not_found"),
    ("Format '", 422, "unsupported_format"),
    ("This file belongs to a book that was deleted from the library", 409, "book_deleted_from_library"),
    (book_trash.IN_TRASH_DETAIL.split("{title}")[0], 409, "book_in_trash"),
)


@contextmanager
def _v1_errors(**dettagli):
    """
    Intorno a una chiamata alle funzioni di services/operations: un
    `HTTPException` diventa un `ApiError` col suo codice, e coi `dettagli`
    di chi chiama. Un 400 senza codice suo diventa 422 `validation_error`
    (in v1 un corpo che non va e' un 422).
    """
    try:
        yield
    except HTTPException as e:
        dettaglio = str(e.detail)
        if dettaglio in _CODICI:
            stato, codice = _CODICI[dettaglio]
            raise ApiError(stato, codice, dettaglio, dettagli) from None
        for prefisso, stato, codice in _PREFISSI:
            if dettaglio.startswith(prefisso):
                raise ApiError(stato, codice, dettaglio, dettagli) from None
        if dettaglio.startswith("Book ") and dettaglio.endswith(" not found"):
            raise ApiError(404, "book_not_found", dettaglio, dettagli) from None
        if e.status_code == 400:
            raise ApiError(422, "validation_error", dettaglio, dettagli) from None
        raise


# ── Le forme ─────────────────────────────────────────────────────────────

def _z(testo: Optional[str]) -> Optional[str]:
    """Un istante ISO col fuso (`istanti.quando`, quello delle funzioni di
    services/operations) nella forma di v1."""
    return istante_z(datetime.fromisoformat(testo)) if testo else None


def _pagina(righe: list) -> dict:
    """Una collezione corta, tutta in una pagina."""
    return {"items": righe, "pagination": {"total": len(righe), "limit": max(len(righe), 1),
                                           "offset": 0, "has_more": False}}


def _id_degli_autori(db: Session, dev: models.Device, nomi) -> dict:
    """
    `{nome: author_id}` per i campi `author` di una risposta: l'id
    dell'autore il cui nome e' esattamente `author` (a meno delle maiuscole,
    come faceva la rotta vecchia della foto per nome fino alla 7a). Un libro
    con piu' autori ha
    `author` = «A & B», che non e' il nome di nessuno: il suo `author_id` e'
    null, come la sua foto nell'handshake (`folder_cover_url`). Solo autori
    che il proprietario del lettore vede (`autori_del_lettore`).
    """
    return autori_del_lettore(db, dev, [n for n in nomi if n])


def _libro_del_catalogo(b: dict, autori: dict) -> dict:
    """Un libro di `catalog._serialize_catalog_book` nella forma v1."""
    return {"book_id": b["id"], "title": b["title"], "author": b["author"],
            "author_id": autori.get(b["author"]), "formats": b["formats"],
            "series": b["series"], "series_index": b["series_index"], "tags": b["tags"],
            "rating": b["rating"], "pub_date": b["pubdate"], "has_cover": b["has_cover"],
            "size_bytes": b["size"], "server_pages": b["server_pages"]}


def _biblioteca_visibile(db: Session, dev: models.Device, library: str) -> None:
    """
    Il catalogo di una biblioteca si sfoglia solo se chi possiede il lettore
    la vede (`permessi.biblioteche_visibili`, la regola di `/libraries`).
    Altrimenti 404 `library_not_found`, la stessa risposta di una biblioteca
    che non c'e': un 403 ne confermerebbe l'esistenza.
    """
    proprietario = db.get(models.User, dev.user_id)
    visibili = {b.folder_name for b in permessi.biblioteche_visibili(db, proprietario)} if proprietario else set()
    if library not in visibili:
        raise ApiError(404, "library_not_found", "This library does not exist.", {"library": library})


# ── Chi sono, e per scegliere ────────────────────────────────────────────

@router.get("/me", responses={200: {"model": DeviceSelf}})
def me(dev: models.Device = Depends(auth.get_current_device)):
    """Il lettore che chiede: il «ci sei?» del plugin prima di ogni azione."""
    return {
        "id": dev.id, "name": dev.name, "model": dev.model, "hardware_id": dev.hardware_id,
        "is_default": bool(dev.is_default), "last_sync_at": istante_z(dev.last_sync_at),
        "last_backup_at": istante_z(dev.last_backup_at), "last_seen_at": istante_z(dev.last_seen_at),
        "plugin_version": dev.plugin_version, "delete_policy": dev.delete_policy or "ask",
        "write_folder_cover": bool(dev.write_folder_cover),
        "storage_used_bytes": dev.storage_used, "storage_total_bytes": dev.storage_total,
        "storage_available_bytes": dev.storage_available,
    }


@router.get("/libraries", responses={200: {"model": DeviceLibraryPage}})
def libraries(db: Session = Depends(database.get_db), dev: models.Device = Depends(auth.get_current_device)):
    """Le biblioteche che chi possiede il lettore vede. `library` e' la
    cartella da mettere nelle richieste; `can_edit` se ci si possono
    aggiungere libri (`books/upload`)."""
    return _pagina(sync_v0.list_libraries_for_device(db=db, current_device=dev))


@router.get("/siblings", responses={200: {"model": SiblingDevicePage}})
def siblings(db: Session = Depends(database.get_db), dev: models.Device = Depends(auth.get_current_device)):
    """Gli altri lettori della stessa persona: da quale ripristinare."""
    return _pagina(sync_v0.list_sibling_devices(db=db, current_device=dev))


@router.get("/capabilities", responses={200: {"model": ServerCapabilities}})
def capabilities(dev: models.Device = Depends(auth.get_current_device)):
    """Che cosa sa fare questo server (costanti nel codice)."""
    esito = sync_v0.device_capabilities(current_device=dev)
    return {"server_version": esito["serverVersion"], "capabilities": esito["capabilities"]}


# ── Le copie ─────────────────────────────────────────────────────────────

@router.post("/pages", responses={200: {"model": PagesReceived}})
def pages(payload: PagesPush, db: Session = Depends(database.get_db),
          dev: models.Device = Depends(auth.get_current_device)):
    """Le pagine contate sul lettore, solo per mostrarle (non vanno nei
    metadati di Calibre)."""
    chiavi = KeyTranslator(db, dev)
    return sync_v0.push_device_pages({"books": [chiavi.item(voce) for voce in payload.books]}, db=db,
                                     current_device=dev)


@router.post("/books/removed", responses={200: {"model": BookRemoved}})
def book_removed(payload: BookRemovedRequest, db: Session = Depends(database.get_db),
                 dev: models.Device = Depends(auth.get_current_device)):
    """«Questo lettore non vuole piu' questo libro»: le sue copie se ne
    vanno, cosi' la sincronizzazione dopo non lo riconsegna."""
    corpo = KeyTranslator(db, dev).item(payload.model_dump(exclude_none=True))
    with _v1_errors(book_id=payload.book_id):
        return sync_v0.report_book_removed(corpo, db=db, current_device=dev)


@router.post("/books/delivered", responses={200: {"model": BookDelivered}})
def book_delivered(payload: BookDeliveredRequest, db: Session = Depends(database.get_db),
                   dev: models.Device = Depends(auth.get_current_device)):
    """Il lettore ha scaricato da se' un libro dal catalogo: da ora il server
    lo gestisce. Risponde la copia nata (o ritrovata). 404 `book_not_found`
    per un `book_id` che non e' un libro."""
    corpo = KeyTranslator(db, dev).item(payload.model_dump(exclude_none=True))
    if payload.book_id is not None and payload.format and "library" not in corpo:
        raise ApiError(404, "book_not_found", "Book not found", {"book_id": payload.book_id})
    with _v1_errors(book_id=payload.book_id):
        esito = sync_v0.report_book_delivered(corpo, db=db, current_device=dev)
    return {"status": esito["status"], "copy_id": esito["book_id"]}


# ── La lettura ───────────────────────────────────────────────────────────

@router.put("/progress", responses={200: {"model": Ok}})
def push_progress(payload: ProgressPush, db: Session = Depends(database.get_db),
                  dev: models.Device = Depends(auth.get_current_device)):
    """La posizione di lettura (vince l'ultima scritta), e lo stato
    dichiarato in KOReader se c'e'."""
    corpo = KeyTranslator(db, dev).item(
        payload.model_dump(exclude_none=True, exclude={"reading_status", "reading_status_date"}))
    if payload.reading_status is not None:
        corpo["stato"] = payload.reading_status
    if payload.reading_status_date is not None:
        corpo["stato_modificato"] = payload.reading_status_date
    with _v1_errors():
        return readings_v0.push_reading_progress(corpo, db=db, current_device=dev)


@router.get("/progress", responses={200: {"model": ReadingProgress}})
def pull_progress(hash: Optional[str] = None, format: Optional[str] = None, book_id: Optional[int] = None,
                  db: Session = Depends(database.get_db), dev: models.Device = Depends(auth.get_current_device)):
    """Dove e' arrivata la lettura di un libro (detto per chiave, `book_id`
    e `format`, o per impronta), da qualunque lettore della stessa
    persona."""
    voce = KeyTranslator(db, dev).item({"hash": hash, "format": format, "book_id": book_id})
    with _v1_errors():
        p = readings_v0.pull_reading_progress(hash=hash, format=format, library=voce.get("library"),
                                              calibre_book_id=voce.get("calibre_book_id"), db=db,
                                              current_device=dev)
    return {"percentage": p.get("percentage"), "progress": p.get("progress"),
            "device_name": p.get("device_name"), "updated_at": _z(p.get("updated_at")),
            "is_own_device": p.get("is_own_device"), "reading_status": p.get("stato"),
            "reading_status_date": p.get("stato_modificato")}


@router.get("/reading-chars/state", responses={200: {"model": ReadingCharsState}})
def reading_chars_state(db: Session = Depends(database.get_db),
                        dev: models.Device = Depends(auth.get_current_device)):
    """Da quale istante mandare le letture misurate in caratteri."""
    s = readings_v0.device_letture_state(db=db, current_device=dev)
    return {"since": s["da"], "rows": s["righe"], "format_version": s["formato"]}


def _motivo_delle_letture(motivo: Optional[str]) -> Optional[str]:
    """Il motivo di un rifiuto in blocco, con le parole di v1."""
    if motivo is None:
        return None
    if motivo.startswith("formato_sconosciuto:"):
        return "unknown_format_version:" + motivo[len("formato_sconosciuto:"):]
    return {"righe_non_una_lista": "rows_not_a_list"}.get(motivo, motivo)


@router.post("/reading-chars/incremental", responses={200: {"model": ReadingCharsReceived}})
def reading_chars_incremental(payload: ReadingCharsPush, db: Session = Depends(database.get_db),
                              dev: models.Device = Depends(auth.get_current_device)):
    """Le letture in caratteri che il server non ha ancora. La conversione
    in caratteri si fa dopo, in sottofondo."""
    corpo = {"formato": payload.format_version, "righe": payload.rows}
    if payload.fields is not None:
        corpo["campi"] = payload.fields
    if payload.unreadable_rows is not None:
        corpo["illeggibili"] = payload.unreadable_rows
    e = readings_v0.upload_letture_incremental(corpo, db=db, current_device=dev)
    return {"status": e["status"], "rows_added": e["righe_aggiunte"], "duplicates": e["doppioni"],
            "rejected": e["rifiutate"], "watermark": e["filigrana"], "rows_total": e.get("righe_in_tutto"),
            "reason": _motivo_delle_letture(e.get("motivo"))}


@router.get("/readings/state", responses={200: {"model": ReadingsState}})
def readings_state(db: Session = Depends(database.get_db),
                   dev: models.Device = Depends(auth.get_current_device)):
    """Da quale numero mandare le righe di lettura del formato 2."""
    return righe_di_lettura.stato(db, dev)


@router.post("/readings", responses={200: {"model": ReadingsReceived}})
def readings(payload: ReadingsPush, db: Session = Depends(database.get_db),
             dev: models.Device = Depends(auth.get_current_device)):
    """Le righe di lettura del formato 2, confermate per numero. La
    conversione in caratteri si fa dopo, in sottofondo."""
    esito = righe_di_lettura.ricevi(db, dev, payload.model_dump())
    if esito["reason"]:
        db.rollback()
        log_message("info", "backup", f"Reading rows from '{dev.name}' refused: {esito['reason']}")
        return esito
    db.commit()
    if esito["added"]:
        dev.last_backup_at = datetime.utcnow()
        db.commit()
        reading_processing.process_readings(dev.id, dev.name, esito["added"], esito["duplicates"])
    return esito


# ── Le note ──────────────────────────────────────────────────────────────

@router.post("/highlights", responses={200: {"model": HighlightsReceived}})
def highlights(payload: HighlightsPush, db: Session = Depends(database.get_db),
               dev: models.Device = Depends(auth.get_current_device)):
    """Le note lette dai file di KOReader. Una nota gia' arrivata (stesso
    punto nel libro) si aggiorna, non si raddoppia."""
    chiavi = KeyTranslator(db, dev)
    chiavi.prefetch(v.get("book_id") for v in payload.highlights
                    if isinstance(v, dict) and isinstance(v.get("book_id"), int) and not isinstance(v["book_id"], bool))
    e = annotations_v0.push_device_annotations({"annotations": [chiavi.item(v) for v in payload.highlights]},
                                               db=db, current_device=dev)
    return {"status": e["status"], "created": e["created"], "updated": e["updated"],
            "unresolved": e["unresolved"], "not_collected": e["not_collected"],
            "kept_deleted": e["kept_deleted"], "orphan_paths": e["orphan_paths"]}


@router.post("/highlights/auto-pair", responses={200: {"model": Ok}})
def highlights_auto_pair(payload: AutoPairRequest, db: Session = Depends(database.get_db),
                         dev: models.Device = Depends(auth.get_current_device)):
    """Un file riconosciuto per contenuto: da ora la sua impronta porta a quel
    libro, e le sue note arrivano alla sincronizzazione dopo. 404
    `book_not_found` per un `book_id` che non e' un libro."""
    corpo = KeyTranslator(db, dev).item(payload.model_dump(exclude_none=True))
    if payload.book_id is not None and "library" not in corpo:
        raise ApiError(404, "book_not_found", "Book not found", {"book_id": payload.book_id})
    with _v1_errors(book_id=payload.book_id):
        annotations_v0.auto_pair_orphan_annotations(corpo, db=db, current_device=dev)
    return {"status": "ok"}


# ── Il catalogo ──────────────────────────────────────────────────────────
#
# Le funzioni vecchie paginano con `page` e `size` (e il catalogo senza
# pagina risponde fino a 500 libri e `truncated`), come le rotte vecchie
# fino alla 7a. Qui `limit` e `offset`, come in
# tutta la v1: si chiede alla funzione vecchia la prima pagina lunga
# `offset + limit` e se ne tiene la coda, cosi' l'ordine e i filtri restano
# i suoi.

@router.get("/catalog/sections/{section}", responses={200: {"model": CatalogSectionPage}})
def catalog_sections(section: str, library: str, q: Optional[str] = None,
                     limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                     db: Session = Depends(database.get_db), dev: models.Device = Depends(auth.get_current_device)):
    """Gli autori (`authors`), le serie (`series`) o le etichette (`tags`)
    della biblioteca, con quanti libri portano ciascuno; `q` filtra i nomi."""
    _biblioteca_visibile(db, dev, library)
    with _v1_errors(section=section):
        e = catalog_v0.catalog_sections(section, library, page=1, size=offset + limit, q=q, db=db,
                                        current_device=dev)
    return {"items": e["items"][offset:],
            "pagination": {"total": e["total"], "limit": limit, "offset": offset,
                           "has_more": offset + limit < e["total"]},
            "ids_epoch": e["ids_epoch"]}


@router.get("/catalog/discover", responses={200: {"model": DiscoverBooks}})
def catalog_discover(library: str, limit: int = Query(12, ge=1, le=200), db: Session = Depends(database.get_db),
                     dev: models.Device = Depends(auth.get_current_device)):
    """«Da scoprire»: libri che su questo lettore non ci sono, vicini a cio'
    che ci si e' letto."""
    _biblioteca_visibile(db, dev, library)
    e = catalog_v0.catalog_discover(library, limit=limit, db=db, current_device=dev)
    autori = _id_degli_autori(db, dev, [b["author"] for b in e["books"]])
    return {"items": [_libro_del_catalogo(b, autori) for b in e["books"]], "ids_epoch": e["ids_epoch"]}


@router.get("/catalog", responses={200: {"model": CatalogPage}})
def catalog(library: str, q: Optional[str] = None, author: Optional[str] = None, series: Optional[str] = None,
            tag: Optional[str] = None, sort: Literal["author", "recent"] = "author",
            exclude_on_device: bool = False, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
            db: Session = Depends(database.get_db), dev: models.Device = Depends(auth.get_current_device)):
    """Il catalogo della biblioteca, filtrato e ordinato (per autore o dal
    piu' recente). `exclude_on_device` toglie i libri gia' su questo
    lettore."""
    _biblioteca_visibile(db, dev, library)
    e = catalog_v0.browse_catalog(library, q=q, author=author, series=series, tag=tag, sort=sort, page=1,
                                  size=offset + limit, exclude_on_device=exclude_on_device, db=db,
                                  current_device=dev)
    pagina = e["books"][offset:]
    autori = _id_degli_autori(db, dev, [b["author"] for b in pagina])
    return {"items": [_libro_del_catalogo(b, autori) for b in pagina],
            "pagination": {"total": e["total"], "limit": limit, "offset": offset,
                           "has_more": offset + limit < e["total"]},
            "ids_epoch": e["ids_epoch"]}


# ── I backup e le statistiche ────────────────────────────────────────────

def _riassunto_statistiche(s: Optional[dict]) -> Optional[dict]:
    if s is None:
        return None
    return {"sessions_added": s["sessions_added"], "positions_updated": s["positions_updated"],
            "books_seen": s["books_seen"], "sessions_skipped_unresolved": s["sessions_skipped_unresolved"],
            "libraries": list(s.get("biblioteche") or [])}


@router.get("/backups/state", responses={200: {"model": BackupState}})
def backups_state(dev: models.Device = Depends(auth.get_current_device)):
    """I file di backup che il server ha gia' per questo lettore, con
    dimensione e MD5: il plugin ricarica solo quelli cambiati."""
    files = backups_v0.device_backup_state(current_device=dev)["files"]
    return _pagina([{"filename": nome, "size_bytes": f["size"], "hash": f["hash"]}
                    for nome, f in sorted(files.items())])


@router.post("/backups", responses={200: {"model": BackupReceived}}, openapi_extra=_CORPO_GREZZO)
async def upload_backup(request: Request, filename: str, db: Session = Depends(database.get_db),
                        dev: models.Device = Depends(auth.get_current_device)):
    """Un file di backup (corpo grezzo, un file per chiamata): il server
    tiene l'ultima copia. `statistics.sqlite3` e `vocabulary_builder.sqlite3`
    si elaborano anche."""
    with _v1_errors(filename=filename):
        e = await backups_v0.upload_device_backup(request, filename, db=db, current_device=dev)
    return {"status": e["status"], "size_bytes": e["bytes"], "stats": _riassunto_statistiche(e["stats"]),
            "vocabulary": e["vocabulary"]}


@router.get("/stats/state", responses={200: {"model": StatsState}})
def stats_state(dev: models.Device = Depends(auth.get_current_device)):
    """Da dove ripartire con le statistiche di KOReader."""
    s = backups_v0.device_stats_state(current_device=dev)
    return {"available": s["disponibile"], "since": s["da"], "rows": s["righe"], "duration_sum": s["somma_durate"]}


def _motivo_delle_statistiche(motivo: Optional[str]) -> Optional[str]:
    """Perche' serve il file intero, con le parole di v1."""
    if motivo is None:
        return None
    if motivo == "nessun_deposito":
        return "no_snapshot"
    if motivo.startswith("deposito_illeggibile:"):
        return "unreadable_snapshot:" + motivo[len("deposito_illeggibile:"):]
    trovato = re.fullmatch(r"(righe|durate) (\d+) contro (\d+)", motivo)
    if trovato:
        return f"{'rows' if trovato.group(1) == 'righe' else 'durations'} {trovato.group(2)} vs {trovato.group(3)}"
    return motivo


@router.post("/stats/incremental", responses={200: {"model": StatsReceived}})
def stats_incremental(payload: StatsPush, db: Session = Depends(database.get_db),
                      dev: models.Device = Depends(auth.get_current_device)):
    """Le righe nuove delle statistiche di KOReader, cucite nel deposito del
    server. Se il conto non torna, `status: "resync"`: serve il file intero
    (`POST /backups?filename=statistics.sqlite3`)."""
    corpo = {"books": payload.books, "rows": payload.rows, "totals": {}}
    if payload.totals.rows is not None:
        corpo["totals"]["righe"] = payload.totals.rows
    if payload.totals.duration_sum is not None:
        corpo["totals"]["somma_durate"] = payload.totals.duration_sum
    e = backups_v0.upload_stats_incremental(corpo, db=db, current_device=dev)
    return {"status": e["status"], "rows_added": e.get("righe_aggiunte", 0),
            "reason": _motivo_delle_statistiche(e.get("motivo"))}


# ── Il ripristino ────────────────────────────────────────────────────────

@router.post("/restore-requests", responses={200: {"model": RestoreRequestCreated}})
def create_restore_request(payload: RestoreRequestCreate, db: Session = Depends(database.get_db),
                           dev: models.Device = Depends(auth.get_current_device)):
    """
    Il lettore chiede di ripartire dai backup di un altro lettore della
    stessa persona. Non applica niente: la persona conferma dal sito, poi il
    lettore scarica i file e chiude la richiesta. Una richiesta nuova
    sostituisce quella aperta.
    """
    with _v1_errors(source_device_id=payload.source_device_id):
        return diagnostics_v0.create_device_restore_request(payload.model_dump(), db=db, current_device=dev)


@router.get("/restore-requests/{source_device_id:int}/file", response_class=FileResponse, responses=_FILE)
def restore_request_file(source_device_id: int, filename: str, db: Session = Depends(database.get_db),
                         dev: models.Device = Depends(auth.get_current_device)):
    """Un file del backup del lettore sorgente, solo con una richiesta
    confermata dalla persona per quel lettore sorgente."""
    with _v1_errors(source_device_id=source_device_id, filename=filename):
        return diagnostics_v0.download_restore_request_file(source_device_id, filename, db=db, current_device=dev)


@router.post("/restore-requests/{request_id:int}/complete", responses={200: {"model": Ok}})
def complete_restore_request(request_id: int, payload: RestoreRequestComplete, db: Session = Depends(database.get_db),
                             dev: models.Device = Depends(auth.get_current_device)):
    """Il lettore ha scritto i file: la richiesta si chiude."""
    with _v1_errors(request_id=request_id):
        return diagnostics_v0.complete_device_restore_request(request_id, payload.model_dump(), db=db,
                                                              current_device=dev)


# ── L'officina: registri e inventario ────────────────────────────────────

@router.post("/diagnostics", responses={200: {"model": DiagnosticReceived}}, openapi_extra=_CORPO_GREZZO)
async def diagnostics(request: Request, db: Session = Depends(database.get_db),
                      dev: models.Device = Depends(auth.get_current_device)):
    """Il registro di KOReader (gia' ripulito dal plugin), come testo
    grezzo. Il nome lo sceglie il server; se ne tengono gli ultimi dieci."""
    with _v1_errors():
        e = await diagnostics_v0.upload_diagnostic_log(request, db=db, current_device=dev)
    return {"filename": e["filename"], "size_bytes": e["size"]}


@router.post("/inventory", responses={200: {"model": InventoryReceived}})
def inventory(payload: InventoryPush, db: Session = Depends(database.get_db),
              dev: models.Device = Depends(auth.get_current_device)):
    """La fotografia della cartella dei libri: sostituisce quella di prima.
    Non cancella e non propone niente sul lettore."""
    e = diagnostics_v0.ricevi_inventario(payload.model_dump(), db=db, current_device=dev)
    r = e["riassunto"]
    return {"status": e["status"],
            "summary": {"files_read": r["file_letti"], "recognized": r["riconosciuti"],
                        "books_in_multiple_copies": r["libri_in_piu_copie"], "extra_copies": r["copie_in_eccesso"],
                        "unknown": r["sconosciuti"], "to_save": r["da_salvare"], "to_review": r["da_guardare"]}}


# ── I dizionari ──────────────────────────────────────────────────────────

@router.post("/dictionaries/ack", responses={200: {"model": Ok}})
def dictionary_ack(payload: DictionaryAck, db: Session = Depends(database.get_db),
                   dev: models.Device = Depends(auth.get_current_device)):
    """«Il dizionario e' arrivato intero»: esce dalla coda del lettore. Una
    conferma ripetuta non e' un errore."""
    return dictionaries_v0.conferma_dizionario_dal_dispositivo({"lang": payload.language}, db=db,
                                                               current_device=dev)


@router.get("/dictionaries/{language}/manifest", responses={200: {"model": DictionaryManifest}})
def dictionary_manifest(language: str, dev: models.Device = Depends(auth.get_current_device)):
    """I file di un dizionario StarDict, da scaricare uno per uno."""
    with _v1_errors(language=language):
        m = dictionaries_v0.dictionary_manifest_for_device(language, current_device=dev)
    return {"language": m["lang"], "display_name": m["display_name"],
            "files": [{"name": f["name"], "size_bytes": f["size"], "sha256": f["sha256"]} for f in m["files"]]}


@router.get("/dictionaries/{language}/files/{filename}", response_class=FileResponse, responses=_FILE)
def dictionary_file(language: str, filename: str, dev: models.Device = Depends(auth.get_current_device)):
    """Un file del dizionario (solo i nomi del suo manifesto)."""
    with _v1_errors(language=language, filename=filename):
        return dictionaries_v0.dictionary_file_for_device(language, filename, current_device=dev)


# ── I file che il server non riconosce ───────────────────────────────────

@router.post("/scan-unmatched", responses={200: {"model": ScanResult}})
def scan_unmatched(payload: ScanUnmatchedRequest, db: Session = Depends(database.get_db),
                   dev: models.Device = Depends(auth.get_current_device)):
    """«Initialize library»: quali file del lettore il server riconosce per
    impronta (coi candidati), quali no (rimandati intatti), quali sono di un
    libro eliminato o nel cestino (da non proporre)."""
    e = flagged_v0.scan_unmatched_books(payload.model_dump(), db=db, current_device=dev)
    autori = _id_degli_autori(db, dev, [c.get("author") for m in e["matched"] for c in m["candidates"]])
    trovati = [{**m, "candidates": [{"book_id": c["calibre_book_id"], "title": c.get("title"),
                                     "author": c.get("author"), "author_id": autori.get(c.get("author"))}
                                    for c in m["candidates"]]}
               for m in e["matched"]]
    return {"matched": trovati, "unmatched": e["unmatched"], "ignored": e["ignored"]}


@router.post("/identify-file", responses={200: {"model": FileIdentification}}, openapi_extra=_CORPO_GREZZO)
async def identify_file(request: Request, filename: str, db: Session = Depends(database.get_db),
                        dev: models.Device = Depends(auth.get_current_device)):
    """Il libro di un file del lettore, riconosciuto per contenuto (il file
    arriva grezzo, il server ne estrae il testo)."""
    with _v1_errors(filename=filename):
        e = await flagged_v0.identify_device_file(request, filename, db=db, current_device=dev)
    autori = _id_degli_autori(db, dev, [e.get("author")])
    return {"matched": e["matched"], "reason": e.get("reason"), "book_id": e.get("calibre_book_id"),
            "title": e.get("title"), "author": e.get("author"), "author_id": autori.get(e.get("author")),
            "formats": e.get("formats") or []}


@router.post("/books/upload", responses={200: {"model": DeviceBookUploaded}}, openapi_extra=_CORPO_GREZZO)
async def upload_book(request: Request, filename: str, library: Optional[str] = None, path: Optional[str] = None,
                      db: Session = Depends(database.get_db), write_queue: CatalogWriter = Depends(get_write_queue),
                      dev: models.Device = Depends(auth.get_current_device)):
    """
    «Manda al server questo file esatto»: un file che nessuna impronta
    riconosce entra in biblioteca (`library`, che chi possiede il lettore
    deve poter modificare) come un libro nuovo, per la stessa strada
    dell'ingest (copertina, pagine, qualita', ricerca nel testo), ed e'
    accoppiato al lettore. Se lo stesso file c'e' gia', si accoppia quello.
    """
    with _v1_errors(filename=filename, library=library):
        e = await flagged_v0.upload_unpaired_device_book(request, filename, library=library, path=path, db=db,
                                                         write_queue=write_queue, current_device=dev)
    autori = _id_degli_autori(db, dev, [e["author"]])
    return {"status": e["status"], "book_id": e["calibre_book_id"],
            "format": e["format"], "title": e["title"], "author": e["author"],
            "author_id": autori.get(e["author"]), "hash": e["hash"],
            "already_present": e["gia_presente"]}


# ── Gli autori, dal nome all'id ──────────────────────────────────────────

@router.post("/authors/resolve", responses={200: {"model": AuthorsResolved}})
def authors_resolve(payload: AuthorsResolveRequest, db: Session = Depends(database.get_db),
                    dev: models.Device = Depends(auth.get_current_device)):
    """
    Gli id degli autori dai loro nomi. Serve alle cartelle d'autore che sono
    gia' sul lettore: si chiamano col nome dell'autore, e la foto per la
    cartella (`.folder.jpg`) in v1 si chiede per id
    (`GET /api/v1/authors/{author_id}/photo/thumbnail`).

    Il nome si confronta come faceva la rotta vecchia della foto per nome:
    senza spazi ai lati, maiuscole ASCII libere. Un elemento per ogni nome
    distinto, nell'ordine della richiesta; `author_id` e' null per un nome
    che non e' di nessun autore e per l'autore che chi possiede il lettore
    non vede (nessun suo libro in una biblioteca che legge): le due cose non
    si distinguono.
    """
    nomi = list(dict.fromkeys(payload.names))
    trovati = autori_del_lettore(db, dev, nomi)
    return {"items": [{"name": n, "author_id": trovati.get(n)} for n in nomi]}
