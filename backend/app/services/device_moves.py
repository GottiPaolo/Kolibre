"""
Il nome della copia sul lettore, e i cambi di nome (F2, 30/11/2026; cambio
dell'id dei libri, D5, 03/12/2026).

**Da zero.** Il plugin KOReader tiene un manifesto dei libri che Kolibre gli
ha consegnato, e ogni voce ha un nome nella forma `biblioteca:numero:FORMATO`
(S8: i nomi dei campi del protocollo restano `library` e `calibre_book_id`).
Il nome GIUSTO di una copia e' (cartella della biblioteca del libro,
`books.id`, formato): lo chiamiamo il nome canonico. Il nome che la copia
ha DAVVERO sul lettore sta nella riga `device_books`
(`device_key_library`, `device_key_number`, `device_key_format`), e puo'
essere diverso:
  * dopo la migrazione 30 ogni copia a bordo ha ancora il numero di Calibre
    della 1.x (vedi app/cambio_id.py), e passa in `pending_move`;
  * dopo un trasloco o un accorpamento (F2) la copia resta sul lettore e la
    riga passa al libro di arrivo: il nome sul lettore e' quello di partenza;
  * dopo un accoppiamento a mano a un altro libro.

**La regola, una sola.** Nome sul lettore uguale al canonico: niente da
fare. Diverso, e la copia e' a bordo: stato `pending_move`, e l'handshake
manda una voce `moves[]` dal nome sul lettore al canonico. L'ack «moved»
riporta la riga a `synced` col nome sul lettore = canonico. Libro eliminato
(`book_id` NULL, la chiave esterna e' ON DELETE SET NULL): la rimozione
usa il nome sul lettore.

**L'ordine dei cambi.** Il plugin 1.0.11 applica la lista in due passi
(prima legge, poi riscrive), e per lui l'ordine non conta. Il server la
manda comunque in un ordine che funziona anche un passo alla volta: prima
la fine di ogni catena (A va sul nome di B, B su quello di C: prima C, poi
B, poi A). Un ciclo un passo alla volta non si risolve, e va in fondo nel
suo ordine di id. Un cambio il cui nome di arrivo e' occupato da una copia
che in questo stesso giro va in rimozione si trattiene al giro dopo.

**Un cambio che fallisce non toglie il libro** (Q1, 03/12/2026). Fino ad
allora l'ack «failed» mandava la copia in rimozione: per un problema di
nomi si toglieva dal lettore un libro letto al 40%. Adesso la riga torna
`synced` col suo nome sul lettore, e si apre un conflitto «di nome»
(services/device_conflicts.py): la persona decide se toglierla o toglierla
e rimandarla. La regola vale per i cambi del cambio dell'id e per i
traslochi di F2.

**Quando la copia non resta** nel trasloco, e si toglie come prima: il file
di arrivo e' un altro libro (impronte diverse, o capitoli sconosciuti); la
copia non ha un'impronta registrata; il formato non c'e' nel libro di
arrivo; il lettore ha gia' il libro di arrivo (due copie dello stesso
libro); la copia era gia' in rimozione.

Niente qui fa commit: chi chiama decide.
"""

from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from .. import config, models
from ..calibre.library import CalibreLibrary
from ..logging_utils import log_message
from . import book_records, device_conflicts

#: La capacita' del plugin 1.0.6 (FileUpdates.CAPABILITIES).
CAP_MOVE = "move_identity"

#: Gli stati di una copia che si puo' traslocare: a bordo, e senza una
#: rimozione gia' chiesta (quella resta una rimozione).
MOVABLE_STATUSES = ("synced", "pending_replace", "delete_declined")

#: L'epoca degli id dei libri, mandata nell'handshake e nelle risposte del
#: catalogo del lettore: il plugin 1.0.11, quando la vede cambiare, butta
#: una volta la sua cache delle copertine (era per numero di Calibre).
IDS_EPOCH = "book-ids-2"

#: «Stessi capitoli» tiene la copia sul lettore nel trasloco? SPENTO
#: (01/12/2026: «stesso libro» non e' ancora deciso, domanda D2). Spento, la
#: copia resta solo con la stessa impronta di KOReader (lo stesso file).
MOVE_KEEPS_SAME_CHAPTERS = False

CASE_SAME_FILE = "same_file"
CASE_SAME_CHAPTERS = "same_chapters"
CASE_REMOVED = "removed"


# ── I nomi ───────────────────────────────────────────────────────────────


def canonical_name(db: Session, row: models.DeviceBook, folders: Optional[dict] = None) -> Optional[tuple]:
    """(cartella della biblioteca del libro, books.id, FORMATO), o None se
    la riga non ha piu' un libro. `folders` e' una cache {book_id: cartella}."""
    if row.book_id is None:
        return None
    if folders is not None and row.book_id in folders:
        folder = folders[row.book_id]
    else:
        folder = book_records.library_of(db, row.book_id)
        if folders is not None:
            folders[row.book_id] = folder
    if folder is None:
        return None
    return (folder, row.book_id, (row.format or "").upper())


def stored_name(row: models.DeviceBook) -> Optional[tuple]:
    """Il nome scritto sulla riga, o None (la copia non e' ancora a bordo)."""
    if row.device_key_library is None or row.device_key_number is None:
        return None
    return (row.device_key_library, row.device_key_number,
            (row.device_key_format or row.format or "").upper())


def device_name(db: Session, row: models.DeviceBook, folders: Optional[dict] = None) -> Optional[tuple]:
    """Il nome che la copia ha sul lettore: quello scritto sulla riga, o, se
    manca, il canonico (una riga nata prima che il nome si scrivesse)."""
    return stored_name(row) or canonical_name(db, row, folders)


def name_after_sync(db: Session, row: models.DeviceBook, folders: Optional[dict] = None) -> Optional[tuple]:
    """Il nome che la copia avra' alla fine di questo giro: il canonico per
    una copia che sta cambiando nome, quello sul lettore per le altre. E'
    la chiave delle mappe che l'handshake manda accanto al manifesto."""
    if row.status == "pending_move":
        return canonical_name(db, row, folders) or stored_name(row)
    return device_name(db, row, folders)


def set_device_name(row: models.DeviceBook, name: Optional[tuple]) -> None:
    if name is None:
        row.device_key_library = row.device_key_number = row.device_key_format = None
    else:
        row.device_key_library, row.device_key_number, row.device_key_format = (
            name[0], int(name[1]), (name[2] or "").upper())


def key_of(name: tuple) -> str:
    """La chiave del manifesto del plugin: `biblioteca:numero:FORMATO`."""
    return "%s:%s:%s" % (name[0], name[1], (name[2] or "").upper())


def wire(name: tuple) -> dict:
    """Un nome nei campi del protocollo (S8)."""
    return {"library": name[0], "calibre_book_id": name[1], "format": name[2]}


def mark_renames(db: Session, device_id: Optional[int] = None,
                 book_ids: Optional[Iterable[int]] = None) -> int:
    """
    Le copie `synced` il cui nome sul lettore non e' il canonico passano in
    `pending_move`. Una copia con un conflitto aperto si lascia stare: e'
    il caso del cambio fallito (il conflitto «di nome»), che decide la
    persona. Gli altri stati non si toccano qui: una sostituzione o una
    rimozione in corso finiscono prima, e la migrazione 30 ha gia' fatto le
    sue. Torna quante righe sono cambiate.
    """
    q = db.query(models.DeviceBook).filter(
        models.DeviceBook.status == "synced",
        models.DeviceBook.book_id.isnot(None),
        models.DeviceBook.device_key_library.isnot(None),
    )
    if device_id is not None:
        q = q.filter(models.DeviceBook.device_id == device_id)
    if book_ids is not None:
        ids = [int(b) for b in book_ids]
        if not ids:
            return 0
        q = q.filter(models.DeviceBook.book_id.in_(ids))
    rows = q.all()
    if not rows:
        return 0
    folders = book_records.libraries_of(db, [r.book_id for r in rows])
    open_rows = {i for (i,) in db.query(models.DeviceConflict.device_book_id).filter(
        models.DeviceConflict.device_book_id.in_([r.id for r in rows]),
        models.DeviceConflict.closed_at.is_(None)).all()}
    changed = 0
    for row in rows:
        canon = canonical_name(db, row, folders)
        if canon is None or stored_name(row) == canon or row.id in open_rows:
            continue
        row.status = "pending_move"
        row.last_error = None
        changed += 1
    if changed:
        db.flush()
    return changed


def pending_count(db: Session, device_id: int) -> int:
    """Quanti cambi di nome aspetta il lettore (M3)."""
    return db.query(models.DeviceBook.id).filter(
        models.DeviceBook.device_id == device_id,
        models.DeviceBook.status == "pending_move",
    ).count()


# ── Il trasloco (F2) ────────────────────────────────────────────────────


def _target_values(db: Session, target_book_id: Optional[int], fmt: str, planned: Optional[dict] = None):
    """(impronta, impronta dei capitoli) del file di arrivo in quel formato,
    o None. `planned` vale per una copia che non esiste ancora (l'anteprima
    di «Copia ed elimina», o i formati che D1 sta per aggiungere a un libro
    che c'e' gia'): {formato: (impronta, capitoli)}; per gli altri formati
    valgono quelli vivi del libro di arrivo."""
    if planned is not None and fmt in planned:
        return planned[fmt]
    if target_book_id is None:
        return None
    live = device_conflicts.live_hash(db, target_book_id, fmt)
    return (live.file_hash, live.chapter_fingerprint) if live else None


def classify(db: Session, row: models.DeviceBook, device: Optional[models.Device],
             target_book_id: Optional[int], planned: Optional[dict] = None) -> tuple:
    """
    Che cosa succede a questa copia se il suo libro diventa
    `target_book_id` (None: un libro che non esiste ancora, l'anteprima di
    «Copia ed elimina»). Torna (caso, motivo): `same_file` /
    `same_chapters` (la copia resta, cambia nome), o `removed` col motivo
    in inglese corto (`not_capable`, `already_removing`, `format_missing`,
    `unknown_file`, `different_file`, `already_on_device`).
    """
    fmt = (row.format or "").upper()
    if device is None or CAP_MOVE not in device_conflicts.capabilities_of(device):
        return CASE_REMOVED, "not_capable"
    if row.status not in MOVABLE_STATUSES:
        return CASE_REMOVED, "already_removing"
    values = _target_values(db, target_book_id, fmt, planned)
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
        mine = device_conflicts.fingerprint_of_hash(db, row.book_id, fmt, row.delivery_hash)
        if not mine or not target_chapters or mine != target_chapters:
            return CASE_REMOVED, "different_file"
        case = CASE_SAME_CHAPTERS
    if target_book_id is not None:
        gia = db.query(models.DeviceBook.id).filter(
            models.DeviceBook.device_id == row.device_id,
            models.DeviceBook.book_id == target_book_id,
            models.DeviceBook.format == fmt,
            models.DeviceBook.id != row.id,
        ).first()
        if gia:
            return CASE_REMOVED, "already_on_device"
    return case, None


def plan_for_release(db: Session, book_id: int, target_book_id: int) -> list:
    """
    Le copie del libro che il lettore puo' tenere col nome nuovo: passano al
    libro di arrivo in `pending_move`, col nome sul lettore che resta quello
    di partenza, e le torna. Va chiamata da `book_records.release_book`
    PRIMA che le impronte del libro di partenza si cancellino (l'impronta
    dei capitoli della copia si cerca li').
    """
    now = datetime.utcnow()
    moved = []
    devices = {}
    folders = {}
    rows = db.query(models.DeviceBook).filter(models.DeviceBook.book_id == book_id).all()
    for row in rows:
        device = devices.setdefault(row.device_id, db.get(models.Device, row.device_id))
        case, _reason = classify(db, row, device, target_book_id)
        if case == CASE_REMOVED:
            continue
        conflict = device_conflicts.open_conflict_for(db, row.id)
        if conflict is not None:
            # Il confronto era col file di partenza, che sparisce: si
            # rivaluta col file di arrivo quando il lettore conferma.
            device_conflicts.close(conflict, "moved", now)
        # Il nome sul lettore resta quello che e': e' da li' che parte il
        # cambio.
        set_device_name(row, device_name(db, row, folders))
        row.book_id = target_book_id
        row.status = "pending_move"
        row.last_error = None
        row.removal_forced = False
        # La riga deve esistere davvero col libro nuovo prima delle UPDATE in
        # blocco di release_book: la sessione non ha l'autoflush, e senza
        # questo la rimozione di massa ripescherebbe la riga.
        db.flush()
        moved.append(row)
    return moved


def conflict_on_failure(db: Session, row: models.DeviceBook, error: Optional[str] = None,
                        now: Optional[datetime] = None) -> None:
    """
    Il cambio di nome non si e' fatto (ack «failed»): la copia resta sul
    lettore col suo nome, la riga torna `synced`, e si apre il conflitto «di
    nome» (Q1). Non va MAI in rimozione da qui.
    """
    if row.status != "pending_move":
        return
    row.status = "synced"
    row.last_error = (str(error)[:500] if error else "rename failed (no detail from the plugin)")
    db.flush()
    device_conflicts.open_name_conflict(db, row, now=now)


# ── Il protocollo col lettore ───────────────────────────────────────────


def _order(entries: list) -> list:
    """
    I cambi in un ordine che funziona anche uno alla volta: un cambio va
    DOPO quello che libera il suo nome di arrivo (la fine di ogni catena per
    prima). I cicli, che uno alla volta non si risolvono, vanno in fondo in
    ordine di id.
    """
    by_from = {e["_from"]: e for e in entries}
    done, out = set(), []
    # Un cambio aspetta quello il cui nome di partenza e' il suo arrivo.
    waiting_on = {id(e): by_from.get(e["_to"]) for e in entries}
    remaining = sorted(entries, key=lambda e: e["book_id"])
    progressed = True
    while remaining and progressed:
        progressed = False
        still = []
        for e in remaining:
            blocker = waiting_on[id(e)]
            if blocker is None or blocker is e or id(blocker) in done:
                out.append(e)
                done.add(id(e))
                progressed = True
            else:
                still.append(e)
        remaining = still
    # Quello che resta e' in un ciclo (o dietro un ciclo).
    out.extend(remaining)
    return out


def build_moves(db: Session, device: models.Device, removing: Iterable[tuple] = ()) -> list:
    """
    `moves[]` per l'handshake, ordinati (vedi `_order`). `removing` sono i
    nomi che in questo stesso giro vanno in rimozione: un cambio verso uno
    di quelli si trattiene al giro dopo. A un lettore senza `move_identity`
    non si manda niente, e le righe restano in attesa (con M1 non succede:
    la Sync rifiuta i plugin piu' vecchi della 1.0.11).
    """
    rows = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device.id,
        models.DeviceBook.status == "pending_move",
    ).order_by(models.DeviceBook.id).all()
    if not rows or CAP_MOVE not in device_conflicts.capabilities_of(device):
        return []
    folders = book_records.libraries_of(db, [r.book_id for r in rows if r.book_id is not None])
    removing = {tuple(n) for n in removing}
    entries, libraries = [], {}
    for row in rows:
        canon = canonical_name(db, row, folders)
        here = stored_name(row)
        if canon is None:
            continue
        if here is None or here == canon:
            # Niente da rinominare: il nome e' gia' quello giusto.
            set_device_name(row, canon)
            row.status = "synced"
            continue
        if canon in removing:
            continue
        lib = libraries.setdefault(canon[0], CalibreLibrary(config.library_path(canon[0])))
        book = lib.get_book(row.book_id)
        entries.append({
            "book_id": row.id,
            "from": wire(here),
            "to": wire(canon),
            "title": book["title"] if book else None,
            "author": lib.get_book_author(row.book_id),
            "local_path": row.device_path,
            "_from": here, "_to": canon,
        })
    out = _order(entries)
    for e in out:
        del e["_from"], e["_to"]
    return out


def _rename_manifest_key(db: Session, device_id: int, prima: tuple, dopo: tuple) -> None:
    """
    Le chiavi dell'ultimo manifesto (M3 per richiesta, `_shared.stale_device_key`)
    seguono il cambio di nome confermato: via la chiave vecchia, dentro la
    nuova. Senza, dopo la Sync che rinomina il server ricordava i nomi di
    PRIMA, che dopo il cambio dell'id sono gli id di altri libri, e li
    bloccava col 409 «sync first» finche' il plugin non rimandava il
    manifesto intero: una Sync non bastava (trovato da N6, 03/12/2026; il
    plugin pulisce il segno di manifesto da rimandare a fine Sync).
    """
    if prima == dopo or None in prima:
        return
    db.query(models.DeviceManifestKey).filter(
        models.DeviceManifestKey.device_id == device_id,
        models.DeviceManifestKey.library == prima[0],
        models.DeviceManifestKey.number == prima[1],
    ).delete(synchronize_session=False)
    if None in dopo:
        return
    gia = db.query(models.DeviceManifestKey).filter(
        models.DeviceManifestKey.device_id == device_id,
        models.DeviceManifestKey.library == dopo[0],
        models.DeviceManifestKey.number == dopo[1],
    ).first()
    if gia is None:
        db.add(models.DeviceManifestKey(device_id=device_id, library=dopo[0], number=dopo[1]))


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
            # Un ack ripetuto: il cambio e' gia' fatto.
            return row.status == "synced"
        canon = canonical_name(db, row)
        prima = (row.device_key_library, row.device_key_number)
        if canon is not None:
            set_device_name(row, canon)
            _rename_manifest_key(db, device.id, prima, (row.device_key_library, row.device_key_number))
        row.status = "synced"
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
            here = stored_name(row)
            log_message("warning", "sync",
                        f"'{device.name}' could not rename book "
                        f"{key_of(here) if here else row.id} to book {row.book_id}: "
                        f"{item.get('error') or 'no detail from the plugin'} "
                        f"(kept on the device, opened a conflict)")
            conflict_on_failure(db, row, item.get("error"), now)
        return True
    return False


# ── L'anteprima del trasloco ────────────────────────────────────────────


def _planned_copy(db: Session, book_id: int, formats) -> dict:
    """Le impronte di una copia byte per byte del libro (quella che «Copia
    ed elimina» sta per fare): sono quelle vive del libro di partenza."""
    out = {}
    for fmt in formats:
        live = device_conflicts.live_hash(db, book_id, fmt.upper())
        if live:
            out[fmt.upper()] = (live.file_hash, live.chapter_fingerprint)
    return out


def preview(db: Session, book_id: int, target_library: str,
            target_book_id: Optional[int] = None) -> dict:
    """
    Per l'avviso prima di traslocare o accorpare: dove va il libro e che
    cosa succede a ogni sua copia sui lettori. Senza `target_book_id` e' un
    «Copia ed elimina» verso `target_library` (la cartella): se la
    destinazione ha gia' il libro si accorpa su quello (F5), aggiungendogli
    prima i formati che non ha (D1, 01/12/2026: sono copie byte per byte di
    quelli dell'origine), altrimenti nasce una copia identica.
    """
    from . import duplicates

    library = book_records.library_of(db, book_id)
    lib = CalibreLibrary(config.library_path(library)) if library else None
    formats = [f["format"].upper() for f in ((lib.get_formats(book_id) if lib else None) or [])]
    planned = None
    if target_book_id is None:
        files = {fmt: lib.get_format_file_path(book_id, fmt) for fmt in formats}
        gia = duplicates.gia_nella_biblioteca(db, target_library, files)
        if gia:
            target_lib = CalibreLibrary(config.library_path(target_library))
            missing = [fmt for fmt, path in files.items()
                       if path and not target_lib.get_format_file_path(gia["book_id"], fmt)]
            if missing:
                planned = _planned_copy(db, book_id, missing)
            target = gia["book_id"]
            kind = "existing"
        else:
            target = None
            planned = _planned_copy(db, book_id, formats)
            kind = "new_copy"
    else:
        target = int(target_book_id)
        kind = "existing"

    out = []
    rows = (
        db.query(models.DeviceBook, models.Device)
        .join(models.Device, models.Device.id == models.DeviceBook.device_id)
        .filter(models.DeviceBook.book_id == book_id,
                models.DeviceBook.status.in_(device_conflicts.HOLDING_STATUSES))
        .order_by(models.Device.name, models.DeviceBook.format)
        .all()
    )
    for row, device in rows:
        case, reason = classify(db, row, device, target, planned)
        out.append({"device_id": device.id, "device_name": device.name, "format": row.format,
                    "case": case, "reason": reason})
    return {"target": {"kind": kind, "library": target_library, "book_id": target}, "devices": out}
