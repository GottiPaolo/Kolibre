"""
Il cestino delle biblioteche (Kolibre 2.0, Q13 b e Q16; piano del 03/12/2026,
risposte di pm dalla stessa data). Migrazione 31.

**Da zero.** Fino a qui eliminare una biblioteca la toglieva subito da
app.db: libri, note, letture e posizioni se ne andavano con la cascata delle
chiavi esterne, la cartella finiva in `_trash_libraries/<cartella>_<data>`
col catalogo scritto in un file, e al suo posto restava una «lapide» (una
cartella vuota con un segno, e una riga in `deleted_library_folders`) per
non farla rinascere. Il ripristino (solo amministratore) rileggeva il file,
ma inventava il nome dalla cartella e perdeva proprietario, permessi,
ordine, note e letture.

**Il disegno**, lo stesso del cestino dei libri (services/book_trash.py)
applicato alla biblioteca intera. Due colonne, non una tabella:
`libraries.deleted_at` e `libraries.deleted_by`. La biblioteca nel cestino
E' la biblioteca: la riga, la cartella (che NON si sposta), i libri, le
note, le letture, i permessi, il proprietario, il nome e l'ordine restano
tutti dove sono. Per il resto del server pero' non c'e': le letture passano
dalla vista `live_libraries` (app/models.py; la prova
`nessuno_legge_libraries_senza_la_vista` cerca chi se ne dimentica). Il nome
e la cartella restano suoi: una biblioteca nuova non li puo' prendere finche'
quella nel cestino c'e' (si ripristina o si cancella per sempre).

**Mettere nel cestino** (`move_to_trash`; il proprietario o il fondatore):
- le copie sui lettori dei suoi libri seguono la strada di un libro nel
  cestino (Q16 = Q12): `pending_delete` forzata, chi le aveva si ricorda in
  `trashed_book_copies`, il lettore manda note e posizione prima di togliere
  il file (le impronte restano e rispondono);
- l'ordine «togli le statistiche dal lettore» (C7) NON parte: toglie righe
  dal `statistics.sqlite3` del lettore, e quello non torna indietro;
- i libri della biblioteca non scadono da soli (Q13): l'orologio dei 30
  giorni del cestino dei libri li salta (book_trash.expired).

**Il ripristino** (`restore`; il proprietario o il fondatore): toglie
`deleted_at` e torna tutto. Le copie che i lettori non hanno ancora tolto
riprendono lo stato di prima; per quelle gia' tolte la risposta elenca libri
e lettori, perche' la finestra proponga di rimandarle. I libri che erano gia'
nel cestino dei libri ci restano, con la loro data.

**La cancellazione per sempre** (`hard_delete`; l'amministratore o il
fondatore), dopo il riepilogo (`deletion_impact`). Database e disco insieme,
come `book_trash.hard_delete`:
  0. le note di tutti i libri si salvano nel file delle note senza libro
     (services/note_senza_libro.py), prima di tutto il resto;
  1. la cartella si SPOSTA, con una rinomina, in
     `LIBRARIES_DIR/.kolibre-in-cancellazione/<id>`: stesso disco della
     cartella delle biblioteche, rinomina atomica. Una biblioteca importata
     per collegamento e' un collegamento: si sposta lui, e del collegamento
     si toglie solo il collegamento, mai la cartella vera;
  2. in UNA transazione gli ordini C7 di tutti i libri, la pulizia delle
     righe che la cascata non tratta nel modo giusto, i libri e la riga
     della biblioteca; se qualcosa fallisce la cartella torna al suo posto;
  3. si cancella la cartella spostata. Se non si riesce, il compito
     giornaliero riprova (`retry_staged_folders`, da book_trash.daily_maintenance).
"""

import os
import shutil
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .. import config, models
from ..catalog.models import Book
from ..istanti import quando
from ..logging_utils import log_message

#: La cartella di passaggio della cancellazione per sempre, dentro la
#: cartella delle biblioteche. Lo stesso nome di quella dei libri
#: (book_trash.STAGING_DIR): comincia con un punto, e nessuna biblioteca la
#: puo' avere come cartella (la porta del catalogo non la trova registrata).
STAGING_DIR = ".kolibre-in-cancellazione"


class NotInTrash(LookupError):
    """La biblioteca non c'e', o non e' nel cestino."""


def _now() -> datetime:
    return datetime.utcnow()


# ── Le righe ──────────────────────────────────────────────────────────────


def live_row(db: Session, folder_name: Optional[str] = None,
             library_id: Optional[int] = None) -> Optional[models.Library]:
    """La riga SCRIVIBILE di una biblioteca viva (per cartella o per id), o
    None. Chi legge e basta usa `models.LiveLibrary`."""
    q = db.query(models.Library).filter(models.Library.deleted_at.is_(None))
    if library_id is not None:
        q = q.filter(models.Library.id == int(library_id))
    elif folder_name is not None:
        q = q.filter(models.Library.folder_name == folder_name)
    else:
        return None
    return q.first()


def add_row(db: Session, **fields) -> models.Library:
    """Una biblioteca nuova (la creazione e l'importazione). Sta qui perche'
    il modello della tabella lo usano solo il cestino e le migrazioni; chi
    chiama ha gia' controllato che nome e cartella siano liberi
    (`holder_of`)."""
    row = models.Library(**fields)
    db.add(row)
    db.flush()
    return row


def trashed_row(db: Session, library_id: int) -> Optional[models.Library]:
    """La riga di una biblioteca nel cestino, o None."""
    return db.query(models.Library).filter(
        models.Library.id == int(library_id), models.Library.deleted_at.isnot(None)).first()


def is_trashed(db: Session, folder_name: str) -> bool:
    """La cartella e' di una biblioteca nel cestino?"""
    return db.query(models.Library.id).filter(
        models.Library.folder_name == folder_name, models.Library.deleted_at.isnot(None)).first() is not None


def holder_of(db: Session, name: str, folder_name: str) -> Optional[models.Library]:
    """La biblioteca, viva o nel cestino, che ha gia' questo nome o questa
    cartella (tutti e due sono unici in `libraries`): chi ne crea una nuova
    deve saperlo prima."""
    return db.query(models.Library).filter(
        (models.Library.folder_name == folder_name) | (models.Library.name == name)).first()


def max_sort_order(db: Session) -> int:
    """Il posto piu' alto nell'ordine, contando anche le biblioteche nel
    cestino: quando tornano riprendono il loro, e una nuova va dopo."""
    from sqlalchemy import func
    return db.query(func.max(models.Library.sort_order)).scalar() or 0


def _book_ids(db: Session, library_id: int, live_only: bool = False) -> list:
    """Gli id dei libri della biblioteca (con quelli nel cestino dei libri,
    salvo `live_only`)."""
    q = db.query(Book.id).filter(Book.library_id == library_id)
    if live_only:
        q = q.filter(Book.deleted_at.is_(None))
    return [r[0] for r in q.order_by(Book.id).all()]


def _forget_cached_list(folder_name: str) -> None:
    from ..calibre.library import dimentica_lista_libri
    dimentica_lista_libri(os.path.join(config.library_path(folder_name), "metadata.db"))


def _usernames(db: Session) -> dict:
    return {u.id: u.username for u in db.query(models.User).all()}


# ── Chi puo' cosa ─────────────────────────────────────────────────────────


def can_restore(user: models.User, library) -> bool:
    """Il proprietario o il fondatore: chi poteva eliminarla la puo' riavere
    (Q13, la stessa regola di permessi.puo_cancellare)."""
    return bool(user.is_founder or (library.owner_id is not None and library.owner_id == user.id))


def can_delete_forever(user: models.User) -> bool:
    """L'amministratore o il fondatore (Q13): e' la sola cancellazione da cui
    non si torna indietro."""
    return bool(user.is_founder or user.is_admin)


# ── Mettere nel cestino ──────────────────────────────────────────────────


def move_to_trash(db: Session, library: models.Library, user_id: Optional[int],
                  now: Optional[datetime] = None) -> dict:
    """
    La biblioteca va nel cestino (vedi il docstring del modulo). Non fa
    commit. Torna {"library", "books", "device_copies", "devices_remembered"}.
    """
    from . import book_trash
    if library.deleted_at is not None:
        raise LookupError(f"Library '{library.folder_name}' is already in the trash")
    now = now or _now()
    library.deleted_at = now
    library.deleted_by = user_id
    copies, remembered = 0, 0
    # I libri gia' nel cestino dei libri hanno gia' mandato via le loro copie
    # e le ricordano: non si toccano.
    for book_id in _book_ids(db, library.id, live_only=True):
        c, r = book_trash.send_copies_away(db, book_id, now)
        copies += c
        remembered += r
    db.flush()
    _forget_cached_list(library.folder_name)
    return {"library": library.folder_name, "books": len(_book_ids(db, library.id)),
            "device_copies": copies, "devices_remembered": remembered}


# ── Il ripristino ─────────────────────────────────────────────────────────


def restore(db: Session, library_id: int) -> dict:
    """
    La biblioteca esce dal cestino, con tutto. Non fa commit.

    Torna {"library", "name", "copies_kept", "devices_that_had_it": [{book_id,
    title, device_id, device_name, format}], "books_expiring"}: le copie
    ancora sul lettore riprendono lo stato di prima; le altre la finestra
    propone di rimandarle.

    `books_expiring`: i libri che erano gia' nel cestino dei libri da piu' di
    TRASH_DAYS giorni. Mentre la biblioteca era nel cestino il compito
    giornaliero li ha saltati (book_trash.expired passa dalla vista dei
    vivi); ora che la biblioteca e' viva li cancella al giro successivo, e
    la finestra lo dice prima, perche' chi ripristina possa rimetterli
    (decisione del 03/12/2026: la data del libro nel cestino resta quella
    in cui ce l'hai messo).
    """
    from . import book_trash
    library = trashed_row(db, library_id)
    if library is None:
        raise NotInTrash(f"Library {library_id} is not in the trash")
    library.deleted_at = None
    library.deleted_by = None
    db.flush()
    kept, to_resend = 0, []
    for book in db.query(Book).filter(Book.library_id == library.id, Book.deleted_at.is_(None)).order_by(Book.id):
        k, devices = book_trash.bring_copies_back(db, book.id)
        kept += k
        to_resend += [{"book_id": book.id, "title": book.title, **d} for d in devices]
        # Le biblioteche portate qui dal cestino vecchio (migrazione 31) non
        # hanno impronte: senza, i loro libri non si riconoscerebbero.
        book_trash.missing_fingerprints(db, book, library.folder_name)
    limite = book_trash._now() - timedelta(days=book_trash.TRASH_DAYS)
    in_scadenza = db.query(Book.id).filter(
        Book.library_id == library.id, Book.deleted_at.isnot(None), Book.deleted_at <= limite).count()
    db.flush()
    _forget_cached_list(library.folder_name)
    return {"library": library.folder_name, "name": library.name, "copies_kept": kept,
            "devices_that_had_it": to_resend, "books_expiring": in_scadenza}


# ── L'elenco e il riepilogo ───────────────────────────────────────────────


def list_trash(db: Session, user: models.User) -> list:
    """
    Le biblioteche nel cestino che questa persona puo' ripristinare o
    cancellare per sempre (il proprietario, l'amministratore, il fondatore),
    le piu' recenti prima.
    """
    names = _usernames(db)
    out = []
    for lib in db.query(models.Library).filter(models.Library.deleted_at.isnot(None)).order_by(
            models.Library.deleted_at.desc(), models.Library.id.desc()).all():
        restore_ok, forever_ok = can_restore(user, lib), can_delete_forever(user)
        if not (restore_ok or forever_ok):
            continue
        out.append({
            "id": lib.id, "name": lib.name, "folder_name": lib.folder_name,
            "owner": names.get(lib.owner_id), "deleted_at": lib.deleted_at,
            "deleted_by": names.get(lib.deleted_by),
            "books_count": len(_book_ids(db, lib.id, live_only=True)),
            "can_restore": restore_ok, "can_delete_forever": forever_ok,
        })
    return out


def count_trash(db: Session, user: models.User) -> int:
    return len(list_trash(db, user))


def deletion_impact(db: Session, library_id: int) -> dict:
    """
    Che cosa sparisce cancellando per sempre questa biblioteca, per la
    finestra di conferma: libri (tutti, anche quelli nel cestino dei libri),
    note, sessioni, posizioni, mappe di copertura, letture di pagina, copie
    sui lettori (i lettori distinti che hanno o avevano un suo libro) e le
    persone con cui e' condivisa. I conti sono quelli di
    book_records.deletion_impact, sui libri della biblioteca.
    """
    from . import book_records
    library = trashed_row(db, library_id)
    if library is None:
        raise NotInTrash(f"Library {library_id} is not in the trash")
    ids = _book_ids(db, library.id)
    totals = book_records.deletion_impact(db, ids, mode="forever")["totals"]
    names = _usernames(db)
    shared = sorted(filter(None, (names.get(p.user_id) for p in db.query(models.LibraryPermission).filter(
        models.LibraryPermission.library_id == library.id).all())))
    explanation = (
        f"The library '{library.name}' is deleted for good, with its folder and {len(ids)} books: "
        f"{totals['notes']} notes, {totals['sessions']} reading sessions, {totals['positions']} reading "
        f"positions. The notes are first saved in a text file on the server. Devices that had its books "
        f"are told to remove their reading statistics.")
    return {"library_id": library.id, "name": library.name, "folder_name": library.folder_name,
            "books": len(ids), **totals, "shared_with": shared, "explanation": explanation}


# ── La cancellazione per sempre ───────────────────────────────────────────


def _save_notes(db: Session, library: models.Library) -> tuple:
    """
    Passo 0: le note di tutti i libri della biblioteca (di tutte le persone,
    anche quelle nel cestino delle note) nel file delle note senza libro.
    Torna (quante, nome del file o None).
    """
    from . import note_senza_libro
    rows = db.execute(text(
        "SELECT b.id, b.title, b.author_sort, u.username, d.name, h.text, h.comment, h.chapter, h.page, "
        "h.color, h.created_at, h.deleted_at, h.id_durevole "
        "FROM highlights h JOIN books b ON b.id = h.book_id "
        "LEFT JOIN users u ON u.id = h.user_id LEFT JOIN devices d ON d.id = h.device_id "
        "WHERE b.library_id = :l ORDER BY b.id, h.page, h.id"), {"l": library.id}).fetchall()
    if not rows:
        return 0, None
    when = quando(_now())
    path = note_senza_libro.scrivi(
        [f"Kolibre: notes of the library '{library.name}' (folder '{library.folder_name}'),",
         f"deleted for good on {when}. The books are gone; their notes are kept here.", ""],
        note_senza_libro.raggruppa(
            rows,
            chiave=lambda r: r[0],
            titolo=lambda r: [f"Book: {r[1]}" + (f" — {r[2]}" if r[2] else "")
                              + f" (#{r[0]}, library '{library.name}')"],
            nota=lambda r: {"user": r[3], "device": r[4], "text": r[5], "comment": r[6], "chapter": r[7],
                            "page": r[8], "colour": r[9], "created": r[10], "deleted": r[11],
                            "durable_id": r[12]}))
    return len(rows), os.path.basename(path)


def _staging_root() -> str:
    return os.path.join(config.LIBRARIES_DIR, STAGING_DIR)


def _move_folder_out(folder: str, library_id: int) -> Optional[str]:
    """Passo 1: la cartella (o il collegamento) in
    `.kolibre-in-cancellazione/<id>`. Torna dove e' finita."""
    if not os.path.lexists(folder):
        return None
    root = _staging_root()
    os.makedirs(root, exist_ok=True)
    dest = os.path.join(root, str(library_id))
    if os.path.lexists(dest):
        # Un avanzo della stessa biblioteca (gli id non si riusano).
        _remove_path(dest)
    os.rename(folder, dest)
    return dest


def _move_folder_back(staged: Optional[str], folder: str) -> None:
    if staged and os.path.lexists(staged) and not os.path.lexists(folder):
        os.rename(staged, folder)


def _remove_path(path: str) -> None:
    """Un collegamento si toglie e basta (la cartella vera di una biblioteca
    importata non e' di Kolibre); una cartella si cancella."""
    if os.path.islink(path):
        os.unlink(path)
    else:
        shutil.rmtree(path)


def _remove_staged(staged: Optional[str]) -> bool:
    """Passo 3. False se la cartella e' rimasta (il compito giornaliero riprova)."""
    if not staged or not os.path.lexists(staged):
        return True
    try:
        _remove_path(staged)
        return True
    except OSError as exc:
        log_message("warning", "libraries",
                    f"Library hard delete: {staged} could not be removed ({exc}); "
                    "the daily maintenance will retry")
        return False


def _purge_rows(db: Session, library: models.Library) -> dict:
    """
    Dentro la transazione: le righe che la cascata non tratterebbe nel modo
    giusto, prima di togliere i libri (era `purge_orphans_for_library` in
    api/libraries.py). Le note, le letture, le posizioni, le impronte e le
    misure se ne vanno con i libri (cascata); le copie sui lettori restano
    col libro vuoto (SET NULL) finche' il lettore non toglie il file.
    """
    from . import fingerprints
    folder = library.folder_name
    ids = select(Book.id).where(Book.library_id == library.id)
    counts = {
        "stats_cache": db.query(models.StatsCache).filter(models.StatsCache.library == folder).delete(),
        "book_fingerprints": fingerprints.forget_library(db, folder),
        "pending_calibre_writes": db.query(models.PendingCalibreWrite).filter(
            models.PendingCalibreWrite.library_path == config.library_path(folder)).delete(),
        "epub_da_allineare": db.query(models.EpubDaAllineare).filter(
            models.EpubDaAllineare.book_id.in_(ids)).delete(synchronize_session=False),
    }
    # Di un libro segnalato su un lettore si toglie solo il SUGGERIMENTO che
    # puntava qui, mai la riga (il file sul lettore resta da accoppiare); una
    # azione in coda verso un libro che non ci sara' piu' si toglie intera.
    counts["flagged_candidates_cleared"] = db.query(models.DeviceFlaggedBook).filter(
        models.DeviceFlaggedBook.candidate_book_id.in_(ids)).update(
        {"candidate_book_id": None, "candidate_title": None, "candidate_author": None},
        synchronize_session=False)
    counts["flagged_actions_cleared"] = db.query(models.DeviceFlaggedBook).filter(
        models.DeviceFlaggedBook.pending_action_book_id.in_(ids)).update(
        {"pending_action": None, "pending_action_book_id": None, "pending_action_format": None},
        synchronize_session=False)
    return counts


def _queue_purges_and_delete(db: Session, library: models.Library) -> dict:
    """Passo 2, dentro la transazione di chi chiama."""
    from ..catalog import library_snapshot
    from . import book_records
    orders = 0
    for book_id, title in db.query(Book.id, Book.title).filter(Book.library_id == library.id).all():
        orders += book_records.ignore_hashes_of_deleted_book(
            db, book_records._hashes_of(db, book_id), book_id, title)
    db.flush()
    counts = _purge_rows(db, library)
    books = library_snapshot.remove_library(db.connection(), library.id)
    db.delete(library)
    db.flush()
    return {**counts, "books_deleted": books, "hashes_purged": orders}


def hard_delete(db: Session, library_id: int) -> dict:
    """
    La cancellazione per sempre di una biblioteca nel cestino (i passi del
    docstring del modulo). FA commit (e rollback, se fallisce): e' una
    transazione a se'. Chi chiama non deve avere scritture aperte.

    Torna i conti, `notes_file` (il file dove sono finite le note) e
    `folder_left` (True se la cartella e' rimasta in
    `.kolibre-in-cancellazione/`).
    """
    library = trashed_row(db, library_id)
    if library is None:
        raise NotInTrash(f"Library {library_id} is not in the trash")
    name, folder_name = library.name, library.folder_name
    impact = deletion_impact(db, library_id)
    notes, notes_file = _save_notes(db, library)
    folder = config.library_path(folder_name)

    staged = _move_folder_out(folder, library.id)
    try:
        counts = _queue_purges_and_delete(db, library)
        db.commit()
    except BaseException:
        db.rollback()
        try:
            _move_folder_back(staged, folder)
        except OSError as exc:
            log_message("error", "libraries",
                        f"Hard delete of library '{folder_name}' failed, and its folder could not be moved "
                        f"back from {staged}: {exc}. The daily maintenance will put it back.")
        raise

    left = not _remove_staged(staged)
    _forget_cached_list(folder_name)
    log_message("info", "libraries",
                f"Library '{name}' ({folder_name}) deleted for good: {counts['books_deleted']} books, "
                f"{notes} notes saved in {notes_file or 'no file'}, "
                f"{counts['hashes_purged']} fingerprints whose statistics devices will remove")
    return {"library_id": library_id, "name": name, "folder_name": folder_name,
            "books": impact["books"], "notes": impact["notes"], "sessions": impact["sessions"],
            "notes_saved": notes, "notes_file": notes_file, "hashes_purged": counts["hashes_purged"],
            "folder_left": left}


def retry_staged_folders(db: Session) -> dict:
    """
    Le cartelle rimaste in `LIBRARIES_DIR/.kolibre-in-cancellazione/`:
    - quella di una biblioteca che non c'e' piu' si cancella (il passo 3 era
      fallito);
    - quella di una biblioteca che c'e' ancora torna al suo posto (il server
      si era fermato fra il passo 1 e il commit).
    Non svuota niente: le biblioteche nel cestino restano dove sono.
    """
    removed, moved_back, left = 0, 0, 0
    root = _staging_root()
    if not os.path.isdir(root):
        return {"removed": 0, "moved_back": 0, "left": 0}
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        row = db.query(models.Library).filter(models.Library.id == int(name)).first() if name.isdigit() else None
        if row is not None:
            try:
                _move_folder_back(path, config.library_path(row.folder_name))
                moved_back += 1
            except OSError as exc:
                left += 1
                log_message("warning", "libraries", f"Could not move {path} back: {exc}")
            continue
        if _remove_staged(path):
            removed += 1
        else:
            left += 1
    try:
        if not os.listdir(root):
            os.rmdir(root)
    except OSError:
        pass
    return {"removed": removed, "moved_back": moved_back, "left": left}
