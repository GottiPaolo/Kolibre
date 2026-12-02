"""
La porta del catalogo: `CatalogLibrary`, con la stessa interfaccia di
`CalibreLibrary` ma i dati in app.db (Kolibre 2.0, fase F2).

**Da zero.** Ogni pezzo del server che vuole un libro passa da
`CalibreLibrary(percorso_della_biblioteca)` e dai suoi 40 metodi. F2 lascia
quella porta com'e' — nomi, argomenti, risposte — e cambia quello che c'e'
dietro: non piu' il `metadata.db` della biblioteca, ma le tabelle del
catalogo (app/catalog/models.py). Le fotografie di F0 e le prove dicono se
la porta risponde ancora uguale.

**I numeri dei libri, fuori dalla porta, restano quelli di oggi** (decisione
D1 del piano di F2). Sessioni, note, impronte e lettori indicano un libro con
(biblioteca, numero di Calibre) fino alla migrazione 25 (F3). Quindi la
porta riceve e restituisce quel numero, e dentro lo traduce nel numero del
catalogo con `old_book_addresses`. Un libro nuovo prende il prossimo numero
della sua biblioteca, come faceva Calibre. In F3-F4 la traduzione si sposta
ai bordi e quella tabella torna un debito e basta.

**Come e' fatta.** Questo modulo e' l'impalcatura: la biblioteca dal nome
della cartella, la connessione, la traduzione dei numeri, la creazione. I
metodi stanno in tre moduli, per gruppi: letture (`door_reads`), scritture
di un libro (`door_writes`), entita' e colonne (`door_entities`).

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
    DELETED_LIBRARY_MARKER, PAGE_COUNT_COLUMN_LABEL, READ_FLAG_COLUMN_LABEL,
    LibraryDeletedError, LibraryMissingError,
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
# le pagine stimate e la spunta «letto».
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
        if os.path.exists(os.path.join(path, DELETED_LIBRARY_MARKER)):
            raise LibraryDeletedError(f"Library folder was explicitly deleted: {path}")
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
        e lo si dice. Alla prima richiesta si assicurano anche le due
        colonne di ogni biblioteca, come faceva l'apertura di Calibre.
        """
        if self._library_id is None:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT id FROM libraries WHERE folder_name = ?", (self.folder,)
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
    # «old» e' il numero di oggi, quello che passa dalla porta; «new» e'
    # l'id del catalogo. Nessun metodo pubblico restituisce un «new».

    def _new_id(self, conn, old_id: int) -> Optional[int]:
        row = conn.execute(
            "SELECT book_id FROM old_book_addresses WHERE library_id = ? AND old_book_id = ?",
            (self.library_id, old_id)).fetchone()
        return row["book_id"] if row else None

    def _old_ids(self, conn) -> dict:
        """new → old, per tutta la biblioteca."""
        return {r["book_id"]: r["old_book_id"] for r in conn.execute(
            "SELECT book_id, old_book_id FROM old_book_addresses WHERE library_id = ?",
            (self.library_id,))}

    def _next_old_id(self, conn) -> int:
        """
        Il numero per un libro nuovo: uno piu' del massimo MAI dato nella
        biblioteca, come faceva Calibre (`books.id` AUTOINCREMENT). Il
        contatore (LibraryBookCounter) avanza nella stessa transazione di
        chi inserisce il libro: se l'inserimento fallisce, torna indietro
        con lui. Il massimo delle righe vive c'e' per sicurezza, se il
        contatore mancasse o fosse indietro.
        """
        lib = self.library_id
        row = conn.execute(
            "SELECT MAX(COALESCE((SELECT last_old_book_id FROM library_book_counters "
            "WHERE library_id = ?), 0), "
            "COALESCE((SELECT MAX(old_book_id) FROM old_book_addresses WHERE library_id = ?), 0)) AS m",
            (lib, lib)).fetchone()
        nuovo = row["m"] + 1
        conn.execute(
            "INSERT INTO library_book_counters (library_id, last_old_book_id) VALUES (?, ?) "
            "ON CONFLICT(library_id) DO UPDATE SET last_old_book_id = excluded.last_old_book_id",
            (lib, nuovo))
        return nuovo


class CatalogLibrary(DoorReads, DoorWrites, DoorEntities, DoorBase):
    """La porta del catalogo. I metodi stanno nei tre moduli door_*."""
