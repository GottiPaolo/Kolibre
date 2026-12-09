"""
Il registro dei conflitti fra i file del server e le copie sui lettori.

**Perche' esiste** (30/11/2026, piano «metadati nel file EPUB», fase 4).
Kolibre sta per riscrivere i file EPUB del server quando cambiano i
metadati (titolo, autori, serie: cambia solo l'OPF). Un libro gia'
consegnato a un lettore resta, sul lettore, la copia di PRIMA: la sua
impronta (`device_books.delivery_hash`, l'MD5 parziale di KOReader misurato
dal lettore stesso) non e' piu' quella viva del server
(`book_fingerprints`, services/fingerprints.py). Quella differenza e' un CONFLITTO, e qui si
registra: una riga `device_conflicts` per episodio.

**Un'impronta sola** (F3, 08/12/2026). Un conflitto e' un'INFORMAZIONE:
la copia del lettore funziona benissimo, e la riga resta come promemoria
finche' il libro non lascia il lettore (per decisione: «lasciare com'e'»
non e' un'azione). Fino a F3 si poteva anche «sovrascrivere»: il plugin
sostituiva il file tenendo la `.sdr`, e KOReader restava con l'impronta
del file di prima nella sua `.sdr` e nelle statistiche — una pezza, tolta
con tutto quello che le serviva (lo stato `pending_replace`, i `replaces`
dell'handshake, le richieste del file al lettore). Le decisioni rimaste:
  * `remove` — la rimozione di sempre, come dal sito (segue la regola del
    lettore, non e' forzata);
  * `remove_and_resend` — rimozione, e a rimozione confermata il libro
    torna in coda di invio: il lettore riceve il file nuovo, senza la
    lettura vecchia;
  * `retry_rename` — solo per il conflitto «di nome», qui sotto.

**Il testo** (`text`). Dice alla persona se la copia del lettore differisce
solo nei metadati (l'OPF: titolo, autori, serie) o anche nel testo.
Le impronte della copia del lettore si cercano, per la sua impronta di
file, fra le impronte vive e storiche (services/fingerprints.py), e si
confrontano con quelle vive: prima l'impronta dei capitoli (ogni documento
dello spine, services/chapter_fingerprint.py), poi, come ripiego,
l'impronta del testo (`content_fingerprint`, una finestra di testo vicino
all'inizio, services/text_fingerprint.py). Uguali → "same" (solo
metadati); diverse → "different"; copia sconosciuta o senza nessuna delle
due → "unknown". L'ordine e il perche' stanno in `compute_text`.

**Quando si chiude una riga**, da sola:
  * `left_device` — la copia lascia il lettore (riga tolta, rimossa dal
    lettore, rimozione confermata);
  * `device_updated` — il lettore conferma l'impronta viva (dopo un nuovo
    invio);
  * `server_matches_device` — il file del server torna uguale alla copia;
  * `server_file_gone` — il server non ha piu' un'impronta viva del libro
    (eliminato o traslocato: la rimozione dal lettore e' gia' in coda).

**Il conflitto «di nome»** (Q1, cambio dell'id dei libri, 03/12/2026). Un
cambio di nome della copia sul lettore (services/device_moves.py) che il
lettore rifiuta non manda piu' la copia in rimozione: la riga torna
`synced` col nome che ha sul lettore, e qui si apre un conflitto
(`open_name_conflict`). Lo riconosce `name_mismatch`: il nome sul lettore
non e' quello giusto e la copia non sta cambiando nome. Resta aperto anche
a file uguali; si decide con «riprova il cambio di nome», «rimuovi» o
«rimuovi e rimanda».

**Il libro e' `books.id`** (`book_id` sulle righe): fino alla migrazione 30
ogni funzione qui riceveva la coppia (biblioteca, numero di Calibre).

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

from .. import database, models
from ..logging_utils import log_message
from . import fingerprints

#: Gli stati di `device_books` in cui il file e' a bordo.
HOLDING_STATUSES = ("synced", "pending_delete", "delete_declined")
#: Gli stati di un invio non ancora riuscito: il file non e' a bordo.
WAITING_STATUSES = ("pending_send", "send_failed")

#: I valori di `device_conflicts.text`: la copia del lettore ha lo stesso
#: testo del file del server (differiscono solo i metadati), un testo
#: diverso, o non si sa.
TEXT_SAME = "same"
TEXT_DIFFERENT = "different"
TEXT_UNKNOWN = "unknown"

#: Le decisioni. «Riprova il cambio di nome» (`retry_rename`, D10, piano
#: 8.13) vale solo per un conflitto «di nome», ed e' la prima proposta: un
#: problema di nomi non deve mai costare una copia sul lettore.
DECISIONS = ("retry_rename", "remove", "remove_and_resend")


def proposed_actions(db: Session, conflict: models.DeviceConflict, device: Optional[models.Device]) -> list:
    """Le decisioni che si possono prendere su questo conflitto, nell'ordine
    in cui proporle: per un conflitto «di nome» prima «riprova il cambio di
    nome», poi le rimozioni. Le rimozioni mancano su un lettore che non le
    accetta."""
    fuori = []
    if is_name_conflict(db, conflict):
        fuori.append("retry_rename")
    if device is None or device.delete_policy != "never":
        fuori += ["remove", "remove_and_resend"]
    return fuori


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
    arriva come `{}`, e vale la lista vuota. Si registrano tutte, anche
    quelle che il server non usa piu' (`replace_keep_sidecar`, `send_file`
    di un plugin di prima di F3): dicono che plugin c'e' sul lettore.
    """
    if not isinstance(reported, list):
        reported = []
    clean = sorted({str(x) for x in reported if isinstance(x, str) and x})
    device.capabilities = json.dumps(clean)


# ── Impronte ─────────────────────────────────────────────────────────────


def live_hash(db: Session, book_id: Optional[int], fmt: str) -> Optional[fingerprints.Fingerprint]:
    """L'impronta viva del formato (services/fingerprints.py), o None (anche
    per una copia il cui libro non c'e' piu')."""
    if book_id is None:
        return None
    return fingerprints.live(db, book_id, fmt)


def fingerprint_of_hash(db: Session, book_id: Optional[int], fmt: str,
                        file_hash: str) -> Optional[str]:
    """
    L'impronta dei capitoli del file che ha questa impronta di file. Prima
    lo stesso libro, poi qualunque riga con quell'impronta: due file con la
    stessa impronta sono lo stesso file, e hanno gli stessi capitoli. La
    usano `compute_text` (la prima prova del testo) e services/device_moves.py
    («stessi capitoli» nel trasloco).
    """
    return fingerprints.chapter_fingerprint_of(db, book_id, fmt, file_hash)


def content_fingerprint_of_hash(db: Session, book_id: Optional[int], fmt: str,
                                file_hash: str) -> Optional[str]:
    """L'impronta del testo del file che ha questa impronta di file (viva o
    storica; prima lo stesso libro, poi qualunque riga)."""
    return fingerprints.content_fingerprint_of(db, book_id, fmt, file_hash)


def compute_text(db: Session, book_id: int, fmt: str, delivered_hash: Optional[str],
                 live: Optional[fingerprints.Fingerprint]) -> str:
    """
    Il testo della copia del lettore contro quello del file vivo: "same"
    (cambiano solo i metadati), "different", o "unknown". Le prove, in
    quest'ordine:
      1. la stessa impronta di file: e' lo stesso file → "same";
      2. l'impronta dei capitoli, se c'e' su tutte e due le righe: uguale
         → "same", diversa → "different". Viene PRIMA perche' e' la prova
         piu' forte: guarda il contenuto di ogni documento dello spine
         (services/chapter_fingerprint.py), mentre l'impronta del testo e'
         una finestra di qualche migliaio di caratteri vicino all'inizio;
         ed e' anche la piu' presente sulle righe storiche (quelle nate da
         `add_historical` l'impronta del testo spesso non ce l'hanno);
      3. l'impronta del testo, come ripiego: uguale → "same", diversa →
         "different";
      4. nessuna delle due su tutte e due le righe → "unknown".
    La migrazione 34 (`migrations._text_of_conflict`) fa lo stesso in SQL.
    """
    if live is None or not delivered_hash:
        return TEXT_UNKNOWN
    if delivered_hash == live.file_hash:
        return TEXT_SAME
    device_chapters = fingerprint_of_hash(db, book_id, fmt, delivered_hash)
    if live.chapter_fingerprint and device_chapters:
        return TEXT_SAME if live.chapter_fingerprint == device_chapters else TEXT_DIFFERENT
    device_text = content_fingerprint_of_hash(db, book_id, fmt, delivered_hash)
    if live.content_fingerprint and device_text:
        return TEXT_SAME if live.content_fingerprint == device_text else TEXT_DIFFERENT
    return TEXT_UNKNOWN


# ── Il conflitto «di nome» ──────────────────────────────────────────────


def name_mismatch(db: Session, row: Optional[models.DeviceBook]) -> bool:
    """
    La copia e' a bordo col nome sbagliato e NON sta cambiando nome: e' il
    conflitto «di nome» (Q1, 03/12/2026), nato da un cambio di nome che il
    lettore ha rifiutato (services/device_moves.py). Il nome giusto e'
    (cartella della biblioteca del libro, id, formato); quello sul lettore
    sta in `device_key_*`.
    """
    if row is None or row.book_id is None or row.status == "pending_move":
        return False
    if row.device_key_library is None or row.device_key_number is None:
        return False
    from . import book_records
    folder = book_records.library_of(db, row.book_id)
    if folder is None:
        return False
    here = (row.device_key_library, int(row.device_key_number),
            (row.device_key_format or row.format or "").upper())
    return here != (folder, int(row.book_id), (row.format or "").upper())


def open_name_conflict(db: Session, row: models.DeviceBook,
                       now: Optional[datetime] = None) -> models.DeviceConflict:
    """
    Apre (o tiene aperto) il conflitto «di nome» di una copia: il cambio di
    nome non si e' fatto, e la copia resta sul lettore col suo nome. Le
    decisioni possibili sono «riprova il cambio di nome», «rimuovi» e
    «rimuovi e rimanda» (la rimozione usa il nome che la copia ha sul
    lettore). Si chiude da solo quando la copia lascia il lettore o quando
    i due nomi tornano uguali.
    """
    now = now or datetime.utcnow()
    live = live_hash(db, row.book_id, row.format)
    conflict = open_conflict_for(db, row.id)
    text = compute_text(db, row.book_id, row.format, row.delivery_hash, live)
    if conflict is None:
        conflict = models.DeviceConflict(
            device_id=row.device_id, device_book_id=row.id, book_id=row.book_id,
            format=row.format, opened_at=now, delivered_hash=row.delivery_hash,
            server_hash=live.file_hash if live else None, text=text,
        )
        db.add(conflict)
    else:
        conflict.delivered_hash = row.delivery_hash
        conflict.server_hash = live.file_hash if live else conflict.server_hash
        conflict.text = text
    db.flush()
    return conflict


def is_name_conflict(db: Session, conflict: models.DeviceConflict) -> bool:
    """Il conflitto e' «di nome»? (Per gli Interventi e per le decisioni.)"""
    if conflict is None or conflict.closed_at is not None:
        return False
    return name_mismatch(db, db.get(models.DeviceBook, conflict.device_book_id))


# ── Le righe ─────────────────────────────────────────────────────────────


def open_conflict_for(db: Session, device_book_id: int) -> Optional[models.DeviceConflict]:
    return db.query(models.DeviceConflict).filter(
        models.DeviceConflict.device_book_id == device_book_id,
        models.DeviceConflict.closed_at.is_(None),
    ).first()


def close(conflict: models.DeviceConflict, reason: str, now: Optional[datetime] = None) -> None:
    conflict.closed_at = now or datetime.utcnow()
    conflict.close_reason = reason


def evaluate(db: Session, row: Optional[models.DeviceBook], conflict: Optional[models.DeviceConflict],
             live: Optional[fingerprints.Fingerprint], device: Optional[models.Device] = None,
             recompute: bool = True, now: Optional[datetime] = None,
             lookup: bool = True) -> Optional[models.DeviceConflict]:
    """
    Apre, aggiorna o chiude il conflitto di UNA copia. Torna la riga
    aperta, o None. `recompute=False` (l'handshake) non ricalcola il testo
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

    if conflict is not None and name_mismatch(db, row):
        # Il conflitto «di nome» resta aperto anche se i file sono uguali:
        # e' il nome che non torna. Si aggiornano solo le impronte.
        conflict.delivered_hash = row.delivery_hash
        if live is not None:
            conflict.server_hash = live.file_hash
        return conflict

    if live is None:
        if conflict is not None:
            close(conflict, "server_file_gone", now)
        return None
    if not row.delivery_hash:
        # Senza l'impronta della copia non si puo' dire niente.
        return conflict
    if row.delivery_hash == live.file_hash:
        if conflict is not None:
            reason = ("server_matches_device" if conflict.delivered_hash == row.delivery_hash
                      else "device_updated")
            close(conflict, reason, now)
        return None

    if conflict is None:
        conflict = models.DeviceConflict(
            device_id=row.device_id, device_book_id=row.id, book_id=row.book_id,
            format=row.format, opened_at=now,
            delivered_hash=row.delivery_hash, server_hash=live.file_hash,
            text=compute_text(db, row.book_id, row.format, row.delivery_hash, live),
        )
        db.add(conflict)
        db.flush()
        return conflict

    changed = conflict.delivered_hash != row.delivery_hash or conflict.server_hash != live.file_hash
    if changed or recompute:
        conflict.delivered_hash = row.delivery_hash
        conflict.server_hash = live.file_hash
        conflict.text = compute_text(db, row.book_id, row.format, row.delivery_hash, live)
    return conflict


def check_book(db: Session, book_id: int, fmt: str = "EPUB",
               recompute: bool = True) -> dict:
    """
    Rivaluta ogni copia di un libro su ogni lettore: apre, aggiorna o chiude
    le righe e ricalcola il testo. Non fa commit.
    """
    fmt = (fmt or "EPUB").upper()
    now = datetime.utcnow()
    live = live_hash(db, book_id, fmt)
    rows = db.query(models.DeviceBook).filter(
        models.DeviceBook.book_id == book_id,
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
        models.DeviceConflict.book_id == book_id,
        models.DeviceConflict.format == fmt,
        models.DeviceConflict.closed_at.is_(None),
    ).all():
        if conflict.device_book_id not in seen:
            close(conflict, "left_device", now)
    db.flush()
    return {"opened": opened}


def check_device(db: Session, device: models.Device, recompute: bool = False) -> None:
    """
    Rivaluta le copie EPUB di UN lettore (l'handshake). Con `recompute`
    falso ricalcola il testo solo se le impronte sono cambiate. Non fa
    commit.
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
        key = (row.book_id, row.format)
        if key not in lives:
            lives[key] = live_hash(db, *key)
        evaluate(db, row, opens.get(row.id), lives[key], device=device, recompute=recompute, now=now,
                 lookup=False)
    db.flush()


def check_all(db: Session) -> dict:
    """Rivaluta tutto (giro giornaliero e «controlla adesso»). Fa commit."""
    keys = set(db.query(models.DeviceBook.book_id, models.DeviceBook.format).filter(
        models.DeviceBook.format == "EPUB", models.DeviceBook.book_id.isnot(None)).distinct().all())
    keys |= set(db.query(models.DeviceConflict.book_id, models.DeviceConflict.format).filter(
        models.DeviceConflict.closed_at.is_(None)).distinct().all())
    opened = 0
    for book_id, fmt in sorted(keys):
        opened += check_book(db, book_id, fmt)["opened"]
    db.commit()
    still_open = db.query(models.DeviceConflict).filter(models.DeviceConflict.closed_at.is_(None)).count()
    return {"checked": len(keys), "opened": opened, "open": still_open}


def rewrite_listener(book_id: int, fmt: str) -> None:
    """
    La funzione da registrare col riallineatore della fase 3
    (`register_rewrite_listener(rewrite_listener)`): dopo che il file di un
    libro e' stato riscritto, e la sua impronta viva aggiornata. Apre una
    sessione sua e fa commit; un errore qui non deve mai far cadere la
    riscrittura, quindi si logga e basta. Riceve quello che
    services/file_rewrites.py passa a ogni ascoltatore, `(book_id, fmt)`:
    il libro e' il suo id, la cartella non serve.
    """
    db = database.SessionLocal()
    try:
        check_book(db, book_id, fmt or "EPUB")
        db.commit()
    except Exception as exc:
        db.rollback()
        log_message("warning", "devices", f"Conflict check failed for book {book_id}: {exc}")
    finally:
        db.close()


# ── Le decisioni ─────────────────────────────────────────────────────────


class DecisionRefused(Exception):
    """Una decisione che non si puo' prendere su questo conflitto (messaggio
    in inglese: arriva al browser)."""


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

    if action == "retry_rename":
        # La copia torna in `pending_move`: alla prossima Sync il server
        # rimanda il cambio di nome (services/device_moves.py), e il
        # conflitto si chiude. Se il lettore lo rifiuta di nuovo, se ne apre
        # uno nuovo. E' la decisione naturale quando il nome occupato sul
        # lettore si e' liberato.
        if not name_mismatch(db, row):
            raise DecisionRefused("This is not a name conflict: there is no rename to retry")
        row.status = "pending_move"
        row.last_error = None
        conflict.decision = action
        conflict.decided_at = now
        close(conflict, "retry_rename", now)
        return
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
    cambio di nome): si rivaluta senza ricalcolare inutilmente."""
    if (row.format or "").upper() != "EPUB":
        return
    evaluate(db, row, None, live_hash(db, row.book_id, row.format), recompute=False)


def open_conflicts_for_devices(db: Session, device_ids: Iterable[int]) -> list:
    ids = list(device_ids)
    if not ids:
        return []
    return db.query(models.DeviceConflict).filter(
        models.DeviceConflict.device_id.in_(ids),
        models.DeviceConflict.closed_at.is_(None),
    ).order_by(models.DeviceConflict.opened_at, models.DeviceConflict.id).all()
