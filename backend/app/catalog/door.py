"""
La porta del catalogo: `CatalogLibrary`, con la stessa interfaccia di
`CalibreLibrary` ma i dati in app.db (Kolibre 2.0, fase F2).

**Da zero.** Ogni pezzo del server che vuole un libro passa da
`CalibreLibrary(percorso_della_biblioteca)` e dai suoi 40 metodi. F2 lascia
quella porta com'e' — nomi, argomenti, risposte — e cambia quello che c'e'
dietro: non piu' il `metadata.db` della biblioteca, ma le tabelle del
catalogo (app/catalog/models.py). Le fotografie di F0 e le prove dicono se
la porta risponde ancora uguale.

**I numeri dei libri sono quelli del catalogo** (Kolibre 2.0, cambio
dell'id, blocco D-base). Fino alla migrazione 30 la porta riceveva e
restituiva il numero di Calibre, per biblioteca, e dentro lo traduceva con
`old_book_addresses` (decisione D1 di F2). Dalla 30 ogni dato punta a
`books.id`, unico in tutto Kolibre: la porta riceve e restituisce quello,
senza traduzioni. Un libro nuovo prende il suo id da `books.id`
(AUTOINCREMENT, mai riusato). La porta resta aperta su UNA biblioteca: un
id di un'altra biblioteca vale «libro che non c'e'» (`_own_id`).

**Come e' fatta.** Questo modulo e' l'impalcatura: la biblioteca dal nome
della cartella, la connessione, il controllo che un libro sia suo, la
creazione. I metodi stanno in tre moduli, per gruppi: letture
(`door_reads`), scritture di un libro (`door_writes`), entita' e colonne
(`door_entities`).

**La connessione** e' una connessione sqlite3 diretta ad app.db, non una
sessione di SQLAlchemy: il codice della porta di Calibre e' scritto cosi'
(`conn.execute(sql, parametri)`, righe come `sqlite3.Row`) e la nuova
lo ricalca, cosi' i due si confrontano a occhio metodo per metodo. Ha le
chiavi esterne accese e le funzioni SQL di Kolibre (`kolibre_senza_accenti`
per la ricerca).
"""

import os
import sqlite3
from contextlib import contextmanager
from typing import Optional

from .. import database
from ..calibre.connection import (
    PAGE_COUNT_COLUMN_LABEL, READ_FLAG_COLUMN_LABEL, LibraryMissingError,
)
from ..calibre.functions import register_calibre_functions
from .door_entities import DoorEntities
from .door_reads import DoorReads
from .door_writes import DoorWrites


def app_db_path() -> str:
    """Il file di app.db, dallo stesso URL che usa SQLAlchemy."""
    return database.engine.url.database


def open_catalog_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(app_db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    register_calibre_functions(conn)
    return conn


class LibraryNotRegisteredError(LibraryMissingError):
    """La cartella c'e', ma in app.db non c'e' la biblioteca."""


# Le due colonne che ogni biblioteca ha (vedi calibre/connection.py):
# le pagine stimate e la spunta «letto». Dalla 6.9 i VALORI di «letto» sono
# per persona e stanno in `user_books` (services/user_books.py): la colonna
# resta come posto in cui la webapp la mostra, la filtra e la ordina.
_DEFAULT_COLUMNS = (
    (PAGE_COUNT_COLUMN_LABEL, "Pages (estimated)", "int", "{}"),
    (READ_FLAG_COLUMN_LABEL, "Read", "bool",
     '{"description": "Ticked by hand when the book has been finished."}'),
)


class DoorBase:
    """L'impalcatura comune ai tre gruppi di metodi."""

    # Gli stessi separatori della porta di Calibre, per le liste dentro
    # un campo (identificatori, autori).
    _ID_PAIR_SEP = "\x1e"
    _ID_KV_SEP = "\x1f"

    def __init__(self, path: str, crea: bool = False):
        self.path = path
        self.folder = os.path.basename(os.path.normpath(path))
        # `db_path` resta: e' la chiave della cache degli elenchi
        # (dimentica_lista_libri) e qualche chiamante la usa come nome
        # della biblioteca. Il file non si apre piu'.
        self.db_path = os.path.join(path, "metadata.db")
        if crea:
            os.makedirs(path, exist_ok=True)
        elif not os.path.isdir(path):
            raise LibraryMissingError(f"No library in {path}")
        self._library_id: Optional[int] = None

    # ── La biblioteca ──────────────────────────────────────────────────

    @property
    def library_id(self) -> int:
        """
        L'id della biblioteca in app.db, trovato dal nome della cartella.

        Si cerca alla prima richiesta e non nel costruttore: chi crea una
        biblioteca apre la porta con `crea=True` PRIMA di scrivere la riga
        in `libraries` (cosi' fa la creazione, e cosi' fanno le prove).
        Alla prima lettura la riga c'e'; se non c'e', e' un nome sbagliato
        e lo si dice. La riga si cerca fra le biblioteche vive
        (`live_libraries`): per la porta una biblioteca nel cestino non c'e'
        (Q13 b), e chi la apre riceve lo stesso «non registrata» (404). Alla prima richiesta si assicurano anche le due
        colonne di ogni biblioteca, come faceva l'apertura di Calibre.
        """
        if self._library_id is None:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT id FROM live_libraries WHERE folder_name = ?", (self.folder,)
                ).fetchone()
                if row is None:
                    raise LibraryNotRegisteredError(f"No library registered for {self.path}")
                self._library_id = row["id"]
                self._ensure_default_columns(conn)
                conn.commit()
        return self._library_id

    def _ensure_default_columns(self, conn) -> None:
        # Prima si guarda, e si scrive solo se manca qualcosa. Un INSERT,
        # anche quando poi non inserisce niente (OR IGNORE), chiede a SQLite
        # il lucchetto di scrittura di tutto app.db: con l'INSERT diretto
        # ogni porta nuova faceva una scrittura alla sua PRIMA LETTURA, e una
        # richiesta che teneva una scrittura aperta nella sua sessione
        # (aggiunte non ancora confermate) e poi leggeva un libro restava
        # ferma ad aspettare se stessa fino a «database is locked» (trovato
        # da la_data_della_consegna con l'interruttore acceso: l'handshake
        # del lettore). Le due colonne si mettono una volta sola, alla prima
        # apertura della biblioteca: dopo, la prima lettura legge e basta.
        presenti = {r["label"] for r in conn.execute(
            "SELECT label FROM custom_columns WHERE library_id = ?", (self._library_id,))}
        for label, name, datatype, display in _DEFAULT_COLUMNS:
            if label in presenti:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO custom_columns (library_id, label, name, datatype, display) "
                "VALUES (?, ?, ?, ?, ?)", (self._library_id, label, name, datatype, display))

    @contextmanager
    def _conn(self):
        conn = open_catalog_connection()
        try:
            yield conn
        finally:
            conn.close()

    # ── I numeri ───────────────────────────────────────────────────────
    #
    # Dalla migrazione 30 il numero di un libro e' uno solo, `books.id`:
    # quello che passa dalla porta e' lo stesso delle righe del catalogo.
    # La porta pero' resta di UNA biblioteca: un id che esiste ma e' di
    # un'altra biblioteca vale «libro che non c'e'», come un id che non
    # esiste affatto. Nessun metodo agisce mai sul libro di un'altra
    # biblioteca, nemmeno se chi chiama gli passa l'id sbagliato.

    def _own_id(self, conn, book_id) -> Optional[int]:
        """
        `book_id` se il libro esiste, e' di questa biblioteca e non e' nel
        cestino, altrimenti None.

        **Il cestino** (blocco D10): un libro nel cestino vale «libro che non
        c'e'» per ogni metodo della porta, letture e scritture. Lo legge e lo
        tocca solo services/book_trash.py (ripristino e cancellazione vera).
        """
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return None
        row = conn.execute(
            "SELECT id FROM live_books WHERE id = ? AND library_id = ?",
            (book_id, self.library_id)).fetchone()
        return row["id"] if row else None


class CatalogLibrary(DoorReads, DoorWrites, DoorEntities, DoorBase):
    """La porta del catalogo. I metodi stanno nei tre moduli door_*."""
