"""
La porta del catalogo, i metodi del gruppo «writes» (fase F2, blocco B2):
le scritture di UN libro. Ogni metodo ha lo stesso nome, gli stessi
argomenti e la stessa risposta del suo gemello in calibre/library.py, e
gli stessi effetti sul disco (cartelle, nomi dei file dei formati,
copertine, cartelle d'autore rimaste vuote).

**Da zero.** In Calibre una parte del lavoro la facevano i trigger di
`metadata.db`: il titolo per l'ordinamento (`title_sort`) e l'uuid di un
libro nuovo, il ricalcolo del titolo per l'ordinamento quando cambia il
titolo, la pulizia dei legami quando si elimina un libro. Il catalogo non
ha trigger: qui lo si fa a mano, con le stesse funzioni
(calibre/functions.py), e la pulizia la fanno le chiavi esterne
(`ondelete=CASCADE`, accese dalla connessione della porta).

**I numeri.** Ogni metodo pubblico riceve `books.id`, l'id del libro in
tutto Kolibre (dalla migrazione 30), e controlla con `_own_id` che sia di
questa biblioteca: un libro di un'altra biblioteca vale «libro che non
c'e'», e nessuna scrittura lo tocca. I metodi privati (`_link_authors`,
`_porta_a_posto`, ...) ricevono un id gia' controllato.

**Il numero nella cartella** `Titolo (numero)` (S4, decisione confermata
da pm il 03/12/2026). Un libro migrato dalla 1.x tiene la cartella col
numero di Calibre finche' non lo si rinomina: il percorso e' un dato
conservato, e il cambio dell'id non sposta niente. Quando autore o titolo
cambiano, la cartella si sposta e prende l'ID del libro: le cartelle non
portano due numerazioni per anni. «Percorsi fuori posto» confronta solo
autore e titolo (`_numero_della_cartella` gli da' il numero che la cartella
ha gia'), quindi un libro migrato non risulta fuori posto per il numero.

**Le date.** Il catalogo tiene istanti UTC senza fuso e, per la data di
pubblicazione, il giorno. Ogni valore che Calibre avrebbe scritto passa
dalle stesse conversioni della migrazione 24 (`calibre_instant`,
`calibre_day`): cosi' un libro scritto da questa porta e' identico a quello
che la migrazione produrrebbe dallo stesso libro scritto dalla porta
vecchia — ed e' proprio quello che la prova differenziale confronta.
"""

import base64
import logging
import os
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from typing import Optional

from ..calibre import book_paths
from ..calibre.functions import author_to_author_sort, make_uuid4, string_to_authors
from .import_calibre import calibre_day, calibre_instant
from .native_columns import native_column

_log = logging.getLogger("kolibre.catalog")


# Gli aiuti della porta vecchia (la cache degli elenchi, il rimedio ai
# traslochi a meta', la pulizia delle cartelle vuote, l'istante di
# Calibre) si prendono al momento dell'uso e non in cima al modulo:
# calibre/library.py importa a sua volta la porta del catalogo in fondo al
# file, e un import qui in cima
# chiuderebbe il cerchio a meta' (chi apre per primo questo modulo
# troverebbe `CatalogLibrary` non ancora definita).
def _old_door():
    from ..calibre import library
    return library


def dimentica_lista_libri(db_path: str) -> None:
    _old_door().dimentica_lista_libri(db_path)


def _rimetti_a_posto(spostamenti: list) -> None:
    _old_door()._rimetti_a_posto(spostamenti)


def _pulisci_cartelle_vuote(spostamenti: list, radice: str) -> None:
    _old_door()._pulisci_cartelle_vuote(spostamenti, radice)


def _now_iso() -> str:
    return _old_door()._now_iso()

# Il percorso provvisorio di un libro appena creato.
#
# In Calibre `insert_book` lascia `path` al suo default, la stringa vuota, e
# chi chiama registra la cartella vera subito dopo con
# `update_book(id, {"path": ...})` (la cartella contiene il numero del
# libro, che prima dell'inserimento non si conosce). Nel catalogo `path` e'
# NOT NULL e unico per biblioteca: due libri creati di seguito con la
# stringa vuota si scontrerebbero. Il provvisorio e' quindi unico (porta
# l'uuid del libro) e riconoscibile da questo prefisso, che non puo' essere
# una cartella vera di Calibre (comincia con un punto). Fuori dalla porta
# vale la stringa vuota: `stored_path`.
PENDING_PATH_PREFIX = ".kolibre-pending/"


def stored_path(value) -> str:
    """Il percorso come lo direbbe Calibre: vuoto se e' ancora provvisorio."""
    if not value or str(value).startswith(PENDING_PATH_PREFIX):
        return ""
    return value


def _db_instant(dt) -> Optional[str]:
    """Un istante come lo scrive la migrazione 24 (adattatore di sqlite3)."""
    return dt.isoformat(" ") if dt is not None else None


def _now_db() -> str:
    """`last_modified` di Calibre (`_now_iso`), portato nella forma del catalogo."""
    return _db_instant(calibre_instant(_now_iso()))


def _current_timestamp() -> str:
    """Il `CURRENT_TIMESTAMP` di sqlite: UTC, al secondo, senza fuso."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _db_day(value) -> Optional[str]:
    """La data di pubblicazione come giorno (D4), o None."""
    day = calibre_day(value)
    return day.isoformat() if day is not None else None


# I tipi di colonna personalizzata il cui valore e' testo (v_text). Per
# questi la stringa vuota e' un valore e si conserva, come faceva la porta
# vecchia sulle colonne che Kolibre crea (piatte); per gli altri tipi una
# stringa vuota e' «niente» (in Calibre finiva scritta tale e quale in una
# colonna numerica, e la migrazione 24 non l'avrebbe potuta leggere).
_TEXT_DATATYPES = ("text", "enumeration", "comments", "series", "composite")


def _custom_typed_value(datatype: str, value) -> Optional[dict]:
    """
    Il valore di una colonna personalizzata nelle quattro colonne del
    catalogo, con le stesse conversioni di `import_calibre._custom_value`
    (cosi' scrivere e migrare danno lo stesso risultato). None vuol dire
    «nessuna riga».
    """
    if value is None:
        return None
    if isinstance(value, str) and not value.strip() and datatype not in _TEXT_DATATYPES:
        return None
    if datatype in ("bool", "int", "rating"):
        # Come l'affinita' INTEGER di sqlite in Calibre: «512» e' 512, e un
        # «3.0» arrivato come testo vale 3.
        if isinstance(value, str):
            return {"v_int": int(float(value))}
        return {"v_int": int(value)}
    if datatype == "float":
        return {"v_real": float(value)}
    if datatype == "datetime":
        instant = calibre_instant(value)
        return {"v_date": _db_instant(instant)} if instant is not None else None
    return {"v_text": str(value)}


_NUMERO_IN_FONDO = re.compile(r"\((\d+)\)$")


def _numero_della_cartella(path: str, book_id: int) -> int:
    """
    Il numero che la cartella `Titolo (numero)` ha GIA', se ne ha uno,
    altrimenti l'id del libro. Serve solo a CONFRONTARE: un libro migrato
    dalla 1.x ha nella cartella il numero di Calibre, e non e' fuori posto
    per questo. Quando la cartella si sposta, prende l'id (S4).
    """
    ultima = (path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    trovato = _NUMERO_IN_FONDO.search(ultima)
    return int(trovato.group(1)) if trovato else book_id


def _missing_book(book_id) -> sqlite3.IntegrityError:
    """
    Lo stesso errore che davano i trigger `fkc_*` di Calibre scrivendo un
    legame per un libro che non c'e'.
    """
    return sqlite3.IntegrityError(f"Foreign key violation: book {book_id} not in books")


class DoorWrites:
    """Le scritture di un libro (vedi il docstring del modulo)."""

    # ── Gli aiuti comuni ────────────────────────────────────────────────

    def _require_own_id(self, conn, book_id: int) -> int:
        own_id = self._own_id(conn, book_id)
        if own_id is None:
            raise _missing_book(book_id)
        return own_id

    @staticmethod
    def _touch(conn, own_id: int, adesso: Optional[str] = None) -> None:
        conn.execute("UPDATE books SET modified_at = ? WHERE id = ?", (adesso or _now_db(), own_id))

    @staticmethod
    def _set_title(conn, own_id: int, title) -> None:
        """
        Il titolo e, se e' cambiato, il titolo per l'ordinamento: e' quello
        che faceva il trigger `books_update_trg` di Calibre. Il confronto e'
        senza maiuscole (la colonna di Calibre e' COLLATE NOCASE, e il
        trigger confronta OLD.title e NEW.title con quella): correggere solo
        le maiuscole del titolo lasciava l'ordinamento com'era, e cosi' qui.
        """
        conn.execute(
            "UPDATE books SET title_sort = title_sort(?) "
            "WHERE id = ? AND title <> ? COLLATE NOCASE",
            (title, own_id, title))
        conn.execute("UPDATE books SET title = ? WHERE id = ?", (title, own_id))

    def _upsert_library_entity(self, conn, tabella: str, nome: str) -> int:
        """
        Una serie, un'etichetta o un editore di questa biblioteca, creati al
        volo se mancano — come faceva `INSERT ... ON CONFLICT(name) DO
        NOTHING` in Calibre. Il nome e' unico senza badare alle maiuscole
        (colonna NOCASE): «gialli» trova «Gialli» e ne prende la grafia.
        Le colonne in piu' sono quelle che Calibre metteva da se': `link`
        vuoto, e per la serie `sort` dal trigger `series_insert_trg`.
        """
        if tabella == "series":
            conn.execute(
                "INSERT INTO series (library_id, name, sort, link) VALUES (?, ?, title_sort(?), '') "
                "ON CONFLICT(library_id, name) DO NOTHING", (self.library_id, nome, nome))
        elif tabella == "publishers":
            conn.execute(
                "INSERT INTO publishers (library_id, name, sort, link) VALUES (?, ?, NULL, '') "
                "ON CONFLICT(library_id, name) DO NOTHING", (self.library_id, nome))
        else:
            conn.execute(
                "INSERT INTO tags (library_id, name, link) VALUES (?, ?, '') "
                "ON CONFLICT(library_id, name) DO NOTHING", (self.library_id, nome))
        return conn.execute(
            f"SELECT id FROM {tabella} WHERE library_id = ? AND name = ?",
            (self.library_id, nome)).fetchone()["id"]

    def _link_series(self, conn, own_id: int, nome, indice=None) -> None:
        """
        Al piu' una serie per libro. In Calibre il numero nella serie sta
        nel libro (`books.series_index`) e sopravvive al cambio di serie:
        qui sta nel legame, e quindi si porta dal legame vecchio al nuovo
        quando chi chiama non ne da' uno.
        """
        prima = conn.execute(
            "SELECT series_index FROM book_series WHERE book_id = ?", (own_id,)).fetchone()
        conn.execute("DELETE FROM book_series WHERE book_id = ?", (own_id,))
        nome = (nome or "").strip()
        if not nome:
            return
        if indice is None:
            indice = prima["series_index"] if prima else 1.0
        conn.execute(
            "INSERT INTO book_series (book_id, series_id, series_index) VALUES (?, ?, ?)",
            (own_id, self._upsert_library_entity(conn, "series", nome), indice))

    @staticmethod
    def _set_series_index(conn, own_id: int, indice) -> None:
        """
        Il numero nella serie. «Vuoto» torna al default di Calibre, 1.0. Un
        libro senza serie non ha dove tenerlo (vedi `_link_series`): il
        valore si perde, come si perdeva di fatto anche in Calibre, dove
        nessuna lettura lo mostrava senza una serie.
        """
        if indice in (None, ""):
            indice = 1.0
        conn.execute("UPDATE book_series SET series_index = ? WHERE book_id = ?", (indice, own_id))

    def _link_publisher(self, conn, own_id: int, nome) -> None:
        conn.execute("DELETE FROM book_publishers WHERE book_id = ?", (own_id,))
        nome = (nome or "").strip()
        if nome:
            conn.execute(
                "INSERT INTO book_publishers (book_id, publisher_id) VALUES (?, ?)",
                (own_id, self._upsert_library_entity(conn, "publishers", nome)))

    def _link_tag(self, conn, own_id: int, nome: str) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO book_tags (book_id, tag_id) VALUES (?, ?)",
            (own_id, self._upsert_library_entity(conn, "tags", nome)))

    @staticmethod
    def _link_language(conn, own_id: int, codice) -> None:
        """
        Una lingua sola (l'editor ne mostra una), al posto di tutte. Il
        vocabolario e' globale; il codice si cerca senza maiuscole come in
        Calibre (lang_code COLLATE NOCASE), che qui la colonna non dichiara.
        """
        conn.execute("DELETE FROM book_languages WHERE book_id = ?", (own_id,))
        codice = (codice or "").strip()
        if not codice:
            return
        riga = conn.execute(
            "SELECT id FROM languages WHERE code = ? COLLATE NOCASE ORDER BY id LIMIT 1",
            (codice,)).fetchone()
        lang_id = riga["id"] if riga else conn.execute(
            "INSERT INTO languages (code) VALUES (?)", (codice,)).lastrowid
        conn.execute(
            "INSERT INTO book_languages (book_id, language_id, position) VALUES (?, ?, 0)",
            (own_id, lang_id))

    @staticmethod
    def _link_rating(conn, own_id: int, stars) -> None:
        """
        Le stelle 0-5 di Kolibre diventano la scala 0-10 di Calibre. Fuori
        scala Calibre rifiutava la riga col suo CHECK: lo stesso errore qui,
        perche' chi passa da questa strada (la modifica in blocco) se lo
        aspetta. `set_rating` controlla prima e ignora, come prima.
        """
        if not stars:
            conn.execute("UPDATE books SET rating = NULL WHERE id = ?", (own_id,))
            return
        raw = round(float(stars) * 2)
        if not 0 <= raw <= 10:
            raise sqlite3.IntegrityError("CHECK constraint failed: rating > -1 AND rating < 11")
        conn.execute("UPDATE books SET rating = ? WHERE id = ?", (raw, own_id))

    @staticmethod
    def _custom_columns_by_label(conn, library_id: int) -> dict:
        return {r["label"]: r["id"] for r in conn.execute(
            "SELECT id, label FROM custom_columns WHERE library_id = ?", (library_id,))}

    @staticmethod
    def _write_custom_value(conn, col_id: int, book_id: int, value) -> None:
        """
        Il valore di una colonna personalizzata per un libro (`book_id` del
        catalogo): una riga di `custom_values`, nella colonna del suo tipo;
        None la toglie (come la porta vecchia, che per «non impostato»
        toglieva la riga invece di scrivere NULL).
        """
        riga = conn.execute("SELECT datatype, label FROM custom_columns WHERE id = ?", (col_id,)).fetchone()
        campo = native_column(riga["label"]) if riga else None
        if campo:
            # Un campo vero del libro (le pagine, Q42): si scrive li'.
            typed = _custom_typed_value("int", value)
            conn.execute(f"UPDATE books SET {campo} = ? WHERE id = ?",
                         ((typed or {}).get("v_int"), book_id))
            return
        typed = _custom_typed_value(riga["datatype"] if riga else "text", value)
        if typed is None:
            conn.execute("DELETE FROM custom_values WHERE book_id = ? AND column_id = ?", (book_id, col_id))
            return
        conn.execute(
            "INSERT INTO custom_values (book_id, column_id, v_text, v_int, v_real, v_date) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(book_id, column_id) DO UPDATE SET "
            "v_text = excluded.v_text, v_int = excluded.v_int, "
            "v_real = excluded.v_real, v_date = excluded.v_date",
            (book_id, col_id, typed.get("v_text"), typed.get("v_int"),
             typed.get("v_real"), typed.get("v_date")))

    # ── Gli autori ──────────────────────────────────────────────────────

    @staticmethod
    def _link_authors(conn, book_id: int, author_str: str) -> str:
        """
        Sostituisce gli autori del libro (`book_id` del catalogo) con quelli
        di `author_str`, divisi come in Calibre («&» separa, «&&» e' una «&»
        dentro un nome). Gli autori sono GLOBALI (S6): un nome che esiste
        gia' in qualunque biblioteca, anche con altre maiuscole, si riusa con
        la sua grafia e il suo `sort`. L'ordine e' `position`. Torna
        l'author_sort del libro (i sort dei nomi dati, uniti da « & »), come
        la porta vecchia.

        Poi toglie gli autori rimasti senza libri, come faceva Calibre
        dentro la sua biblioteca: qui l'elenco e' di tutte, quindi un autore
        che ha ancora libri in un'altra biblioteca resta.
        """
        conn.execute("DELETE FROM book_authors WHERE book_id = ?", (book_id,))
        sorts = []
        for position, name in enumerate(string_to_authors(author_str or "")):
            sort = author_to_author_sort(name)
            conn.execute(
                "INSERT INTO authors (name, sort, link) VALUES (?, ?, '') ON CONFLICT(name) DO NOTHING",
                (name, sort))
            row = conn.execute("SELECT id FROM authors WHERE name = ?", (name,)).fetchone()
            conn.execute(
                "INSERT INTO book_authors (book_id, author_id, position) VALUES (?, ?, ?)",
                (book_id, row["id"], position))
            sorts.append(sort)
        conn.execute("DELETE FROM authors WHERE id NOT IN (SELECT author_id FROM book_authors)")
        return " & ".join(sorts)

    @staticmethod
    def _autore_di(conn, book_id: int) -> str:
        """Gli autori del libro (`book_id` del catalogo) in ordine, uniti da « & »."""
        return " & ".join(r["name"] for r in conn.execute(
            "SELECT a.name FROM book_authors ba JOIN authors a ON a.id = ba.author_id "
            "WHERE ba.book_id = ? ORDER BY ba.position", (book_id,)))

    # ── Creare un libro ─────────────────────────────────────────────────

    def insert_book(self, title: str, author: str, has_cover: bool = False, timestamp: Optional[str] = None) -> int:
        """
        Un libro nuovo, senza cartella: chi chiama la registra dopo con
        `update_book(numero, {"path": ...})` (vedi PENDING_PATH_PREFIX).
        Torna l'id del libro nuovo (`books.id`, AUTOINCREMENT: mai uno gia'
        dato, neanche a un libro eliminato).

        Quello che in Calibre facevano i default e i trigger, qui a mano:
        `title_sort` e `uuid` (books_insert_trg); `added_at` = `timestamp`
        se c'e', altrimenti adesso; la data di pubblicazione = oggi (il
        default CURRENT_TIMESTAMP di Calibre, portato al giorno come fa la
        migrazione).
        """
        library_id = self.library_id
        with self._conn() as conn:
            author_sort = " & ".join(author_to_author_sort(n) for n in string_to_authors(author or ""))
            adesso = _current_timestamp()
            uuid = make_uuid4()
            added = calibre_instant(timestamp) if timestamp else calibre_instant(adesso)
            book_id = conn.execute(
                "INSERT INTO books (library_id, title, title_sort, author_sort, uuid, path, "
                "pubdate, added_at, modified_at, rating, has_cover) "
                "VALUES (?, ?, title_sort(?), ?, ?, ?, ?, ?, ?, NULL, ?)",
                # pubdate NULL, e non oggi come metteva Calibre: un libro
                # appena entrato non ha una data di pubblicazione vera finche'
                # qualcuno non gliela da' (S14, 02/12/2026).
                (library_id, title, title, author_sort, uuid, PENDING_PATH_PREFIX + uuid,
                 None, _db_instant(added), _now_db(), int(bool(has_cover)))).lastrowid
            self._link_authors(conn, book_id, author)
            conn.commit()
        dimentica_lista_libri(self.db_path)
        return book_id

    # ── I formati ───────────────────────────────────────────────────────

    def add_format(self, book_id: int, fmt: str, size_bytes: int, name: str) -> None:
        with self._conn() as conn:
            own_id = self._require_own_id(conn, book_id)
            conn.execute(
                "INSERT INTO book_files (book_id, format, file_name, size) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(book_id, format) DO UPDATE SET size = excluded.size, "
                "file_name = excluded.file_name",
                (own_id, fmt.upper(), name, size_bytes))
            self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    def remove_format(self, book_id: int, fmt: str) -> None:
        """
        Toglie un formato: la riga e il file. Rifiuta di togliere l'ultimo
        (un libro senza file non nasce mai di proposito: si elimina il
        libro). Il file si cancella dopo il commit, come nella porta vecchia.
        """
        library_id = self.library_id
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            remaining = conn.execute(
                "SELECT COUNT(*) AS c FROM book_files WHERE book_id = ?", (own_id,)).fetchone()["c"]
            if remaining <= 1:
                raise ValueError("Cannot delete the only remaining format: delete the whole book instead.")
            row = conn.execute(
                "SELECT file_name FROM book_files WHERE book_id = ? AND format = ?",
                (own_id, fmt.upper())).fetchone()
            if not row:
                return
            book_row = conn.execute(
                "SELECT path FROM books WHERE id = ? AND library_id = ?", (own_id, library_id)).fetchone()
            conn.execute("DELETE FROM book_files WHERE book_id = ? AND format = ?", (own_id, fmt.upper()))
            self._touch(conn, own_id)
            conn.commit()
            path = stored_path(book_row["path"]) if book_row else ""
            if path:
                file_path = os.path.join(self.path, path, f"{row['file_name']}.{fmt.lower()}")
                if os.path.exists(file_path):
                    os.remove(file_path)
        dimentica_lista_libri(self.db_path)

    def update_format_size(self, book_id: int, fmt: str, size_bytes: int) -> bool:
        """
        Il peso nuovo di un formato riscritto (l'allineamento dei metadati),
        e il libro segnato come modificato. False se il formato non c'e'.
        """
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            cur = conn.execute(
                "UPDATE book_files SET size = ? WHERE book_id = ? AND format = ?",
                (int(size_bytes), own_id, fmt.upper()))
            touched = bool(cur.rowcount)
            if touched:
                self._touch(conn, own_id)
            conn.commit()
        if touched:
            dimentica_lista_libri(self.db_path)
        return touched

    def touch_last_modified(self, book_id: int) -> None:
        """Per chi scrive i file del libro fuori dalla porta (l'editor dell'indice)."""
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            if own_id is not None:
                self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    # ── Identificatori, etichette, serie, valutazione, editore, lingua ──

    def set_identifier(self, book_id: int, id_type: str, value: str) -> None:
        """
        Un identificatore, aggiunto o sostituito. Il tipo si confronta senza
        maiuscole come in Calibre (type COLLATE NOCASE, UNIQUE(book, type)):
        «ISBN» sostituisce «isbn» e ne tiene la grafia.
        """
        with self._conn() as conn:
            own_id = self._require_own_id(conn, book_id)
            self._upsert_identifier(conn, own_id, id_type, value)
            self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    @staticmethod
    def _upsert_identifier(conn, own_id: int, id_type: str, value: str) -> None:
        cur = conn.execute(
            "UPDATE book_identifiers SET value = ? WHERE book_id = ? AND type = ? COLLATE NOCASE",
            (value, own_id, id_type))
        if not cur.rowcount:
            conn.execute(
                "INSERT INTO book_identifiers (book_id, type, value) VALUES (?, ?, ?)",
                (own_id, id_type, value))

    def set_identifiers(self, book_id: int, identifiers: dict) -> None:
        """Sostituisce TUTTI gli identificatori (l'editor salva l'insieme intero)."""
        with self._conn() as conn:
            own_id = self._require_own_id(conn, book_id)
            conn.execute("DELETE FROM book_identifiers WHERE book_id = ?", (own_id,))
            for id_type, value in (identifiers or {}).items():
                if id_type and value:
                    self._upsert_identifier(conn, own_id, id_type, value)
            self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    def set_book_tags(self, book_id: int, tags: list) -> None:
        """Sostituisce le etichette; quelle nuove nascono nella biblioteca."""
        with self._conn() as conn:
            own_id = self._require_own_id(conn, book_id)
            conn.execute("DELETE FROM book_tags WHERE book_id = ?", (own_id,))
            for name in tags or []:
                name = (name or "").strip()
                if name:
                    self._link_tag(conn, own_id, name)
            self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    def set_book_series(self, book_id: int, series_name: str, series_index: float = None) -> None:
        with self._conn() as conn:
            own_id = self._require_own_id(conn, book_id)
            self._link_series(conn, own_id, series_name, series_index)
            self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    def set_rating(self, book_id: int, stars) -> None:
        """
        Stelle 0-5 → 0-10 come in Calibre. Fuori scala si ignora (e si
        toglie la valutazione che c'era: la porta vecchia cancellava il
        legame prima di controllare) invece di far fallire il caricamento
        di un libro intero per un campo accessorio.
        """
        with self._conn() as conn:
            own_id = self._require_own_id(conn, book_id)
            raw = round(float(stars) * 2) if stars else None
            if raw is not None and not 0 <= raw <= 10:
                _log.warning("Out-of-range rating for book %s: %s stars (%s raw), ignored",
                             book_id, stars, raw)
                conn.execute("UPDATE books SET rating = NULL WHERE id = ?", (own_id,))
            else:
                self._link_rating(conn, own_id, stars)
            self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    def set_publisher(self, book_id: int, name: str) -> None:
        with self._conn() as conn:
            own_id = self._require_own_id(conn, book_id)
            self._link_publisher(conn, own_id, name)
            self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    def set_language(self, book_id: int, lang_code: str) -> None:
        with self._conn() as conn:
            own_id = self._require_own_id(conn, book_id)
            self._link_language(conn, own_id, lang_code)
            self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    def set_languages(self, book_id: int, lang_codes: list) -> None:
        """
        Tutte le lingue di un libro, nell'ordine dato, al posto di quelle che
        c'erano. La usa la copia fra biblioteche (tappa 0 del piano API): un
        libro in due lingue arriva in due lingue, mentre l'editor ne mostra
        e ne scrive una sola (`set_language`).
        """
        with self._conn() as conn:
            own_id = self._require_own_id(conn, book_id)
            conn.execute("DELETE FROM book_languages WHERE book_id = ?", (own_id,))
            posizione = 0
            for codice in lang_codes or []:
                codice = (codice or "").strip()
                if not codice:
                    continue
                riga = conn.execute(
                    "SELECT id FROM languages WHERE code = ? COLLATE NOCASE ORDER BY id LIMIT 1",
                    (codice,)).fetchone()
                lang_id = riga["id"] if riga else conn.execute(
                    "INSERT INTO languages (code) VALUES (?)", (codice,)).lastrowid
                conn.execute(
                    "INSERT OR IGNORE INTO book_languages (book_id, language_id, position) VALUES (?, ?, ?)",
                    (own_id, lang_id, posizione))
                posizione += 1
            self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    def set_comments(self, book_id: int, text: str) -> None:
        with self._conn() as conn:
            own_id = self._require_own_id(conn, book_id)
            conn.execute(
                "INSERT INTO book_descriptions (book_id, html) VALUES (?, ?) "
                "ON CONFLICT(book_id) DO UPDATE SET html = excluded.html",
                (own_id, text))
            self._touch(conn, own_id)
            conn.commit()
        dimentica_lista_libri(self.db_path)

    def set_cover(self, book_id: int, image_b64: str) -> None:
        """La copertina `cover.jpg` nella cartella del libro; niente se non ha cartella."""
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            row = conn.execute("SELECT path FROM books WHERE id = ?", (own_id,)).fetchone()
            path = stored_path(row["path"]) if row else ""
            if not path:
                return
            folder = os.path.join(self.path, path)
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "cover.jpg"), "wb") as f:
                f.write(base64.b64decode(image_b64))
            conn.execute("UPDATE books SET has_cover = 1, modified_at = ? WHERE id = ?", (_now_db(), own_id))
            conn.commit()
        dimentica_lista_libri(self.db_path)

    # ── Modificare un libro ─────────────────────────────────────────────

    def update_book(self, book_id: int, fields: dict) -> None:
        """
        I campi del libro (title, path, series_index, has_cover, timestamp,
        pubdate), l'autore (`author`, una relazione) e le colonne
        personalizzate («#etichetta»). Cambiati titolo o autore, cartella e
        file seguono (`_porta_a_posto`), salvo un `path` esplicito, che vuol
        dire «mettilo esattamente qui».

        `modified_at` si aggiorna ogni volta che c'e' almeno un campo,
        anche solo una colonna personalizzata, come nella porta vecchia.
        """
        library_id = self.library_id
        spostamenti, traslochi = [], []
        with self._conn() as conn:
            try:
                own_id = self._own_id(conn, book_id)
                if own_id is not None and fields:
                    self._update_book_fields(conn, own_id, fields, library_id)
                    if ("author" in fields or "title" in fields) and "path" not in fields:
                        mossa = self._porta_a_posto(
                            conn, own_id, titolo=fields.get("title"), autore=fields.get("author"))
                        spostamenti.extend(mossa["annulla"])
                        if mossa["mossa"]:
                            traslochi.append(mossa["mossa"])
                conn.commit()
            except Exception:
                _rimetti_a_posto(spostamenti)
                raise
        dimentica_lista_libri(self.db_path)
        _pulisci_cartelle_vuote(traslochi, self.path)

    def _update_book_fields(self, conn, own_id: int, fields: dict, library_id: int) -> None:
        """Il corpo di update_book, senza il trasloco (vedi sopra)."""
        if "author" in fields:
            author_sort = self._link_authors(conn, own_id, fields["author"] or "")
            conn.execute("UPDATE books SET author_sort = ? WHERE id = ?", (author_sort, own_id))
        if "title" in fields:
            self._set_title(conn, own_id, fields["title"])
        if "path" in fields:
            conn.execute("UPDATE books SET path = ? WHERE id = ?", (fields["path"], own_id))
        if "series_index" in fields:
            self._set_series_index(conn, own_id, fields["series_index"])
        if "has_cover" in fields:
            has_cover = fields["has_cover"]
            conn.execute("UPDATE books SET has_cover = ? WHERE id = ?",
                         (int(bool(has_cover)) if has_cover is not None else 0, own_id))
        if "timestamp" in fields:
            conn.execute("UPDATE books SET added_at = ? WHERE id = ?",
                         (_db_instant(calibre_instant(fields["timestamp"])), own_id))
        if "pubdate" in fields:
            conn.execute("UPDATE books SET pubdate = ? WHERE id = ?", (_db_day(fields["pubdate"]), own_id))
        self._touch(conn, own_id)

        custom_keys = [k for k in fields if k.startswith("#")]
        if custom_keys:
            cols_by_label = self._custom_columns_by_label(conn, library_id)
            for key in custom_keys:
                col_id = cols_by_label.get(key[1:])
                if col_id is not None:
                    self._write_custom_value(conn, col_id, own_id, fields[key])

    def bulk_update_books(
        self,
        book_ids: list,
        fields: Optional[dict] = None,
        tags_add: Optional[list] = None,
        tags_remove: Optional[list] = None,
    ) -> int:
        """
        Gli STESSI campi su molti libri, in una transazione sola: o passa
        tutto o niente. Chiavi come il PUT su un libro singolo; assente =
        non toccare, None = azzerare. Le etichette si aggiungono e tolgono
        (non si sostituiscono). Torna quanti libri ha toccato.
        """
        fields = dict(fields or {})
        tags_add = [t.strip() for t in (tags_add or []) if (t or "").strip()]
        tags_remove = [t.strip() for t in (tags_remove or []) if (t or "").strip()]
        if not book_ids or (not fields and not tags_add and not tags_remove):
            return 0

        _unset = object()
        series_name = fields.pop("series", _unset)
        series_index = fields.pop("series_index", _unset)
        publisher = fields.pop("publisher", _unset)
        language = fields.pop("language", _unset)
        description = fields.pop("description", _unset)
        rating = fields.pop("rating", _unset)
        author = fields.pop("author", _unset)

        allowed_columns = {"title", "pubdate", "timestamp"}
        colonne_semplici = {k: v for k, v in fields.items() if k in allowed_columns}
        custom_keys = [k for k in fields if k.startswith("#")]

        library_id = self.library_id
        spostamenti, traslochi = [], []
        with self._conn() as conn:
            try:
                cols_by_label = self._custom_columns_by_label(conn, library_id) if custom_keys else {}
                adesso = _now_db()
                toccati = 0
                for book_id in book_ids:
                    own_id = self._own_id(conn, book_id)
                    if own_id is None:
                        # Un libro eliminato mentre il dialog era aperto non
                        # deve far fallire tutta la modifica di massa.
                        continue

                    if "title" in colonne_semplici:
                        self._set_title(conn, own_id, colonne_semplici["title"])
                    if "pubdate" in colonne_semplici:
                        conn.execute("UPDATE books SET pubdate = ? WHERE id = ?",
                                     (_db_day(colonne_semplici["pubdate"]), own_id))
                    if "timestamp" in colonne_semplici:
                        conn.execute("UPDATE books SET added_at = ? WHERE id = ?",
                                     (_db_instant(calibre_instant(colonne_semplici["timestamp"])), own_id))
                    if author is not _unset:
                        conn.execute("UPDATE books SET author_sort = ? WHERE id = ?",
                                     (self._link_authors(conn, own_id, author or ""), own_id))
                    self._touch(conn, own_id, adesso)

                    if author is not _unset or "title" in colonne_semplici:
                        mossa = self._porta_a_posto(
                            conn, own_id,
                            titolo=colonne_semplici.get("title"),
                            autore=None if author is _unset else (author or ""))
                        spostamenti.extend(mossa["annulla"])
                        if mossa["mossa"]:
                            traslochi.append(mossa["mossa"])

                    if series_name is not _unset:
                        self._link_series(conn, own_id, series_name)
                    if series_index is not _unset:
                        self._set_series_index(conn, own_id, series_index)
                    if publisher is not _unset:
                        self._link_publisher(conn, own_id, publisher)
                    if language is not _unset:
                        self._link_language(conn, own_id, language)
                    if rating is not _unset:
                        self._link_rating(conn, own_id, rating)
                    if description is not _unset:
                        conn.execute(
                            "INSERT INTO book_descriptions (book_id, html) VALUES (?, ?) "
                            "ON CONFLICT(book_id) DO UPDATE SET html = excluded.html",
                            (own_id, description or ""))
                    for key in custom_keys:
                        col_id = cols_by_label.get(key[1:])
                        if col_id is not None:
                            self._write_custom_value(conn, col_id, own_id, fields[key])
                    for nome in tags_add:
                        self._link_tag(conn, own_id, nome)
                    for nome in tags_remove:
                        conn.execute(
                            "DELETE FROM book_tags WHERE book_id = ? AND tag_id IN "
                            "(SELECT id FROM tags WHERE library_id = ? AND name = ?)",
                            (own_id, library_id, nome))
                    toccati += 1

                # Una volta sola alla fine, non per libro (sono scansioni
                # intere). `_link_authors` pulisce gia' gli autori orfani a
                # ogni giro: qui resta solo la pulizia delle etichette tolte,
                # e solo di quelle (non di tutti gli orfani della biblioteca).
                for nome in tags_remove:
                    conn.execute(
                        "DELETE FROM tags WHERE library_id = ? AND name = ? "
                        "AND id NOT IN (SELECT tag_id FROM book_tags)",
                        (library_id, nome))
                conn.commit()
                dimentica_lista_libri(self.db_path)
            except Exception:
                _rimetti_a_posto(spostamenti)
                raise
        _pulisci_cartelle_vuote(traslochi, self.path)
        return toccati

    # ── La cartella e i file sul disco ──────────────────────────────────

    def _porta_a_posto(self, conn, book_id: int, titolo=None, autore=None):
        """
        Porta cartella e file del libro (`book_id` del catalogo) nella forma
        di Calibre, e registra il percorso nuovo nella transazione aperta:
        prima rinomina i file (`Titolo - Autore.est`), poi sposta la
        cartella (`Primo autore/Titolo (numero)`, il numero da
        _numero_della_cartella). Stesso esito
        della porta vecchia: `mossa`, `file_rinominati`, `bloccato`,
        `annulla` (tutto quello che si e' toccato sul disco, in ordine).

        Non tocca niente se il percorso e' gia' giusto, se la cartella di
        partenza non c'e', o se la destinazione e' occupata.
        """
        esito = {"mossa": None, "file_rinominati": 0, "bloccato": None, "annulla": []}
        riga = conn.execute(
            "SELECT path, title FROM books WHERE id = ?", (book_id,)).fetchone()
        path = stored_path(riga["path"]) if riga else ""
        if not path:
            return esito
        if titolo is None:
            titolo = riga["title"]
        if autore is None:
            autore = self._autore_di(conn, book_id)

        origine = os.path.join(self.path, path)
        if not os.path.isdir(origine):
            esito["bloccato"] = "the book folder does not exist on disk"
            return esito

        formati = [r["format"] for r in conn.execute(
            "SELECT format FROM book_files WHERE book_id = ? ORDER BY id", (book_id,))]
        rinomini = self._rinomina_file_formati(conn, book_id, origine, titolo, autore, formati)
        esito["file_rinominati"] = len(rinomini)
        esito["annulla"].extend(rinomini)

        # Fuori posto per autore o titolo? Si guarda col numero che la
        # cartella ha gia': un salvataggio che non cambia niente non sposta
        # la cartella di un libro migrato. Se si sposta, prende l'id (S4).
        if not book_paths.percorso_corretto(path, autore, _numero_della_cartella(path, book_id), titolo):
            return esito
        nuovo = book_paths.percorso_corretto(path, autore, book_id, titolo)
        if not nuovo:
            return esito
        destinazione = os.path.join(self.path, nuovo)
        if os.path.exists(destinazione):
            esito["bloccato"] = f"the destination folder already exists: {nuovo}"
            return esito
        os.makedirs(os.path.dirname(destinazione), exist_ok=True)
        shutil.move(origine, destinazione)
        # Registrato subito in `annulla`: se l'UPDATE qui sotto fallisce
        # (un altro libro con quel percorso nel catalogo, che e' unico per
        # biblioteca), il trasloco va comunque riportato indietro.
        esito["annulla"].append((origine, destinazione))
        conn.execute("UPDATE books SET path = ? WHERE id = ?", (nuovo, book_id))
        esito["mossa"] = (origine, destinazione)
        return esito

    def _rinomina_file_formati(self, conn, book_id: int, cartella: str, titolo: str, autore: str, formati: list) -> list:
        """
        I file dentro la cartella si chiamano `Titolo - Autore.est`, come in
        Calibre. Per formato e senza insistere: un file che non si riesce a
        rinominare resta com'e', e `file_name` continua a dire il vero.
        """
        if not formati:
            return []
        fatti = []
        atteso = book_paths.nome_file_canonico(titolo, autore, formati)
        for fmt in formati:
            riga = conn.execute(
                "SELECT file_name FROM book_files WHERE book_id = ? AND format = ?", (book_id, fmt)
            ).fetchone()
            if not riga or riga["file_name"] == atteso:
                continue
            estensione = fmt.lower()
            vecchio = os.path.join(cartella, f"{riga['file_name']}.{estensione}")
            nuovo = os.path.join(cartella, f"{atteso}.{estensione}")
            if not os.path.isfile(vecchio) or os.path.exists(nuovo):
                continue
            try:
                os.rename(vecchio, nuovo)
            except OSError:
                continue
            conn.execute(
                "UPDATE book_files SET file_name = ? WHERE book_id = ? AND format = ?",
                (atteso, book_id, fmt))
            fatti.append((vecchio, nuovo))
        return fatti

    def percorsi_fuori_posto(self) -> list:
        """
        I libri che non stanno dove Calibre li metterebbe, per cartella o per
        nome dei file. Sola lettura. Gli `id` sono `books.id`.
        """
        library_id = self.library_id
        with self._conn() as conn:
            righe = conn.execute(
                "SELECT id, title, path FROM books WHERE library_id = ? ORDER BY id",
                (library_id,)).fetchall()
            autori = {}
            for r in conn.execute(
                "SELECT ba.book_id, a.name FROM book_authors ba JOIN authors a ON a.id = ba.author_id "
                "JOIN books b ON b.id = ba.book_id WHERE b.library_id = ? "
                "ORDER BY ba.book_id, ba.position", (library_id,)):
                autori.setdefault(r["book_id"], []).append(r["name"])
            formati_per_libro, nomi_per_libro = {}, {}
            for r in conn.execute(
                "SELECT f.book_id, f.format, f.file_name FROM book_files f "
                "JOIN books b ON b.id = f.book_id WHERE b.library_id = ? ORDER BY f.id", (library_id,)):
                formati_per_libro.setdefault(r["book_id"], []).append(r["format"])
                nomi_per_libro.setdefault(r["book_id"], set()).add(r["file_name"])

        fuori = []
        for riga in righe:
            path = stored_path(riga["path"])
            if not path:
                continue
            book_id = riga["id"]
            autore = " & ".join(autori.get(book_id, []))
            # Fuori posto solo per autore o titolo; la cartella proposta,
            # se si sistema, prende l'id (come in _porta_a_posto).
            fuori_posto = book_paths.percorso_corretto(
                path, autore, _numero_della_cartella(path, book_id), riga["title"])
            nuovo = book_paths.percorso_corretto(path, autore, book_id, riga["title"]) if fuori_posto else ""
            formati = formati_per_libro.get(book_id, [])
            nome_atteso = book_paths.nome_file_canonico(riga["title"], autore, formati) if formati else ""
            file_da_rinominare = bool(nome_atteso) and nomi_per_libro.get(book_id, set()) != {nome_atteso}
            if not nuovo and not file_da_rinominare:
                continue
            fuori.append({
                "id": book_id,
                "title": riga["title"],
                "author": autore,
                "path": path,
                "new_path": nuovo or path,
                "rename_files": file_da_rinominare,
                "reason": book_paths.motivo(path, autore, riga["title"]) if nuovo
                          else "file name different from the one Calibre would use",
                "missing": not os.path.isdir(os.path.join(self.path, path)),
            })
        return fuori

    def ripara_percorsi(self, book_ids: Optional[list] = None, limite: int = 0) -> dict:
        """
        Porta i libri nella forma di Calibre, uno per transazione: rifarla
        non fa danni, interromperla lascia fatti quelli fatti. `remaining`
        conta quelli che c'erano PRIMA del taglio al blocco.
        """
        da_fare = [v for v in self.percorsi_fuori_posto() if not v["missing"]]
        if book_ids is not None:
            voluti = set(book_ids)
            da_fare = [v for v in da_fare if v["id"] in voluti]
        totale = len(da_fare)
        if limite:
            da_fare = da_fare[:limite]

        sistemati, falliti = 0, []
        for voce in da_fare:
            esito = None
            with self._conn() as conn:
                try:
                    own_id = self._own_id(conn, voce["id"])
                    esito = self._porta_a_posto(conn, own_id)
                    if esito["bloccato"]:
                        # I file gia' rinominati prima del blocco sono lavoro
                        # riuscito: si conferma, o `file_name` direbbe il falso.
                        if esito["file_rinominati"]:
                            conn.commit()
                        else:
                            conn.rollback()
                        falliti.append({"id": voce["id"], "title": voce["title"], "error": esito["bloccato"]})
                        continue
                    self._touch(conn, own_id)
                    conn.commit()
                    sistemati += 1
                except Exception as exc:
                    if esito and esito["annulla"]:
                        _rimetti_a_posto(esito["annulla"])
                    falliti.append({"id": voce["id"], "title": voce["title"], "error": str(exc)[:200]})
                    continue
            if esito["mossa"]:
                _pulisci_cartelle_vuote([esito["mossa"]], self.path)

        if sistemati:
            dimentica_lista_libri(self.db_path)
        return {"moved": sistemati, "failed": falliti, "remaining": totale - sistemati - len(falliti)}

    # ── Eliminare un libro ──────────────────────────────────────────────

    def delete_book(self, book_id: int) -> None:
        """
        Toglie il libro dal catalogo e la sua cartella dal disco, piu' la
        cartella d'autore se resta vuota, e la sua riga dall'indice
        full-text.

        Nel catalogo basta togliere la riga di `books`: legami, formati,
        identificatori, descrizione, colonne personalizzate, impronte e i
        dati di lettura che puntano al libro vanno via con lei (ondelete=CASCADE; le chiavi
        esterne sono accese dalla connessione della porta). Poi gli autori
        rimasti senza libri, come faceva la porta vecchia. Il disco si tocca
        solo dopo il commit: il catalogo resta la fonte di verita'.
        """
        library_id = self.library_id
        path = ""
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            if own_id is not None:
                row = conn.execute(
                    "SELECT path FROM books WHERE id = ? AND library_id = ?", (own_id, library_id)).fetchone()
                path = stored_path(row["path"]) if row else ""
                conn.execute("DELETE FROM books WHERE id = ?", (own_id,))
                conn.execute("DELETE FROM authors WHERE id NOT IN (SELECT author_id FROM book_authors)")
            conn.commit()
        dimentica_lista_libri(self.db_path)

        if path:
            book_dir = os.path.join(self.path, path)
            if os.path.isdir(book_dir):
                shutil.rmtree(book_dir, ignore_errors=True)
            author_dir = os.path.dirname(book_dir)
            if (
                os.path.isdir(author_dir)
                and os.path.normpath(author_dir) != os.path.normpath(self.path)
                and not os.listdir(author_dir)
            ):
                os.rmdir(author_dir)

        # L'indice full-text e' per id del libro (vive in fulltext.db
        # accanto alla biblioteca). Non bloccante: e' ricostruibile, e la
        # cancellazione nel catalogo e' gia' avvenuta.
        try:
            from ..services import fulltext_index

            fulltext_index.remove_book_index(self.path, book_id)
        except Exception as exc:  # pragma: no cover - difensivo
            _log.warning("Full-text index not cleaned up for book %s: %s", book_id, exc)
