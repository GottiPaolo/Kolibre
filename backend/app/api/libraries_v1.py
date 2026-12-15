"""
Le biblioteche della nuova API (tappa 3 del piano API, gruppo 2, sezione
4.3), sotto `/api/v1/libraries`:

    elenco e modifica   GET  "", GET /{library_slug}, PATCH /{library_slug}
                        POST "" (201), PUT /order, DELETE /{library_slug}
    cestino             GET  /trash, /trash/count, /trash/{library_id}/deletion-impact
                        POST /trash/{library_id}/restore, DELETE /trash/{library_id}
    permessi            GET  /{library_slug}/permissions
                        PUT  e DELETE /{library_slug}/permissions/{user_id}
                        PUT  /{library_slug}/owner
    colonne             GET  e POST /{library_slug}/custom-columns
                        DELETE /{library_slug}/custom-columns/{label}
    plugin di Calibre   GET  /{library_slug}/sync-manifest, /{library_slug}/fulltext/download
                        POST /{library_slug}/books/upload

Qualita', ricerca nel testo, manutenzione e importazione stanno in
api/libraries_v1_jobs.py.

**La logica non sta qui.** Ogni rotta chiama le funzioni di
services/operations (services/operations/libraries.py,
services/operations/custom_columns.py, services/operations/library_transfer.py,
services/operations/qualita.py, services/operations/fulltext.py) o dei servizi, e cambia solo la forma:
nomi inglesi, `slug` al posto della cartella, istanti con la Z, la busta
degli errori. Le rotte vecchie sono state tolte con lo stacco della 7a: le
loro funzioni stanno in services/operations.

**I permessi** sono quelli di sempre: leggere la biblioteca per guardarla,
modificarla per cambiarla, il proprietario (o il fondatore) per cancellarla
e cederla, e le regole della condivisione in `set_library_permission`. Una
biblioteca che chi chiede non vede risponde 404 `library_not_found`, come
una che non c'e'.

**I percorsi statici** (`/trash`, `/order`, `/import`) vengono prima di
`/{library_slug}` e sono nomi che una biblioteca non puo' avere
(services/link_condivisibile.NOMI_RISERVATI).
"""

import os
from contextlib import contextmanager
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from .. import auth, config, database, models
from ..calibre.write_queue import CatalogWriter
from ..deps import get_write_queue
from ..istanti import istante_z
from ..schemas_v1 import TrashCount
from ..schemas_v1_libraries import (
    BookUploaded, CustomColumnCreate, CustomColumnCreated, CustomColumnDeleted, CustomColumnPage,
    Library, LibraryCreate, LibraryDeletionImpact, LibraryOrder, LibraryPage, LibraryPermissions,
    LibraryPurged, LibraryRestored, LibraryShare, LibraryTrashed, LibraryUpdate, OwnerChange,
    OwnerChanged, PermissionGrant, PermissionRevoked, SyncManifest, TrashedLibraryPage,
)
from ..services import app_settings, fulltext_index, permessi
from ..services.operations import custom_columns as columns_v0
from ..services.operations import fulltext as fulltext_v0
from ..services.operations import libraries as libraries_v0
from ..services.operations import library_transfer as transfer_v0
from ..services.operations import qualita as qualita_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/libraries", tags=["libraries"], responses=V1_ERROR_RESPONSES)

_BINARY = {"schema": {"type": "string", "format": "binary"}}


# ── Gli errori delle funzioni vecchie, nella busta di v1 ─────────────────

# I messaggi delle funzioni di services/operations che hanno un codice
# loro. Gli altri
# prendono il codice del loro stato (api/v1_common.code_for_status).
_CODICI = {
    "Library not found": "library_not_found",
    "User not found": "user_not_found",
    "A library with this name already exists": "library_name_taken",
    "The owner already has every permission.": "owner_has_every_permission",
    "No full-text index for this library": "fulltext_index_not_found",
    "This library is not in the trash": "library_not_in_trash",
}


@contextmanager
def _v1_errors():
    """
    Intorno a una chiamata alle funzioni di services/operations: un
    `HTTPException` diventa un `ApiError` col suo codice vero. 400 diventa
    422 (in v1 un corpo che non va e' un 422); 403 e' sempre
    `library_permission_denied`.
    """
    try:
        yield
    except HTTPException as e:
        dettaglio = str(e.detail)
        if e.status_code == 403:
            raise ApiError(403, "library_permission_denied", dettaglio) from None
        if dettaglio.startswith("A library with this name ("):
            raise ApiError(409, "library_name_in_trash", dettaglio) from None
        if e.status_code == 404 and dettaglio.startswith("Library "):
            raise ApiError(404, "library_not_found", dettaglio) from None
        codice = _CODICI.get(dettaglio)
        stato = 422 if e.status_code == 400 else e.status_code
        if codice is None:
            codice = "validation_error" if stato == 422 else None
        if codice is None:
            raise
        raise ApiError(stato, codice, dettaglio) from None


def _visibile(db: Session, utente, slug: str) -> models.LiveLibrary:
    """La riga di una biblioteca viva che chi chiede puo' leggere; 404
    `library_not_found` se non c'e' o non la vede (le due cose si
    confondono di proposito)."""
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == slug).first()
    if riga is None or not permessi.puo_leggere(db, utente, riga):
        raise ApiError(404, "library_not_found", f"Library '{slug}' not found", {"library_slug": slug})
    return riga


def _scrivibile(db: Session, utente, slug: str) -> models.LiveLibrary:
    riga = _visibile(db, utente, slug)
    if not permessi.puo_modificare(db, utente, riga):
        raise ApiError(403, "library_permission_denied", f"You cannot edit library '{slug}'",
                       {"library_slug": slug})
    return riga


def _pagina(righe: list, total: Optional[int] = None) -> dict:
    """La busta di paginazione per gli elenchi corti, tutti in una pagina."""
    n = len(righe) if total is None else total
    return {"items": righe, "pagination": {"total": n, "limit": max(n, 1), "offset": 0, "has_more": False}}


def _utente(db: Session, user_id) -> Optional[dict]:
    if user_id is None:
        return None
    u = db.get(models.User, user_id)
    return {"id": u.id, "username": u.username} if u is not None else None


def _biblioteca(db: Session, utente, riga: models.LiveLibrary, posizione: int, nomi: dict) -> dict:
    stats = libraries_v0._library_stats(riga.folder_name)
    condivisa = sorted(filter(None, (nomi.get(p.user_id) for p in db.query(models.LibraryPermission).filter(
        models.LibraryPermission.library_id == riga.id).all())))
    return {
        "id": riga.id, "slug": riga.folder_name, "name": riga.name,
        "owner": {"id": riga.owner_id, "username": nomi[riga.owner_id]} if riga.owner_id in nomi else None,
        "shared_with": condivisa, "position": posizione, "is_default": posizione == 0,
        "can_edit": permessi.puo_modificare(db, utente, riga),
        "can_share": permessi.puo_condividere(db, utente, riga),
        "can_delete": permessi.puo_cancellare(db, utente, riga),
        "quality_enabled": app_settings.is_qualita_enabled(db, riga.folder_name),
        "fulltext_enabled": app_settings.is_fulltext_enabled(db, riga.folder_name),
        **stats,
    }


def _nomi(db: Session) -> dict:
    return {u.id: u.username for u in db.query(models.User).all()}


# ── Il cestino delle biblioteche (prima di /{library_slug}) ──────────────

@router.get("/trash", responses={200: {"model": TrashedLibraryPage}})
def list_trash(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """Le biblioteche nel cestino su cui chi chiede puo' fare qualcosa, le
    piu' recenti prima."""
    righe = libraries_v0.list_trashed_libraries(db=db, current_user=utente)["items"]
    from ..services import library_trash
    crude = {r["id"]: r for r in library_trash.list_trash(db, utente)}
    return _pagina([{
        "id": r["id"], "slug": r["folder_name"], "name": r["name"], "owner": r["owner"],
        "deleted_at": istante_z(crude[r["id"]]["deleted_at"]) if r["id"] in crude else None,
        "deleted_by": r["deleted_by"], "books_count": r["books_count"], "size_bytes": r["size_bytes"],
        "can_restore": r["can_restore"], "can_delete_forever": r["can_delete_forever"],
    } for r in righe])


@router.get("/trash/count", responses={200: {"model": TrashCount}})
def count_trash(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    return libraries_v0.count_trashed_libraries(db=db, current_user=utente)


@router.get("/trash/{library_id:int}/deletion-impact", responses={200: {"model": LibraryDeletionImpact}})
def trash_deletion_impact(library_id: int, db: Session = Depends(database.get_db),
                          utente: models.User = Depends(auth.get_current_user)):
    """Il riepilogo prima della cancellazione per sempre: l'amministratore o
    il fondatore."""
    with _v1_errors():
        esito = libraries_v0.trashed_library_deletion_impact(library_id, db=db, current_user=utente)
    esito = dict(esito)
    esito["library_slug"] = esito.pop("folder_name")
    return esito


@router.post("/trash/{library_id:int}/restore", responses={200: {"model": LibraryRestored}})
def restore_from_trash(library_id: int, db: Session = Depends(database.get_db),
                       utente: models.User = Depends(auth.get_current_user)):
    """La biblioteca esce dal cestino con tutto; `devices_that_had_it` sono
    i libri che i lettori avevano gia' tolto, da proporre di rimandare."""
    with _v1_errors():
        esito = libraries_v0.restore_trashed_library(library_id, db=db, current_user=utente)
    return {"library_id": library_id, "library_slug": esito["library"], "name": esito["name"],
            "copies_kept": esito["copies_kept"], "devices_that_had_it": esito["devices_that_had_it"],
            "books_expiring": esito.get("books_expiring")}


@router.delete("/trash/{library_id:int}", responses={200: {"model": LibraryPurged}})
def purge_from_trash(library_id: int, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """La cancellazione per sempre, database e disco: l'amministratore o il
    fondatore."""
    with _v1_errors():
        esito = libraries_v0.delete_trashed_library_forever(library_id, db=db, current_user=utente)
    return {"library_id": esito["library_id"], "library_slug": esito["folder_name"], "name": esito["name"],
            "books": esito["books"], "notes": esito["notes"], "sessions": esito["sessions"],
            "notes_saved": esito["notes_saved"],
            # Gia' il solo nome del file (library_trash._save_notes): il
            # percorso sul server non esce.
            "notes_file_name": esito.get("notes_file"),
            "folder_left": esito["folder_left"]}


# ── Elenco, ordine, creazione ────────────────────────────────────────────

@router.get("", responses={200: {"model": LibraryPage}})
def list_libraries(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """Le biblioteche che chi chiede puo' vedere, nell'ordine
    dell'installazione: la prima e' la predefinita."""
    nomi = _nomi(db)
    return _pagina([_biblioteca(db, utente, riga, i, nomi)
                    for i, riga in enumerate(permessi.biblioteche_visibili(db, utente))])


@router.put("/order", responses={200: {"model": LibraryOrder}})
def reorder(body: LibraryOrder, db: Session = Depends(database.get_db),
            utente: models.User = Depends(auth.get_current_active_admin)):
    """L'ordine delle biblioteche (per id): la prima diventa la predefinita
    per tutti. Solo l'amministratore: e' una scelta dell'installazione."""
    if not body.order:
        raise ApiError(422, "validation_error", "order (a list of library ids) is required")
    libraries_v0.reorder_libraries({"order": body.order}, db=db, _chi=utente)
    return {"order": [r.id for r in db.query(models.LiveLibrary).order_by(models.LiveLibrary.sort_order).all()]}


@router.post("", status_code=201, responses={201: {"model": Library}})
def create(body: LibraryCreate, db: Session = Depends(database.get_db),
           utente: models.User = Depends(permessi.richiede_creare_biblioteche)):
    """Una biblioteca nuova e vuota, di chi la crea. 409 `library_name_taken`
    se il nome c'e' gia', `library_name_in_trash` se e' di una biblioteca nel
    cestino; 422 se la cartella sarebbe il nome di una pagina del sito."""
    with _v1_errors():
        libraries_v0.create_library({"name": body.name}, db=db, current_user=utente)
    slug = body.name.lower().replace(" ", "_")
    return _dettaglio(db, utente, slug)


def _dettaglio(db: Session, utente, slug: str) -> dict:
    _visibile(db, utente, slug)
    visibili = permessi.biblioteche_visibili(db, utente)
    nomi = _nomi(db)
    for i, riga in enumerate(visibili):
        if riga.folder_name == slug:
            return _biblioteca(db, utente, riga, i, nomi)
    raise ApiError(404, "library_not_found", f"Library '{slug}' not found", {"library_slug": slug})


@router.get("/{library_slug}", responses={200: {"model": Library}})
def get_library(library_slug: str, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user)):
    return _dettaglio(db, utente, library_slug)


@router.patch("/{library_slug}", responses={200: {"model": Library}})
def update_library(library_slug: str, body: LibraryUpdate, db: Session = Depends(database.get_db),
                   utente: models.User = Depends(auth.get_current_user)):
    """
    Le impostazioni della biblioteca: `quality_enabled` (accenderla mette in
    coda un giro di misura, come l'interruttore di prima) e
    `fulltext_enabled`. Un campo omesso non si tocca. Serve poter
    modificare la biblioteca.
    """
    _scrivibile(db, utente, library_slug)
    if body.quality_enabled is not None:
        qualita_v0.scrivi_impostazioni({"enabled": body.quality_enabled}, library=library_slug, db=db, chi=utente)
    if body.fulltext_enabled is not None:
        fulltext_v0.set_fulltext_settings({"enabled": body.fulltext_enabled}, library=library_slug, db=db)
    return _dettaglio(db, utente, library_slug)


@router.delete("/{library_slug}", responses={200: {"model": LibraryTrashed}})
def delete_library(library_slug: str, db: Session = Depends(database.get_db),
                   utente: models.User = Depends(auth.get_current_user)):
    """La biblioteca va nel cestino delle biblioteche, con tutto: solo il
    proprietario o il fondatore."""
    _visibile(db, utente, library_slug)
    with _v1_errors():
        esito = libraries_v0.delete_library(library_slug, db=db, current_user=utente)
    return {"library_id": esito["library_id"], "library_slug": esito["library"], "books": esito["books"],
            "device_copies": esito["device_copies"], "devices_remembered": esito["devices_remembered"]}


# ── Permessi e proprietario ──────────────────────────────────────────────

@router.get("/{library_slug}/permissions", responses={200: {"model": LibraryPermissions}})
def get_permissions(library_slug: str, db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user)):
    """Con chi e' condivisa la biblioteca, e con che livello."""
    riga = _visibile(db, utente, library_slug)
    with _v1_errors():
        esito = libraries_v0.library_permissions(library_slug, db=db, current_user=utente)
    return {"library_slug": library_slug, "owner": _utente(db, riga.owner_id),
            "can_manage": esito["puoi_gestire"], "shares": esito["condivisioni"]}


@router.put("/{library_slug}/permissions/{user_id:int}", responses={200: {"model": LibraryShare}})
def grant_permission(library_slug: str, user_id: int, body: PermissionGrant,
                     db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """
    Da' o cambia l'accesso di una persona. Chi puo' condividere puo' dare
    accesso e alzare entro quello che ha; abbassare (e togliere, con DELETE)
    chiede di poter gestire i permessi, il proprietario o il fondatore.
    """
    _visibile(db, utente, library_slug)
    with _v1_errors():
        libraries_v0.set_library_permission(library_slug, {"user_id": user_id, **body.model_dump()},
                                            db=db, current_user=utente)
    return {"user_id": user_id, "username": _utente(db, user_id)["username"], **body.model_dump()}


@router.delete("/{library_slug}/permissions/{user_id:int}", responses={200: {"model": PermissionRevoked}})
def revoke_permission(library_slug: str, user_id: int, db: Session = Depends(database.get_db),
                      utente: models.User = Depends(auth.get_current_user)):
    """Toglie l'accesso di una persona: chiede di poter gestire i permessi."""
    riga = _visibile(db, utente, library_slug)
    aveva = db.query(models.LibraryPermission).filter(
        models.LibraryPermission.library_id == riga.id, models.LibraryPermission.user_id == user_id).first() is not None
    with _v1_errors():
        libraries_v0.set_library_permission(library_slug, {"user_id": user_id, "revoca": True},
                                            db=db, current_user=utente)
    return {"library_slug": library_slug, "user_id": user_id, "revoked": aveva}


@router.put("/{library_slug}/owner", responses={200: {"model": OwnerChanged}})
def change_owner(library_slug: str, body: OwnerChange, db: Session = Depends(database.get_db),
                 utente: models.User = Depends(auth.get_current_user)):
    """Cede la biblioteca a un'altra persona: solo il proprietario o il
    fondatore. Il proprietario di prima tiene una condivisione piena."""
    _visibile(db, utente, library_slug)
    with _v1_errors():
        libraries_v0.set_library_owner(library_slug, {"user_id": body.user_id}, db=db, current_user=utente)
    return {"library_slug": library_slug, "owner": _utente(db, body.user_id)}


# ── Colonne personalizzate ───────────────────────────────────────────────

@router.get("/{library_slug}/custom-columns", responses={200: {"model": CustomColumnPage}})
def list_custom_columns(library_slug: str, db: Session = Depends(database.get_db),
                        utente: models.User = Depends(auth.get_current_user)):
    _visibile(db, utente, library_slug)
    colonne = columns_v0.list_custom_columns(library=library_slug)
    return _pagina([{k: c.get(k) for k in ("id", "label", "name", "datatype")} | {"display": c.get("display") or {}}
                    for c in colonne])


@router.post("/{library_slug}/custom-columns", status_code=201, responses={201: {"model": CustomColumnCreated}})
async def create_custom_column(library_slug: str, body: CustomColumnCreate, db: Session = Depends(database.get_db),
                               utente: models.User = Depends(auth.get_current_user),
                               write_queue: CatalogWriter = Depends(get_write_queue)):
    """Una colonna nuova. 422 se l'etichetta o il tipo non vanno."""
    _scrivibile(db, utente, library_slug)
    with _v1_errors():
        esito = await columns_v0.create_custom_column(body.model_dump(), library=library_slug, write_queue=write_queue)
    return {"id": esito["id"], "label": body.label}


@router.delete("/{library_slug}/custom-columns/{label}", responses={200: {"model": CustomColumnDeleted}})
async def delete_custom_column(library_slug: str, label: str, db: Session = Depends(database.get_db),
                               utente: models.User = Depends(auth.get_current_user),
                               write_queue: CatalogWriter = Depends(get_write_queue)):
    """Toglie una colonna e i suoi valori. Le pagine stimate non si tolgono
    (422)."""
    _scrivibile(db, utente, library_slug)
    with _v1_errors():
        await columns_v0.delete_custom_column(label, library=library_slug, write_queue=write_queue)
    return {"label": label}


# ── Le rotte del plugin di Calibre ───────────────────────────────────────

@router.get("/{library_slug}/sync-manifest", responses={200: {"model": SyncManifest}})
def sync_manifest(library_slug: str, db: Session = Depends(database.get_db),
                  utente: models.User = Depends(auth.get_current_user)):
    """Il piano per scaricare la biblioteca: colonne, indice della ricerca
    nel testo e numero dei libri. I libri si chiedono poi a pagine con
    `GET /api/v1/books?library_slug=...`."""
    riga = _visibile(db, utente, library_slug)
    percorso = os.path.join(config.library_path(library_slug), fulltext_index.FULLTEXT_DB_FILENAME)
    esiste = os.path.exists(percorso)
    colonne = list_custom_columns(library_slug, db=db, utente=utente)["items"]
    return {"library_slug": library_slug, "name": riga.name, "custom_columns": colonne,
            "fulltext": {"available": esiste, "size_bytes": os.path.getsize(percorso) if esiste else 0},
            "total_books": libraries_v0._library_stats(library_slug)["books_count"]}


@router.get("/{library_slug}/fulltext/download", response_class=FileResponse,
            responses={200: {"content": {"application/octet-stream": _BINARY}}})
def fulltext_download(library_slug: str, db: Session = Depends(database.get_db),
                      utente: models.User = Depends(auth.get_current_user)):
    """L'indice della ricerca nel testo della biblioteca (e' il testo dei
    libri: serve poterla leggere). 404 `fulltext_index_not_found` se non
    c'e'."""
    _visibile(db, utente, library_slug)
    with _v1_errors():
        return transfer_v0.download_library_fulltext_db(library_slug, db=db, current_user=utente)


@router.post("/{library_slug}/books/upload", status_code=201, responses={201: {"model": BookUploaded}})
async def upload_book(
    library_slug: str,
    metadata: str = Form(...),
    files: List[UploadFile] = File(default=[]),
    cover: Optional[UploadFile] = File(None),
    write_queue: CatalogWriter = Depends(get_write_queue),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    """
    Un libro caricato direttamente nella biblioteca (il plugin di Calibre):
    `metadata` (JSON, almeno `title`), i file dei formati (anche nessuno:
    una scheda solo record) e la copertina. Dopo, come per ogni libro che
    entra: la qualita' (se accesa) e l'indice della ricerca nel testo, in
    coda.
    """
    _scrivibile(db, utente, library_slug)
    with _v1_errors():
        esito = await transfer_v0.upload_library_book(library_slug, metadata=metadata, files=files, cover=cover,
                                                      write_queue=write_queue, db=db, current_user=utente)
    return {"book_id": esito["book_id"], "library_slug": library_slug,
            "formats": [str(f).upper() for f in esito.get("formats") or []]}
