"""
Real-time filesystem watcher for the ingest/staging folder, replacing the
previous "rescan the whole folder on every GET /api/kolibre/ingest" approach.
Uses watchdog so new files are staged into IngestedBook rows as soon as they
land on disk (e.g. via a Syncthing-synced folder, scp, Finder drag-and-drop),
not only when someone happens to open the Ingest page afterwards.
"""

import os
import threading

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from .. import config, models, database
from ..logging_utils import log_message
from . import ingest_folders, ingest_jobs, koreader_hash, metadata_parser

# Give a copy-in-progress file a moment to finish writing before we read it.
DEBOUNCE_SECONDS = 2.0

# Gli stati in cui una riga di staging "occupa" ancora il suo percorso: il
# file e' in attesa o sta venendo importato proprio adesso. SOLO questi
# bloccano una nuova messa in attesa dello stesso percorso. Una riga
# "confirmed" invece e' storia: il suo file e' stato spostato in biblioteca,
# e se allo stesso percorso c'e' DI NUOVO un file, e' un file nuovo — va
# rimesso in attesa, non ignorato. (22/11/2026: otto EPUB rimessi in ingest
# coi nomi di importazioni di settembre erano invisibili da giorni, perche'
# il controllo era "esiste una riga qualsiasi per questo percorso".)
ACTIVE_INGEST_STATUSES = ("pending", "importing")


def stage_ingest_file(db, file_path: str) -> bool:
    """
    Parses a file sitting in the ingest folder and inserts an IngestedBook
    staging row for it, unless an ACTIVE one (pending/importing) already
    exists for this exact path — a confirmed row from a past import does not
    hide a file dropped in again with the same name (see ACTIVE_INGEST_STATUSES).
    Shared by the real-time watcher below and by the plain poll-on-request
    fallback in services/operations/ingest.py (which still matters for files already present
    before the watcher started, or if it was ever restarted mid-copy).
    Returns True if a new row was actually created.
    """
    file_path = os.path.abspath(file_path)
    if not os.path.isfile(file_path) or os.path.basename(file_path).startswith('.'):
        return False
    # Con le sottocartelle per utente (21/11/2026) la sorveglianza e'
    # ricorsiva, e in vista entrano anche le cartelle di servizio dei
    # sincronizzatori (.stfolder, .stversions): niente di nascosto si stagia.
    if ingest_folders.is_hidden_ingest_path(file_path):
        return False
    if db.query(models.IngestedBook).filter(
        models.IngestedBook.file_path == file_path,
        models.IngestedBook.status.in_(ACTIVE_INGEST_STATUSES),
    ).first():
        return False

    # Il proprietario, dichiarato dal percorso (21/11/2026): un file in
    # `ingest/<id>-<utente>/` appartiene a quell'utente. L'id si accetta
    # solo se l'utente esiste davvero: una cartella `99-fantasma/` non
    # inventa un proprietario, il file resta «di nessuno» (NULL) e lo vede
    # l'amministratore — mai perso, mai attribuito per deduzione.
    owner_id = ingest_folders.owner_id_from_path(file_path)
    if owner_id is not None and not db.query(models.User.id).filter(models.User.id == owner_id).first():
        owner_id = None

    ext = os.path.splitext(file_path)[1].lower()
    filename = os.path.basename(file_path)
    meta = {"title": os.path.splitext(filename)[0], "author": None, "description": "", "tags": []}
    if ext == '.epub':
        meta = metadata_parser.parse_epub_metadata(file_path)
    elif ext == '.pdf':
        meta = metadata_parser.parse_pdf_metadata(file_path)

    item = models.IngestedBook(
        user_id=owner_id,
        file_path=file_path,
        filename=filename,
        file_format=ext.upper().replace('.', ''),
        file_size_bytes=os.path.getsize(file_path),
        # L'impronta di KOReader (l'MD5 parziale, voce 2.7, 08/12/2026),
        # calcolata adesso e una volta sola: dodici campioni da un kilobyte,
        # costa poco. Con questa l'avviso doppioni dell'ingest riconosce un
        # file che la biblioteca ha gia' (vive o storiche, in
        # book_fingerprints), qualunque cosa dicano i metadati. None se il
        # file non si legge: si mette in attesa lo stesso.
        file_hash=koreader_hash.partial_md5(file_path),
        title=meta.get("title") or os.path.splitext(filename)[0],
        author=meta.get("author"),
        description=meta.get("description"),
        tags=",".join(meta.get("tags") or []),
        series=meta.get("series"),
        series_index=meta.get("series_index"),
        language=meta.get("language"),
        isbn=meta.get("isbn"),
    )
    db.add(item)
    # flush (not commit) first: cover_path names the file after the row's own
    # id, so the id needs to exist before the file is written — a plain
    # add()+commit() would still be fine for the id itself (autoincrement is
    # assigned on flush regardless), but flushing explicitly here makes that
    # ordering dependency obvious rather than incidental.
    db.flush()
    cover_bytes = meta.get("cover_bytes")
    if cover_bytes:
        os.makedirs(config.INGEST_COVERS_DIR, exist_ok=True)
        cover_ext = meta.get("cover_ext") or ".jpg"
        cover_path = os.path.join(config.INGEST_COVERS_DIR, f"{item.id}{cover_ext}")
        try:
            with open(cover_path, "wb") as f:
                f.write(cover_bytes)
            item.cover_path = cover_path
        except OSError as e:
            log_message("warning", "ingest", f"Saving the cover to the staging folder failed for '{filename}': {e}")
    # Qualita' e pagine si misurano adesso, non quando qualcuno apre la
    # pagina: il punto di quei numeri e' scegliere fra due versioni dello
    # stesso libro PRIMA di importarlo, quindi devono essere gia' li' quando
    # guardi. Un lavoro della coda unica (ingest.analyze_item, tappa 1a del
    # piano API), che decide da se' che cosa sa misurare: un file grosso non
    # fa aspettare il watcher, e una raffica di file non fa partire una
    # raffica di thread.
    #
    # **Nella stessa sessione, e confermato con la voce** (`db=db`). Con una
    # sessione sua la coda chiedeva una seconda connessione mentre il
    # watcher tiene la prima: con una raffica di file (un thread del watcher
    # per file) le quindici connessioni del pool finivano tutte a thread che
    # ne aspettavano una sedicesima, e dopo 30 secondi il file cadeva senza
    # entrare. Trovato al banco della sosta 1 (36 file su 50 persi).
    ingest_jobs.analyze_item(item.id, db=db)
    db.commit()
    return True


class _IngestEventHandler(FileSystemEventHandler):
    """
    Debounces filesystem events per-path (a file copy fires multiple
    create/modify events) before handing the path to stage_ingest_file, and
    opens its own DB session since watchdog callbacks run on their own thread,
    not on the asyncio event loop.
    """

    def __init__(self):
        self._pending_timers = {}
        self._lock = threading.Lock()

    def _schedule(self, path: str) -> None:
        with self._lock:
            existing = self._pending_timers.get(path)
            if existing:
                existing.cancel()
            timer = threading.Timer(DEBOUNCE_SECONDS, self._process, args=(path,))
            self._pending_timers[path] = timer
            timer.start()

    def _process(self, path: str) -> None:
        with self._lock:
            self._pending_timers.pop(path, None)
        db = database.SessionLocal()
        try:
            if stage_ingest_file(db, path):
                log_message("info", "ingest", f"Watcher: new file in ingest '{os.path.basename(path)}'")
        finally:
            db.close()

    def on_created(self, event):
        if not event.is_directory:
            self._schedule(event.src_path)

    def on_moved(self, event):
        if not event.is_directory:
            self._schedule(event.dest_path)


_observer = None


def start_watcher() -> None:
    global _observer
    if _observer is not None:
        return
    os.makedirs(config.INGEST_DIR, exist_ok=True)
    _observer = Observer()
    # recursive=True dal 21/11/2026: dentro ingest c'e' una sottocartella
    # per utente (services/ingest_folders.py) e i file arrivano li'. Le
    # cartelle nuove — un utente creato a server acceso — entrano da sole
    # nella sorveglianza, e' il funzionamento normale di watchdog.
    _observer.schedule(_IngestEventHandler(), config.INGEST_DIR, recursive=True)
    _observer.start()
    log_message("info", "ingest", f"Watcher started on {config.INGEST_DIR}")


def stop_watcher() -> None:
    global _observer
    if _observer is not None:
        _observer.stop()
        _observer.join(timeout=5)
        _observer = None
