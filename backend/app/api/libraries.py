import os
import shutil
import time
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy import func
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import auth, config, models, database
from ..istanti import quando
from ..logging_utils import log_message
from ..schemas_risposte import (
    AllineamentoEpub, Biblioteca, BibliotecaRipristinata, BibliotecaRiscandita, CestinoBiblioteche,
    ConteggiRicalcolati, Esito, PercorsiFuoriPosto, PercorsiRiparati,
    PermessiBiblioteca, PermessoScritto, ProprietarioScritto,
)
from ..calibre.connection import page_count_fields, DELETED_LIBRARY_MARKER
from ..calibre.library import CalibreLibrary
from ..calibre.functions import string_to_authors
from ..calibre.write_queue import CalibreWriteQueue
from ..catalog import library_snapshot
from ..catalog.direct_access import catalog_connection, catalog_library_id
from ..deps import get_write_queue
from ..services import stats_service, epub_aligner, library_scanner, page_counter, app_settings, book_hash_service, fingerprints, author_ingest_hook, author_stats_service, permessi

router = APIRouter(prefix="/api/kolibre/libraries", tags=["libraries"])

TRASH_DIR = os.path.join(config.DATA_DIR, "_trash_libraries")


def _next_sort_order(db: Session) -> int:
    """A newly-created/discovered library is appended at the end of the
    user's order, never inserted at the top (which would silently make it
    "the default" — see resolve_default_library_folder)."""
    current_max = db.query(func.max(models.Library.sort_order)).scalar()
    return (current_max or 0) + 1


def resolve_default_library_folder(db: Session, utente: models.User = None):
    """
    La biblioteca predefinita e' semplicemente la prima nell'ordine scelto
    dall'utente (Impostazioni → Librerie ▲▼): nessun flag dedicato, nessun
    nome di cartella privilegiato. In particolare **non esiste una biblioteca
    chiamata "default"** — il nome compare solo come valore di ripiego in due
    schemi Pydantic antichi, e non corrisponde a niente sul disco.

    Con un `utente`, la predefinita e' la prima **fra quelle che quella
    persona puo' vedere**. Senza questo, chi non ha accesso a nessuna
    biblioteca si vedeva assegnare d'ufficio la prima del server e riceveva
    un 403 su ogni singola cosa che apriva: un rifiuto al posto di una
    spiegazione. Riscontrato in uso il 28/09/2026.

    Torna None se non ce n'e' nessuna: chi chiama deve gestirlo, perche' il
    server deve continuare a funzionare con zero biblioteche.
    """
    if utente is not None:
        visibili = permessi.biblioteche_visibili(db, utente)
        return visibili[0].folder_name if visibili else None
    row = db.query(models.Library).order_by(models.Library.sort_order, models.Library.id).first()
    return row.folder_name if row else None


# Il messaggio che riceve chi non ha nessuna biblioteca da guardare.
#
# Distinto da "non ce n'e' nessuna sul server": sono due situazioni che si
# risolvono in modi opposti — una si risolve creandone una, l'altra
# chiedendo a qualcuno di condividerla. Dire "errore" per entrambe non
# aiuterebbe nessuno dei due.
NESSUNA_BIBLIOTECA_TUA = (
    "You do not have access to any library. Ask someone who owns one to share it with you, or create one yourself if your account is allowed to."
)
NESSUNA_BIBLIOTECA_ESISTE = "There is no library yet. Create one to get started."


def default_library_param(
    library: str = None,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
) -> str:
    """
    Risolve il parametro `library` in un nome di cartella, ripiegando sulla
    biblioteca predefinita (la prima in ordine) quando non viene indicata.

    **Ed e' anche il cancello di lettura.** Ci passa ogni endpoint che
    lavora su una biblioteca, quindi controllare qui vuol dire controllare
    ovunque in una volta sola — invece di aggiungere lo stesso `if` a un
    centinaio di funzioni e dimenticarlo in tre.

    Chi chiede senza credenziali (le poche rotte pubbliche: copertine,
    caratteri) passa come prima: quelle rotte sono in sola lettura e
    pubbliche per scelta, e chiuderle qui sarebbe cambiarle di nascosto.
    Un dispositivo vale per il suo proprietario.

    Una biblioteca non ancora registrata nella tabella `libraries` non viene
    rifiutata: esiste quel momento, durante una creazione o una scansione, in
    cui la cartella c'e' e la riga non ancora, e rispondere 403 li' sarebbe
    un difetto travestito da rigore.
    """
    if not library:
        library = resolve_default_library_folder(db, utente)
        if not library:
            # 404 e non 403: non e' un permesso negato su una cosa precisa,
            # e' che non c'e' niente da aprire. Il messaggio distingue i due
            # casi perche' si risolvono in modi opposti — creare una
            # biblioteca, o farsene condividere una.
            esistono = db.query(models.Library).first() is not None
            raise HTTPException(
                status_code=404,
                detail=NESSUNA_BIBLIOTECA_TUA if (esistono and utente is not None) else NESSUNA_BIBLIOTECA_ESISTE,
            )
    if utente is not None:
        riga = db.query(models.Library).filter(models.Library.folder_name == library).first()
        if riga is not None and not permessi.puo_leggere(db, utente, riga):
            raise HTTPException(status_code=403, detail=f"You do not have access to the '{riga.name}' library.")
    return library


def biblioteca_scrivibile(
    library: str = Depends(default_library_param),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
) -> str:
    """Come sopra, ma per chi scrive: serve il permesso di modifica.

    Si appoggia a `default_library_param`, quindi chi non puo' nemmeno
    leggere riceve il 403 di la' — e chi legge ma non modifica lo riceve
    qui, con il motivo giusto."""
    if utente is not None:
        riga = db.query(models.Library).filter(models.Library.folder_name == library).first()
        if riga is not None and not permessi.puo_modificare(db, utente, riga):
            raise HTTPException(status_code=403, detail=f"You cannot edit the '{riga.name}' library.")
    return library


def esigi_biblioteca_scrivibile(db: Session, utente, folder_name: str) -> None:
    """Lo stesso controllo di `biblioteca_scrivibile`, per chi ha il nome
    della cartella in mano invece del parametro `library`.

    **Perche' serve una seconda forma.** Il cancello qui sopra e' una
    dipendenza FastAPI che legge il parametro di richiesta `library`. Tre
    endpoint — il caricamento di un libro, la copia fra biblioteche e la
    sostituzione dell'indice di ricerca — prendono la cartella
    nell'INDIRIZZO (`/{folder}/...`), quindi quel cancello non li copriva
    affatto: fino al 04/11/2026 bastava essere autenticati per caricare un
    libro in una biblioteca che non si poteva nemmeno vedere, o per portarne
    via uno con «copia ed elimina l'originale».

    Non e' una dipendenza anche questa perche' due di quei tre endpoint
    hanno DUE biblioteche da controllare (origine e destinazione), e una
    dipendenza sa guardarne una sola.

    Un utente `None` (nessuna sessione) non viene fermato qui: a quel punto
    non si e' passati dall'autenticazione, che e' un problema diverso e si
    risolve prima — vedi `_AUTH` in main.py.
    """
    if utente is None:
        return
    riga = db.query(models.Library).filter(models.Library.folder_name == folder_name).first()
    if riga is not None and not permessi.puo_modificare(db, utente, riga):
        raise HTTPException(status_code=403, detail=f"You cannot edit the '{riga.name}' library.")


def esigi_biblioteca_leggibile(db: Session, utente, folder_name: str) -> None:
    """Il gemello in LETTURA di `esigi_biblioteca_scrivibile`, per chi ha il
    nome della cartella in mano invece del parametro `library`.

    **Perche' mancava proprio questo.** Il 04/11/2026 si era chiuso il buco
    in scrittura — tre endpoint che prendono la cartella nell'INDIRIZZO
    (`/{folder}/...`) e che il cancello `default_library_param` non copriva
    affatto. Il buco in lettura della stessa famiglia e' rimasto aperto
    fino all'8/11: `GET /library-transfer/{folder}/manifest` rispondeva con
    titoli, autori e tag di QUALUNQUE biblioteca a chiunque fosse
    autenticato, e `/{folder}/fulltext-db` con l'indice del testo intero,
    cioe' una copia cercabile dei libri. Nessuno dei due e' una rotta del
    web: le usa il plugin di Calibre Desktop, e si guardano meno.

    Un `utente` None non viene fermato — vedi il gemello qui sopra per il
    perche'.
    """
    if utente is None:
        return
    riga = db.query(models.Library).filter(models.Library.folder_name == folder_name).first()
    if riga is not None and not permessi.puo_leggere(db, utente, riga):
        raise HTTPException(status_code=403, detail=f"You do not have access to the '{riga.name}' library.")


def library_display_name(db: Session, folder_name: str) -> str:
    row = db.query(models.Library).filter(models.Library.folder_name == folder_name).first()
    return row.name if row else folder_name.capitalize().replace("_", " ")


# `sync_library_registry` (fino alla 1.7, e durante F2 con l'interruttore
# spento) registrava da sola ogni cartella con un metadata.db che non aveva
# una riga in `libraries`, a ogni avvio e a ogni elenco delle biblioteche.
# Con il catalogo in app.db (Kolibre 2.0) una biblioteca E' la sua riga in
# `libraries`: i suoi libri stanno in app.db con quell'id. Una cartella con
# un metadata.db e senza riga non ha niente nel catalogo, e registrarla
# darebbe una biblioteca vuota che sul disco sembra piena. Portarla dentro
# e' un'importazione (vedi import_library), non una registrazione: la
# funzione e' stata tolta alla fine di F2, insieme all'interruttore.


def resolve_folder_name(db: Session, name: str) -> str:
    """
    Resolves a library's real on-disk folder_name from either its display
    `name` OR the folder_name itself (the frontend now sends the real
    folder_name it got from GET /api/kolibre/libraries — see librarySlug in
    App.vue — but this also still accepts a raw display name for any older
    cached client). Checking folder_name first matters for real: a display
    name containing characters that don't round-trip through a naive
    lowercase+underscore slug (parens, accents, a "(2)" disambiguation
    suffix — see sync_library_registry) used to make every one of these
    per-library actions (delete/rescan/recompute-*) silently 404 forever,
    with no way to recover from the web UI (confirmed as a real, not
    hypothetical, stuck-library bug).
    """
    row = db.query(models.Library).filter(
        (models.Library.folder_name == name) | (models.Library.name == name)
    ).first()
    return row.folder_name if row else name.lower().replace(" ", "_")


def _clear_deletion_tombstone(db: Session, folder_name: str) -> None:
    """Un-deletes a folder_name: the user is intentionally (re)creating a
    library at this slug, so it should no longer be excluded from
    sync_library_registry, nor refused by bootstrap_library's own on-disk
    marker (see DELETED_LIBRARY_MARKER) — a folder about to be recreated
    at this same path can't still carry the "never resurrect me" marker."""
    db.query(models.DeletedLibraryFolder).filter(models.DeletedLibraryFolder.folder_name == folder_name).delete()
    marker_path = os.path.join(config.library_path(folder_name), DELETED_LIBRARY_MARKER)
    if os.path.exists(marker_path):
        os.remove(marker_path)


def _library_stats(folder_name: str) -> dict:
    """
    Libri, autori e byte di una biblioteca, dal catalogo in app.db (nella
    1.x si contavano nel suo metadata.db).

    SQL qui e non un metodo della porta: dei tre, solo il primo ha un
    gemello (`count_books`), e aprire la porta per ognuna delle biblioteche
    elencate costerebbe tre connessioni invece di una. **Una differenza
    voluta:** in Calibre `authors` e' della biblioteca e puo' tenere autori
    rimasti senza libri, che il conteggio della 1.x contava; nel catalogo gli
    autori sono di tutto Kolibre (S6), e quelli di una biblioteca sono
    quelli dei suoi libri. Una biblioteca che app.db non conosce vale zero,
    come nella 1.x una senza metadata.db.
    """
    zero = {"books_count": 0, "authors_count": 0, "size_bytes": 0}
    try:
        with catalog_connection() as conn:
            lib_id = catalog_library_id(conn, folder_name)
            if lib_id is None:
                return zero
            books_count = conn.execute(
                "SELECT COUNT(*) FROM books WHERE library_id = ?", (lib_id,)).fetchone()[0]
            authors_count = conn.execute(
                "SELECT COUNT(DISTINCT ba.author_id) FROM book_authors ba "
                "JOIN books b ON b.id = ba.book_id WHERE b.library_id = ?", (lib_id,)).fetchone()[0]
            size_bytes = conn.execute(
                "SELECT COALESCE(SUM(f.size), 0) FROM book_files f "
                "JOIN books b ON b.id = f.book_id WHERE b.library_id = ?", (lib_id,)).fetchone()[0]
    except Exception:
        # Come nella 1.x: un elenco delle biblioteche con un
        # conteggio a zero e' meglio di un elenco che non si apre.
        return zero
    return {"books_count": books_count, "authors_count": authors_count, "size_bytes": size_bytes}


@router.get("", responses={200: {"model": list[Biblioteca]}})
def list_libraries(
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Le biblioteche che QUESTA persona puo' vedere.

    Fino al 28/09/2026 le restituiva tutte, e `visibleUsers` era la stringa
    fissa con due nomi inventati — un segnaposto che raccontava una
    condivisione inesistente."""
    # Questo ordine E' l'ordine di priorita' dell'utente (Impostazioni →
    # Librerie ▲▼): il frontend tratta libraries[0] come predefinita.
    rows = permessi.biblioteche_visibili(db, current_user)
    nomi_utenti = {u.id: u.username for u in db.query(models.User).all()}
    per_biblioteca = {}
    for p in db.query(models.LibraryPermission).all():
        per_biblioteca.setdefault(p.library_id, []).append(p)
    libs = []
    for i, row in enumerate(rows):
        stats = _library_stats(row.folder_name)
        condivisa_con = [
            nomi_utenti.get(p.user_id) for p in per_biblioteca.get(row.id, [])
            if nomi_utenti.get(p.user_id)
        ]
        libs.append({
            "id": row.id,
            "name": row.name,
            "folder_name": row.folder_name,
            "path": row.path,
            "icon": "library" if i == 0 else "archive",
            "owner": nomi_utenti.get(row.owner_id),
            "visibleUsers": sorted(filter(None, [nomi_utenti.get(row.owner_id)] + condivisa_con)),
            # Cosa puo' farci chi sta guardando: serve al frontend per
            # nascondere i comandi invece di offrirli e poi rispondere 403.
            "canEdit": permessi.puo_modificare(db, current_user, row),
            "canShare": permessi.puo_condividere(db, current_user, row),
            "canDelete": permessi.puo_cancellare(db, current_user, row),
            "fulltextEnabled": app_settings.is_fulltext_enabled(db, row.folder_name),
            **stats,
        })
    return libs


@router.put("/order", responses={200: {"model": Esito}})
def reorder_libraries(
    payload: dict,
    db: Session = Depends(database.get_db),
    # L'ordine e' globale, e il primo elemento diventa la biblioteca
    # predefinita per TUTTI (vedi resolve_default_library_folder): non e' una
    # preferenza di chi clicca, e' una scelta dell'installazione.
    _chi: models.User = Depends(auth.get_current_active_admin),
):
    """Body: {"order": [id, id, ...]} in the desired display order — the
    first entry becomes the new default library (see resolve_default_library_folder).
    Persists what the ▲▼ buttons in Impostazioni → Librerie only used to
    change in local frontend state."""
    order = payload.get("order")
    if not isinstance(order, list) or not order:
        raise HTTPException(status_code=400, detail="order (a list of ids) is required")
    rows = {row.id: row for row in db.query(models.Library).filter(models.Library.id.in_(order)).all()}
    for position, lib_id in enumerate(order):
        if lib_id in rows:
            rows[lib_id].sort_order = position
    db.commit()
    return {"status": "ok"}


@router.post("", responses={200: {"model": Esito}})
def create_library(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(permessi.richiede_creare_biblioteche),
):
    name = payload.get("name")
    if not name:
        raise HTTPException(status_code=400, detail="Name required")
    folder_name = name.lower().replace(" ", "_")
    if db.query(models.Library).filter(models.Library.folder_name == folder_name).first():
        raise HTTPException(status_code=409, detail="A library with this name already exists")

    # Must run BEFORE CalibreLibrary(...) below: bootstrap_library refuses to
    # create a metadata.db while the on-disk DELETED_LIBRARY_MARKER is still
    # present (see LibraryDeletedError), which this same folder_name can
    # carry if a library with this exact name was deleted before. Recreating
    # a deleted library used to fail unconditionally here — the tombstone
    # was only ever cleared AFTER the CalibreLibrary(...) call already threw.
    _clear_deletion_tombstone(db, folder_name)
    # Creazione vera: e' l'unico posto, con l'importazione qui sotto, che
    # ha il diritto di far nascere una biblioteca (vedi bootstrap_library).
    CalibreLibrary(config.library_path(folder_name), crea=True)
    db.add(models.Library(
        name=name, folder_name=folder_name, path=config.library_path(folder_name),
        sort_order=_next_sort_order(db),
        # Chi la crea la possiede: e' l'unica assegnazione che non richiede
        # di chiedere niente a nessuno.
        owner_id=current_user.id,
    ))
    db.commit()
    log_message("info", "libraries", f"Created library: {name}")
    return {"status": "ok"}


async def _recompute_after_import(folder_name: str, write_queue: CalibreWriteQueue) -> None:
    """
    Fire-and-forget follow-up to a zero-copy library import: the imported
    folder can be an existing Calibre library with hundreds of books already
    in it, so computing every page count/hash synchronously inside the
    import request — the way the single-book upload paths do inline — would
    make that one request hang for minutes. Instead this just triggers the
    exact same per-library loops the "Ricalcola" buttons in Impostazioni
    already run by hand (POST .../recompute-pages and .../recompute-hashes),
    right after the import instead of leaving every imported book without a
    page count until someone remembers to press them.

    Runs on its own DB session: the request's own session is closed once the
    response is sent, well before a library-wide recompute over hundreds of
    books would finish.
    """
    db = database.SessionLocal()
    try:
        await recompute_page_counts(folder_name, db=db, write_queue=write_queue)
        recompute_hashes(folder_name, db=db)
        # Only meaningful once the pass above has ensured the `pages` custom
        # column exists and populated it for this newly-imported library —
        # doing this any earlier (e.g. inline in import_library itself)
        # would mark the cache dirty before there's anything real to
        # recompute from, and the next GET /authors would just cache zeros
        # for this library's authors again.
        author_stats_service.safe_mark_author_pages_dirty(db)
    except Exception as e:
        log_message("warning", "libraries", f"Automatic post-import recompute failed for '{folder_name}': {e}")
    finally:
        db.close()


@router.post("/import", responses={200: {"model": Esito}})
def import_library(
    payload: dict,
    background_tasks: BackgroundTasks,
    request: Request,
    db: Session = Depends(database.get_db),
    # Stesso permesso di create_library: le due rotte fanno la stessa cosa —
    # far nascere una biblioteca — e questa non chiedeva niente. Con un
    # `path` arbitrario creava anche un metadata.db dentro una cartella
    # qualunque del server.
    current_user: models.User = Depends(permessi.richiede_creare_biblioteche),
):
    """
    Zero-copy import of an existing Calibre library: we never duplicate the
    library's metadata.db or book files, only point at the external folder via
    a symlink under LIBRARIES_DIR. If the filesystem doesn't support symlinks
    we fail loudly instead of silently falling back to copying just the
    metadata.db (the previous behavior left a copy that referenced book files
    which weren't actually copied alongside it — a broken, misleading "import").

    Schedules _recompute_after_import as a background task once the import
    itself is done — see its own docstring for why this is async/background
    rather than inline like every other book-add path in this codebase.
    """
    name = payload.get("name")
    path = payload.get("path")
    if not name or not path:
        raise HTTPException(status_code=400, detail="Name and path required")

    folder_name = name.lower().replace(" ", "_")
    if db.query(models.Library).filter(models.Library.folder_name == folder_name).first():
        raise HTTPException(status_code=409, detail="A library with this name already exists")

    db_path = os.path.join(path, "metadata.db")
    if not os.path.exists(db_path):
        CalibreLibrary(path, crea=True)  # bootstraps a fresh Calibre-compatible metadata.db in place

    target_link = config.library_path(folder_name)
    if os.path.lexists(target_link):
        if os.path.islink(target_link):
            os.unlink(target_link)
        else:
            # An unregistered real folder is already sitting at this slug
            # (the common case — a name already used by a registered library —
            # is rejected above). Trash it rather than rmtree, same reasoning
            # as delete_library: never silently destroy real files on disk.
            os.makedirs(TRASH_DIR, exist_ok=True)
            shutil.move(target_link, os.path.join(TRASH_DIR, f"{folder_name}_{int(time.time())}"))

    try:
        os.symlink(path, target_link)
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=(
                f"Could not create a symlink to '{path}': the zero-copy import "
                f"needs a filesystem that supports symlinks ({exc})"
            ),
        )

    db.add(models.Library(
        name=name, folder_name=folder_name, path=target_link, sort_order=_next_sort_order(db),
    ))
    _clear_deletion_tombstone(db, folder_name)
    db.commit()
    # I libri di una biblioteca di Calibre entrano nel catalogo dal suo
    # metadata.db, come fa la migrazione 24 per tutte.
    _catalogo_dalla_cartella(db, folder_name, path)
    log_message("info", "libraries", f"Imported library: {name} from {path}")
    background_tasks.add_task(_recompute_after_import, folder_name, request.app.state.write_queue)
    return {"status": "ok"}


def _catalogo_dalla_cartella(db: Session, folder_name: str, cartella: str) -> None:
    """
    Riempie il catalogo di una biblioteca appena registrata, dal file del
    catalogo o dal metadata.db che ha nella cartella. Se non riesce, la
    registrazione si disfa: una biblioteca senza i suoi libri sembrerebbe
    vuota, ed e' peggio di un errore.
    """
    riga = db.query(models.Library).filter(models.Library.folder_name == folder_name).one()
    try:
        with database.engine.begin() as conn:
            library_snapshot.restore_library(conn, riga.id, cartella)
    except Exception as exc:
        db.delete(riga)
        db.commit()
        raise HTTPException(status_code=500, detail=f"Could not read the library's catalog: {exc}")


def _trash_entry_path(entry: str) -> str:
    """Resolves a trash listing id — always the literal subfolder name under
    _trash_libraries, e.g. "narrativa_1787094506" — to an absolute path,
    rejecting anything that could escape TRASH_DIR (this comes straight from
    a URL path parameter, not from a listing we generated ourselves)."""
    if not entry or "/" in entry or "\\" in entry or entry in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid trash folder name")
    path = os.path.abspath(os.path.join(TRASH_DIR, entry))
    if not path.startswith(os.path.abspath(TRASH_DIR) + os.sep):
        raise HTTPException(status_code=400, detail="Invalid trash folder name")
    return path


def _dir_size_bytes(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for fname in files:
            try:
                total += os.path.getsize(os.path.join(root, fname))
            except OSError:
                pass
    return total


@router.get("/trash", responses={200: {"model": CestinoBiblioteche}})
def list_trashed_libraries(_chi: models.User = Depends(auth.get_current_active_admin)):
    """
    Contents of _trash_libraries — folders moved there by delete_library/
    import_library instead of being deleted outright (see TRASH_DIR's own
    docstring above) with, until now, NO way to act on them at all: confirmed
    nothing else in this codebase ever reads from or writes into this
    directory besides those two call sites. Without this (and the
    restore/purge endpoints below), it only ever grows.
    """
    if not os.path.isdir(TRASH_DIR):
        return {"items": []}
    items = []
    for entry in sorted(os.listdir(TRASH_DIR)):
        full_path = os.path.join(TRASH_DIR, entry)
        if not os.path.isdir(full_path):
            continue
        # Every entry is named "{folder_name}_{unix_timestamp}" by the two
        # write sites above — rsplit once from the right so a folder_name
        # that itself contains underscores still parses correctly.
        folder_name, _, ts = entry.rpartition("_")
        deleted_at = None
        if ts.isdigit():
            try:
                deleted_at = quando(datetime.utcfromtimestamp(int(ts)))
            except (OverflowError, OSError, ValueError):
                deleted_at = None
        items.append({
            "id": entry,
            "folder_name": folder_name or entry,
            "deleted_at": deleted_at,
            "size_bytes": _dir_size_bytes(full_path),
        })
    return {"items": items}


@router.post("/trash/{entry}/restore", responses={200: {"model": BibliotecaRipristinata}})
def restore_trashed_library(
    entry: str,
    background_tasks: BackgroundTasks,
    request: Request,
    db: Session = Depends(database.get_db),
    # Come il purge accanto: il cestino contiene biblioteche di chiunque, e
    # elencarle o farne rinascere una non puo' essere alla portata di ogni
    # account. Il purge il controllo ce l'aveva, questi due no.
    _chi: models.User = Depends(auth.get_current_active_admin),
):
    """
    The reverse of delete_library: moves a trashed folder back to its
    original slug and re-registers it, same shape as import_library (down to
    reusing its own post-restore background recompute). Refuses outright
    rather than guessing whenever the slug is no longer free — silently
    overwriting whatever is there now would be exactly the kind of
    "eliminates real files with no undo" mistake TRASH_DIR exists to avoid.
    """
    trash_path = _trash_entry_path(entry)
    if not os.path.isdir(trash_path):
        raise HTTPException(status_code=404, detail="Trash entry not found")

    folder_name = entry.rpartition("_")[0]
    if not folder_name:
        raise HTTPException(status_code=400, detail="Could not reconstruct the library name from this entry")
    if db.query(models.Library).filter(models.Library.folder_name == folder_name).first():
        raise HTTPException(
            status_code=409,
            detail=f"A library called '{folder_name}' is already registered — remove it before restoring this one",
        )

    target_path = config.library_path(folder_name)
    if os.path.isdir(target_path):
        # The only legitimate reason this exists is delete_library's own
        # tombstone placeholder (an empty folder + DELETED_LIBRARY_MARKER) —
        # anything else is a real, unregistered folder already occupying
        # this slug, which must never be silently clobbered.
        if sorted(os.listdir(target_path)) not in ([], [DELETED_LIBRARY_MARKER]):
            raise HTTPException(
                status_code=409,
                detail=f"'{folder_name}' already exists on disk with content of its own — move or remove it before restoring",
            )
        shutil.rmtree(target_path)

    shutil.move(trash_path, target_path)
    db.add(models.Library(
        name=folder_name.replace("_", " ").capitalize(),
        folder_name=folder_name,
        path=target_path,
        sort_order=_next_sort_order(db),
    ))
    _clear_deletion_tombstone(db, folder_name)
    db.commit()
    # Il catalogo torna dal file che l'eliminazione ha lasciato nella
    # cartella, con gli stessi numeri dei libri (o dal metadata.db, se
    # la biblioteca era stata eliminata con la 1.x).
    _catalogo_dalla_cartella(db, folder_name, target_path)
    log_message("info", "libraries", f"Restored library '{folder_name}' from trash entry '{entry}'")
    background_tasks.add_task(_recompute_after_import, folder_name, request.app.state.write_queue)
    return {"status": "ok", "folder_name": folder_name}


@router.delete("/trash/{entry}", responses={200: {"model": Esito}})
def purge_trashed_library(
    entry: str,
    _admin: models.User = Depends(auth.get_current_active_admin),
):
    """Permanent, unrecoverable delete of one trash entry — the action
    TRASH_DIR was always missing a way to actually perform.

    Riservato a un amministratore: e' l'unica cancellazione del progetto
    da cui non si torna indietro."""
    trash_path = _trash_entry_path(entry)
    if not os.path.isdir(trash_path):
        raise HTTPException(status_code=404, detail="Trash entry not found")
    shutil.rmtree(trash_path)
    log_message("warning", "libraries", f"Permanently deleted trash entry '{entry}' ({trash_path})")
    return {"status": "ok"}


@router.post("/{name}/rescan", responses={200: {"model": BibliotecaRiscandita}})
async def rescan_library(
    name: str,
    db: Session = Depends(database.get_db),
    write_queue: CalibreWriteQueue = Depends(get_write_queue),
):
    """
    Indexes book folders that already exist on disk (Author/Title/file.ext)
    but aren't yet in this library's metadata.db — e.g. a library recovered
    without its index, or files copied in by hand outside the normal ingest
    flow. Files are read in place and never moved (unlike ingest import, which
    relocates staged files into the folder structure).

    Also computes BookHash for every format found here — this was the one
    path into a library that never did (ingest and recompute-hashes both
    already did), so a book that only ever entered its library via rescan had
    no row for a KOReader device's push_device_annotations to resolve its own
    reported hash against, and every annotation for it was silently dropped
    into that endpoint's 'unresolved' counter with no error anywhere.

    Same reasoning now applies to the page-count estimate: this used to be
    the one book-add path that left it uncomputed until someone ran the
    library-wide "Ricalcola" tool by hand (reported in use — a book that
    reached the server only via rescan showed up on a KOReader device with
    no page count at all).
    """
    folder_name = resolve_folder_name(db, name)
    library_path = config.library_path(folder_name)
    if not os.path.isdir(library_path):
        raise HTTPException(status_code=404, detail="Library not found")

    lib = CalibreLibrary(library_path)
    # Stesso motivo di recompute_page_counts: camminare l'intero albero della
    # libreria e poi hashare/contare pagine file per file sono lavori da
    # secondi, e questo e' un `async def`.
    already_indexed = await run_in_threadpool(lib.list_book_paths)
    candidates = await run_in_threadpool(
        library_scanner.find_unindexed_book_folders, library_path, already_indexed
    )
    page_settings = app_settings.get_page_count_settings(db)

    discovered_authors: set[str] = set()
    tenuti: list[int] = []
    for item in candidates:
        discovered_authors.update(string_to_authors(item["author"]))
        book_id = await write_queue.submit(
            "insert_book", {"title": item["title"], "author": item["author"]}, library_path
        )
        # Fermo per l'allineamento dei metadati nel file fino al commit delle
        # impronte, che qui arriva in fondo al giro (services/epub_aligner.py).
        # Se qualcosa solleva prima, la presa scade da sola.
        epub_aligner.hold(folder_name, book_id)
        tenuti.append(book_id)
        await write_queue.submit(
            "update_book", {"book_id": book_id, "fields": {"path": item["rel_dir"]}}, library_path
        )
        format_paths: dict[str, str] = {}
        for fmt in item["formats"]:
            await write_queue.submit(
                "add_format",
                {
                    "book_id": book_id,
                    "fmt": fmt["format"],
                    "size_bytes": fmt["size_bytes"],
                    "name": os.path.splitext(fmt["file_name"])[0],
                },
                library_path,
            )
            file_path = os.path.join(library_path, item["rel_dir"], fmt["file_name"])
            format_paths[fmt["format"]] = file_path

        if format_paths:
            preferred_fmt = page_counter.pick_preferred_format(list(format_paths.keys()))
            preferred_path = format_paths[preferred_fmt]
            pages = await run_in_threadpool(
                page_counter.count_pages,
                preferred_path, preferred_fmt, page_settings["mode"],
                page_settings["words_per_page"], page_settings["chars_per_page"],
            )
            if pages is not None:
                await write_queue.submit(
                    "update_book", {"book_id": book_id, "fields": page_count_fields(pages)}, library_path
                )
            # Le impronte, nel servizio: fino al 04/11/2026 si calcolavano qui
            # sopra, PRIMA che l'incorporamento del conteggio pagine
            # riscrivesse l'EPUB (125 impronte rotte su 157 in una biblioteca
            # reale). Dal 24/11/2026 il file non si riscrive piu', e la regola
            # sta comunque in un posto solo.
            try:
                await run_in_threadpool(
                    book_hash_service.chiudi_i_formati,
                    db, library_path, folder_name, book_id, format_paths,
                )
            except Exception as e:
                log_message("warning", "libraries",
                            f"Closing the formats failed for book {book_id}: {e}")
            # Le impronte si confermano libro per libro, non in fondo al
            # giro. Con il catalogo in app.db (Kolibre 2.0) la coda scrive
            # nello STESSO file della sessione, da un'altra connessione: le
            # impronte ancora aperte del libro di prima (chiudi_i_formati
            # scrive senza confermare) terrebbero il lucchetto, e
            # l'insert_book del libro dopo aspetterebbe questa richiesta, che
            # aspetta lui («database is locked»). Come recompute_page_counts.
            db.commit()
    db.commit()
    for book_id in tenuti:
        epub_aligner.release(folder_name, book_id)

    if candidates:
        author_stats_service.safe_mark_author_pages_dirty(db)
    author_ingest_hook.maybe_trigger_wiki_scrape(discovered_authors)
    log_message("info", "libraries", f"Rescan '{name}': indexed {len(candidates)} new book folder(s)")
    return {"status": "ok", "imported": len(candidates)}


@router.post("/{name}/recompute-pages", responses={200: {"model": ConteggiRicalcolati}})
async def recompute_page_counts(
    name: str,
    db: Session = Depends(database.get_db),
    write_queue: CalibreWriteQueue = Depends(get_write_queue),
):
    """
    (Re)computes the "Pagine (stimate)" value for every book in a library,
    using each book's first available format and the current global
    page-count settings (PUT /api/kolibre/settings/page-count). Needed for
    books that existed before this feature (imported/rescanned libraries),
    since normal ingest already computes it at import time.
    """
    folder_name = resolve_folder_name(db, name)
    library_path = config.library_path(folder_name)
    if not os.path.isdir(library_path):
        raise HTTPException(status_code=404, detail="Library not found")

    settings = app_settings.get_page_count_settings(db)
    lib = CalibreLibrary(library_path)
    updated = 0
    # run_in_threadpool su tutto cio' che apre file veri: questo endpoint e'
    # `async def`, quindi senza girava sull'event loop e per tutta la sua
    # durata OGNI altra richiesta al server si metteva in coda. Misurato:
    # 53 ms a libro, cioe' ~65 secondi su 1.216 libri, con le richieste
    # normali ritardate fino a 309 ms. La stessa cosa e' gia' fatta bene in
    # books.py (recompute pagine di un libro singolo); qui mancava.
    # recompute_hashes qui sotto non ne ha bisogno: e' `def` e basta, quindi
    # FastAPI lo manda gia' in un thread da solo.
    for book in await run_in_threadpool(lib.list_books):
        formats = lib.get_formats(book["id"])
        if not formats:
            continue
        fmt = page_counter.pick_preferred_format([f["format"] for f in formats])
        file_path = lib.get_format_file_path(book["id"], fmt)
        if not file_path:
            continue
        pages = await run_in_threadpool(
            page_counter.count_pages,
            file_path, fmt, settings["mode"], settings["words_per_page"], settings["chars_per_page"],
        )
        # Nello stesso giro si registra anche quanti caratteri ha il libro:
        # il testo e' gia' stato estratto per contare le pagine, e senza quel
        # numero una frazione di libro letta non si puo' tradurre in
        # caratteri letti (vedi stats_service). E' anche il modo in cui una
        # biblioteca esistente si riempie: questo e' il pulsante "Ricalcola
        # le pagine stimate" che si usa gia'.
        await run_in_threadpool(
            stats_service.registra_conteggio_testo, db, folder_name, book["id"], file_path, fmt
        )
        if pages is None:
            await run_in_threadpool(db.commit)
            continue
        await write_queue.submit(
            "update_book", {"book_id": book["id"], "fields": page_count_fields(pages)}, library_path
        )
        # Solo la colonna `pages`: dal 24/11/2026 il file non si tocca. Fino
        # al 17/11 questo pulsante riscriveva ogni EPUB della biblioteca senza
        # ricalcolare l'impronta (107 righe di consegna su 296, tutte qui).
        # Si passa da `chiudi_i_formati`, che registra le impronte dei file
        # come sono: la regola sta in un posto solo.
        try:
            percorsi = {}
            for f in formats:
                percorso = lib.get_format_file_path(book["id"], f["format"])
                if percorso:
                    percorsi[f["format"]] = percorso
            await run_in_threadpool(
                book_hash_service.chiudi_i_formati,
                db, library_path, folder_name, book["id"], percorsi,
            )
        except Exception as e:
            log_message("warning", "libraries",
                        f"Closing the formats failed for book {book['id']}: {e}")
        # A3 (01/12/2026): un commit per libro. Con un commit solo
        # alla fine app.db restava bloccato in scrittura per tutto il giro
        # (minuti, su una biblioteca grande): ogni altra scrittura del
        # server — una Sync, una nota, la coda dei file — aspettava, e dopo
        # il busy_timeout falliva.
        await run_in_threadpool(db.commit)
        updated += 1

    db.commit()
    log_message("info", "libraries", f"Recompute pages '{name}': updated {updated} book(s)")
    return {"status": "ok", "updated": updated}


@router.post("/{name}/recompute-hashes", responses={200: {"model": ConteggiRicalcolati}})
def recompute_hashes(name: str, db: Session = Depends(database.get_db)):
    """
    Computes/refreshes the KOReader-compatible partial-MD5 for every format of
    every book in a library — needed so a device's sync handshake can resolve
    its own reported hashes to a Calibre book. Normal ingest already computes
    this at import time; this catches books that existed before (imported or
    rescanned libraries).
    """
    folder_name = resolve_folder_name(db, name)
    library_path = config.library_path(folder_name)
    if not os.path.isdir(library_path):
        raise HTTPException(status_code=404, detail="Library not found")

    lib = CalibreLibrary(library_path)
    updated = 0
    for book in lib.list_books():
        percorsi = {}
        for fmt_info in lib.get_formats(book["id"]):
            fmt = fmt_info["format"]
            file_path = lib.get_format_file_path(book["id"], fmt)
            if file_path:
                percorsi[fmt] = file_path
        if not percorsi:
            continue
        # Si passa dalla stessa funzione degli altri percorsi perche' la
        # regola non abbia eccezioni — un'eccezione e' il posto dove il
        # prossimo difetto si nasconde.
        esito = book_hash_service.chiudi_i_formati(
            db, library_path, folder_name, book["id"], percorsi)
        # A3 (01/12/2026): un commit per libro, non uno alla fine.
        # Il lucchetto di scrittura di app.db si tiene per il tempo di un
        # libro, non per tutto il ricalcolo (minuti su una biblioteca
        # grande), e le altre scritture del server passano in mezzo.
        db.commit()
        updated += len(esito["impronte"])
    db.commit()

    log_message("info", "libraries", f"Recompute hashes '{name}': updated {updated} format(s)")
    return {"status": "ok", "updated": updated}


@router.post("/{name}/align-epub-metadata", responses={200: {"model": AllineamentoEpub}})
def align_epub_metadata(
    name: str,
    dry_run: bool = True,
    db: Session = Depends(database.get_db),
    _admin: models.User = Depends(auth.get_current_active_admin),
):
    """
    Riallinea ai metadati di metadata.db gli EPUB che dicono altro — il caso
    delle modifiche fatte con Calibre desktop, che non passano dalla coda di
    scrittura di Kolibre e quindi non accodano niente da sole.

    Solo amministratori: puo' riscrivere centinaia di file in una volta.
    `dry_run` (vero se non lo si dice) confronta e basta: conta i libri e ne
    da' gli id senza accodarli. Con `dry_run=false` li accoda; li riscrive
    il lavoratore in sottofondo (services/epub_aligner.py), la risposta non
    lo aspetta. Il confronto apre ogni EPUB: su una biblioteca grande e' una
    richiesta lenta, e per questo e' una `def` (gira nel threadpool).
    """
    folder_name = resolve_folder_name(db, name)
    if not os.path.isdir(config.library_path(folder_name)):
        raise HTTPException(status_code=404, detail="Library not found")
    esito = epub_aligner.enqueue_library(folder_name, dry_run=dry_run)
    return {"status": "ok", **esito}


@router.get("/{name}/book-paths", responses={200: {"model": PercorsiFuoriPosto}})
def analyze_book_paths(name: str, limit: int = 50, db: Session = Depends(database.get_db)):
    """
    Quali libri stanno in una cartella intestata a un autore che non e' piu'
    il loro. Sola lettura: serve a far vedere cosa si sta per spostare prima
    di spostarlo.

    `limit` limita solo gli ESEMPI riportati, non il conteggio: su una
    biblioteca grande non ha senso spedire diecimila righe a una pagina che
    ne mostra una manciata, ma il totale deve restare quello vero.
    """
    folder_name = resolve_folder_name(db, name)
    library_path = config.library_path(folder_name)
    if not os.path.isdir(library_path):
        raise HTTPException(status_code=404, detail="Library not found")

    fuori = CalibreLibrary(library_path).percorsi_fuori_posto()
    mancanti = [v for v in fuori if v["missing"]]
    spostabili = [v for v in fuori if not v["missing"]]
    return {
        "total": len(fuori),
        "movable": len(spostabili),
        "missing": len(mancanti),
        "sample": spostabili[:limit],
        "missing_sample": mancanti[:limit],
    }


@router.post("/{name}/book-paths/repair", responses={200: {"model": PercorsiRiparati}})
async def repair_book_paths(
    name: str,
    payload: dict | None = None,
    db: Session = Depends(database.get_db),
    write_queue: CalibreWriteQueue = Depends(get_write_queue),
):
    """
    Sposta i libri sotto la cartella dell'autore giusto.

    Passa dalla coda di scrittura come ogni altra modifica a metadata.db:
    spostare la cartella e aggiornare `books.path` sono la stessa operazione,
    e non deve intrecciarsi con altre scritture sulla stessa biblioteca.

    Accetta un `limit` perche' e' pensata per essere chiamata piu' volte: e'
    idempotente e riprendibile, quindi la pagina puo' avanzare a blocchi e
    mostrare a che punto e' senza bloccare tutto in un'unica richiesta lunga.
    """
    folder_name = resolve_folder_name(db, name)
    library_path = config.library_path(folder_name)
    if not os.path.isdir(library_path):
        raise HTTPException(status_code=404, detail="Library not found")

    payload = payload or {}
    esito = await write_queue.submit(
        "ripara_percorsi",
        {"book_ids": payload.get("ids"), "limite": int(payload.get("limit") or 0)},
        library_path,
    )
    log_message(
        "info", "libraries",
        f"Book paths '{name}': {esito['moved']} moved, "
        f"{len(esito['failed'])} failed, {esito['remaining']} still to do",
    )
    return {"status": "ok", **esito}


def purge_orphans_for_library(db: Session, folder_name: str) -> dict:
    """
    Rows that become pure dead weight once a library is really gone — no
    authored content, no path back to anything a user could want restored,
    unlike Highlight (see delete_library's own comment) or SavedChart (a
    user's own chart configuration, left alone for the same "authored
    content" reason). Split out from delete_library so the exact same
    cleanup can also be run once, by hand, for libraries deleted BEFORE this
    function existed (their DeletedLibraryFolder tombstone is already
    there — see the one-off admin script that calls this for each of them).

    Fino al blocco C6 (N2) si toglievano qui anche gli accoppiamenti a mano
    (`stats_hash_pairings`): sono diventati impronte storiche, che se ne
    vanno con `forget_library`.
    """
    counts = {
        "stats_cache": db.query(models.StatsCache).filter(models.StatsCache.library == folder_name).delete(),
        # Le impronte, vive e storiche (services/fingerprints.py): di una
        # biblioteca che se ne va non c'e' niente da riconoscere.
        "book_fingerprints": fingerprints.forget_library(db, folder_name),
        "pending_calibre_writes": db.query(models.PendingCalibreWrite).filter(
            models.PendingCalibreWrite.library_path == config.library_path(folder_name)
        ).delete(),
        # I libri in coda per l'allineamento degli EPUB (services/epub_aligner.py):
        # di una biblioteca che non c'e' piu' non c'e' niente da riscrivere.
        "epub_da_allineare": db.query(models.EpubDaAllineare).filter(
            models.EpubDaAllineare.library == folder_name
        ).delete(),
    }

    # A flagged-book row's own identity (device_id, local_path) has nothing
    # to do with any library — only clear the now-meaningless SUGGESTION
    # fields that pointed at the deleted one, never the row itself (deleting
    # it would silently drop a real "questo file non è mai stato accoppiato"
    # signal the device still needs surfaced).
    stale_candidates = db.query(models.DeviceFlaggedBook).filter(
        models.DeviceFlaggedBook.candidate_library == folder_name
    ).update({
        "candidate_library": None,
        "candidate_calibre_book_id": None,
        "candidate_title": None,
        "candidate_author": None,
    }, synchronize_session=False)
    # A queued 'overwrite'/'delete' action pointing at the deleted library
    # can never be applied by the plugin on its next sync — drop the whole
    # pending action, not just the library reference, so the row goes back
    # to plain "flagged, nothing queued" instead of retrying forever.
    stale_pending = db.query(models.DeviceFlaggedBook).filter(
        models.DeviceFlaggedBook.pending_action_library == folder_name
    ).update({
        "pending_action": None,
        "pending_action_library": None,
        "pending_action_calibre_book_id": None,
        "pending_action_format": None,
    }, synchronize_session=False)
    counts["device_flagged_book_candidates_cleared"] = stale_candidates
    counts["device_flagged_book_pending_actions_cleared"] = stale_pending
    return counts


@router.delete("/{name}", responses={200: {"model": Esito}})
def delete_library(
    name: str,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Riservato al PROPRIETARIO della biblioteca (e al fondatore).

    Decisione del 28/09/2026: cancellare non e' una modifica piu'
    grande delle altre, e' un'altra cosa. Chi puo' modificare puo' sbagliare
    un titolo; chi puo' cancellare porta via i libri a tutti quelli con cui
    la biblioteca e' condivisa. Prima bastava essere amministratore, e prima
    ancora — fino al 27/09 — bastava essere autenticati.

    `is_admin` esisteva sul modello Utente da sempre, `get_current_active_admin`
    era scritta in auth.py, e NESSUN endpoint la usava: qualunque utente
    autenticato poteva cancellare una biblioteca intera. Questo e questo solo
    e' il punto che si puo' chiudere senza aver prima deciso niente sul
    multiutente — chi possiede una biblioteca, chi la condivide e con quali
    livelli sono sei domande ancora aperte, ma "cancellare
    tutto non e' un gesto da ospite" non ne richiede nessuna.

    Il commento qui sotto sul cestino diceva gia' "until an admin empties the
    trash": il codice dava per scontato un controllo che non c'era."""
    folder_name = resolve_folder_name(db, name)
    lib_path = config.library_path(folder_name)
    row = db.query(models.Library).filter(models.Library.folder_name == folder_name).first()
    if not (os.path.exists(lib_path) or os.path.lexists(lib_path)) and not row:
        raise HTTPException(status_code=404, detail="Library not found")
    if row is not None and not permessi.puo_cancellare(db, current_user, row):
        raise HTTPException(status_code=403, detail=f"Only the owner can delete '{row.name}'.")

    if row is not None:
        # Con il catalogo in app.db la cartella da sola non contiene piu' i
        # libri: il catalogo della biblioteca si scrive in un file dentro la
        # cartella, che va nel cestino con lei (il ripristino lo rilegge),
        # e poi si toglie da app.db. Una biblioteca importata per
        # collegamento non va nel cestino (si toglie solo il collegamento):
        # il file finisce nella sua cartella vera, accanto al suo
        # metadata.db. Vedi catalog/library_snapshot.py.
        with database.engine.begin() as conn:
            if os.path.isdir(lib_path):
                library_snapshot.write_snapshot(conn, row.id, lib_path)
            library_snapshot.remove_library(conn, row.id)

    if os.path.islink(lib_path):
        # Zero-copy imported library: the real data lives elsewhere, untouched.
        # Removing the symlink is inherently safe, nothing to lose.
        os.unlink(lib_path)
    elif os.path.exists(lib_path):
        # This folder IS the library's actual storage — never permanently
        # delete real book files on a single click with no undo. Move it into
        # a timestamped trash folder instead of shutil.rmtree; recoverable
        # manually until an admin empties the trash for real.
        os.makedirs(TRASH_DIR, exist_ok=True)
        trashed_path = os.path.join(TRASH_DIR, f"{folder_name}_{int(time.time())}")
        shutil.move(lib_path, trashed_path)
        log_message("warning", "libraries", f"Library '{name}' moved to trash: {trashed_path}")

    # A fresh, empty folder holding ONLY the tombstone marker (see
    # bootstrap_library) — without this, the very next plain CalibreLibrary(...)
    # call for this folder_name (e.g. a cross-library book-title lookup keyed
    # off a stale BookHash/DeviceBook row, below) would silently recreate a
    # real, empty metadata.db here, undoing the deletion from the inside.
    os.makedirs(lib_path, exist_ok=True)
    with open(os.path.join(lib_path, DELETED_LIBRARY_MARKER), "w"):
        pass

    # Fingerprint/DeviceBook/ReadingPosition/ReadingSession rows for this
    # folder_name are all mechanical tracking data (a hash is just a
    # fingerprint, a DeviceBook row just "this file is on this device", a
    # reading position/session just "how far/how long" — none of it
    # authored content) — cascading them on every deletion, not just once
    # by hand, is what makes "elimina libreria" leave nothing dangling
    # behind for a real, confirmed-gone library ever again. Highlights
    # (actual notes/quotes the user wrote or selected) are the one
    # exception, deliberately left alone: real authored content shouldn't
    # silently vanish just because its library did, in case the trashed
    # folder (or a manual restore) ever makes calibre_book_id meaningful
    # again for this folder_name.
    db.query(models.DeviceBook).filter(models.DeviceBook.library == folder_name).delete()
    db.query(models.ReadingPosition).filter(models.ReadingPosition.library == folder_name).delete()
    db.query(models.ReadingSession).filter(models.ReadingSession.library == folder_name).delete()
    purge_orphans_for_library(db, folder_name)

    if row:
        db.delete(row)
    if not db.query(models.DeletedLibraryFolder).filter(models.DeletedLibraryFolder.folder_name == folder_name).first():
        db.add(models.DeletedLibraryFolder(folder_name=folder_name))
    db.commit()

    author_stats_service.safe_mark_author_pages_dirty(db)
    log_message("info", "libraries", f"Deleted library: {name}")
    return {"status": "ok"}


# ── Condividere una biblioteca ────────────────────────────────────────────

def _biblioteca(db: Session, name: str) -> models.Library:
    riga = db.query(models.Library).filter(
        models.Library.folder_name == resolve_folder_name(db, name)
    ).first()
    if not riga:
        raise HTTPException(status_code=404, detail="Library not found")
    return riga


@router.get("/{name}/permessi", responses={200: {"model": PermessiBiblioteca}})
def library_permissions(
    name: str,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Con chi e' condivisa questa biblioteca, e con che livello."""
    riga = _biblioteca(db, name)
    if not permessi.puo_leggere(db, current_user, riga):
        raise HTTPException(status_code=403, detail="You do not have access to this library.")
    nomi = {u.id: u.username for u in db.query(models.User).all()}
    condivisioni = db.query(models.LibraryPermission).filter(
        models.LibraryPermission.library_id == riga.id
    ).all()
    return {
        "library": riga.folder_name,
        "owner": nomi.get(riga.owner_id),
        "owner_id": riga.owner_id,
        "puoi_gestire": permessi.puo_gestire_permessi(db, current_user, riga),
        "condivisioni": [
            {
                "user_id": p.user_id, "username": nomi.get(p.user_id),
                "can_edit": p.can_edit, "can_share": p.can_share, "can_manage": p.can_manage,
            }
            for p in condivisioni if nomi.get(p.user_id)
        ],
    }


@router.put("/{name}/permessi", responses={200: {"model": PermessoScritto}})
def set_library_permission(
    name: str,
    payload: dict,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    Da', cambia o toglie l'accesso di una persona a questa biblioteca.
    Body: {"user_id": n, "can_edit": bool, "can_share": bool, "can_manage": bool}
    oppure {"user_id": n, "revoca": true}.

    Chi puo' **condividere** puo' dare accesso; chi puo' **gestire** puo'
    anche togliere e assegnare a sua volta i permessi di gestione. La
    differenza conta: condividere un libro e decidere chi altro puo'
    condividerlo sono due gesti diversi.

    Nessuno puo' dare piu' di quello che ha — tranne il proprietario e il
    fondatore, che hanno tutto. Senza questa regola, "condividere" sarebbe
    la scala che porta ovunque: basterebbe darsi can_manage da soli.
    """
    riga = _biblioteca(db, name)
    if not permessi.puo_condividere(db, current_user, riga):
        raise HTTPException(status_code=403, detail="You cannot share this library.")

    user_id = payload.get("user_id")
    destinatario = db.query(models.User).filter(models.User.id == user_id).first()
    if not destinatario:
        raise HTTPException(status_code=404, detail="User not found")
    if destinatario.id == riga.owner_id:
        raise HTTPException(status_code=400, detail="The owner already has every permission.")

    esistente = db.query(models.LibraryPermission).filter(
        models.LibraryPermission.library_id == riga.id,
        models.LibraryPermission.user_id == destinatario.id,
    ).first()

    if payload.get("revoca"):
        if not permessi.puo_gestire_permessi(db, current_user, riga):
            raise HTTPException(status_code=403, detail="Removing an access requires the permission to manage permissions.")
        if esistente:
            db.delete(esistente)
            db.commit()
        return {"status": "ok", "revocato": True}

    puo_gestire = permessi.puo_gestire_permessi(db, current_user, riga)
    voluto = {
        "can_edit": bool(payload.get("can_edit")),
        "can_share": bool(payload.get("can_share")),
        "can_manage": bool(payload.get("can_manage")),
    }
    if not puo_gestire and (voluto["can_share"] or voluto["can_manage"]):
        raise HTTPException(
            status_code=403,
            detail="You can grant access, not the power to share or manage in turn.",
        )
    # «Nessuno puo' dare piu' di quello che ha» era scritto nel docstring ma
    # valeva solo per can_share e can_manage: can_edit non era controllato,
    # quindi chi aveva can_share e NON can_edit poteva darlo lo stesso.
    if voluto["can_edit"] and not permessi.puo_modificare(db, current_user, riga):
        raise HTTPException(
            status_code=403,
            detail="You cannot grant edit permission on a library you cannot edit yourself.",
        )
    # E non lo si da' a se' stessi: con can_share ci si scriveva la propria
    # riga di permesso e ci si aggiungeva can_edit.
    if destinatario.id == current_user.id and not puo_gestire:
        raise HTTPException(
            status_code=403,
            detail="You cannot change your own permissions on this library.",
        )

    if esistente:
        for campo, valore in voluto.items():
            setattr(esistente, campo, valore)
    else:
        db.add(models.LibraryPermission(library_id=riga.id, user_id=destinatario.id, **voluto))
    db.commit()
    log_message("info", "auth", f"Permissions on '{riga.name}' updated for '{destinatario.username}'.")
    return {"status": "ok", **voluto}


@router.put("/{name}/proprietario", responses={200: {"model": ProprietarioScritto}})
def set_library_owner(
    name: str,
    payload: dict,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Passa la proprieta' a un'altra persona. Solo il proprietario (o il
    fondatore) puo' farlo: cedere e' un gesto del proprietario, non di chi
    amministra."""
    riga = _biblioteca(db, name)
    if not permessi.puo_cancellare(db, current_user, riga):
        raise HTTPException(status_code=403, detail="Only the owner can hand over the library.")
    nuovo = db.query(models.User).filter(models.User.id == payload.get("user_id")).first()
    if not nuovo:
        raise HTTPException(status_code=404, detail="User not found")
    vecchio_id = riga.owner_id
    riga.owner_id = nuovo.id
    # Il vecchio proprietario non resta fuori dalla sua biblioteca: prende
    # una condivisione piena. Cedere non e' cacciarsi.
    if vecchio_id and vecchio_id != nuovo.id:
        gia = db.query(models.LibraryPermission).filter(
            models.LibraryPermission.library_id == riga.id,
            models.LibraryPermission.user_id == vecchio_id,
        ).first()
        if not gia:
            db.add(models.LibraryPermission(
                library_id=riga.id, user_id=vecchio_id,
                can_edit=True, can_share=True, can_manage=True,
            ))
    # Una condivisione verso il nuovo proprietario non serve piu'.
    db.query(models.LibraryPermission).filter(
        models.LibraryPermission.library_id == riga.id,
        models.LibraryPermission.user_id == nuovo.id,
    ).delete(synchronize_session=False)
    db.commit()
    log_message("info", "auth", f"'{riga.name}' passa a '{nuovo.username}'.")
    return {"status": "ok", "owner": nuovo.username}
