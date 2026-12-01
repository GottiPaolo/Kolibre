"""
Il file di un libro chiesto dal server al lettore (plugin 1.0.6).

**Perche' esiste** (30/11/2026, piano «metadati nel file EPUB», fase 4,
punto M7). Quando la copia di un libro su un lettore e' diversa dal file
del server, per decidere se si puo' sovrascrivere tenendo la lettura il
server deve sapere se i capitoli sono gli stessi
(services/device_conflicts.py). Di solito lo sa dallo storico delle
impronte; quando non lo sa («unknown»), lo chiede al lettore: la risposta
all'handshake porta `file_requests[]`, e il plugin carica il file grezzo
qui (kolibre_file_updates.lua, answerFileRequests → api:uploadFile).

La rotta (plugin, token di dispositivo, su sync_router):
* POST /api/kolibre/devices/file-requests/{request_id}/upload — il corpo
  e' il file, senza multipart (come /backup e /identify-file).

Le regole:
* si accetta solo per una richiesta APERTA di QUESTO lettore;
* il file scende in un temporaneo a pezzi, con lo stesso tetto degli
  upload dell'ingest (`MAX_UPLOAD_SIZE_BYTES`);
* l'impronta di KOReader del file deve essere quella della copia in
  conflitto (`expected_hash`): se non lo e' si registra e ci si ferma;
* dal file si calcola SOLO l'impronta dei capitoli, che va sulla riga
  dello storico con quell'impronta di file; poi il file si cancella, in
  ogni caso. Il server non tiene mai la copia del lettore.
"""

import os
import tempfile
from datetime import datetime

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ... import models, database, auth
from ...logging_utils import log_message
from ...schemas_risposte import DeviceFileReceived
from ...services import chapter_fingerprint, device_conflicts, koreader_hash

from ._shared import sync_router


def _max_upload_bytes() -> int:
    from ..ingest import MAX_UPLOAD_SIZE_BYTES
    return MAX_UPLOAD_SIZE_BYTES


@sync_router.post(
    "/file-requests/{request_id}/upload",
    responses={200: {"model": DeviceFileReceived}},
)
async def upload_requested_file(
    request_id: int,
    request: Request,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    Riceve il file chiesto in `file_requests[]`, ne calcola l'impronta dei
    capitoli, la registra e butta il file. Risponde `status`:
    `received` (impronta registrata, conflitto rivalutato: `chapters` dice
    com'e' ora) o `unreadable` (non e' un EPUB che si legge). Un file con
    un'impronta diversa da quella attesa e' un 409, e la richiesta si chiude
    come `mismatch`.
    """
    req = db.query(models.DeviceFileRequest).filter(
        models.DeviceFileRequest.id == request_id,
        models.DeviceFileRequest.device_id == current_device.id,
    ).first()
    if req is None:
        raise HTTPException(status_code=404, detail="Unknown file request for this device")
    if req.status != "open":
        raise HTTPException(status_code=409, detail=f"The file request is no longer open ({req.status})")

    limit = _max_upload_bytes()
    suffix = "." + (req.format or "epub").lower()
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp_path = tmp.name
            size = 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(status_code=413, detail="File is too large")
                tmp.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="Empty request body")

        now = datetime.utcnow()
        measured = koreader_hash.partial_md5(tmp_path)
        if measured != req.expected_hash:
            req.status = "mismatch"
            req.answered_at = now
            req.last_error = f"expected {req.expected_hash}, got {measured}"
            db.commit()
            log_message("warning", "devices",
                        f"'{current_device.name}' sent a file for request {req.id} whose fingerprint "
                        f"is not the one of its copy: {req.last_error}")
            raise HTTPException(status_code=409,
                                detail="The file is not the copy the server asked for (fingerprint mismatch)")

        fingerprint = chapter_fingerprint.chapter_fingerprint(tmp_path)
        req.answered_at = now
        if not fingerprint:
            req.status = "unreadable"
            req.last_error = "not a readable EPUB"
            db.commit()
            return {"status": "unreadable", "chapters": None}

        device_conflicts.store_device_fingerprint(db, req, fingerprint)
        req.status = "received"
        db.flush()
        device_conflicts.check_book(db, req.library, req.calibre_book_id, req.format)
        conflict = db.get(models.DeviceConflict, req.conflict_id) if req.conflict_id else None
        db.commit()
        chapters = conflict.chapters if conflict is not None else None
        log_message("info", "devices",
                    f"'{current_device.name}' sent its copy of book {req.calibre_book_id} "
                    f"('{req.library}'): chapters {chapters}")
        return {"status": "received", "chapters": chapters}
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)
