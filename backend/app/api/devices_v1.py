"""
I lettori visti dal sito nella nuova API (tappa 3 del piano API, gruppo 3,
parte 3c; sezione 4.11, righe 237-258), sotto `/api/v1/devices`:

    i lettori        POST "" (201), GET "", PATCH e DELETE /{device_id}
                     POST /{device_id}/set-default
    la coda          POST /{device_id}/queue, POST /{device_id}/queue/bulk
    le copie         POST /{device_id}/copies/{copy_id}/acknowledge-removal
                     POST /{device_id}/copies/{copy_id}/cancel-pending
                     POST /{device_id}/copies/{copy_id}/pair
    lo storico       GET  /{device_id}/sync-history
    il vocabolario   DELETE /{device_id}/vocabulary
    i backup         GET  /{device_id}/backups, GET /{device_id}/backups/download
    il ripristino    POST /{device_id}/restore-request/confirm
                     DELETE /{device_id}/restore-request
    la diagnostica   GET  /{device_id}/diagnostics, GET /{device_id}/diagnostics/{filename}
    l'inventario     GET  /{device_id}/inventory
    i dizionari      POST /{device_id}/dictionaries
                     DELETE /{device_id}/dictionaries/{language}

**Da zero.** Un lettore e' un e-reader con KOReader e il plugin di
Kolibre. Un server non puo' raggiungere un e-reader: e' il lettore che si
fa vivo quando e' acceso e ha la rete. Per questo quasi tutto qui e' una
**decisione scritta** che il lettore leggera' alla sincronizzazione
successiva: la coda di invio e di rimozione (le righe di `device_books`, le
«copie»), la conferma di un ripristino, i dizionari da mandare. Il resto e'
da guardare: le copie, lo storico, i backup, i registri, l'inventario.

**La logica non sta qui, e non deve starci.** Quello che queste rotte
scrivono lo legge il protocollo del lettore
(services/operations/devices_sync.py): fino alla
7a, se la v1 avesse scritto anche solo un campo in modo diverso dalla rotta
vecchia, un lettore si sarebbe comportato diversamente a seconda di quale
rotta aveva usato il sito. Per questo ogni rotta chiama la funzione che
usava la rotta vecchia
(services/operations/devices_management.py, backups_stats.py, diagnostics.py,
dictionaries.py) passandole i valori delle dipendenze, e cambia solo la
forma: nomi inglesi, istanti con la Z, la busta degli errori, gli elenchi
nella busta di paginazione. La prova `i_lettori_dal_sito_v1.py` lo
verifica su lettori gemelli. Le rotte vecchie sono state tolte con lo
stacco della 7a.

**I permessi sono quelli di oggi.** Un lettore e' di chi lo possiede: il
lettore di un'altra persona risponde 404 `device_not_found`, come uno che
non c'e' (un 403 ne confermerebbe l'esistenza). Registrare un lettore
chiede il permesso d'account `can_register_devices`. Mandare a un lettore
un libro di una biblioteca che non si legge risponde 404
`book_not_found`, come un libro che non c'e'.

**Le credenziali.** Il JWT della sessione o un token d'applicazione
(`kolibre_app_...`), come ogni rotta v1 (la dipendenza `_AUTH` di main.py).
Lo scaricamento dei backup accetta anche, in query (`?token=`), il token per
i link (5 minuti, solo i tre download di `auth.MEDIA_ROUTES`): si apre da un
link del browser, che un'intestazione non la sa mandare. La lettura di un
registro no, da S5 (P2): il frontend la chiede con l'intestazione. **Il token di un lettore
(`kolibre_tok_...`) non apre niente qui**: queste rotte sono della persona,
il lettore ha le sue sotto `/api/kolibre/devices` (domani
`/api/v1/device-sync`, tappa 4).

**Fuori di qui, di proposito:** `GET /api/devices/me` (la usa il lettore,
va con il protocollo nella tappa 4) e le quattro rotte di `flagged-books`
(ritirate nella tappa 4, 12/12/2026, senza una versione v1).
"""

from contextlib import contextmanager
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from .. import auth, database, models, schemas
from ..istanti import istante_z
from ..schemas_v1_devices import (
    BulkQueueRequest, BulkQueueResult, CopyPairRequest, CopyPaired, CopyPendingCancelled,
    CopyRemovalAcknowledged, Device, DeviceCreate, DeviceDeleted, DeviceFilePage, DeviceInventory,
    DevicePage, DeviceRegistered, DeviceUpdate, DictionaryQueue, DictionaryQueueRequest, QueueRequest,
    QueueResult, RestoreConfirmRequest, RestoreRequestCancelled, RestoreRequestConfirmed, SyncSessionPage,
    VocabularyForgotten,
)
from ..services import permessi
from ..services.operations import devices_shared as shared_v0
from ..services.operations import devices_backups_stats as backups_v0
from ..services.operations import devices_diagnostics as diagnostics_v0
from ..services.operations import devices_dictionaries as dictionaries_v0
from ..services.operations import devices_management as management_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/devices", tags=["devices"], responses=V1_ERROR_RESPONSES)


# ── Gli errori delle funzioni vecchie, nella busta di v1 ─────────────────

#: I messaggi delle funzioni di services/operations che hanno un codice
#: loro: (stato v1, codice).
_CODICI = {
    "Device not found": (404, "device_not_found"),
    "Book not found": (404, "book_not_found"),
    "Book not found on this device": (404, "copy_not_found"),
    "The book has no formats available to send": (409, "book_has_no_format"),
    "The book is not on this device: there is nothing to remove": (404, "book_not_on_device"),
    "The book is not in the 'removed_by_device' state": (409, "copy_not_removed_by_device"),
    "Migration request not found": (404, "restore_request_not_found"),
    "No migration request is in progress": (404, "restore_request_not_found"),
    "No backup available for this device": (404, "backup_not_found"),
    "Invalid file name": (422, "invalid_file_name"),
    "Log not found": (404, "diagnostic_not_found"),
    # Il blocco dell'invio (management._SEND_BLOCK_DETAILS): gli stessi
    # codici dei motivi dell'invio multiplo.
    management_v0._SEND_BLOCK_DETAILS["already_on_device"]: (409, "already_on_device"),
    management_v0._SEND_BLOCK_DETAILS["removal_pending"]: (409, "removal_pending"),
    management_v0._SEND_BLOCK_DETAILS["already_queued"]: (409, "already_queued"),
}

#: I messaggi che cominciano cosi' (portano un valore dentro).
_PREFISSI = (
    ("Nothing to undo: ", 409, "copy_nothing_to_cancel"),
    ("The request is already in state ", 409, "restore_request_not_pending"),
    ("Unknown dictionary: ", 404, "dictionary_not_found"),
)


@contextmanager
def _v1_errors(**dettagli):
    """
    Intorno a una chiamata alle funzioni di services/operations: un
    `HTTPException` diventa un `ApiError` col suo codice, e coi `dettagli`
    di chi chiama (l'id del lettore, della copia...). Un 400 senza codice
    suo diventa 422 `validation_error` (in v1 un corpo che non va e' un 422).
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
        if " dictionary is not installed on the server" in dettaglio:
            raise ApiError(409, "dictionary_not_installed", dettaglio, dettagli) from None
        if " dictionary is not queued for this device" in dettaglio:
            raise ApiError(404, "dictionary_not_queued", dettaglio, dettagli) from None
        if e.status_code == 400:
            raise ApiError(422, "validation_error", dettaglio, dettagli) from None
        raise


def _registra(current_user: models.User = Depends(auth.get_current_user),
              db: Session = Depends(database.get_db)) -> models.User:
    """Il permesso d'account `can_register_devices`,
    con il 403 nella forma di v1. Si chiama la dipendenza vecchia, non se ne
    riscrive la regola."""
    try:
        return permessi.richiede_registrare_dispositivi(current_user=current_user, db=db)
    except HTTPException as e:
        raise ApiError(403, "user_permission_denied", str(e.detail),
                       {"required_permission": "can_register_devices"}) from None


def _mio(db: Session, utente: models.User, device_id: int) -> models.Device:
    """Il lettore, se e' di chi chiede; 404 `device_not_found` altrimenti
    (la stessa regola di `_get_owned_device`, che si chiama)."""
    with _v1_errors(device_id=device_id):
        return shared_v0._get_owned_device(db, device_id, utente)


# ── Le forme ─────────────────────────────────────────────────────────────

def _z(testo: Optional[str]) -> Optional[str]:
    """
    Un istante scritto dalle funzioni vecchie, nella forma di v1. Le vecchie
    ne scrivono due: `YYYY-MM-DD HH:MM:SS` (UTC senza fuso, l'elenco dei
    lettori) e l'ISO col fuso di `istanti.quando`. Tutte e due diventano
    `YYYY-MM-DDTHH:MM:SSZ`.
    """
    if not testo:
        return None
    dt = datetime.fromisoformat(testo)
    return istante_z(dt)


_STATI_DELLE_PATCH = {"aggiornata": "up_to_date", "da_aggiornare": "outdated", "assente": "missing"}


def _copia(b: dict) -> dict:
    """Una copia dell'elenco vecchio (una voce di `books`) nella forma v1."""
    return {
        "id": b["id"], "book_id": b["book_id"], "library_slug": b["library"], "format": b["format"],
        "device_key": b["device_key"], "title": b["book_title"], "author": b["book_author"],
        # La copertina della v1, che risponde sempre (anche costruita:
        # api/books_v1_actions.py).
        "cover_url": f"/api/v1/books/{b['book_id']}/cover" if b["cover_url"] and b["book_id"] is not None else None,
        "hash_verified": b["hash_verified"], "status": b["status"], "created_at": _z(b["created_at"]),
        "device_pages": b["device_pages"], "device_path": b["device_path"],
        "requested_by": b["requested_by"], "last_error": b["last_error"],
        "progress_percent": b["progress_percent"], "highlights_count": b["highlights_count"],
    }


def _richiesta_di_ripristino(r: Optional[dict]) -> Optional[dict]:
    if r is None:
        return None
    return {"id": r["id"], "source_device_id": r["source_device_id"],
            "source_device_name": r["source_device_name"], "status": r["status"],
            "requested_at": _z(r["requested_at"]), "confirmed_at": _z(r["confirmed_at"])}


def _lettore(d: dict, hardware_id: Optional[str]) -> dict:
    """Un lettore dell'elenco vecchio (`_serialize_device`) nella forma v1.
    Il `sync_queue` dell'elenco vecchio non c'e': e' la stessa informazione
    delle copie, rifatta per un sito che non c'e' piu'."""
    return {
        "id": d["id"], "name": d["name"], "model": d["model"], "hardware_id": hardware_id,
        "is_default": d["is_default"],
        "last_sync_at": _z(d["last_sync_at"]), "last_backup_at": _z(d["last_backup_at"]),
        "last_seen_at": _z(d["last_seen_at"]),
        "plugin_version": d["plugin_version"], "delete_policy": d["delete_policy"],
        "write_folder_cover": d["write_folder_cover"],
        "patches": [{"file": p["file"], "name": p["nome"], "description": p["descrizione"],
                     "version": p["versione"], "status": _STATI_DELLE_PATCH[p["stato"]]}
                    for p in d["patches"]],
        "patches_reported": d["patches_riportate"],
        "queued_dictionaries": d["dizionari_richiesti"],
        "storage_used_bytes": d["storage_used"], "storage_total_bytes": d["storage_total"],
        "storage_available_bytes": d["storage_available"],
        "backup_file_count": d["backup_file_count"],
        "pending_restore_request": _richiesta_di_ripristino(d["pending_restore_request"]),
        "supported_formats": d["supported_formats"],
        "copies": [_copia(b) for b in d["books"]],
    }


def _lettore_intero(db: Session, dev: models.Device) -> dict:
    """Un lettore con tutte le sue copie, come nell'elenco."""
    righe = db.query(models.DeviceBook).filter(models.DeviceBook.device_id == dev.id).all()
    return _lettore(management_v0._serialize_device(db, dev, righe), dev.hardware_id)


def _copie(db: Session, dev: models.Device, righe: list) -> list:
    """Le copie `righe` (DeviceBook) di un lettore, nella forma v1."""
    return [_copia(b) for b in management_v0._serialize_device(db, dev, righe)["books"]]


def _pagina(righe: list, limit: Optional[int] = None, total: Optional[int] = None) -> dict:
    n = len(righe) if total is None else total
    lim = max(len(righe), 1) if limit is None else limit
    return {"items": righe, "pagination": {"total": n, "limit": lim, "offset": 0, "has_more": n > len(righe)}}


def _file(f: dict) -> dict:
    return {"filename": f["filename"], "size_bytes": f["size"], "modified_at": _z(f["modified_at"])}


# ── I lettori ────────────────────────────────────────────────────────────

@router.post("", status_code=201, responses={201: {"model": DeviceRegistered}})
def register_device(payload: DeviceCreate, db: Session = Depends(database.get_db),
                    utente: models.User = Depends(_registra)):
    """
    Registra un lettore per chi chiede. La risposta porta il token da
    copiare nel plugin, **una volta sola**: il server ne conserva
    l'impronta e non puo' ridirlo.
    """
    nuovo = management_v0.register_device(
        schemas.DeviceCreate(**payload.model_dump()), db=db, current_user=utente)
    dev = db.get(models.Device, nuovo.id)
    return {**_lettore_intero(db, dev), "device_token": nuovo.device_token}


@router.get("", responses={200: {"model": DevicePage}})
def list_devices(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """I lettori di chi chiede, con le loro copie. Tutti in una pagina:
    una persona ne ha pochi."""
    elenco = management_v0.list_devices(db=db, current_user=utente)
    hardware = dict(db.query(models.Device.id, models.Device.hardware_id)
                    .filter(models.Device.user_id == utente.id).all())
    return _pagina([_lettore(d, hardware.get(d["id"])) for d in elenco])


@router.patch("/{device_id:int}", responses={200: {"model": Device}})
def update_device(device_id: int, payload: DeviceUpdate, db: Session = Depends(database.get_db),
                  utente: models.User = Depends(auth.get_current_user)):
    """Cambia nome, modello, la copertina della cartella o la regola delle
    rimozioni. Solo i campi mandati."""
    dev = _mio(db, utente, device_id)
    with _v1_errors(device_id=device_id):
        management_v0.update_device(device_id, schemas.DeviceUpdate(**payload.model_dump(exclude_unset=True)),
                                    db=db, current_user=utente)
    return _lettore_intero(db, dev)


@router.delete("/{device_id:int}", responses={200: {"model": DeviceDeleted}})
def delete_device(device_id: int, db: Session = Depends(database.get_db),
                  utente: models.User = Depends(auth.get_current_user)):
    """Cancella il lettore, con le sue copie, il suo storico e i suoi
    backup. Il token smette di valere."""
    nome = _mio(db, utente, device_id).name
    with _v1_errors(device_id=device_id):
        management_v0.delete_device(device_id, db=db, current_user=utente)
    return {"device_id": device_id, "name": nome}


@router.post("/{device_id:int}/set-default", responses={200: {"model": Device}})
def set_default_device(device_id: int, db: Session = Depends(database.get_db),
                       utente: models.User = Depends(auth.get_current_user)):
    """Questo diventa il lettore predefinito di chi chiede (e gli altri
    smettono di esserlo)."""
    dev = _mio(db, utente, device_id)
    with _v1_errors(device_id=device_id):
        management_v0.set_default_device(device_id, db=db, current_user=utente)
    return _lettore_intero(db, dev)


# ── La coda ──────────────────────────────────────────────────────────────

#: Le azioni di v1 e quelle di services/operations.
_AZIONI = {"send": "queued_download", "remove": "queued_delete"}


@router.post("/{device_id:int}/queue", responses={200: {"model": QueueResult}})
def queue_book(device_id: int, payload: QueueRequest, db: Session = Depends(database.get_db),
               utente: models.User = Depends(auth.get_current_user)):
    """
    Un libro da mandare al lettore (`send`) o da togliergli (`remove`), alla
    prossima sincronizzazione.

    `send` rifiuta un libro gia' a bordo (409 `already_on_device`), in
    attesa di essere tolto (409 `removal_pending`) o gia' in coda (409
    `already_queued`). `remove` di un libro non ancora partito annulla
    l'invio; di uno a bordo lo mette in rimozione, secondo la regola del
    lettore.
    """
    dev = _mio(db, utente, device_id)
    corpo = {"action": _AZIONI[payload.action], "book_id": payload.book_id}
    if payload.format:
        corpo["format"] = payload.format
    with _v1_errors(device_id=device_id, book_id=payload.book_id):
        management_v0.queue_book_for_device(device_id, corpo, db=db, current_user=utente)
    righe = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device_id, models.DeviceBook.book_id == payload.book_id).all()
    return {"device_id": device_id, "book_id": payload.book_id, "action": payload.action,
            "copies": _copie(db, dev, righe)}


@router.post("/{device_id:int}/queue/bulk", responses={200: {"model": BulkQueueResult}})
def queue_books(device_id: int, payload: BulkQueueRequest, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user)):
    """L'invio di piu' libri: partono solo quelli che sul lettore mancano;
    gli altri tornano in `skipped` col motivo (la selezione mista e' il caso
    normale, non un errore)."""
    corpo = {"action": _AZIONI[payload.action],
             "books": [{"book_id": b.book_id, **({"format": b.format} if b.format else {})}
                       for b in payload.books]}
    _mio(db, utente, device_id)
    with _v1_errors(device_id=device_id):
        esito = management_v0.queue_books_for_device(device_id, corpo, db=db, current_user=utente)
    return {"device_id": device_id, "queued": esito["queued"], "skipped": esito["skipped"]}


# ── Le copie ─────────────────────────────────────────────────────────────

@router.post("/{device_id:int}/copies/{copy_id:int}/acknowledge-removal",
             responses={200: {"model": CopyRemovalAcknowledged}})
def acknowledge_removal(device_id: int, copy_id: int, db: Session = Depends(database.get_db),
                        utente: models.User = Depends(auth.get_current_user)):
    """La persona ha visto che il lettore ha tolto il libro: la copia
    (`removed_by_device`) si archivia."""
    _mio(db, utente, device_id)
    with _v1_errors(device_id=device_id, copy_id=copy_id):
        management_v0.acknowledge_book_removal(device_id, copy_id, db=db, current_user=utente)
    return {"device_id": device_id, "copy_id": copy_id}


@router.post("/{device_id:int}/copies/{copy_id:int}/cancel-pending",
             responses={200: {"model": CopyPendingCancelled}})
def cancel_pending(device_id: int, copy_id: int, db: Session = Depends(database.get_db),
                   utente: models.User = Depends(auth.get_current_user)):
    """Annulla quello che il lettore non ha ancora fatto: un invio sparisce,
    una rimozione (anche rifiutata dal lettore) torna `synced`."""
    dev = _mio(db, utente, device_id)
    with _v1_errors(device_id=device_id, copy_id=copy_id):
        management_v0.cancel_pending_book_action(device_id, copy_id, db=db, current_user=utente)
    riga = db.query(models.DeviceBook).filter(models.DeviceBook.id == copy_id,
                                              models.DeviceBook.device_id == device_id).first()
    return {"device_id": device_id, "copy_id": copy_id,
            "device_copy": _copie(db, dev, [riga])[0] if riga is not None else None}


@router.post("/{device_id:int}/copies/{copy_id:int}/pair", responses={200: {"model": CopyPaired}})
def pair_copy(device_id: int, copy_id: int, payload: CopyPairRequest, db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user)):
    """
    «Accoppia a mano»: la copia indica un altro libro, scelto dalla persona
    (un libro di una biblioteca che legge). Le note di questo lettore sul
    libro di prima passano al nuovo.
    """
    dev = _mio(db, utente, device_id)
    corpo = {"book_id": payload.book_id}
    if payload.format:
        corpo["format"] = payload.format
    with _v1_errors(device_id=device_id, copy_id=copy_id, book_id=payload.book_id):
        riga = management_v0._get_owned_device_book(db, device_id, copy_id, utente)
        formato = (payload.format or riga.format or "").upper()
        esito = management_v0.pair_device_book(device_id, copy_id, corpo, db=db, current_user=utente)
    dopo = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device_id, models.DeviceBook.book_id == payload.book_id,
        models.DeviceBook.format == formato).first()
    return {"device_id": device_id, "device_copy": _copie(db, dev, [dopo])[0],
            "migrated_highlights": int((esito or {}).get("migrated_highlights") or 0)}


# ── Lo storico e il vocabolario ──────────────────────────────────────────

@router.get("/{device_id:int}/sync-history", responses={200: {"model": SyncSessionPage}})
def sync_history(device_id: int, limit: int = Query(30, ge=1, le=shared_v0._SYNC_HISTORY_KEEP),
                 db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """Le ultime sessioni di sincronizzazione, dalla piu' recente. Il
    server ne tiene cento per lettore."""
    with _v1_errors(device_id=device_id):
        righe = management_v0.get_device_sync_history(device_id, limit=limit, db=db, current_user=utente)
    totale = db.query(models.DeviceSyncHistory).filter(models.DeviceSyncHistory.device_id == device_id).count()
    return _pagina([{**h, "started_at": _z(h["started_at"]), "finished_at": _z(h["finished_at"])}
                    for h in righe], limit=limit, total=totale)


@router.delete("/{device_id:int}/vocabulary", responses={200: {"model": VocabularyForgotten}})
def forget_vocabulary(device_id: int, db: Session = Depends(database.get_db),
                      utente: models.User = Depends(auth.get_current_user)):
    """Dimentica le parole di questo lettore (e la copia del loro file fra i
    backup, altrimenti tornerebbero). Il lettore resta com'e'."""
    with _v1_errors(device_id=device_id):
        esito = management_v0.forget_device_vocabulary(device_id, db=db, current_user=utente)
    return {"device_id": device_id, "words_removed": esito["parole_tolte"],
            "snapshot_removed": esito["snapshot_rimosso"]}


# ── I backup e il ripristino ─────────────────────────────────────────────

@router.get("/{device_id:int}/backups", responses={200: {"model": DeviceFilePage}})
def list_backups(device_id: int, db: Session = Depends(database.get_db),
                 utente: models.User = Depends(auth.get_current_user)):
    """I file che il lettore ha salvato sul server (le statistiche, le
    impostazioni, il vocabolario di KOReader)."""
    with _v1_errors(device_id=device_id):
        righe = backups_v0.list_device_backups(device_id, db=db, current_user=utente)
    return _pagina([_file(f) for f in righe])


@router.get("/{device_id:int}/backups/download", response_class=FileResponse,
            responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}})
def download_backups(device_id: int, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user_flexible)):
    """Tutti i backup del lettore in uno zip. Accetta anche il token per i
    link in `?token=` (si apre da un link del browser)."""
    with _v1_errors(device_id=device_id):
        return backups_v0.download_device_backups(device_id, db=db, current_user=utente)


@router.post("/{device_id:int}/restore-request/confirm", responses={200: {"model": RestoreRequestConfirmed}})
def confirm_restore_request(device_id: int, payload: RestoreConfirmRequest, db: Session = Depends(database.get_db),
                            utente: models.User = Depends(auth.get_current_user)):
    """
    La seconda delle tre conferme di un ripristino: la richiesta l'ha aperta
    il lettore, la persona la conferma qui, il lettore la applica alla
    prossima sincronizzazione.
    """
    with _v1_errors(device_id=device_id, request_id=payload.request_id):
        diagnostics_v0.confirm_device_restore_request(device_id, {"request_id": payload.request_id},
                                                      db=db, current_user=utente)
    riga = db.get(models.DeviceRestoreRequest, payload.request_id)
    return {"device_id": device_id,
            "restore_request": _richiesta_di_ripristino(shared_v0._serialize_restore_request(db, riga))}


@router.delete("/{device_id:int}/restore-request", responses={200: {"model": RestoreRequestCancelled}})
def cancel_restore_request(device_id: int, db: Session = Depends(database.get_db),
                           utente: models.User = Depends(auth.get_current_user)):
    """Annulla la richiesta di ripristino aperta per questo lettore."""
    _mio(db, utente, device_id)
    aperta = shared_v0._get_open_restore_request(db, device_id)
    aperta_id = aperta.id if aperta is not None else None
    with _v1_errors(device_id=device_id):
        diagnostics_v0.cancel_device_restore_request(device_id, db=db, current_user=utente)
    return {"device_id": device_id, "restore_request_id": aperta_id}


# ── La diagnostica e l'inventario ────────────────────────────────────────

@router.get("/{device_id:int}/diagnostics", responses={200: {"model": DeviceFilePage}})
def list_diagnostics(device_id: int, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """I registri di diagnostica (il `crash.log` di KOReader ripulito) che il
    lettore ha mandato, dal piu' recente."""
    with _v1_errors(device_id=device_id):
        righe = diagnostics_v0.list_device_diagnostics(device_id, db=db, current_user=utente)
    return _pagina([_file(f) for f in righe])


@router.get("/{device_id:int}/diagnostics/{filename}", response_class=Response,
            responses={200: {"content": {"text/plain": {"schema": {"type": "string"}}}}})
def read_diagnostic(device_id: int, filename: str, db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Un registro, come testo da leggere nel browser. Solo con l'intestazione:
    `?token=` non vale, da S5 (P2).

    Il nome passa dal filtro di services/operations (`_SAFE_BACKUP_FILENAME`:
    lettere, cifre, `_`, `.`, `-`): un nome con `/` o `\\` non arriva mai al
    disco, e `..` da solo e' una cartella, non un file, quindi risponde 404.
    """
    with _v1_errors(device_id=device_id, filename=filename):
        return diagnostics_v0.read_device_diagnostic(device_id, filename, db=db, current_user=utente)


def _file_dell_inventario(r: dict) -> dict:
    return {"local_path": r["local_path"], "format": r["format"], "file_hash": r["file_hash"],
            "size_bytes": r["size_bytes"], "percent_finished": r["percent_finished"],
            "reading_status": r["stato_lettura"], "status_modified": r["stato_modificato"],
            "highlights_count": r["annotazioni"], "pages": r["pagine"],
            "last_position": r["ultima_posizione"], "seen_at": _z(r["visto_il"]),
            "live_fingerprint": bool(r.get("impronta_viva"))}


def _valore(t) -> dict:
    """La tupla di `inventario_dispositivo.valore_di_lettura`, coi nomi."""
    return {"live_fingerprint": bool(t[0]), "highlights_count": t[1],
            "percent_finished": float(t[2]), "size_bytes": t[3]}


@router.get("/{device_id:int}/inventory", responses={200: {"model": DeviceInventory}})
def inventory(device_id: int, db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user)):
    """
    L'inventario della cartella dei libri del lettore (l'ultimo che ha
    mandato), confrontato adesso con quello che il server sa: i libri in
    piu' copie con quella da tenere, i gruppi da guardare, i file non
    riconosciuti e quelli fra loro con note da salvare. Non propone e non
    cancella niente sul lettore.
    """
    with _v1_errors(device_id=device_id):
        esito = diagnostics_v0.inventario_del_dispositivo(device_id, db=db, current_user=utente)
    r = esito["riassunto"]
    return {
        "updated_at": _z(esito["aggiornato_il"]),
        "summary": {"files_read": r["file_letti"], "recognized": r["riconosciuti"],
                    "books_in_multiple_copies": r["libri_in_piu_copie"], "extra_copies": r["copie_in_eccesso"],
                    "unknown": r["sconosciuti"], "to_save": r["da_salvare"], "to_review": r["da_guardare"]},
        "duplicates": [{"library_slug": g["library"], "book_id": g["calibre_book_id"], "format": g["format"],
                        "keep": _file_dell_inventario(g["tenere"]),
                        "discard": [_file_dell_inventario(x) for x in g["scartare"]],
                        "kept_reading": _valore(g["lettura_tenuta"]),
                        "discarded_reading": _valore(g["lettura_scartata"])}
                       for g in esito["doppioni"]],
        "to_review": [{"library_slug": g["library"], "book_id": g["calibre_book_id"], "format": g["format"],
                       "files": [_file_dell_inventario(x) for x in g["file"]],
                       "suspicious_paths": g["sospetti"]}
                      for g in esito["da_guardare"]],
        "unknown": [_file_dell_inventario(x) for x in esito["sconosciuti"]],
        "to_save": [_file_dell_inventario(x) for x in esito["da_salvare"]],
        "unconverted_copies": _copie_non_convertite(db, device_id),
    }


def _copie_non_convertite(db: Session, device_id: int) -> list:
    """
    Le copie che il lettore non ha potuto convertire alle chiavi v1
    (`device_unconverted_copies`, scritte dall'ack della conversione,
    api/device_sync_v1_keys.py). Il libro e il suo titolo solo se chi
    possiede il lettore lo vede (la regola della conversione,
    `BookVisibility`): di un libro che non vede non si dice nemmeno quale.
    """
    from ..catalog.models import Book
    from .device_sync_v1_keys import BookVisibility
    righe = (db.query(models.DeviceUnconvertedCopy)
             .filter(models.DeviceUnconvertedCopy.device_id == device_id)
             .order_by(models.DeviceUnconvertedCopy.old_key).all())
    if not righe:
        return []
    visibile = BookVisibility(db, db.get(models.Device, device_id))
    ids = {r.book_id for r in righe if r.book_id is not None and visibile(r.book_id)}
    # anche-nel-cestino: il titolo di una copia non convertita si mostra anche se il libro e' nel cestino
    titoli = dict(db.query(Book.id, Book.title).filter(Book.id.in_(ids)).all()) if ids else {}
    return [{"old_key": r.old_key, "reason": r.reason, "path": r.path, "file_hash": r.file_hash,
             "book_id": r.book_id if r.book_id in ids else None,
             "book_title": titoli.get(r.book_id) if r.book_id in ids else None,
             "first_seen_at": istante_z(r.first_seen_at), "last_seen_at": istante_z(r.last_seen_at)}
            for r in righe]


# ── I dizionari ──────────────────────────────────────────────────────────

@router.post("/{device_id:int}/dictionaries", responses={200: {"model": DictionaryQueue}})
def queue_dictionary(device_id: int, payload: DictionaryQueueRequest, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """
    Mette in coda un dizionario per il lettore: lo prendera' alla prossima
    sincronizzazione. Rifiuta una lingua che il server non conosce (404
    `dictionary_not_found`) e un dizionario che il server non ha installato
    (409 `dictionary_not_installed`). Accodarlo due volte non cambia niente.
    """
    with _v1_errors(device_id=device_id, language=payload.language):
        esito = dictionaries_v0.accoda_dizionario_per_dispositivo(
            device_id, {"lang": payload.language}, db=db, current_user=utente)
    return {"device_id": device_id, "queued_dictionaries": esito["dizionari_richiesti"]}


@router.delete("/{device_id:int}/dictionaries/{language}", responses={200: {"model": DictionaryQueue}})
def unqueue_dictionary(device_id: int, language: str, db: Session = Depends(database.get_db),
                       utente: models.User = Depends(auth.get_current_user)):
    """Toglie dalla coda un dizionario non ancora arrivato. Non disinstalla
    niente dal lettore."""
    with _v1_errors(device_id=device_id, language=language):
        esito = dictionaries_v0.annulla_dizionario_per_dispositivo(device_id, language, db=db, current_user=utente)
    return {"device_id": device_id, "queued_dictionaries": esito["dizionari_richiesti"]}
