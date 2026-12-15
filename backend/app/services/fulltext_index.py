"""
Real full-text search: a per-library SQLite FTS5 index kept in a separate
`fulltext.db` file next to each library's `metadata.db` — never inside it, so
a real Calibre-compatible library folder stays exactly what Calibre itself
would produce, openable by Calibre Desktop without surprises.

Modeled on Calibre's own approach (src/calibre/db/fts/ in the calibre
source): a separate FTS5-backed database, one row of extracted plain text per
(book, format), with SQLite's native `snippet()` doing the highlighted-excerpt
work. Deliberately simpler in scope: no per-format dirty-tracking, text extraction is pure Python (pypdf / the same
zipfile+regex approach as page_counter.py) rather than shelling out to
`pdftotext`, and the query string is passed straight to FTS5 MATCH — its
native syntax already gives us everything asked for: implicit AND between
bare words, `"exact phrase"` for phrase search, case-insensitivity and
punctuation-as-separator via the unicode61 tokenizer, all for free.

**L'indicizzazione e' un lavoro della coda unica** (tappa 1b del piano API;
services/jobs.py e services/library_jobs.py). Fino alla 1b una biblioteca si
indicizzava in un thread suo, con l'avanzamento in un dizionario in memoria
e senza modo di fermarla. Ora:

  * `library.index_fulltext` (corsia `bulk`): tutta la biblioteca, un libro
    alla volta, fermabile fra un libro e l'altro; dopo un riavvio riparte da
    solo e salta i libri gia' indicizzati;
  * `book.index_fulltext` (corsia `fast`): un libro solo, per quando il suo
    file cambia.

L'avanzamento che `/api/kolibre/fulltext/status` mostra (`progress`) si
legge dalla riga del lavoro, con la stessa forma di prima.
"""

import json
import os
import re
import sqlite3
import time
from typing import Optional

from . import jobs, library_jobs, page_counter
from .. import config, database
from ..logging_utils import log_message

FULLTEXT_DB_FILENAME = "fulltext.db"

# rowid-keyed, not book-id-keyed: FTS5 tables are naturally rowid tables, and
# we look up by book_id via a plain column instead of trying to force rowid
# to double as the Calibre book id (a book can have zero or one indexed row,
# never more, since only the preferred format is indexed).
_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS books_fts USING fts5(
    text,
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS fts_meta (
    book_id INTEGER PRIMARY KEY,
    fts_rowid INTEGER NOT NULL,
    format TEXT NOT NULL,
    indexed_at REAL NOT NULL
);
"""

def _db_path(library_path: str) -> str:
    return os.path.join(library_path, FULLTEXT_DB_FILENAME)


# **La forma degli id dell'indice** (cambio dell'id, Kolibre 2.0,
# migrazione 30), scritta in `PRAGMA user_version` del file. Fino alla 1.x
# `fts_meta.book_id` era il numero di Calibre del libro nella sua
# biblioteca; dalla 30 e' `books.id`, e i numeri vecchi indicano altri libri:
# una ricerca mostrerebbe il titolo sbagliato accanto al brano trovato. Un
# indice di una forma piu' vecchia (compreso uno caricato dal plugin di
# Calibre, che porta i numeri della biblioteca di Calibre) si svuota alla
# prima apertura, e si ricostruisce con «Reindicizza» (POST
# /fulltext/reindex): la reindicizzazione senza `force` rifa' tutti i libri
# che l'indice non ha.
ID_SCHEME = 2


def _connect(library_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(library_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    if conn.execute("PRAGMA user_version").fetchone()[0] < ID_SCHEME:
        vecchie = conn.execute("SELECT COUNT(*) FROM fts_meta").fetchone()[0]
        if vecchie:
            conn.execute("DELETE FROM books_fts")
            conn.execute("DELETE FROM fts_meta")
            log_message("warning", "fulltext",
                        f"Full-text index of '{library_path}' was built with the book numbers of "
                        f"before the change of ids: {vecchie} entries dropped, reindex the library")
        conn.execute(f"PRAGMA user_version = {ID_SCHEME}")
        conn.commit()
    return conn


_WHITESPACE_RE = re.compile(r"\s+")


def extract_text(file_path: str, fmt: str) -> str:
    """Best-effort plain-text extraction; '' (not None) if the format isn't
    supported or extraction fails, so callers can index-and-skip uniformly."""
    fmt = fmt.upper()
    if not os.path.exists(file_path):
        return ""
    try:
        if fmt == "EPUB":
            return _WHITESPACE_RE.sub(" ", page_counter._extract_epub_text(file_path) or "").strip()
        if fmt == "PDF":
            return _WHITESPACE_RE.sub(" ", _extract_pdf_text(file_path)).strip()
        if fmt == "TXT":
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                return _WHITESPACE_RE.sub(" ", f.read()).strip()
    except Exception as e:
        log_message("warning", "fulltext", f"Error extracting text for fulltext index ({fmt}): {e}")
    return ""


def _extract_pdf_text(pdf_path: str) -> str:
    from pypdf import PdfReader
    reader = PdfReader(pdf_path)
    parts = []
    for page in reader.pages:
        try:
            parts.append(page.extract_text() or "")
        except Exception:
            continue
    return "\n".join(parts)


def index_book(library_path: str, book_id: int, fmt: str, file_path: str) -> bool:
    """(Re)indexes a single book's preferred format. Returns whether any
    (possibly empty) text was actually indexed — False only on a hard
    extraction failure, so callers can tell "indexed, just has no text" (a
    scanned-image PDF, say) apart from "never even tried"."""
    text = extract_text(file_path, fmt)
    conn = _connect(library_path)
    try:
        existing = conn.execute("SELECT fts_rowid FROM fts_meta WHERE book_id = ?", (book_id,)).fetchone()
        if existing:
            conn.execute("DELETE FROM books_fts WHERE rowid = ?", (existing["fts_rowid"],))
        cur = conn.execute("INSERT INTO books_fts(text) VALUES (?)", (text,))
        fts_rowid = cur.lastrowid
        conn.execute(
            "INSERT INTO fts_meta(book_id, fts_rowid, format, indexed_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(book_id) DO UPDATE SET fts_rowid=excluded.fts_rowid, format=excluded.format, indexed_at=excluded.indexed_at",
            (book_id, fts_rowid, fmt, time.time()),
        )
        conn.commit()
        return True
    finally:
        conn.close()


def remove_book_index(library_path: str, book_id: int) -> None:
    conn = _connect(library_path)
    try:
        existing = conn.execute("SELECT fts_rowid FROM fts_meta WHERE book_id = ?", (book_id,)).fetchone()
        if existing:
            conn.execute("DELETE FROM books_fts WHERE rowid = ?", (existing["fts_rowid"],))
            conn.execute("DELETE FROM fts_meta WHERE book_id = ?", (book_id,))
            conn.commit()
    finally:
        conn.close()


def get_status(library_path: str, library: Optional[str] = None) -> dict:
    """Quanti libri ha l'indice, e (con la cartella `library`) l'avanzamento
    dell'ultima indicizzazione di quella biblioteca, vedi `progress`."""
    conn = _connect(library_path)
    try:
        indexed = conn.execute("SELECT COUNT(*) AS c FROM fts_meta").fetchone()["c"]
    finally:
        conn.close()
    return {"indexed": indexed, "progress": progress(library) if library else None}


def progress(library: str) -> Optional[dict]:
    """
    L'avanzamento dell'indicizzazione di una biblioteca, letto dall'ultimo
    lavoro `library.index_fulltext`, nella forma di sempre: `done`, `total`,
    `running` e, a lavoro finito, `stopped_by_limit`. None se la biblioteca
    non e' mai stata indicizzata (o se il lavoro non c'e' piu' nello
    storico della coda).

    Un lavoro ancora in attesa conta come `running`: e' quello che il sito
    vedeva quando il thread partiva subito.
    """
    righe = library_jobs.find_jobs(library_jobs.LIBRARY_FULLTEXT, None, library_jobs.library_id_of(library))
    job = next((j for j in righe if _cartella(j) == library), None)
    if job is None:
        return None
    fuori = {"done": job.progress_current or 0, "total": job.progress_total or 0,
             "running": library_jobs.is_running(job)}
    if job.status in jobs.FINAL:
        try:
            risultato = json.loads(job.result_json or "{}") or {}
        except ValueError:
            risultato = {}
        fuori["stopped_by_limit"] = bool(risultato.get("stopped_by_limit"))
    return fuori


def _is_up_to_date(library_path: str, book_id: int, fmt: str, file_path: str) -> bool:
    """Se questo libro è già indicizzato, nello stesso formato, e il file non
    è stato toccato dopo l'indicizzazione, non c'è niente da rifare.

    Confronto mtime vs indexed_at invece di una colonna dedicata: fulltext.db
    è una cache derivata, e questo evita una migrazione di schema su un file
    che esiste già in produzione. Un file SOSTITUITO con una copia più
    vecchia sfuggirebbe al controllo — per quel caso (e per quando cambia
    l'estrattore stesso) c'è `force`.
    """
    conn = _connect(library_path)
    try:
        row = conn.execute("SELECT format, indexed_at FROM fts_meta WHERE book_id = ?", (book_id,)).fetchone()
    finally:
        conn.close()
    if not row or row["format"] != fmt:
        return False
    try:
        return os.path.getmtime(file_path) <= row["indexed_at"]
    except OSError:
        return False


def index_size_bytes(library_path: str) -> int:
    """Quanto pesa l'indice di questa biblioteca, zero se non esiste."""
    try:
        return os.path.getsize(os.path.join(library_path, FULLTEXT_DB_FILENAME))
    except OSError:
        return 0


def start_reindex(library: str, force: bool = False, max_bytes: int = 0, user_id=None,
                  trigger_source: str = "api") -> Optional[int]:
    """
    Mette in coda l'indicizzazione di una biblioteca (`library.index_fulltext`)
    e torna l'id del lavoro; None (niente di nuovo) se ce n'e' gia' una in
    coda o in corso per quella biblioteca.

    Di default salta i libri già indicizzati e non più modificati: estrarre
    il testo da un PDF è costoso (pypdf, pure Python) e su una libreria da
    mille libri una passata completa tiene un core occupato per parecchio
    tempo. Prima ogni riindicizzazione ripartiva da zero, quindi il costo si
    ripagava una volta sola e poi si ripeteva identico a ogni click.
    `force=True` rifà tutto, per quando cambia l'estrattore.

    `max_bytes` (0 = nessun tetto) ferma l'indicizzazione quando il file
    dell'indice raggiunge quella dimensione. L'indice contiene il testo
    estratto di ogni libro — circa 1,6 MB a libro misurati su un impianto
    reale — quindi cresce senza un limite naturale: a 100.000 libri
    sarebbero 160 GB sullo stesso disco delle biblioteche. Fermarsi non
    cancella niente e non spegne la ricerca: quello che c'e' resta
    cercabile, semplicemente non se ne aggiunge altro finche' il tetto non
    viene alzato.
    """
    library_id = library_jobs.library_id_of(library)
    gia = library_jobs.find_jobs(library_jobs.LIBRARY_FULLTEXT, jobs.ACTIVE, library_id)
    if any(_cartella(j) == library for j in gia):
        return None
    return jobs.enqueue(
        library_jobs.LIBRARY_FULLTEXT,
        {"library": library, "force": bool(force), "max_bytes": int(max_bytes or 0)},
        library_id=library_id, resource_lock=f"library:{library_id or library}:fts",
        dedupe_key=f"library:{library_id or library}:fts",
        priority=library_jobs.PRIORITY_USER if trigger_source == "api" else library_jobs.PRIORITY_HOOK,
        trigger_source=trigger_source, user_id=user_id,
    )


def active_job(library: str):
    """Il lavoro `library.index_fulltext` di questa biblioteca ancora in coda
    o in corso (il piu' vecchio), o None."""
    gia = library_jobs.find_jobs(library_jobs.LIBRARY_FULLTEXT, jobs.ACTIVE,
                                 library_jobs.library_id_of(library), newest_first=False)
    return next((j for j in gia if _cartella(j) == library), None)


def library_status(db, library: str) -> dict:
    """
    Lo stato della ricerca nel testo di una biblioteca, comune a
    `/api/kolibre/fulltext/status` e a `/api/v1/libraries/{slug}/fulltext/status`:
    `enabled`, `indexed` (i libri nell'indice), `total` (i libri della
    biblioteca), `progress` (l'ultima indicizzazione, vedi `progress`), e
    quanto pesa l'indice rispetto al suo tetto. L'indice contiene il testo
    di ogni libro e cresce senza un limite naturale (~1,6 MB a libro):
    quanto pesa e quanto puo' pesare sono due numeri che vanno detti, non
    scoperti quando il disco e' pieno.
    """
    from ..calibre.library import CalibreLibrary
    from . import app_settings
    percorso = config.library_path(library)
    total = len(CalibreLibrary(percorso).list_books())
    status = get_status(percorso, library)
    tetto_gb = app_settings.get_fulltext_limit_gb(db)
    dimensione = index_size_bytes(percorso)
    return {
        "enabled": app_settings.is_fulltext_enabled(db, library),
        "indexed": status["indexed"],
        "total": total,
        "progress": status["progress"],
        "size_bytes": dimensione,
        "limit_gb": tetto_gb,
        "limit_reached": bool(tetto_gb) and dimensione >= tetto_gb * 1e9,
    }


# FTS5's snippet() wraps matches in \x01/\x02 (chosen precisely because real
# book text won't contain raw control characters) — the raw snippet text is
# HTML-escaped first (defense in depth: extraction strips tags but shouldn't
# be trusted to be perfectly clean), THEN the markers become real <b> tags,
# so nothing from the book's own content can inject markup into the result
# the frontend renders with v-html.
def snippet_to_html(raw: str) -> str:
    import html
    escaped = html.escape(raw)
    return escaped.replace("\x01", "<b>").replace("\x02", "</b>")


def search_library(library: str, query: str, limit: int = 40) -> list:
    """
    La ricerca nel testo di una biblioteca, coi dati del libro: comune a
    `/api/kolibre/fulltext/search` e a `/api/v1/fulltext/search`. Ogni
    risultato: `id`, `title`, `author`, `format`, `snippet_html` (il brano
    trovato, con `<b>` attorno alle parole cercate) e `rank`. Un libro che
    l'indice ha ma il catalogo no (cancellato) si salta.
    """
    from ..calibre.library import CalibreLibrary
    percorso = config.library_path(library)
    matches = search(percorso, query, limit=limit)
    books_by_id = {b["id"]: b for b in CalibreLibrary(percorso).list_books()}
    results = []
    for m in matches:
        book = books_by_id.get(m["book_id"])
        if not book:
            continue
        results.append({"id": book["id"], "title": book["title"], "author": book["author"],
                        "format": m["format"], "snippet_html": snippet_to_html(m["snippet"]),
                        "rank": m["rank"]})
    return results


def _cartella(job) -> Optional[str]:
    """La cartella della biblioteca di un lavoro d'indicizzazione."""
    try:
        return json.loads(job.payload_json or "{}").get("library")
    except ValueError:
        return None


def index_library(ctx) -> dict:
    """
    Il lavoro `library.index_fulltext`: indicizza i libri della biblioteca,
    uno alla volta, saltando quelli gia' a posto (salvo `force`).

    Fra un libro e l'altro guarda se qualcuno ha chiesto di fermarsi: il
    libro in corso finisce, gli altri restano per il prossimo giro, che li
    trova perche' salta solo quelli gia' indicizzati. La bassa priorita' la
    da' il lavoratore della corsia `bulk` (services/jobs.py): un server di
    casa ospita spesso anche altri servizi, e l'indicizzazione deve usare la
    CPU libera senza rubarla a loro ne' alle richieste di Kolibre.
    """
    from ..calibre.library import CalibreLibrary
    library = ctx.payload["library"]
    force = bool(ctx.payload.get("force"))
    max_bytes = int(ctx.payload.get("max_bytes") or 0)
    library_path = config.library_path(library)
    lib = CalibreLibrary(library_path)

    indexed = skipped = 0
    fermato_dal_tetto = False
    books = lib.list_books()
    passo = library_jobs.Pacer(ctx, len(books))
    done = 0
    for book in books:
        passo.checkpoint(done)
        formats = lib.get_formats(book["id"])
        if formats:
            fmt = page_counter.pick_preferred_format([f["format"] for f in formats])
            file_path = lib.get_format_file_path(book["id"], fmt)
            if file_path:
                if not force and _is_up_to_date(library_path, book["id"], fmt, file_path):
                    skipped += 1
                elif max_bytes and index_size_bytes(library_path) >= max_bytes:
                    # Si controlla PRIMA di indicizzare, non dopo: un
                    # libro grosso puo' far crescere l'indice di parecchio
                    # in un colpo solo, e il tetto deve essere un tetto,
                    # non una soglia che si scavalca sempre di un libro.
                    fermato_dal_tetto = True
                    break
                else:
                    # Prima di un libro che costa, il controllo si fa
                    # sempre: chi chiede di fermarsi non aspetta un PDF.
                    passo.checkpoint(done, heavy=True)
                    index_book(library_path, book["id"], fmt, file_path)
                    indexed += 1
        done += 1
    passo.done(done)
    if fermato_dal_tetto:
        log_message(
            "warning", "fulltext",
            f"Indexing stopped by the cap of {max_bytes / 1e9:.1f} GB: "
            f"{indexed} books indexed, {skipped} already up to date. Whatever is already indexed stays searchable.",
        )
    else:
        log_message(
            "info", "fulltext",
            f"Reindexing completed: {indexed} books indexed, {skipped} already up to date and skipped.",
        )
    return {"library": library, "indexed": indexed, "skipped": skipped,
            "stopped_by_limit": fermato_dal_tetto}


def index_book_later(book_id: int, db=None, delay: float = 0.0, trigger_source: str = "hook",
                     user_id=None) -> int:
    """Mette in coda l'indice di un libro solo (`book.index_fulltext`, corsia
    `fast`): per quando il suo file cambia, o a richiesta (`POST
    /api/v1/books/{book_id}/index-fulltext`). Un lavoro uguale ancora in
    attesa non si raddoppia."""
    return jobs.enqueue(library_jobs.BOOK_FULLTEXT, {}, book_id=book_id,
                        resource_lock=f"book:{book_id}", dedupe_key=f"book:{book_id}:fulltext",
                        delay=delay, trigger_source=trigger_source, user_id=user_id, db=db)


def index_one_book(ctx) -> dict:
    """
    Il lavoro `book.index_fulltext`: rifa' la riga dell'indice di un libro,
    dal suo formato preferito. Non fa niente se la ricerca a testo pieno e'
    spenta per la sua biblioteca, e toglie la riga se il libro non ha piu'
    un file da leggere.
    """
    from ..calibre.library import CalibreLibrary
    from . import app_settings, book_records
    book_id = int(ctx.book_id)
    db = database.SessionLocal()
    try:
        library = book_records.libraries_of(db, [book_id]).get(book_id)
        if library is None:
            return {"book_id": book_id, "skipped": "book not found"}
        if not app_settings.is_fulltext_enabled(db, library):
            return {"book_id": book_id, "skipped": "full-text search is off for this library"}
    finally:
        db.close()
    library_path = config.library_path(library)
    lib = CalibreLibrary(library_path)
    formats = lib.get_formats(book_id)
    fmt = page_counter.pick_preferred_format([f["format"] for f in formats]) if formats else None
    file_path = lib.get_format_file_path(book_id, fmt) if fmt else None
    if not file_path:
        remove_book_index(library_path, book_id)
        return {"book_id": book_id, "removed": True}
    index_book(library_path, book_id, fmt, file_path)
    return {"book_id": book_id, "format": fmt}


# FTS5's snippet() wants a byte-offset column index (0, our only column) and
# start/end markers we control — plain <b>/</b> since the surrounding text is
# our own extracted-and-stripped plain text, not raw book HTML, so there's no
# markup to collide with (and the frontend still HTML-escapes the non-tag
# portions before rendering, see services/operations/fulltext.py).
def search(library_path: str, query: str, limit: int = 40) -> list:
    conn = _connect(library_path)
    try:
        try:
            rows = conn.execute(
                "SELECT fm.book_id, fm.format, "
                "snippet(books_fts, 0, '\x01', '\x02', '…', 20) AS snippet, rank "
                "FROM books_fts JOIN fts_meta fm ON fm.fts_rowid = books_fts.rowid "
                "WHERE books_fts.text MATCH ? "
                "ORDER BY rank LIMIT ?",
                (query, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            # Malformed FTS5 query syntax (e.g. an unmatched quote the user
            # is still typing) — degrade to treating it as a single phrase
            # rather than erroring the whole search out from under them.
            safe_query = '"' + query.replace('"', '""') + '"'
            rows = conn.execute(
                "SELECT fm.book_id, fm.format, "
                "snippet(books_fts, 0, '\x01', '\x02', '…', 20) AS snippet, rank "
                "FROM books_fts JOIN fts_meta fm ON fm.fts_rowid = books_fts.rowid "
                "WHERE books_fts.text MATCH ? "
                "ORDER BY rank LIMIT ?",
                (safe_query, limit),
            ).fetchall()
        # `rank` (bm25: piu' basso, piu' pertinente) serve a chi unisce i
        # risultati di piu' biblioteche (GET /api/v1/fulltext/search).
        return [{"book_id": r["book_id"], "format": r["format"], "snippet": r["snippet"],
                 "rank": r["rank"]} for r in rows]
    finally:
        conn.close()
