"""
Il corredo comune del pacchetto dei dispositivi.

Qui vivono i tre router su cui gli altri moduli del pacchetto appendono le
loro rotte, e gli attrezzi che servono a piu' di un mestiere. Nessuna rotta
e' definita qui. Il modulo esiste perche' il trasloco del 20/11/2026 (punto
A1 della revisione del 19/11: api/devices.py era un file solo di ~4.300
righe e 61 rotte) ha spaccato il file per mestiere, e quello che dentro un
file unico era semplicemente "sopra" e' rimasto condiviso fra moduli:
spostato qui UNA volta, mai duplicato.

I tre router (ricomposti per main.py da __init__.py):
* `router` — /api/devices, autenticazione col JWT dell'utente: main.py gli
  applica la dipendenza di autenticazione quando lo monta. E' la webapp.
* `device_token_router` — stesso prefisso /api/devices ma col TOKEN DI
  DISPOSITIVO (vedi il commento accanto alla definizione: il plugin
  KOReader un JWT non ce l'ha). main.py lo monta PRIMA di `router`.
* `sync_router` — /api/kolibre/devices, il protocollo di sincronizzazione,
  sempre col token di dispositivo.

Gli attrezzi condivisi, e chi li usa:
* `_SENDABLE_STATUSES` — gli stati di DeviceBook "da mandare": li guardano
  il manifesto del sync, la coda della webapp (management) e la conferma
  legacy; `_SYNC_HISTORY_KEEP` — quante sessioni di storico si tengono
  (le scrive sync, le rilegge management);
* `_get_owned_device` — carica un dispositivo solo se e' dell'utente del
  JWT: un id altrui vale un 404, mai un 403 che ne confermerebbe
  l'esistenza (dictionaries e diagnostics);
* `_get_open_restore_request` / `_serialize_restore_request` — la
  richiesta di ripristino aperta: la mostrano l'elenco dispositivi
  (management) e l'handshake (sync), la gestisce diagnostics;
* `_dizionari_in_coda` — la coda dei dizionari sul dispositivo, letta da
  management, sync e dictionaries;
* `_SAFE_BACKUP_FILENAME` — il filtro sui nomi di file che arrivano dal
  dispositivo, contro i path traversal (flagged_books, backups_stats,
  diagnostics);
* il macchinario delle evidenziazioni (`_parse_koreader_datetime`,
  `_utente_del_dispositivo`, `_migrate_device_highlights_to_new_book`): lo
  usano le annotazioni (annotations) e l'accoppiamento manuale della
  webapp (management). Fino al blocco C6 di F3 qui stavano anche le
  evidenziazioni orfane (`_upsert_orphan_highlight`,
  `_migrate_orphan_highlights`): con N2 le note di un file che Kolibre non
  riconosce restano sul lettore.
"""

import json
import re

from datetime import datetime

from fastapi import APIRouter, HTTPException
from sqlalchemy.orm import Session

from ... import models

from ...services import identita_durevole
from ...services import stardict_service


router = APIRouter(prefix="/api/devices", tags=["devices"])

# KOReader-facing sync protocol, device-token authenticated,
# kept under its own prefix/router since it's a different auth scheme (permanent
# device bearer token) from the rest of /api/devices (human JWT).
sync_router = APIRouter(prefix="/api/kolibre/devices", tags=["koreader-sync"])

# Terzo router, stesso prefisso di `router` ma senza la dipendenza JWT che
# main.py applica a quest'ultimo: raccoglie gli endpoint sotto /api/devices
# che si autenticano con il TOKEN DI DISPOSITIVO invece che con il JWT
# dell'utente. Senza questa separazione avrebbero preteso entrambi, e il
# plugin KOReader (che il JWT non ce l'ha) si sarebbe visto rifiutare anche
# il semplice "prova connessione".
device_token_router = APIRouter(prefix="/api/devices", tags=["devices"])

_SAFE_BACKUP_FILENAME = re.compile(r"^[A-Za-z0-9_.-]+$")


# DeviceBook rows in these statuses are offered to the device in sends[].
_SENDABLE_STATUSES = ("pending_send", "send_failed")


_SYNC_HISTORY_KEEP = 100                             # max history rows per device


def _get_open_restore_request(db: Session, target_device_id: int):
    """Most recent non-'done' DeviceRestoreRequest for this target, or None —
    there is at most one 'alive' request per target by construction (see
    create_device_restore_request, which clears any prior one first)."""
    return (
        db.query(models.DeviceRestoreRequest)
        .filter(
            models.DeviceRestoreRequest.target_device_id == target_device_id,
            models.DeviceRestoreRequest.status != "done",
        )
        .order_by(models.DeviceRestoreRequest.id.desc())
        .first()
    )


def _serialize_restore_request(db: Session, req: models.DeviceRestoreRequest) -> dict:
    source = db.query(models.Device).filter(models.Device.id == req.source_device_id).first()
    return {
        "id": req.id,
        "source_device_id": req.source_device_id,
        "source_device_name": source.name if source else None,
        "status": req.status,
        "requested_at": req.requested_at.strftime('%Y-%m-%d %H:%M:%S') if req.requested_at else None,
        "confirmed_at": req.confirmed_at.strftime('%Y-%m-%d %H:%M:%S') if req.confirmed_at else None,
    }


def _dizionari_in_coda(d: models.Device) -> list:
    """I dizionari che si e' chiesto di mandare a questo lettore.

    Sempre una lista, anche quando la colonna e' NULL o illeggibile: qui,
    al contrario delle patch, non c'e' niente da distinguere fra «non lo so»
    e «nessuno» — in entrambi i casi non c'e' niente da mandare.
    """
    if not d.dizionari_richiesti:
        return []
    try:
        valore = json.loads(d.dizionari_richiesti)
    except (ValueError, TypeError):
        return []
    if not isinstance(valore, list):
        return []
    return [x for x in valore if isinstance(x, str) and x in stardict_service.KNOWN_DICTIONARIES]


def _get_owned_device(db: Session, device_id: int, current_user: models.User) -> models.Device:
    dev = db.query(models.Device).filter(
        models.Device.id == device_id, models.Device.user_id == current_user.id
    ).first()
    if not dev:
        raise HTTPException(status_code=404, detail="Device not found")
    return dev


def _parse_koreader_datetime(value):
    """KOReader's own highlight-creation timestamp (readerannotation.lua
    stamps this once, "%Y-%m-%d %H:%M:%S", never touched again after) — see
    main.lua's own comment on why this is forwarded now. Returns None for
    anything missing/malformed (older plugin builds before this field
    existed, or a genuinely garbled value) so callers can fall back to their
    own "now" default exactly like before this existed."""
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return None


def _istante_della_nota(item):
    """
    Quando e' stata fatta una nota del lettore, in UTC: (istante, vero_utc).

    **Il difetto (25/11/2026).** `datetime` e' l'ora che KOReader scrive nel
    sidecar, ed e' l'ora LOCALE del lettore, senza fuso. Si salvava cosi'
    com'era, cioe' come se fosse UTC: misurato contro le sessioni di lettura
    dello stesso libro, su un Kindle vero 633 note su 659 erano avanti
    esattamente di +1 d'inverno e +2 d'estate (Europe/Rome), mentre il
    KOReader di sviluppo, che gira in UTC, era giusto. Il fuso non lo sa il
    server: lo sa solo il lettore.

    **Adesso** il plugin 1.0.3 manda anche `datetime_utc`, l'istante in
    secondi calcolato sul lettore (`os.time` sull'ora locale, quindi col
    suo fuso e la sua ora legale). Se c'e', vale quello e `vero_utc` e'
    True. Se manca (plugin vecchio) si ricade sull'ora locale di sempre, e
    `vero_utc` e' False: i chiamanti la usano solo per una nota NUOVA, mai
    per riscrivere quella di una nota gia' sul server, che lo script di
    correzione puo' aver gia' sistemato.
    """
    valore = item.get("datetime_utc")
    if isinstance(valore, (int, float)) and not isinstance(valore, bool) and valore > 0:
        try:
            return datetime.utcfromtimestamp(int(valore)), True
        except (OverflowError, OSError, ValueError):
            pass
    return _parse_koreader_datetime(item.get("datetime")), False


def _scegli_fra_le_righe(righe):
    """
    Fra le righe con la stessa chiave: (quella viva, ce_n_e_una_nel_cestino).

    **Una nota cancellata dal sito resta cancellata** (26/11/2026, la regola:
    le note si cancellano solo dal server). Il plugin non tocca mai i
    sidecar, quindi una nota cancellata sul server resta sul lettore, e alla
    prima Sync di quel libro tornava: la ricerca del doppione guardava solo
    le righe fuori dal cestino, non la trovava e la ricreava come riga nuova
    (caso reale: la 1040, cestinata, rinata come 1124). Ora una chiave che
    corrisponde a una riga nel cestino non si ricrea e non si ripristina.
    """
    viva = next((r for r in righe if r.deleted_at is None), None)
    return viva, viva is None and bool(righe)


def _utente_del_dispositivo(db: Session, device_id: int):
    """L'utente a cui appartiene un dispositivo. Serve ai filtri per utente
    delle note, dove l'alternativa era passare l'id dell'utente attraverso
    quattro chiamanti diversi."""
    return db.query(models.Device.user_id).filter(models.Device.id == device_id).scalar()


def _migrate_device_highlights_to_new_book(
    db: Session, current_user: models.User, device_id: int,
    old_library: str, old_calibre_book_id: int, new_library: str, new_calibre_book_id: int,
) -> int:
    """
    Used by the "Accoppia manualmente" action on an already-matched
    DeviceBook row (pair_device_book below) — a re-pairing, not a first-time
    pairing (see _migrate_orphan_highlights for that case, which is a
    different, mutually exclusive scenario: an orphan was never matched to
    any book, a DeviceBook row always already is).

    Deliberately scoped to THIS device's own 'device'-sourced highlights on
    the OLD book — never every Highlight on (old_library, old_calibre_book_id):
    that same book identity may also carry 'web'/'calibre' highlights, or
    'device' highlights pushed by a DIFFERENT device that is correctly
    matched to it, none of which have anything to do with this one device's
    mismatch and must not be dragged along.

    cfi_start/cfi_end/position_status are reset to None — a position
    resolved against the OLD book's EPUB structure is almost certainly wrong
    against the NEW one, so each migrated highlight re-enters the normal
    lazy CFI-resolution batch (annotations.py's list_annotations) instead of
    keeping a stale, silently-wrong deep link.
    """
    rows = db.query(models.Highlight).filter(
        models.Highlight.user_id == current_user.id,
        models.Highlight.library == old_library,
        models.Highlight.calibre_book_id == old_calibre_book_id,
        models.Highlight.source == "device",
        models.Highlight.device_id == device_id,
    ).all()
    for h in rows:
        # A Highlight may already sit at the NEW book identity for the same
        # koreader_pos0 — e.g. re-pairing to a book this same device (or
        # another one) already correctly synced highlights for. Blindly
        # mutating h.library/calibre_book_id in that case would leave two
        # rows sharing an identical (library, calibre_book_id, pos0) — a
        # genuine collision the dedup key elsewhere (push_device_annotations)
        # is supposed to prevent, but a straight re-point bypasses it
        # entirely. Merge into the existing row instead, same pattern
        # _migrate_orphan_highlights already uses for the analogous case.
        collision = None
        if h.koreader_pos0:
            collision = db.query(models.Highlight).filter(
                models.Highlight.id != h.id,
                models.Highlight.library == new_library,
                models.Highlight.calibre_book_id == new_calibre_book_id,
                models.Highlight.koreader_pos0 == h.koreader_pos0,
                models.Highlight.deleted_at.is_(None),
            ).first()
        if collision:
            collision.text = h.text
            collision.comment = collision.comment or h.comment
            collision.color = h.color or collision.color
            collision.chapter = collision.chapter or h.chapter
            collision.koreader_pos1 = collision.koreader_pos1 or h.koreader_pos1
            collision.page = collision.page or h.page
            # Come sopra: la riga `h` se ne va e il suo nome durevole
            # continuerebbe a non significare niente. Da adesso significa la
            # nota sopravvissuta.
            identita_durevole.registra_rimando(db, h.id_durevole, collision.id_durevole)
            db.delete(h)
        else:
            h.library = new_library
            h.calibre_book_id = new_calibre_book_id
            h.cfi_start = None
            h.cfi_end = None
            h.position_status = None
    return len(rows)
