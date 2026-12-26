"""
Il cestino dei libri (Kolibre 2.0, cambio dell'id, blocco D10; piano 8.9 e
8.11, risposte di Paolo del 03/12/2026: Q10, Q11, Q12).

**Da zero.** Fino alla 1.7 eliminare un libro lo toglieva subito: le sue
sessioni, posizioni e note se ne andavano (le note nel cestino delle note),
e i lettori ricevevano l'ordine di togliere le sue statistiche. Dalla
migrazione 30 le righe della lettura puntano al libro con chiavi esterne in
cascata, e togliere il libro le porterebbe via tutte nello stesso istante,
note comprese. Paolo: «sono piuttosto per abilitare un cestino dei libri (e
cio' che si portano dietro)».

**Il disegno.** Una colonna, non una tabella: `books.deleted_at`. Il libro
nel cestino E' il libro: la riga c'e', e ogni chiave esterna verso di lui
resta vera. Le letture del catalogo passano dalla vista `live_books`, che
non lo vede (app/catalog/models.py; la prova
`nessuno_legge_books_senza_la_vista` cerca chi se ne dimentica).

**Mettere nel cestino** (`move_to_trash`):
- letture, note e posizioni restano dove sono, intatte, ma non si vedono;
- le copie sui lettori si tolgono SUBITO, con la rimozione di oggi
  (`pending_delete` forzata). Chi le aveva si ricorda in
  `trashed_book_copies`, per il ripristino e per gli ordini della
  cancellazione vera;
- le impronte restano: un file uguale che arriva risponde «questo libro e'
  nel cestino» invece di nascere doppio, e le note che un lettore manda per
  quel libro arrivano sul libro (Q12);
- i file restano su disco, nella cartella del libro;
- l'ordine «togli le statistiche dal lettore» (C7) NON parte: toglie righe
  dal `statistics.sqlite3` del lettore, e quello non torna indietro.

**Il ripristino** (`restore`): `deleted_at = NULL`, e torna tutto. Le copie
che i lettori non hanno ancora tolto (niente Sync nel frattempo) riprendono
lo stato di prima; quelle gia' tolte non tornano da sole: la risposta dice
quali lettori le avevano, per proporre di rimandarle.

**La cancellazione vera** (`hard_delete`), dopo 30 giorni o con «Elimina
definitivamente» / «Svuota il cestino». Database e disco insieme:
  1. la cartella del libro si SPOSTA, con una rinomina, in
     `<biblioteca>/.kolibre-in-cancellazione/<id>/`: dentro la biblioteca,
     quindi sullo stesso disco, e la rinomina e' atomica (una biblioteca puo'
     stare su un altro disco di DATA_DIR, e li' una rinomina fallirebbe con
     EXDEV);
  2. gli ordini «togli le statistiche» (C7) e `DELETE FROM books` in UNA
     transazione, poi il commit; se qualcosa fallisce la cartella torna al
     suo posto e non resta niente a meta' (ne' ordini senza cancellazione, ne'
     cancellazione senza ordini);
  3. si cancella la cartella spostata. Se non si riesce (un permesso, un
     disco), il libro non c'e' piu', la cartella resta in
     `.kolibre-in-cancellazione/`, il registro lo dice e il compito
     giornaliero riprova. Nessuno la scambia per un libro: «Riscansiona»,
     l'allineamento, lo spazio occupato e la qualita' saltano quella cartella
     (`is_staging_dir`).

**Il compito giornaliero** (`daily_maintenance`, da main.py all'avvio e
ogni 24 ore): la cancellazione vera dei libri nel cestino da piu' di 30
giorni, e le cartelle rimaste in `.kolibre-in-cancellazione/`. E' il primo
compito del «manutentore» di F6 (P14), che poi lo raccogliera' con gli
altri.

**Le biblioteche nel cestino** (Q13 b, services/library_trash.py): i libri
di una biblioteca nel cestino non si vedono qui (l'elenco, il conto e
l'orologio dei 30 giorni passano dalla vista `live_libraries`), e non
scadono da soli: la biblioteca si cancella per sempre solo a mano. Le loro
copie sui lettori seguono la stessa strada di un libro nel cestino
(`send_copies_away`, `bring_copies_back`), e `trashed_titles` li conta
come libri nel cestino.
"""

import os
import shutil
from datetime import datetime, timedelta
from typing import Iterable, Optional

from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session

from .. import config, models
from ..catalog.models import Book
from ..logging_utils import log_message

#: Quanto un libro resta nel cestino prima della cancellazione vera (Paolo,
#: Q11: «30 e' ok»). Meno delle note (90 giorni): un libro porta con se'
#: file pesanti.
TRASH_DAYS = 30

#: La cartella di passaggio della cancellazione vera, dentro ogni biblioteca.
#: Comincia con un punto: nessun lettore e nessuna scansione la prende per
#: la cartella di un autore.
STAGING_DIR = ".kolibre-in-cancellazione"

#: Gli stati in cui il file e' sul lettore (lo stesso elenco di
#: book_records._ON_DEVICE): sono le copie che si ricordano.
_ON_DEVICE = ("synced", "pending_delete", "delete_declined", "pending_move")


class NotInTrash(LookupError):
    """Il libro non c'e', o non e' nel cestino."""


def is_staging_dir(name: str) -> bool:
    """La cartella di passaggio della cancellazione vera: chi scorre le
    cartelle di una biblioteca la salta."""
    return name == STAGING_DIR


def _now() -> datetime:
    return datetime.utcnow()


def _row(db: Session, book_id: int):
    return db.query(Book).filter(Book.id == int(book_id)).first()


def _forget_cached_list(library: Optional[str]) -> None:
    """L'elenco dei libri in cache della porta (cinque secondi) si butta:
    il libro e' appena sparito o tornato."""
    if not library:
        return
    from ..calibre.library import dimentica_lista_libri
    dimentica_lista_libri(os.path.join(config.library_path(library), "metadata.db"))


def trashed_titles(db: Session, book_ids: Iterable[int]) -> dict:
    """{id: titolo} dei libri, fra questi, che stanno nel cestino, da soli o
    con la loro biblioteca (Q16). Serve a chi riceve un file e lo riconosce
    per impronta: un libro nel cestino risponde «e' nel cestino» invece di
    nascere doppio (piano 8.9), e la sua copia su un lettore va in
    rimozione."""
    ids = sorted({int(b) for b in book_ids if b is not None})
    if not ids:
        return {}
    return dict(db.query(Book.id, Book.title)
                .join(models.Library, models.Library.id == Book.library_id)  # anche-nel-cestino: conta proprio quelle nel cestino
                .filter(Book.id.in_(ids),
                        or_(Book.deleted_at.isnot(None), models.Library.deleted_at.isnot(None))).all())


IN_TRASH_DETAIL = ("This file belongs to a book that is in the trash{title}: restore it from the trash "
                   "instead of adding it again.")


def library_of_trashed(db: Session, book_id: int) -> Optional[str]:
    """La cartella della biblioteca di un libro nel cestino; None se il
    libro non c'e', non e' nel cestino, o la sua biblioteca e' nel cestino
    (allora il libro torna solo con lei)."""
    return (db.query(models.LiveLibrary.folder_name)
            .join(Book, Book.library_id == models.LiveLibrary.id)
            .filter(Book.id == int(book_id), Book.deleted_at.isnot(None)).scalar())


def _folder_of(db: Session, library_id: int) -> Optional[str]:
    """La cartella della biblioteca viva con questo id (None se e' nel
    cestino: i suoi libri non passano da qui)."""
    return db.query(models.LiveLibrary.folder_name).filter(models.LiveLibrary.id == library_id).scalar()


# ── Le copie sui lettori ──────────────────────────────────────────────────


def send_copies_away(db: Session, book_id: int, now: datetime) -> tuple:
    """
    Le copie di un libro sui lettori vanno in rimozione, forzata come per un
    libro eliminato (`pending_delete`, `removal_forced`), e chi le aveva si
    ricorda in `trashed_book_copies`. La usano il cestino dei libri e quello
    delle biblioteche (Q16). Non fa commit. Torna (copie, lettori ricordati).
    """
    copie = db.query(models.DeviceBook).filter(models.DeviceBook.book_id == book_id).all()
    ricordate = 0
    for c in copie:
        if c.status in _ON_DEVICE and c.device_id is not None:
            gia = db.query(models.TrashedBookCopy).filter_by(
                book_id=book_id, device_id=c.device_id, format=c.format).first()
            if gia is None:
                db.add(models.TrashedBookCopy(book_id=book_id, device_id=c.device_id, format=c.format,
                                              previous_status=c.status, trashed_at=now))
                ricordate += 1
        # La rimozione di oggi, forzata come per un libro eliminato: un libro
        # nel cestino non resta su nessun lettore, qualunque sia la sua regola.
        c.status = "pending_delete"
        c.last_error = None
        c.removal_forced = True
    db.flush()
    return len(copie), ricordate


def bring_copies_back(db: Session, book_id: int) -> tuple:
    """
    Il contrario di `send_copies_away`: le copie che il lettore non ha ancora
    tolto (niente Sync nel frattempo) riprendono lo stato di prima; per le
    altre torna l'elenco dei lettori, perche' la finestra proponga di
    rimandarle. Non fa commit. Torna (copie tenute, [{device_id,
    device_name, format}]).
    """
    tenute, da_rimandare = 0, []
    for ricordo in db.query(models.TrashedBookCopy).filter(
            models.TrashedBookCopy.book_id == book_id).order_by(models.TrashedBookCopy.id).all():
        ancora = db.query(models.DeviceBook).filter(
            models.DeviceBook.book_id == book_id,
            models.DeviceBook.device_id == ricordo.device_id,
            models.DeviceBook.format == ricordo.format,
            models.DeviceBook.status == "pending_delete",
        ).first()
        if ancora is not None:
            ancora.status = ricordo.previous_status
            ancora.removal_forced = False
            tenute += 1
        else:
            nome = db.query(models.Device.name).filter(models.Device.id == ricordo.device_id).scalar()
            da_rimandare.append({"device_id": ricordo.device_id, "device_name": nome,
                                 "format": ricordo.format})
        db.delete(ricordo)
    db.flush()
    return tenute, da_rimandare


# ── Mettere nel cestino ──────────────────────────────────────────────────


def move_to_trash(db: Session, book_id: int, now: Optional[datetime] = None) -> dict:
    """
    Il libro va nel cestino (vedi il docstring del modulo). Non fa commit.
    Torna {"book_id", "library", "device_copies"} (le copie mandate in
    rimozione). Un libro che non c'e' o che e' gia' nel cestino:
    `LookupError`.
    """
    libro = _row(db, book_id)
    if libro is None or libro.deleted_at is not None:
        raise LookupError(f"Book {book_id} is not in the catalog")
    now = now or _now()
    libro.deleted_at = now
    copie, ricordate = send_copies_away(db, libro.id, now)
    library = _folder_of(db, libro.library_id)
    _forget_cached_list(library)
    return {"book_id": libro.id, "library": library, "device_copies": copie,
            "devices_remembered": ricordate}


# ── Il ripristino ─────────────────────────────────────────────────────────


def restore(db: Session, book_id: int) -> dict:
    """
    Il libro esce dal cestino. Non fa commit.

    Torna {"book_id", "library", "copies_kept": n, "devices_that_had_it":
    [{"device_id", "device_name", "format"}]}: le copie ancora sul lettore
    (la rimozione non era ancora arrivata) riprendono lo stato di prima;
    gli altri lettori la copia l'hanno tolta, e la risposta li elenca perche'
    la finestra del ripristino proponga di rimandarla.
    """
    libro = _row(db, book_id)
    if libro is None or libro.deleted_at is None:
        raise NotInTrash(f"Book {book_id} is not in the trash")
    libro.deleted_at = None
    tenute, da_rimandare = bring_copies_back(db, libro.id)
    # Le righe di lettura arrivate mentre il libro era nel cestino sono
    # `book_missing`: tornano in coda e si convertono (statistiche T1).
    from . import letture_service
    letture_service.rimetti_in_coda_il_libro(db, libro.id)
    library = _folder_of(db, libro.library_id)
    missing_fingerprints(db, libro, library)
    _forget_cached_list(library)
    return {"book_id": libro.id, "library": library, "copies_kept": tenute,
            "devices_that_had_it": da_rimandare}


def missing_fingerprints(db: Session, libro, library: Optional[str]) -> None:
    """
    Le impronte vive dei formati che non ne hanno una. Succede ai libri di
    una biblioteca eliminata col cestino vecchio (`_trash_libraries`, fino
    alla migrazione 31): quell'eliminazione toglieva tutte le impronte della
    biblioteca, e la 31 la porta nel cestino nuovo senza. Senza, il libro
    recuperato non si riconoscerebbe piu' per impronta, e le letture del suo
    file nei depositi non tornerebbero (trovato dalla prova
    il_ripristino_di_una_biblioteca, 03/12/2026). La chiamano il ripristino
    di un libro e quello di una biblioteca (services/library_trash.py). I
    percorsi si leggono dalla sessione, non dalla porta: qui non c'e' ancora
    commit, e la porta usa un'altra connessione.
    """
    from ..catalog.door_writes import stored_path
    from ..catalog.models import BookFile
    from . import book_hash_service, fingerprints
    if not library:
        return
    cartella = os.path.join(config.library_path(library), stored_path(libro.path) or "")
    percorsi = {}
    for f in db.query(BookFile).filter(BookFile.book_id == libro.id).all():
        if fingerprints.live(db, libro.id, f.format) is not None:
            continue
        percorso = os.path.join(cartella, f"{f.file_name}.{f.format.lower()}")
        if os.path.isfile(percorso):
            percorsi[f.format] = percorso
    if percorsi:
        book_hash_service.chiudi_i_formati(db, libro.id, percorsi)
        log_message("info", "trash", f"Book {libro.id} restored without fingerprints: "
                                     f"recorded {len(percorsi)} format(s)")


# ── L'elenco ──────────────────────────────────────────────────────────────


def list_trash(db: Session, libraries: Optional[Iterable[str]] = None) -> list:
    """
    I libri nel cestino, i piu' recenti prima: book_id, library, title,
    author, deleted_at, expires_at (quando parte la cancellazione vera).
    `libraries` restringe alle cartelle date (quelle che chi chiede vede).
    """
    q = (db.query(Book.id, Book.title, Book.author_sort, Book.deleted_at, models.LiveLibrary.folder_name,
                  models.LiveLibrary.name)
         .join(models.LiveLibrary, models.LiveLibrary.id == Book.library_id)
         .filter(Book.deleted_at.isnot(None)))
    if libraries is not None:
        q = q.filter(models.LiveLibrary.folder_name.in_(list(libraries)))
    fuori = []
    for book_id, title, author_sort, deleted_at, cartella, nome in q.order_by(
            Book.deleted_at.desc(), Book.id.desc()).all():
        autori = [r[0] for r in db.execute(text(
            "SELECT a.name FROM book_authors ba JOIN authors a ON a.id = ba.author_id "
            "WHERE ba.book_id = :b ORDER BY ba.position"), {"b": book_id}).fetchall()]
        fuori.append({
            "book_id": book_id, "library": cartella, "library_name": nome, "title": title,
            "author": " & ".join(autori) or author_sort or None,
            "deleted_at": deleted_at, "expires_at": deleted_at + timedelta(days=TRASH_DAYS),
        })
    return fuori


def count_trash(db: Session, libraries: Optional[Iterable[str]] = None) -> int:
    """Quanti libri nel cestino, con lo stesso filtro di `list_trash` ma in
    una query sola: lo chiede la barra laterale del sito a ogni pagina, per
    mostrare la voce del cestino solo quando c'e' qualcosa dentro."""
    q = (db.query(func.count(Book.id))
         .join(models.LiveLibrary, models.LiveLibrary.id == Book.library_id)
         .filter(Book.deleted_at.isnot(None)))
    if libraries is not None:
        q = q.filter(models.LiveLibrary.folder_name.in_(list(libraries)))
    return int(q.scalar() or 0)


# ── La cancellazione vera ─────────────────────────────────────────────────


def _staging_root(library: str) -> str:
    return os.path.join(config.library_path(library), STAGING_DIR)


def _book_dir(library: str, path: str) -> Optional[str]:
    from ..catalog.door_writes import stored_path
    path = stored_path(path)
    if not path:
        return None
    return os.path.join(config.library_path(library), path)


def _move_folder_out(cartella: Optional[str], library: str, book_id: int) -> Optional[str]:
    """Passo 1: la cartella del libro in `.kolibre-in-cancellazione/<id>/`.
    Torna dove e' finita (None se il libro non aveva una cartella)."""
    if not cartella or not os.path.isdir(cartella):
        return None
    radice = _staging_root(library)
    os.makedirs(radice, exist_ok=True)
    dest = os.path.join(radice, str(book_id))
    if os.path.exists(dest):
        # Un avanzo dello stesso libro (gli id non si riusano): si toglie.
        shutil.rmtree(dest)
    os.rename(cartella, dest)
    return dest


def _move_folder_back(spostata: Optional[str], cartella: Optional[str]) -> None:
    if spostata and cartella and os.path.isdir(spostata) and not os.path.exists(cartella):
        os.makedirs(os.path.dirname(cartella), exist_ok=True)
        os.rename(spostata, cartella)


def _queue_purges_and_delete(db: Session, libro: Book) -> dict:
    """
    Passo 2, dentro la transazione di chi chiama: gli ordini «togli le
    statistiche» (C7) per tutte le impronte del libro e la riga del libro.
    Le cascate della 30 portano via sessioni, posizioni, note, impronte,
    misure; le copie sui lettori restano col libro vuoto (SET NULL) finche'
    il lettore non toglie il file.
    """
    from . import book_records

    hashes = book_records._hashes_of(db, libro.id)
    conti = book_records.deletion_impact(db, [libro.id], mode="forever")["totals"]
    ordini = book_records.ignore_hashes_of_deleted_book(db, hashes, libro.id, libro.title)
    db.flush()
    _delete_row(db, libro.id)
    return {**conti, "hashes_purged": ordini}


def _delete_row(db: Session, book_id: int) -> None:
    """La riga del libro, e gli autori rimasti senza libri (come la porta)."""
    db.execute(text("DELETE FROM books WHERE id = :b"), {"b": book_id})
    db.execute(text("DELETE FROM authors WHERE id NOT IN (SELECT author_id FROM book_authors)"))


def _remove_staged(spostata: Optional[str]) -> bool:
    """Passo 3. Torna False se la cartella e' rimasta (il registro lo dice,
    il compito giornaliero riprova)."""
    if not spostata or not os.path.exists(spostata):
        return True
    try:
        shutil.rmtree(spostata)
        return True
    except OSError as exc:
        log_message("warning", "books",
                    f"Hard delete: the folder {spostata} could not be removed ({exc}); "
                    "the daily maintenance will retry")
        return False


def _drop_empty_author_dir(cartella: Optional[str], library: str) -> None:
    if not cartella:
        return
    autore = os.path.dirname(cartella)
    radice = os.path.normpath(config.library_path(library))
    try:
        if os.path.isdir(autore) and os.path.normpath(autore) != radice and not os.listdir(autore):
            os.rmdir(autore)
    except OSError:
        pass


def hard_delete(db: Session, book_id: int) -> dict:
    """
    La cancellazione vera di un libro nel cestino, database e disco insieme
    (i tre passi del docstring del modulo). FA commit (e rollback, se
    fallisce): e' una transazione a se'. Chi chiama non deve avere scritture
    aperte nella sessione.

    Torna i conti di quello che e' sparito, piu' `folder_left` (True se la
    cartella e' rimasta in `.kolibre-in-cancellazione/`). Un libro che non e'
    nel cestino: `NotInTrash`.
    """
    libro = _row(db, book_id)
    if libro is None or libro.deleted_at is None:
        raise NotInTrash(f"Book {book_id} is not in the trash")
    library = _folder_of(db, libro.library_id)
    if library is None:
        # La sua biblioteca e' nel cestino: il libro se ne va solo con lei
        # (services/library_trash.hard_delete).
        raise NotInTrash(f"Book {book_id} belongs to a library in the trash")
    cartella = _book_dir(library, libro.path)

    spostata = _move_folder_out(cartella, library, libro.id)
    try:
        esito = _queue_purges_and_delete(db, libro)
        db.commit()
    except BaseException:
        db.rollback()
        try:
            _move_folder_back(spostata, cartella)
        except OSError as exc:
            log_message("error", "books",
                        f"Hard delete of book {book_id} failed, and its folder could not be moved back "
                        f"from {spostata}: {exc}. The daily maintenance will put it back.")
        raise

    rimasta = not _remove_staged(spostata)
    _drop_empty_author_dir(cartella, library)
    try:
        from . import fulltext_index
        fulltext_index.remove_book_index(config.library_path(library), book_id)
    except Exception as exc:  # noqa: BLE001 — l'indice si ricostruisce
        log_message("warning", "books", f"Full-text index not cleaned up for book {book_id}: {exc}")
    _forget_cached_list(library)
    log_message("info", "books",
                f"Book {book_id} deleted for good from library '{library}' "
                f"({esito.get('notes', 0)} notes, {esito.get('page_reads', 0)} page reads, "
                f"{esito.get('hashes_purged', 0)} fingerprints whose statistics devices will remove)")
    return {"book_id": book_id, "library": library, **esito, "folder_left": rimasta}


# ── Il compito giornaliero ────────────────────────────────────────────────


def expired(db: Session, now: Optional[datetime] = None) -> list:
    """Gli id dei libri nel cestino da piu' di TRASH_DAYS giorni. Quelli di
    una biblioteca nel cestino non scadono: la biblioteca si cancella per
    sempre solo a mano (Q13), e i suoi libri con lei."""
    limite = (now or _now()) - timedelta(days=TRASH_DAYS)
    return [r[0] for r in db.query(Book.id)
            .join(models.LiveLibrary, models.LiveLibrary.id == Book.library_id)
            .filter(Book.deleted_at.isnot(None), Book.deleted_at <= limite).order_by(Book.id).all()]


def retry_staged_folders(db: Session) -> dict:
    """
    Le cartelle rimaste in `<biblioteca>/.kolibre-in-cancellazione/`:
    - quella di un libro che non c'e' piu' si cancella (il passo 3 era
      fallito);
    - quella di un libro che c'e' ancora torna al suo posto (il server si era
      fermato fra il passo 1 e il commit).
    """
    tolte, rimesse, rimaste = 0, 0, 0
    # anche-nel-cestino: la cartella di una biblioteca nel cestino resta al suo posto, e puo' avere avanzi
    for (cartella_bib,) in db.query(models.Library.folder_name).all():
        radice = _staging_root(cartella_bib)
        if not os.path.isdir(radice):
            continue
        for nome in sorted(os.listdir(radice)):
            percorso = os.path.join(radice, nome)
            libro = _row(db, int(nome)) if nome.isdigit() else None
            if libro is not None:
                cartella = _book_dir(cartella_bib, libro.path)
                try:
                    _move_folder_back(percorso, cartella)
                    rimesse += 1
                except OSError as exc:
                    rimaste += 1
                    log_message("warning", "books", f"Could not move {percorso} back to {cartella}: {exc}")
                continue
            if _remove_staged(percorso):
                tolte += 1
            else:
                rimaste += 1
        try:
            if not os.listdir(radice):
                os.rmdir(radice)
        except OSError:
            pass
    return {"removed": tolte, "moved_back": rimesse, "left": rimaste}


def daily_maintenance(db: Session, now: Optional[datetime] = None) -> dict:
    """
    Il compito giornaliero del cestino: la cancellazione vera dei libri nel
    cestino da piu' di 30 giorni (non quelli di una biblioteca nel cestino),
    poi le cartelle rimaste, dei libri e delle biblioteche cancellate per
    sempre. Un libro che fallisce non ferma gli altri.
    """
    cancellati, falliti = [], []
    for book_id in expired(db, now):
        try:
            hard_delete(db, book_id)
            cancellati.append(book_id)
        except Exception as exc:  # noqa: BLE001 — si riprova domani
            falliti.append(book_id)
            log_message("warning", "books", f"Daily trash maintenance: book {book_id} not deleted: {exc}")
    cartelle = retry_staged_folders(db)
    # Le cartelle rimaste dalla cancellazione per sempre di una biblioteca
    # (non e' uno svuotamento: quelle biblioteche sono gia' cancellate).
    from . import library_trash
    cartelle_bib = library_trash.retry_staged_folders(db)
    esito = {"deleted": cancellati, "failed": falliti, "folders": cartelle, "library_folders": cartelle_bib}
    if cancellati or falliti or any(cartelle.values()) or any(cartelle_bib.values()):
        log_message("info", "books", f"Daily trash maintenance: {esito}")
    return esito
