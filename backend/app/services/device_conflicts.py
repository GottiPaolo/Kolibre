"""
Il registro dei conflitti fra i file del server e le copie sui lettori.

**Perche' esiste** (30/11/2026, piano «metadati nel file EPUB», fase 4).
Kolibre sta per riscrivere i file EPUB del server quando cambiano i
metadati (titolo, autori, serie: cambia solo l'OPF). Un libro gia'
consegnato a un lettore resta, sul lettore, la copia di PRIMA: la sua
impronta (`device_books.delivery_hash`, l'MD5 parziale di KOReader misurato
dal lettore stesso) non e' piu' quella viva del server
(`book_hashes.file_hash`). Quella differenza e' un CONFLITTO, e qui si
registra: una riga `device_conflicts` per episodio.

**Che cosa si puo' fare di un conflitto.** Niente, per difetto: la copia
del lettore funziona benissimo, e la riga resta come promemoria finche' il
libro non lascia il lettore (decisione di Paolo: «lasciare com'e'» non e'
un'azione). Oppure:
  * `overwrite` — il plugin 1.0.6 sostituisce il file TENENDO la `.sdr`
    (posizione, note, statistiche). Si puo' solo se i capitoli sono gli
    stessi (`chapters = "same"`): le note di KOReader sono ancorate a
    indice del capitolo + percorso dell'elemento + carattere, e con capitoli
    diversi finirebbero altrove. E solo se il lettore ha dichiarato
    `replace_keep_sidecar`;
  * `remove` — la rimozione di sempre, come dal sito (segue la regola del
    lettore, non e' forzata);
  * `remove_and_resend` — rimozione, e a rimozione confermata il libro
    torna in coda di invio: il lettore riceve il file nuovo, senza la
    lettura vecchia.

**I capitoli** (`chapters`). L'impronta dei capitoli della copia del lettore
si cerca, per la sua impronta di file, in `book_hashes` o nello storico
`book_hash_history` (services/chapter_fingerprint.py); si confronta con
quella viva. Uguali → "same"; diverse → "different"; impronta sconosciuta o
senza impronta dei capitoli → "unknown". Una regola in piu': se la persona
ha una nota (non cancellata) dentro il nav dell'EPUB3
(`/body/DocFragment[N]`, N = posto del nav nello spine del file vivo),
allora "different" — l'impronta del nav guarda solo il suo posto, non il
contenuto, e una nota li' potrebbe spostarsi.

**Quando i capitoli sono "unknown"** e il lettore ha dichiarato
`send_file`, il server gli chiede il file (`device_file_requests`, M7):
arriva grezzo, se ne calcola l'impronta dei capitoli, la si registra
sulla riga dello storico con quell'impronta di file, e il file si butta.
Il conflitto si rivaluta da se'.

**Quando si chiude una riga**, da sola:
  * `left_device` — la copia lascia il lettore (riga tolta, rimossa dal
    lettore, rimozione confermata);
  * `device_updated` — il lettore conferma l'impronta viva (dopo una
    sostituzione o un nuovo invio);
  * `server_matches_device` — il file del server torna uguale alla copia;
  * `server_file_gone` — il server non ha piu' un'impronta viva del libro
    (eliminato o traslocato: la rimozione dal lettore e' gia' in coda).

Chi rivaluta: `check_book` (il riallineatore della fase 3 lo chiama dopo
ogni riscrittura, attraverso `rewrite_listener`), `check_all` (ogni giorno
col giro delle statistiche, e a mano dagli Interventi), e l'handshake di
ogni lettore (`check_device`, che solo apre e chiude, senza riaprire i
file). Nessuna funzione qui fa commit, tranne `rewrite_listener`: chi
chiama decide.
"""

import json
from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from .. import config, database, models
from ..calibre.library import CalibreLibrary
from ..logging_utils import log_message
from . import chapter_fingerprint

#: Le capacita' del plugin 1.0.6 (FileUpdates.CAPABILITIES in
#: kolibre_file_updates.lua).
CAP_REPLACE = "replace_keep_sidecar"
CAP_SEND_FILE = "send_file"

#: Gli stati di `device_books` in cui il file e' a bordo.
HOLDING_STATUSES = ("synced", "pending_replace", "pending_delete", "delete_declined")
#: Gli stati di un invio non ancora riuscito: il file non e' a bordo.
WAITING_STATUSES = ("pending_send", "send_failed")

CHAPTERS_SAME = "same"
CHAPTERS_DIFFERENT = "different"
CHAPTERS_UNKNOWN = "unknown"

DECISIONS = ("overwrite", "remove", "remove_and_resend")

#: Quante volte si richiede un file il cui invio e' fallito, prima di
#: smettere (l'ack «failed» del plugin).
MAX_FILE_REQUEST_ATTEMPTS = 3

UPLOAD_URL = "/api/kolibre/devices/file-requests/{id}/upload"


# ── Capacita' del lettore ────────────────────────────────────────────────


def capabilities_of(device: models.Device) -> set:
    """Le capacita' dichiarate dal lettore nell'ultimo handshake v2."""
    try:
        value = json.loads(device.capabilities or "[]")
    except (TypeError, ValueError):
        return set()
    return {x for x in value if isinstance(x, str)} if isinstance(value, list) else set()


def store_capabilities(device: models.Device, reported) -> None:
    """
    Registra le capacita' riportate nell'handshake v2. Un campo assente vuol
    dire plugin precedente alla 1.0.6, cioe' «nessuna»: qui, a differenza
    delle patch, l'assenza e' un'informazione vera. Una tabella Lua vuota
    arriva come `{}`, e vale la lista vuota.
    """
    if not isinstance(reported, list):
        reported = []
    clean = sorted({str(x) for x in reported if isinstance(x, str) and x})
    device.capabilities = json.dumps(clean)


# ── Impronte ─────────────────────────────────────────────────────────────


def live_hash(db: Session, library: str, calibre_book_id: int, fmt: str) -> Optional[models.BookHash]:
    return db.query(models.BookHash).filter(
        models.BookHash.library == library,
        models.BookHash.calibre_book_id == calibre_book_id,
        models.BookHash.format == fmt,
    ).first()


def fingerprint_of_hash(db: Session, library: str, calibre_book_id: int, fmt: str,
                        file_hash: str) -> Optional[str]:
    """
    L'impronta dei capitoli del file che ha questa impronta di file. Prima
    lo stesso libro (riga viva, poi storico dal piu' recente), poi qualunque
    riga con quell'impronta: due file con la stessa impronta sono lo stesso
    file, e hanno gli stessi capitoli.
    """
    if not file_hash:
        return None
    row = db.query(models.BookHash.chapter_fingerprint).filter(
        models.BookHash.library == library, models.BookHash.calibre_book_id == calibre_book_id,
        models.BookHash.format == fmt, models.BookHash.file_hash == file_hash,
        models.BookHash.chapter_fingerprint.isnot(None),
    ).first()
    if row:
        return row[0]
    row = db.query(models.BookHashHistory.chapter_fingerprint).filter(
        models.BookHashHistory.library == library,
        models.BookHashHistory.calibre_book_id == calibre_book_id,
        models.BookHashHistory.format == fmt, models.BookHashHistory.file_hash == file_hash,
        models.BookHashHistory.chapter_fingerprint.isnot(None),
    ).order_by(models.BookHashHistory.recorded_at.desc(), models.BookHashHistory.id.desc()).first()
    if row:
        return row[0]
    row = db.query(models.BookHash.chapter_fingerprint).filter(
        models.BookHash.file_hash == file_hash, models.BookHash.chapter_fingerprint.isnot(None),
    ).first()
    if row:
        return row[0]
    row = db.query(models.BookHashHistory.chapter_fingerprint).filter(
        models.BookHashHistory.file_hash == file_hash,
        models.BookHashHistory.chapter_fingerprint.isnot(None),
    ).order_by(models.BookHashHistory.recorded_at.desc(), models.BookHashHistory.id.desc()).first()
    return row[0] if row else None


def _live_file_path(library: str, calibre_book_id: int, fmt: str) -> Optional[str]:
    try:
        return CalibreLibrary(config.library_path(library)).get_format_file_path(calibre_book_id, fmt)
    except Exception:
        return None


def _note_in_nav(db: Session, user_id: int, library: str, calibre_book_id: int, fmt: str) -> bool:
    """
    La persona ha una nota dentro il nav dell'EPUB3? Il file vivo si apre
    solo se ha almeno una nota con posizione KOReader su quel libro.
    """
    positions = db.query(models.Highlight.koreader_pos0, models.Highlight.koreader_pos1).filter(
        models.Highlight.user_id == user_id,
        models.Highlight.library == library,
        models.Highlight.calibre_book_id == calibre_book_id,
        models.Highlight.deleted_at.is_(None),
    ).all()
    positions = [p for pair in positions for p in pair if p]
    if not positions:
        return False
    path = _live_file_path(library, calibre_book_id, fmt)
    index = chapter_fingerprint.nav_spine_index(path) if path else None
    if not index:
        return False
    # Con la parentesi chiusa: DocFragment[1] non deve prendere DocFragment[10].
    prefix = f"/body/DocFragment[{index}]"
    return any(p.startswith(prefix) for p in positions)


def compute_chapters(db: Session, device: models.Device, library: str, calibre_book_id: int,
                     fmt: str, delivered_hash: str, live: models.BookHash) -> str:
    live_fp = live.chapter_fingerprint if live else None
    device_fp = fingerprint_of_hash(db, library, calibre_book_id, fmt, delivered_hash)
    if not live_fp or not device_fp:
        return CHAPTERS_UNKNOWN
    if live_fp != device_fp:
        return CHAPTERS_DIFFERENT
    if device is not None and _note_in_nav(db, device.user_id, library, calibre_book_id, fmt):
        return CHAPTERS_DIFFERENT
    return CHAPTERS_SAME


# ── Le righe ─────────────────────────────────────────────────────────────


def open_conflict_for(db: Session, device_book_id: int) -> Optional[models.DeviceConflict]:
    return db.query(models.DeviceConflict).filter(
        models.DeviceConflict.device_book_id == device_book_id,
        models.DeviceConflict.closed_at.is_(None),
    ).first()


def close(conflict: models.DeviceConflict, reason: str, now: Optional[datetime] = None) -> None:
    conflict.closed_at = now or datetime.utcnow()
    conflict.close_reason = reason


def _revert_pending_replace(row: Optional[models.DeviceBook], conflict: models.DeviceConflict) -> None:
    """Una sovrascrittura decisa che non si puo' piu' fare torna indietro."""
    if row is not None and row.status == "pending_replace":
        row.status = "synced"
    if conflict.decision == "overwrite":
        conflict.decision = None
        conflict.decided_at = None


def evaluate(db: Session, row: Optional[models.DeviceBook], conflict: Optional[models.DeviceConflict],
             live: Optional[models.BookHash], device: Optional[models.Device] = None,
             recompute: bool = True, now: Optional[datetime] = None,
             lookup: bool = True) -> Optional[models.DeviceConflict]:
    """
    Apre, aggiorna o chiude il conflitto di UNA copia. Torna la riga
    aperta, o None. `recompute=False` (l'handshake) non ricalcola i capitoli
    di una riga gia' aperta se le impronte non sono cambiate. `lookup=False`
    quando chi chiama sa gia' che `conflict` e' la riga aperta (o che non
    ce n'e').
    """
    now = now or datetime.utcnow()
    if row is None:
        if conflict is not None:
            close(conflict, "left_device", now)
        return None
    if (row.format or "").upper() != "EPUB":
        return conflict
    if conflict is None and lookup:
        conflict = open_conflict_for(db, row.id)

    if row.status == "removed_by_device":
        if conflict is not None:
            close(conflict, "left_device", now)
        return None
    if row.status in WAITING_STATUSES:
        # In attesa del nuovo invio deciso col conflitto: la riga resta
        # aperta finche' il lettore non conferma il file nuovo.
        if conflict is not None and conflict.decision != "remove_and_resend":
            close(conflict, "left_device", now)
            return None
        return conflict
    if row.status not in HOLDING_STATUSES:
        return conflict

    if live is None:
        if conflict is not None:
            close(conflict, "server_file_gone", now)
            _revert_pending_replace(row, conflict)
        return None
    if not row.delivery_hash:
        # Senza l'impronta della copia non si puo' dire niente.
        return conflict
    if row.delivery_hash == live.file_hash:
        if conflict is not None:
            reason = ("server_matches_device" if conflict.delivered_hash == row.delivery_hash
                      else "device_updated")
            close(conflict, reason, now)
            if row.status == "pending_replace":
                row.status = "synced"
        return None

    if device is None:
        device = db.get(models.Device, row.device_id)
    if conflict is None:
        conflict = models.DeviceConflict(
            device_id=row.device_id, device_book_id=row.id, library=row.library,
            calibre_book_id=row.calibre_book_id, format=row.format, opened_at=now,
            delivered_hash=row.delivery_hash, server_hash=live.file_hash,
            chapters=compute_chapters(db, device, row.library, row.calibre_book_id, row.format,
                                      row.delivery_hash, live),
        )
        db.add(conflict)
        db.flush()
        return conflict

    changed = conflict.delivered_hash != row.delivery_hash or conflict.server_hash != live.file_hash
    if changed or recompute:
        conflict.delivered_hash = row.delivery_hash
        conflict.server_hash = live.file_hash
        conflict.chapters = compute_chapters(db, device, row.library, row.calibre_book_id,
                                             row.format, row.delivery_hash, live)
    if conflict.chapters != CHAPTERS_SAME and (row.status == "pending_replace" or conflict.decision == "overwrite"):
        _revert_pending_replace(row, conflict)
    return conflict


def check_book(db: Session, library: str, calibre_book_id: int, fmt: str = "EPUB",
               recompute: bool = True) -> dict:
    """
    Rivaluta ogni copia di un libro su ogni lettore: apre, aggiorna o chiude
    le righe e ricalcola i capitoli. Poi chiede i file che servono ai
    lettori che li sanno mandare. Non fa commit.
    """
    fmt = (fmt or "EPUB").upper()
    now = datetime.utcnow()
    live = live_hash(db, library, calibre_book_id, fmt)
    rows = db.query(models.DeviceBook).filter(
        models.DeviceBook.library == library,
        models.DeviceBook.calibre_book_id == calibre_book_id,
        models.DeviceBook.format == fmt,
    ).all()
    seen = {r.id for r in rows}
    devices = {}
    opened = 0
    for row in rows:
        device = devices.setdefault(row.device_id, db.get(models.Device, row.device_id))
        existing = open_conflict_for(db, row.id)
        result = evaluate(db, row, existing, live, device=device, recompute=recompute, now=now,
                          lookup=False)
        if result is not None and existing is None:
            opened += 1
    # Le righe aperte la cui copia non c'e' piu' fra le righe del libro.
    for conflict in db.query(models.DeviceConflict).filter(
        models.DeviceConflict.library == library,
        models.DeviceConflict.calibre_book_id == calibre_book_id,
        models.DeviceConflict.format == fmt,
        models.DeviceConflict.closed_at.is_(None),
    ).all():
        if conflict.device_book_id not in seen:
            close(conflict, "left_device", now)
    db.flush()
    for device in devices.values():
        if device is not None:
            ensure_file_requests(db, device)
    return {"opened": opened}


def check_device(db: Session, device: models.Device, recompute: bool = False) -> None:
    """
    Rivaluta le copie EPUB di UN lettore (l'handshake). Con `recompute`
    falso non riapre i file: ricalcola i capitoli solo se le impronte sono
    cambiate. Non fa commit.
    """
    now = datetime.utcnow()
    rows = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device.id,
        models.DeviceBook.format == "EPUB",
    ).all()
    by_id = {r.id: r for r in rows}
    opens = {c.device_book_id: c for c in db.query(models.DeviceConflict).filter(
        models.DeviceConflict.device_id == device.id,
        models.DeviceConflict.closed_at.is_(None),
    ).all()}
    for book_row_id, conflict in opens.items():
        if book_row_id not in by_id:
            close(conflict, "left_device", now)
    lives = {}
    for row in rows:
        key = (row.library, row.calibre_book_id, row.format)
        if key not in lives:
            lives[key] = live_hash(db, *key)
        evaluate(db, row, opens.get(row.id), lives[key], device=device, recompute=recompute, now=now,
                 lookup=False)
    db.flush()
    ensure_file_requests(db, device)


def check_all(db: Session) -> dict:
    """Rivaluta tutto (giro giornaliero e «controlla adesso»). Fa commit."""
    keys = set(db.query(models.DeviceBook.library, models.DeviceBook.calibre_book_id,
                        models.DeviceBook.format).filter(models.DeviceBook.format == "EPUB").distinct().all())
    keys |= set(db.query(models.DeviceConflict.library, models.DeviceConflict.calibre_book_id,
                         models.DeviceConflict.format).filter(
                             models.DeviceConflict.closed_at.is_(None)).distinct().all())
    opened = 0
    for library, calibre_book_id, fmt in sorted(keys):
        opened += check_book(db, library, calibre_book_id, fmt)["opened"]
    db.commit()
    still_open = db.query(models.DeviceConflict).filter(models.DeviceConflict.closed_at.is_(None)).count()
    return {"checked": len(keys), "opened": opened, "open": still_open}


def rewrite_listener(library: str, calibre_book_id: int, fmt: str) -> None:
    """
    La funzione da registrare col riallineatore della fase 3
    (`register_rewrite_listener(rewrite_listener)`): dopo che il file di un
    libro e' stato riscritto, e la sua impronta viva aggiornata. Apre una
    sessione sua e fa commit; un errore qui non deve mai far cadere la
    riscrittura, quindi si logga e basta.
    """
    db = database.SessionLocal()
    try:
        check_book(db, library, calibre_book_id, fmt or "EPUB")
        db.commit()
    except Exception as exc:
        db.rollback()
        log_message("warning", "devices",
                    f"Conflict check failed for book {calibre_book_id} in '{library}': {exc}")
    finally:
        db.close()


# ── Le decisioni ─────────────────────────────────────────────────────────


class DecisionRefused(Exception):
    """Una decisione che non si puo' prendere su questo conflitto (messaggio
    in inglese: arriva al browser)."""


def can_overwrite(conflict: models.DeviceConflict, device: models.Device) -> bool:
    return conflict.chapters == CHAPTERS_SAME and CAP_REPLACE in capabilities_of(device)


def decide(db: Session, conflict: models.DeviceConflict, action: str,
           now: Optional[datetime] = None) -> None:
    """
    Applica una decisione a un conflitto aperto, o solleva DecisionRefused.
    Non fa commit.
    """
    now = now or datetime.utcnow()
    if action not in DECISIONS:
        raise DecisionRefused(f"Unknown action '{action}'")
    if conflict.closed_at is not None:
        raise DecisionRefused("The conflict is already closed")
    row = db.get(models.DeviceBook, conflict.device_book_id)
    device = db.get(models.Device, conflict.device_id)
    if row is None or row.status not in HOLDING_STATUSES:
        raise DecisionRefused("The book is no longer on this device")

    if action == "overwrite":
        if conflict.chapters != CHAPTERS_SAME:
            raise DecisionRefused(
                "The copy on the device has different or unknown chapters: overwriting it "
                "could move its notes")
        if CAP_REPLACE not in capabilities_of(device):
            raise DecisionRefused(
                "This device cannot replace a file keeping its reading data (plugin 1.0.6 or later)")
        if row.status not in ("synced", "pending_replace"):
            raise DecisionRefused(f"The book is in state '{row.status}' on this device")
        row.status = "pending_replace"
        row.last_error = None
    else:
        if device.delete_policy == "never":
            raise DecisionRefused("This device does not accept removals")
        # La rimozione di sempre, come dal sito: segue la regola del
        # lettore, non e' forzata.
        row.status = "pending_delete"
        row.requested_by = "server"
        row.last_error = None
        row.removal_forced = False
    conflict.decision = action
    conflict.decided_at = now


def clear_decision(conflict: Optional[models.DeviceConflict]) -> None:
    if conflict is not None and conflict.closed_at is None:
        conflict.decision = None
        conflict.decided_at = None


# ── Il protocollo col lettore ───────────────────────────────────────────


def on_removal_confirmed(db: Session, row: models.DeviceBook, now: Optional[datetime] = None) -> bool:
    """
    Il lettore ha confermato la rimozione di questa copia. Se il conflitto
    aveva deciso `remove_and_resend`, la riga torna in coda di invio (e il
    conflitto resta aperto finche' il lettore non conferma il file nuovo):
    torna True e la riga NON va cancellata. Altrimenti chiude il conflitto e
    torna False.
    """
    now = now or datetime.utcnow()
    conflict = open_conflict_for(db, row.id)
    if conflict is not None and conflict.decision == "remove_and_resend":
        row.status = "pending_send"
        row.requested_by = "server"
        row.delivery_hash = None
        row.device_path = None
        row.last_error = None
        row.removed_at = None
        row.removal_forced = False
        return True
    if conflict is not None:
        close(conflict, "left_device", now)
    return False


def on_removal_declined(db: Session, row: models.DeviceBook) -> None:
    """Il lettore ha rifiutato la rimozione: la decisione si azzera, il
    conflitto resta aperto come promemoria."""
    conflict = open_conflict_for(db, row.id)
    if conflict is not None and conflict.decision in ("remove", "remove_and_resend"):
        clear_decision(conflict)


def on_device_report(db: Session, row: models.DeviceBook) -> None:
    """Il lettore ha riportato un'impronta per questa copia (consegna,
    sostituzione): si rivaluta senza riaprire file inutilmente."""
    if (row.format or "").upper() != "EPUB":
        return
    evaluate(db, row, None, live_hash(db, row.library, row.calibre_book_id, row.format),
             recompute=False)


def ensure_file_requests(db: Session, device: models.Device) -> None:
    """
    Le richieste di file per i conflitti «unknown» di un lettore che sa
    mandare i file; e l'annullo di quelle che non servono piu'. Una sola
    richiesta per episodio di conflitto: una richiesta chiusa male
    (impronta diversa, file illeggibile, troppi fallimenti) non si rifa'.
    """
    now = datetime.utcnow()
    for req in db.query(models.DeviceFileRequest).filter(
        models.DeviceFileRequest.device_id == device.id,
        models.DeviceFileRequest.status == "open",
    ).all():
        conflict = db.get(models.DeviceConflict, req.conflict_id) if req.conflict_id else None
        if (conflict is None or conflict.closed_at is not None or conflict.chapters != CHAPTERS_UNKNOWN
                or conflict.delivered_hash != req.expected_hash):
            req.status = "cancelled"
            req.answered_at = now
    if CAP_SEND_FILE not in capabilities_of(device):
        return
    asked = {cid for (cid,) in db.query(models.DeviceFileRequest.conflict_id).filter(
        models.DeviceFileRequest.device_id == device.id,
        models.DeviceFileRequest.status != "cancelled",
    ).all()}
    for conflict in db.query(models.DeviceConflict).filter(
        models.DeviceConflict.device_id == device.id,
        models.DeviceConflict.closed_at.is_(None),
        models.DeviceConflict.chapters == CHAPTERS_UNKNOWN,
    ).all():
        if conflict.id in asked or not conflict.delivered_hash:
            continue
        db.add(models.DeviceFileRequest(
            device_id=device.id, conflict_id=conflict.id, device_book_id=conflict.device_book_id,
            library=conflict.library, calibre_book_id=conflict.calibre_book_id,
            format=conflict.format, expected_hash=conflict.delivered_hash, requested_at=now,
            status="open",
        ))
    db.flush()


def build_file_requests(db: Session, device: models.Device) -> list:
    """`file_requests[]` per l'handshake (solo a chi ha `send_file`)."""
    if CAP_SEND_FILE not in capabilities_of(device):
        return []
    out = []
    for req in db.query(models.DeviceFileRequest).filter(
        models.DeviceFileRequest.device_id == device.id,
        models.DeviceFileRequest.status == "open",
    ).order_by(models.DeviceFileRequest.id).all():
        row = db.get(models.DeviceBook, req.device_book_id) if req.device_book_id else None
        out.append({
            "request_id": req.id,
            "library": req.library,
            "calibre_book_id": req.calibre_book_id,
            "format": req.format,
            "local_path": row.device_path if row else None,
            "upload_url": UPLOAD_URL.format(id=req.id),
        })
    return out


def apply_file_request_ack(db: Session, device: models.Device, item: dict,
                           now: Optional[datetime] = None) -> bool:
    """Un esito `kind: "file_request"` dell'ack. Torna False se la richiesta
    non e' di questo lettore."""
    now = now or datetime.utcnow()
    req = db.query(models.DeviceFileRequest).filter(
        models.DeviceFileRequest.id == item.get("request_id"),
        models.DeviceFileRequest.device_id == device.id,
    ).first()
    if req is None:
        return False
    if req.status != "open":
        # Gia' chiusa (dall'upload, o annullata): l'esito non cambia niente.
        return True
    result = item.get("result")
    if result == "missing":
        req.status = "missing"
        req.answered_at = now
    elif result == "failed":
        req.attempts = (req.attempts or 0) + 1
        req.last_error = str(item.get("error") or "upload failed (no detail from the plugin)")[:500]
        if req.attempts >= MAX_FILE_REQUEST_ATTEMPTS:
            req.status = "failed"
            req.answered_at = now
    # "deferred" (libro aperto) e "sent" (l'upload ha gia' chiuso la
    # richiesta, o se non e' arrivato si richiede al giro dopo): resta aperta.
    return True


def store_device_fingerprint(db: Session, req: models.DeviceFileRequest, fingerprint: str) -> None:
    """
    Registra l'impronta dei capitoli del file mandato dal lettore sulle
    righe che hanno la sua impronta di file per quel libro (viva o
    storico); se non ce n'e' nessuna, nasce una riga di storico.
    """
    touched = 0
    for row in db.query(models.BookHash).filter(
        models.BookHash.library == req.library, models.BookHash.calibre_book_id == req.calibre_book_id,
        models.BookHash.format == req.format, models.BookHash.file_hash == req.expected_hash,
    ).all():
        row.chapter_fingerprint = fingerprint
        touched += 1
    for row in db.query(models.BookHashHistory).filter(
        models.BookHashHistory.library == req.library,
        models.BookHashHistory.calibre_book_id == req.calibre_book_id,
        models.BookHashHistory.format == req.format,
        models.BookHashHistory.file_hash == req.expected_hash,
    ).all():
        row.chapter_fingerprint = fingerprint
        touched += 1
    if not touched:
        db.add(models.BookHashHistory(
            library=req.library, calibre_book_id=req.calibre_book_id, format=req.format,
            file_hash=req.expected_hash, chapter_fingerprint=fingerprint,
        ))
    db.flush()


def open_conflicts_for_devices(db: Session, device_ids: Iterable[int]) -> list:
    ids = list(device_ids)
    if not ids:
        return []
    return db.query(models.DeviceConflict).filter(
        models.DeviceConflict.device_id.in_(ids),
        models.DeviceConflict.closed_at.is_(None),
    ).order_by(models.DeviceConflict.opened_at, models.DeviceConflict.id).all()
