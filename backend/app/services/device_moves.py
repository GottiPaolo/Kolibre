"""
Il libro cambia nome, la copia sul lettore resta (F2, Paolo 30/11/2026).

**Da zero.** Un libro sta in una biblioteca con un numero: «Il Gattopardo»
e' Sperimentazione n.42, e sul Kindle la sua copia si chiama
`sperimentazione:42:EPUB` nel manifesto del plugin — ed e' letta al 40%,
con note e statistiche nella sua `.sdr`. Tre operazioni del server fanno
sparire quel numero lasciando il libro: «Copia ed elimina» verso un'altra
biblioteca (diventa Archivio n.900), l'accorpamento dei doppioni e
l'accorpamento sul libro gia' presente nella destinazione (F5). Fino a ieri
la copia del lettore andava in rimozione e il libro, rimandato, ripartiva da
una `.sdr` vuota.

**Che cosa cambia.** Se il file di arrivo e' lo stesso della copia del
lettore — stessa impronta di KOReader, oppure stessi capitoli (i metadati
scritti nel file cambiano solo l'OPF) — il server dice al lettore
«`sperimentazione:42:EPUB` adesso si chiama `archivio:900:EPUB`» (`moves[]`
nell'handshake) invece di toglierla. Il plugin rinomina la voce del
manifesto; il file e la `.sdr` restano dove sono (decisione di Paolo: la
strada piu' semplice; il file cambiera' posto, se deve, alla prossima
sovrascrittura). Con capitoli uguali e byte diversi la copia diventa un
conflitto «capitoli uguali» (services/device_conflicts.py), sovrascrivibile
dopo tenendo la lettura.

**Quando no**, e si toglie come prima: il lettore non ha dichiarato
`move_identity` (plugin piu' vecchio della 1.0.6); il file di arrivo e' un
altro libro (impronte e capitoli diversi, o capitoli sconosciuti); la copia
non ha un'impronta registrata; il formato non c'e' nel libro di arrivo; il
lettore ha gia' il libro di arrivo (due copie dello stesso libro); la copia
era gia' in rimozione.

**La riga.** Si ripunta subito la riga `device_books` all'identita' nuova
(stato `pending_move`, quella vecchia in `move_from_*`): una riga sola per
copia, nessun buco in cui il libro di arrivo non risulta sul lettore, e il
vincolo di unicita' `(device_id, library, calibre_book_id, format)` si
controlla una volta sola, qui. L'ack «moved» la rimette `synced`; l'ack
«failed» (o un lettore che nel frattempo ha perso la capacita') la riporta
all'identita' vecchia in `pending_delete`, cioe' la rimozione di prima.

Niente qui fa commit: chi chiama decide.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from .. import config, models
from ..calibre.library import CalibreLibrary
from ..logging_utils import log_message
from . import device_conflicts

#: La capacita' del plugin 1.0.6 (FileUpdates.CAPABILITIES).
CAP_MOVE = "move_identity"

#: Gli stati di una copia che si puo' traslocare: a bordo, e senza una
#: rimozione gia' chiesta (quella resta una rimozione).
MOVABLE_STATUSES = ("synced", "pending_replace", "delete_declined")

#: «Stessi capitoli» tiene la copia sul lettore nel trasloco? SPENTO (Paolo,
#: 01/12/2026: «stesso libro» non e' ancora deciso, domanda D2; pm ha
#: proposto «stessi capitoli» proprio qui, dove la domanda e' se le note
#: restano valide). Spento, la copia resta solo con la stessa impronta di
#: KOReader (lo stesso file); con capitoli uguali e byte diversi si toglie,
#: come prima di F2. Acceso, diventa un conflitto «capitoli uguali».
MOVE_KEEPS_SAME_CHAPTERS = False

CASE_SAME_FILE = "same_file"
CASE_SAME_CHAPTERS = "same_chapters"
CASE_REMOVED = "removed"


def _target_values(db: Session, target: tuple, fmt: str, planned: Optional[dict] = None):
    """(impronta, impronta dei capitoli) del file di arrivo in quel formato,
    o None. `planned` vale per una copia che non esiste ancora (l'anteprima
    di «Copia ed elimina», o i formati che D1 sta per aggiungere a un libro
    che c'e' gia'): {formato: (impronta, capitoli)}; per gli altri formati
    valgono quelli vivi del libro di arrivo."""
    if planned is not None and fmt in planned:
        return planned[fmt]
    if target[1] is None:
        return None
    live = device_conflicts.live_hash(db, target[0], target[1], fmt)
    return (live.file_hash, live.chapter_fingerprint) if live else None


def classify(db: Session, row: models.DeviceBook, device: Optional[models.Device], target: tuple,
             planned: Optional[dict] = None) -> tuple:
    """
    Che cosa succede a questa copia se il suo libro diventa `target`
    (biblioteca, id). Torna (caso, motivo): `same_file` / `same_chapters`
    (la copia resta, cambia nome), o `removed` col motivo in inglese
    corto (`not_capable`, `already_removing`, `format_missing`,
    `unknown_file`, `different_file`, `already_on_device`).
    """
    fmt = (row.format or "").upper()
    if device is None or CAP_MOVE not in device_conflicts.capabilities_of(device):
        return CASE_REMOVED, "not_capable"
    if row.status not in MOVABLE_STATUSES:
        return CASE_REMOVED, "already_removing"
    values = _target_values(db, target, fmt, planned)
    if not values or not values[0]:
        return CASE_REMOVED, "format_missing"
    if not row.delivery_hash:
        return CASE_REMOVED, "unknown_file"
    target_hash, target_chapters = values
    if row.delivery_hash == target_hash:
        case = CASE_SAME_FILE
    elif not MOVE_KEEPS_SAME_CHAPTERS:
        return CASE_REMOVED, "different_file"
    else:
        mine = device_conflicts.fingerprint_of_hash(
            db, row.library, row.calibre_book_id, fmt, row.delivery_hash)
        if not mine or not target_chapters or mine != target_chapters:
            return CASE_REMOVED, "different_file"
        case = CASE_SAME_CHAPTERS
    if target[1] is not None:
        gia = db.query(models.DeviceBook.id).filter(
            models.DeviceBook.device_id == row.device_id,
            models.DeviceBook.library == target[0],
            models.DeviceBook.calibre_book_id == target[1],
            models.DeviceBook.format == fmt,
            models.DeviceBook.id != row.id,
        ).first()
        if gia:
            return CASE_REMOVED, "already_on_device"
    return case, None


def plan_for_release(db: Session, library: str, calibre_book_id: int, target: tuple) -> list:
    """
    Le copie del libro che il lettore puo' tenere col nome nuovo: le ripunta
    a `target` in `pending_move` e le torna. Va chiamata da
    `book_records.release_book` PRIMA che le impronte del libro di partenza
    si cancellino (l'impronta dei capitoli della copia si cerca li').
    """
    now = datetime.utcnow()
    moved = []
    devices = {}
    rows = db.query(models.DeviceBook).filter(
        models.DeviceBook.library == library,
        models.DeviceBook.calibre_book_id == calibre_book_id,
    ).all()
    for row in rows:
        device = devices.setdefault(row.device_id, db.get(models.Device, row.device_id))
        case, _reason = classify(db, row, device, target)
        if case == CASE_REMOVED:
            continue
        conflict = device_conflicts.open_conflict_for(db, row.id)
        if conflict is not None:
            # Il confronto era col file di partenza, che sparisce: si
            # rivaluta col file di arrivo quando il lettore conferma.
            device_conflicts.close(conflict, "moved", now)
        row.move_from_library = row.library
        row.move_from_calibre_book_id = row.calibre_book_id
        row.move_from_format = row.format
        row.library, row.calibre_book_id = target[0], target[1]
        row.status = "pending_move"
        row.last_error = None
        row.removal_forced = False
        # La riga nuova deve esistere davvero prima delle UPDATE in blocco di
        # release_book: la sessione non ha l'autoflush, e senza questo la
        # rimozione di massa ripescherebbe la riga col nome vecchio.
        db.flush()
        moved.append(row)
    return moved


def fallback_to_removal(db: Session, row: models.DeviceBook, error: Optional[str] = None) -> None:
    """
    Il trasloco non si fa (ack «failed», o lettore senza la capacita'): la
    copia torna al suo nome vecchio e va in rimozione, come prima di F2 —
    secondo la regola del lettore, non forzata. Se nel frattempo e' nata
    un'altra riga col nome vecchio, questa si toglie (il vincolo di unicita'
    non lascia scelta, e il lettore ha gia' la sua riga).
    """
    if row.status != "pending_move" or not row.move_from_library:
        return
    old = (row.move_from_library, row.move_from_calibre_book_id, row.move_from_format or row.format)
    clash = db.query(models.DeviceBook.id).filter(
        models.DeviceBook.device_id == row.device_id,
        models.DeviceBook.library == old[0],
        models.DeviceBook.calibre_book_id == old[1],
        models.DeviceBook.format == old[2],
        models.DeviceBook.id != row.id,
    ).first()
    if clash:
        db.delete(row)
        return
    row.library, row.calibre_book_id, row.format = old
    row.move_from_library = row.move_from_calibre_book_id = row.move_from_format = None
    row.status = "pending_delete"
    row.removal_forced = False
    row.requested_by = row.requested_by or "server"
    row.last_error = (str(error)[:500] if error else None)


def build_moves(db: Session, device: models.Device) -> list:
    """`moves[]` per l'handshake. A un lettore senza `move_identity` non si
    manda niente: le sue righe in `pending_move` (la capacita' persa dopo il
    trasloco) tornano rimozioni, e partono con `removes[]` nello stesso
    giro se chi chiama costruisce le rimozioni dopo."""
    rows = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device.id,
        models.DeviceBook.status == "pending_move",
    ).order_by(models.DeviceBook.id).all()
    if not rows:
        return []
    if CAP_MOVE not in device_conflicts.capabilities_of(device):
        for row in rows:
            fallback_to_removal(db, row, "the device cannot rename a book (plugin 1.0.6 or later)")
        db.flush()
        return []
    out, libraries = [], {}
    for row in rows:
        lib = libraries.setdefault(row.library, CalibreLibrary(config.library_path(row.library)))
        book = lib.get_book(row.calibre_book_id)
        out.append({
            "book_id": row.id,
            "from": {"library": row.move_from_library,
                     "calibre_book_id": row.move_from_calibre_book_id,
                     "format": row.move_from_format or row.format},
            "to": {"library": row.library, "calibre_book_id": row.calibre_book_id,
                   "format": row.format},
            "title": book["title"] if book else None,
            "author": lib.get_book_author(row.calibre_book_id),
            "local_path": row.device_path,
        })
    return out


def apply_move_ack(db: Session, device: models.Device, item: dict, now: Optional[datetime] = None) -> bool:
    """
    Un esito `kind: "move"` dell'ack: `result` = moved | failed. Torna False
    se la voce non e' di questo lettore o non si capisce.
    """
    book_id = item.get("book_id")
    if book_id is None or isinstance(book_id, str):
        return False
    row = db.query(models.DeviceBook).filter(
        models.DeviceBook.id == book_id,
        models.DeviceBook.device_id == device.id,
    ).first()
    if row is None:
        return False
    result = item.get("result")
    if result == "moved":
        if row.status != "pending_move":
            # Un ack ripetuto: il trasloco e' gia' fatto.
            return row.status == "synced"
        row.status = "synced"
        row.move_from_library = row.move_from_calibre_book_id = row.move_from_format = None
        row.last_error = None
        row.synced_at = now or datetime.utcnow()
        if item.get("path"):
            row.device_path = item["path"]
        if item.get("hash"):
            row.delivery_hash = item["hash"]
        # Con capitoli uguali e byte diversi nasce qui il conflitto
        # «capitoli uguali», sovrascrivibile tenendo la lettura.
        device_conflicts.on_device_report(db, row)
        return True
    if result == "failed":
        if row.status == "pending_move":
            log_message("warning", "sync",
                        f"'{device.name}' could not rename book {row.move_from_library}:"
                        f"{row.move_from_calibre_book_id} to {row.library}:{row.calibre_book_id}: "
                        f"{item.get('error') or 'no detail from the plugin'} (removing it instead)")
            fallback_to_removal(db, row, item.get("error") or "move failed (no detail from the plugin)")
        return True
    return False


def _planned_copy(db: Session, library: str, calibre_book_id: int, formats) -> dict:
    """Le impronte di una copia byte per byte del libro (quella che «Copia
    ed elimina» sta per fare): sono quelle vive del libro di partenza."""
    out = {}
    for fmt in formats:
        live = device_conflicts.live_hash(db, library, calibre_book_id, fmt.upper())
        if live:
            out[fmt.upper()] = (live.file_hash, live.chapter_fingerprint)
    return out


def preview(db: Session, library: str, calibre_book_id: int, target_library: str,
            target_book_id: Optional[int] = None) -> dict:
    """
    Per l'avviso prima di traslocare o accorpare: dove va il libro e che
    cosa succede a ogni sua copia sui lettori. Senza `target_book_id` e' un
    «Copia ed elimina» verso `target_library`: se la destinazione ha gia' il
    libro si accorpa su quello (F5), aggiungendogli prima i formati che non
    ha (D1, Paolo 01/12/2026: sono copie byte per byte di quelli
    dell'origine), altrimenti nasce una copia identica.
    """
    from . import duplicates

    lib = CalibreLibrary(config.library_path(library))
    formats = [f["format"].upper() for f in (lib.get_formats(calibre_book_id) or [])]
    planned = None
    if target_book_id is None:
        files = {fmt: lib.get_format_file_path(calibre_book_id, fmt) for fmt in formats}
        gia = duplicates.gia_nella_biblioteca(db, target_library, files)
        if gia:
            target_lib = CalibreLibrary(config.library_path(target_library))
            missing = [fmt for fmt, path in files.items()
                       if path and not target_lib.get_format_file_path(gia["book_id"], fmt)]
            if missing:
                planned = {fmt: v for fmt, v in _planned_copy(db, library, calibre_book_id, missing).items()}
            target = (target_library, gia["book_id"])
            kind = "existing"
        else:
            target = (target_library, None)
            planned = _planned_copy(db, library, calibre_book_id, formats)
            kind = "new_copy"
    else:
        target = (target_library, int(target_book_id))
        kind = "existing"

    out = []
    rows = (
        db.query(models.DeviceBook, models.Device)
        .join(models.Device, models.Device.id == models.DeviceBook.device_id)
        .filter(models.DeviceBook.library == library,
                models.DeviceBook.calibre_book_id == calibre_book_id,
                models.DeviceBook.status.in_(device_conflicts.HOLDING_STATUSES))
        .order_by(models.Device.name, models.DeviceBook.format)
        .all()
    )
    for row, device in rows:
        case, reason = classify(db, row, device, target, planned)
        out.append({"device_id": device.id, "device_name": device.name, "format": row.format,
                    "case": case, "reason": reason})
    return {"target": {"kind": kind, "library": target[0], "book_id": target[1]}, "devices": out}
