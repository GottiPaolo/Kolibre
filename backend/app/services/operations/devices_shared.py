"""
Il corredo comune dei dispositivi: gli attrezzi usati da piu' mestieri.

Spostato da app/api/devices/_shared.py nella tappa 7a (Strada B): le
funzioni sono le stesse, con la stessa firma e lo stesso corpo. In quel
file erano rimasti i tre router delle rotte vecchie e
`_utente_del_dispositivo`, fino allo stacco della 7a, che lo ha tolto.
`_migrate_device_highlights_to_new_book` e' arrivata dopo, con la gestione
dei dispositivi (gruppo B4), che e' la sola a usarla.
"""

import json
import re

from datetime import datetime
from typing import Optional

from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ... import auth, database, models

from ...services import book_records, device_moves, permessi
from ...services import identita_durevole
from ...services import stardict_service


_SAFE_BACKUP_FILENAME = re.compile(r"^[A-Za-z0-9_.-]+$")


# DeviceBook rows in these statuses are offered to the device in sends[].
_SENDABLE_STATUSES = ("pending_send", "send_failed")


_SYNC_HISTORY_KEEP = 100                             # max history rows per device

#: L'epoca degli id dei libri (services/device_moves.py): va nella risposta
#: all'handshake e in quelle del catalogo del lettore.
IDS_EPOCH = device_moves.IDS_EPOCH

#: Il testo del 409 di M3.
RENAMES_PENDING_DETAIL = (
    "The server changed the book ids: this device asked for a book by a name "
    "that is not up to date. Run a Sync first, then try again.")

#: Gli stati di una copia che non e' (o non e' piu') sul lettore: il suo nome
#: sul lettore non esiste nel manifesto, e non puo' confondere una richiesta.
_NOT_ON_BOARD = _SENDABLE_STATUSES + ("removed_by_device",)


def stale_device_key(db: Session, device_id: int, number: int,
                     library: Optional[str] = None) -> bool:
    """
    M3 per richiesta (cambio dell'id dei libri, D10, 03/12/2026; piano,
    sezione 8.13). Il plugin chiede copertina e scaricamento col nome che la
    copia ha nel SUO manifesto: biblioteca e numero, dove il numero finisce
    nel percorso come `{id}`. Dopo la migrazione 30, o con un conflitto «di
    nome» aperto, quel numero puo' essere l'id di un ALTRO libro: la
    risposta sarebbe la copertina (o il file) sbagliata, in silenzio.

    True se la chiave chiesta — (biblioteca, numero), o il solo numero se la
    biblioteca non c'e' — e' il nome sul lettore (`device_key_*`) di una sua
    copia a bordo il cui nome giusto (cartella del libro, books.id) e'
    diverso; vale qualunque sia lo stato, anche `synced` (il conflitto «di
    nome»); una copia di un libro eliminato non ha un nome giusto, e conta.
    In v1 succede col trasloco: finche' il lettore non rinomina la copia,
    il suo nome e' quello del libro di partenza.
    Tutto il resto passa: il lettore che chiede un libro col nome giusto non
    si ferma per i cambi di nome degli altri.

    **C'era una regola b**, tolta con lo stacco della 7a (15/12/2026): una
    chiave dell'ultimo manifesto (`DeviceManifestKey`) che non fosse il
    nome giusto di nessuna copia. Serviva ai manifesti coi nomi della 1.x,
    dove una voce sconosciuta col numero vecchio indicava un altro libro.
    In v1 il manifesto dice `book_id`, e il server ne ricava la cartella:
    cercato uno stato v1 che la attivasse da sola, non c'e' (un libro mai
    visto diventa una copia all'handshake; uno inesistente non scrive la
    chiave; uno nel cestino la attivava, ma la risposta era 404 lo stesso).
    Le chiavi del manifesto restano: le usa la salvaguardia 1 della
    sessione v1 (api/device_sync_v1_session.py).
    """
    # Una copia col nome sul lettore uguale alla chiave, e un nome giusto
    # diverso.
    q = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device_id,
        models.DeviceBook.device_key_number == number,
        models.DeviceBook.status.notin_(_NOT_ON_BOARD),
    )
    if library:
        q = q.filter(models.DeviceBook.device_key_library == library)
    for row in q.all():
        canon = device_moves.canonical_name(db, row)
        if canon is None or (canon[0], canon[1]) != (row.device_key_library, row.device_key_number):
            return True
    return False


def require_current_key(db: Session, device: Optional[models.Device], number: int,
                        library: Optional[str] = None) -> None:
    """Il 409 «sync first» di `stale_device_key`."""
    if device is not None and stale_device_key(db, device.id, number, library):
        raise HTTPException(status_code=409, detail=RENAMES_PENDING_DETAIL)


def device_key_current(
    id: int,
    request: Request,
    token_header: Optional[str] = Depends(auth.oauth2_scheme_optional),
    token: Optional[str] = Query(None, include_in_schema=False),
    db: Session = Depends(database.get_db),
) -> None:
    """
    La regola come dipendenza delle rotte che rispondono sia a una persona
    sia a un lettore (la copertina, la miniatura e lo scaricamento in
    services/operations/books.py): vale solo quando chi chiama presenta un token di
    dispositivo. Non autentica: l'accesso lo decide la dipendenza della
    rotta. La chiave e' `{id}` del percorso e il `library` che il plugin
    manda nella query (letto dalla richiesta, non dichiarato: per il sito
    le rotte prendono il solo id).
    """
    grezzo = (token_header or token or "").strip()
    if grezzo.startswith("Bearer "):
        grezzo = grezzo[len("Bearer "):].strip()
    if not grezzo.startswith(auth.DEVICE_TOKEN_PREFIX):
        return
    library = (request.query_params.get("library") or "").strip() or None
    require_current_key(db, auth.find_device_by_token(db, grezzo), id, library)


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


# ── Che cosa puo' vedere un lettore (12/12/2026) ──────────────────────────
#
# Un lettore legge quello che legge chi lo possiede, ne' piu' ne' meno: le
# biblioteche visibili al suo proprietario (services/permessi). Fino al
# 12/12/2026 il catalogo del lettore apriva qualunque biblioteca nominata in
# `library`, e un lettore poteva registrare come consegnato, posizionare o
# accoppiare un libro di una biblioteca che il suo proprietario non vede.

def biblioteca_del_lettore(db: Session, device: models.Device, folder) -> bool:
    """
    Vero se il proprietario del lettore puo' leggere la biblioteca.

    **Anche nel cestino** (Q12, Q16): le note e le posizioni che arrivano
    dal lettore su un libro nel cestino, o di una biblioteca nel cestino, si
    tengono, perche' un ripristino le ritrovi. Conta il permesso che la
    persona ha su quella biblioteca, viva o nel cestino.
    """
    if not folder:
        return False
    proprietario = db.get(models.User, device.user_id)
    riga = db.query(models.Library).filter(models.Library.folder_name == folder).first()  # anche-nel-cestino: vedi sopra
    return proprietario is not None and riga is not None and permessi.puo_leggere(db, proprietario, riga)


def libro_del_lettore(db: Session, device: models.Device, book_id) -> bool:
    """Vero se il libro sta in una biblioteca che il proprietario del
    lettore puo' leggere (anche nel cestino, il libro o la biblioteca)."""
    return book_id is not None and biblioteca_del_lettore(
        db, device, book_records.library_of(db, book_id, anche_nel_cestino=True))


# ── Gli autori che un lettore vede (12/12/2026, tappa 4) ──────────────────
#
# Il plugin 1.1.0 chiede la foto di un autore per id
# (`/api/v1/authors/{id}/photo/thumbnail`), e per le cartelle che ha gia'
# sul lettore conosce solo il nome: lo risolve con
# `POST /api/v1/device-sync/authors/resolve`. La regola e' la stessa dei
# libri: un autore lo vede chi possiede il lettore se ha almeno un libro in
# una biblioteca che quella persona puo' leggere (anche nel cestino, come
# `libro_del_lettore`). Un autore che non vede e' come uno che non c'e'.

def _biblioteche_del_lettore(db: Session, device: models.Device) -> list:
    """Gli id delle biblioteche (anche nel cestino) che il proprietario del
    lettore puo' leggere."""
    proprietario = db.get(models.User, device.user_id)
    if proprietario is None:
        return []
    return [riga.id for riga in db.query(models.Library).all()  # anche-nel-cestino: vedi sopra
            if permessi.puo_leggere(db, proprietario, riga)]


#: Le maiuscole che SQLite ignora con NOCASE (la colonna `authors.name`):
#: solo quelle ASCII. Serve a rimettere ogni nome trovato accanto al nome
#: chiesto, che puo' avere le maiuscole diverse.
_NOCASE = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def autori_del_lettore(db: Session, device: models.Device, nomi) -> dict:
    """
    `{nome chiesto: id dell'autore}` per i nomi di autori che il proprietario
    del lettore vede; i nomi sconosciuti o che non vede non ci sono.

    Il confronto e' quello di
    services/author_cards.find_author: il nome senza spazi ai lati, uguale
    a quello del catalogo a meno delle maiuscole ASCII (NOCASE).
    """
    Author = models.CATALOG_MODELS.Author
    BookAuthor = models.CATALOG_MODELS.BookAuthor
    # anche-nel-cestino: un autore resta del lettore anche coi libri nel cestino, come libro_del_lettore (Q12/Q16)
    Book = models.CATALOG_MODELS.Book
    puliti = {}
    for nome in nomi:
        if isinstance(nome, str) and nome.strip():
            puliti.setdefault(nome.strip().translate(_NOCASE), []).append(nome)
    biblioteche = _biblioteche_del_lettore(db, device)
    if not puliti or not biblioteche:
        return {}
    fuori = {}
    cercati = sorted({n.strip() for elenco in puliti.values() for n in elenco})
    for i in range(0, len(cercati), 500):
        # anche-nel-cestino: come libro_del_lettore, i libri nel cestino contano (Q12/Q16)
        righe = (db.query(Author.id, Author.name)
                 .join(BookAuthor, BookAuthor.author_id == Author.id)
                 .join(Book, Book.id == BookAuthor.book_id)
                 .filter(Author.name.in_(cercati[i:i + 500]), Book.library_id.in_(biblioteche))
                 .distinct().all())
        for author_id, nome in righe:
            for chiesto in puliti.get(nome.translate(_NOCASE), []):
                fuori[chiesto] = author_id
    return fuori


def autore_del_lettore(db: Session, device: models.Device, author_id: int) -> bool:
    """Vero se l'autore ha almeno un libro in una biblioteca che il
    proprietario del lettore puo' leggere (anche nel cestino)."""
    BookAuthor = models.CATALOG_MODELS.BookAuthor
    # anche-nel-cestino: un autore resta del lettore anche coi libri nel cestino, come libro_del_lettore (Q12/Q16)
    Book = models.CATALOG_MODELS.Book
    biblioteche = _biblioteche_del_lettore(db, device)
    # anche-nel-cestino: come libro_del_lettore, i libri nel cestino contano (Q12/Q16)
    return bool(biblioteche) and db.query(BookAuthor.book_id).join(Book, Book.id == BookAuthor.book_id).filter(
        BookAuthor.author_id == author_id, Book.library_id.in_(biblioteche)).first() is not None


def _migrate_device_highlights_to_new_book(
    db: Session, current_user: models.User, device_id: int, old_book_id: int, new_book_id: int,
) -> int:
    """
    Used by the "Accoppia manualmente" action on an already-matched
    DeviceBook row (pair_device_book below) — a re-pairing, not a first-time
    pairing (see _migrate_orphan_highlights for that case, which is a
    different, mutually exclusive scenario: an orphan was never matched to
    any book, a DeviceBook row always already is).

    Deliberately scoped to THIS device's own 'device'-sourced highlights on
    the OLD book — never every Highlight on old_book_id (`books.id`):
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
        models.Highlight.book_id == old_book_id,
        models.Highlight.source == "device",
        models.Highlight.device_id == device_id,
    ).all()
    for h in rows:
        # A Highlight may already sit at the NEW book identity for the same
        # koreader_pos0 — e.g. re-pairing to a book this same device (or
        # another one) already correctly synced highlights for. Blindly
        # mutating h.book_id in that case would leave two
        # rows sharing an identical (book_id, pos0) — a
        # genuine collision the dedup key elsewhere (push_device_annotations)
        # is supposed to prevent, but a straight re-point bypasses it
        # entirely. Merge into the existing row instead, same pattern
        # _migrate_orphan_highlights already uses for the analogous case.
        collision = None
        if h.koreader_pos0:
            collision = db.query(models.Highlight).filter(
                models.Highlight.id != h.id,
                models.Highlight.book_id == new_book_id,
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
            h.book_id = new_book_id
            h.cfi_start = None
            h.cfi_end = None
            h.position_status = None
    return len(rows)
