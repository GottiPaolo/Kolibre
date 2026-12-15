"""
La migrazione 24: i metadata.db di Calibre entrano nel catalogo di app.db.

**Da zero.** Ogni biblioteca della 1.x ha il suo `metadata.db`, cioe' un
database di Calibre con libri, autori, serie, tag, formati e colonne
personalizzate. Questa migrazione li legge tutti e li scrive nelle tabelle
di app/catalog/models.py, dando a ogni libro il suo numero di Kolibre. Per
ogni libro scrive anche il vecchio indirizzo (biblioteca, numero di
Calibre) → numero nuovo in `old_book_addresses`: le migrazioni 26, 28 e 30
lo usano per portare sul libro i dati che lo indicavano con la coppia
vecchia, e la 30 poi lo toglie.

**Le due tabelle della traduzione le crea questo modulo**, con una forma
congelata (`TRANSLATION_DDL`), e non i modelli: dalla 2.0 (cambio dell'id,
blocco D-base) i modelli `OldBookAddress` e `LibraryBookCounter` non ci
sono piu', ma un database della 1.x che sale di versione passa ancora di
qui, e le migrazioni dopo la 24 le cercano. Fuori dalla migrazione
(un'importazione di una biblioteca di Calibre o un ripristino, a server
acceso) le tabelle non si toccano: i libri prendono il loro id e basta.

**Che cosa non fa (in F1):**
- non tocca i `metadata.db`: li legge e basta. Rinominarli in
  `metadata.db.kolibre-1.7` e' l'ultimo passo, quando il catalogo nuovo
  sara' quello che si usa (F2): fino ad allora la 1.7 lavora su di loro;
- non sposta i dati che oggi puntano a (biblioteca, numero): e' la
  migrazione 25 (F3);
- non trasforma `pages` e `letto` in dati di Kolibre: entrano come
  colonne personalizzate qualunque, senza perdere niente, e il passaggio
  si fa con le misure (P8) e lo stato «finito» (F3).

**Il numero dei libri** e' quello che da' sqlite, da 1 in su, nell'ordine
(biblioteca, numero vecchio). La proposta di partire da 100.000 (S13) e'
stata scartata il 02/12/2026: serviva solo al ritorno alla 1.7 di
un'istanza, ed e' un bisogno da strumento personale, non del programma.

**La verifica** (`verify`) rilegge ogni libro da Calibre e dal catalogo e
li confronta campo per campo, legami compresi. E' quella che finisce nel
rapporto della migrazione a vuoto: il lavoro di F1 e' portarla a zero
differenze sulla copia dei dati veri.

**Le biblioteche si chiamano per id** in tutto quello che esce da qui
(rapporto, esempi): i nomi delle cartelle restano dentro.
"""

import json
import os
import sqlite3
from datetime import date, datetime, timezone

from sqlalchemy import text


# Il «non definito» di Calibre per le date: l'anno 101.
_CALIBRE_UNDEFINED_YEAR = 101


# ── Le conversioni ─────────────────────────────────────────────────────

def calibre_instant(value):
    """
    Un istante di Calibre come datetime UTC senza fuso, come il resto di
    app.db. Calibre lo scrive in piu' forme («2026-07-14 00:43:13+00:00»,
    con la «T», con i microsecondi); la data non definita (anno 101) vale
    None.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip())
        except ValueError:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    if dt.year <= _CALIBRE_UNDEFINED_YEAR:
        return None
    return dt


def calibre_day(value):
    """
    La data di pubblicazione come giorno, o None. Calibre scrive la
    mezzanotte locale in UTC («1999-12-31 23:00:00+00:00» e' il 1° gennaio
    2000 a Roma): si riporta nel fuso dell'istanza e si prende il giorno,
    con lo stesso normalizzatore che usa lo scrittore dei metadati nei
    file (services/opf_writer.py), cosi' file e catalogo non si
    contraddicono mai.
    """
    from ..services.opf_writer import _norm_date
    day = _norm_date(value)
    return day if isinstance(day, date) else None


def _custom_value(datatype: str, value) -> dict:
    """Il valore di una colonna personalizzata nella sua colonna tipizzata."""
    if value is None:
        return {}
    if datatype in ("bool", "int", "rating"):
        return {"v_int": int(value)}
    if datatype == "float":
        return {"v_real": float(value)}
    if datatype == "datetime":
        return {"v_date": calibre_instant(value)}
    return {"v_text": str(value)}


# ── La lettura di una biblioteca di Calibre ───────────────────────────

def _open_calibre(path: str) -> sqlite3.Connection:
    # `immutable=1`: nessuno scrive il metadata.db durante la migrazione
    # (il server non e' ancora partito), e cosi' sqlite non prova a
    # toccare il journal accanto al file.
    conn = sqlite3.connect(f"file:{path}?immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _custom_columns(cal: sqlite3.Connection) -> list:
    return [dict(r) for r in cal.execute(
        "SELECT id, label, name, datatype, display, normalized, is_multiple "
        "FROM custom_columns WHERE mark_for_delete = 0 ORDER BY id")]


def _custom_values_of_column(cal: sqlite3.Connection, col: dict) -> dict:
    """book → valore, per una colonna (normalizzata o no)."""
    n = col["id"]
    if col["normalized"]:
        sql = (f"SELECT l.book, v.value FROM books_custom_column_{n}_link l "
               f"JOIN custom_column_{n} v ON v.id = l.value")
    else:
        sql = f"SELECT book, value FROM custom_column_{n}"
    return {book: value for book, value in cal.execute(sql)}


def read_calibre_book_records(cal: sqlite3.Connection) -> dict:
    """
    Ogni libro di una biblioteca di Calibre come un dizionario completo,
    old_id → record. E' la forma unica che usano sia l'importazione sia la
    verifica.
    """
    records = {}
    for b in cal.execute(
        "SELECT id, title, sort, author_sort, uuid, path, pubdate, timestamp, "
        "last_modified, has_cover FROM books ORDER BY id"
    ):
        records[b["id"]] = {
            "title": b["title"], "title_sort": b["sort"], "author_sort": b["author_sort"],
            "uuid": b["uuid"], "path": b["path"], "pubdate": calibre_day(b["pubdate"]),
            "added_at": calibre_instant(b["timestamp"]),
            "modified_at": calibre_instant(b["last_modified"]),
            "has_cover": bool(b["has_cover"]), "rating": None,
            "authors": [], "series": None, "tags": [], "publishers": [], "languages": [],
            "identifiers": {}, "description": None, "files": {}, "custom": {},
        }
    for r in cal.execute(
        "SELECT l.book, a.name, a.sort, a.link FROM books_authors_link l "
        "JOIN authors a ON a.id = l.author ORDER BY l.book, l.id"
    ):
        records[r["book"]]["authors"].append((r["name"], r["sort"], r["link"]))
    for r in cal.execute(
        "SELECT l.book, s.name, s.sort, s.link, b.series_index FROM books_series_link l "
        "JOIN series s ON s.id = l.series JOIN books b ON b.id = l.book"
    ):
        records[r["book"]]["series"] = (r["name"], r["sort"], r["link"], r["series_index"])
    for r in cal.execute(
        "SELECT l.book, t.name, t.link FROM books_tags_link l JOIN tags t ON t.id = l.tag"
    ):
        records[r["book"]]["tags"].append((r["name"], r["link"]))
    for r in cal.execute(
        "SELECT l.book, p.name, p.sort, p.link FROM books_publishers_link l "
        "JOIN publishers p ON p.id = l.publisher"
    ):
        records[r["book"]]["publishers"].append((r["name"], r["sort"], r["link"]))
    for r in cal.execute(
        "SELECT l.book, g.lang_code FROM books_languages_link l "
        "JOIN languages g ON g.id = l.lang_code ORDER BY l.book, l.item_order, l.id"
    ):
        records[r["book"]]["languages"].append(r["lang_code"])
    for r in cal.execute("SELECT book, type, val FROM identifiers"):
        records[r["book"]]["identifiers"][r["type"]] = r["val"]
    for r in cal.execute("SELECT book, text FROM comments"):
        if r["text"] is not None:
            records[r["book"]]["description"] = r["text"]
    for r in cal.execute("SELECT l.book, g.rating FROM books_ratings_link l JOIN ratings g ON g.id = l.rating"):
        records[r["book"]]["rating"] = r["rating"]
    for r in cal.execute("SELECT book, format, name, uncompressed_size FROM data"):
        records[r["book"]]["files"][r["format"].upper()] = (r["name"], r["uncompressed_size"])
    for col in _custom_columns(cal):
        for book, value in _custom_values_of_column(cal, col).items():
            if book in records and value is not None:
                records[book]["custom"][col["label"]] = _custom_value(col["datatype"], value)
    for rec in records.values():
        rec["tags"].sort()
        rec["publishers"].sort()
    return records


def fake_pubdate_books(cal: sqlite3.Connection) -> dict:
    """
    I libri la cui data di pubblicazione e' finta: old_id → titolo (S14,
    deciso il 02/12/2026: nel catalogo diventano NULL).

    Finta vuol dire quello che gia' dice lo scrittore dei metadati nei file
    (services/opf_writer.py, catalog_pubdate): la data e' lo stesso giorno
    dell'importazione (Calibre, e chi importa come lui, la mette dove la
    data manca), oppure e' uno dei «giorni finti» della biblioteca (A1-d:
    un giorno di quest'anno che hanno piu' di venti libri). Una sola regola
    per file e catalogo, cosi' i due non si contraddicono.
    """
    from ..services.opf_writer import catalog_pubdate, fake_pubdate_days
    righe = cal.execute("SELECT id, title, pubdate, timestamp FROM books").fetchall()
    finti = fake_pubdate_days(r["pubdate"] for r in righe)
    return {
        r["id"]: r["title"] for r in righe
        if calibre_day(r["pubdate"]) is not None
        and catalog_pubdate(r["pubdate"], r["timestamp"], finti) is None
    }


def _libraries_to_import(conn, data_dir: str) -> tuple:
    """(da importare, saltate con il motivo), per id."""
    to_import, skipped = [], []
    # Una biblioteca eliminata nella 1.x non ha piu' la sua riga: la lapide
    # nella cartella (tolta con la 31) non serve a riconoscerla.
    for lib_id, folder in conn.execute(text(
            "SELECT id, folder_name FROM libraries ORDER BY id")):  # anche-nel-cestino: la migrazione 24 gira prima della 31, che porta la colonna
        folder_path = os.path.join(data_dir, "libraries", folder)
        meta = os.path.join(folder_path, "metadata.db")
        if not os.path.exists(meta):
            skipped.append((lib_id, "no metadata.db"))
        else:
            to_import.append((lib_id, meta))
    return to_import, skipped


# ── Le tabelle della traduzione (solo per la migrazione 24) ───────────

#: La forma che `old_book_addresses` e `library_book_counters` avevano nei
#: modelli fino alla 2.0 (create_all di SQLAlchemy, copiata il 03/12/2026).
#: Congelata: una migrazione non cambia quando cambiano i modelli.
TRANSLATION_DDL = (
    "CREATE TABLE IF NOT EXISTS old_book_addresses (\n"
    "\tlibrary_id INTEGER NOT NULL, \n"
    "\told_book_id INTEGER NOT NULL, \n"
    "\tbook_id INTEGER NOT NULL, \n"
    "\tPRIMARY KEY (library_id, old_book_id), \n"
    "\tFOREIGN KEY(library_id) REFERENCES libraries (id) ON DELETE CASCADE, \n"
    "\tFOREIGN KEY(book_id) REFERENCES books (id) ON DELETE CASCADE\n"
    ")",
    "CREATE INDEX IF NOT EXISTS ix_old_book_addresses_book_id ON old_book_addresses (book_id)",
    "CREATE TABLE IF NOT EXISTS library_book_counters (\n"
    "\tlibrary_id INTEGER NOT NULL, \n"
    "\tlast_old_book_id INTEGER NOT NULL, \n"
    "\tPRIMARY KEY (library_id), \n"
    "\tFOREIGN KEY(library_id) REFERENCES libraries (id) ON DELETE CASCADE\n"
    ")",
)


def create_translation_tables(conn) -> None:
    """Le due tabelle della traduzione, se mancano (`conn` di SQLAlchemy)."""
    for ddl in TRANSLATION_DDL:
        conn.exec_driver_sql(ddl)


# ── La migrazione ──────────────────────────────────────────────────────

class _Importer:
    """
    Chi scrive le biblioteche nel catalogo, una alla volta.

    Gli autori e le lingue sono globali: le due mappe (nome senza
    maiuscole → id, codice → id) partono da quello che il catalogo ha GIA'
    (vuoto alla migrazione, pieno quando si importa o si ripristina una
    biblioteca in un catalogo vivo) e crescono biblioteca dopo biblioteca.
    Vince la grafia di chi e' arrivato prima; le altre si contano.
    """

    def __init__(self, conn, report: dict):
        self.conn = conn
        self.report = report
        self.authors = {
            r[1].casefold(): (r[0], (r[1], r[2], r[3]))
            for r in conn.execute(text("SELECT id, name, sort, link FROM authors"))
        }
        self.languages = {r[1]: r[0] for r in conn.execute(text("SELECT id, code FROM languages"))}

    def author_id(self, name, sort, link):
        key = name.casefold()
        if key in self.authors:
            known_id, known = self.authors[key]
            if known[0] != name:
                self.report["authors_merged_by_case"] += 1
            elif (known[1], known[2]) != (sort, link):
                self.report["author_conflicts"] += 1
            return known_id
        new_id = self.conn.execute(
            text("INSERT INTO authors (name, sort, link) VALUES (:n, :s, :l)"),
            {"n": name, "s": sort, "l": link}).lastrowid
        self.authors[key] = (new_id, (name, sort, link))
        return new_id

    def language_id(self, code):
        if code not in self.languages:
            self.languages[code] = self.conn.execute(
                text("INSERT INTO languages (code) VALUES (:c)"), {"c": code}).lastrowid
        return self.languages[code]

    def import_library(self, lib_id: int, records: dict, columns: list, sequence: int = 0,
                       keep_ids: bool = False, old_addresses: bool = False) -> dict:
        """
        Una biblioteca: `records` nella forma di read_calibre_book_records
        (numero → record), `columns` le colonne personalizzate (label,
        name, datatype, display). Torna {numero del record: books.id}.

        Tre modi, secondo chi chiama:
        - la migrazione 24 (`old_addresses=True`): ogni libro prende un id
          nuovo, e la coppia (biblioteca, numero di Calibre) → id va in
          `old_book_addresses`; `sequence` (il numero piu' alto che Calibre
          ricorda) va in `library_book_counters`;
        - il ripristino di una biblioteca eliminata (`keep_ids=True`): i
          numeri dei record SONO gli id che i libri avevano, e li
          riprendono (un id non si riusa mai, quindi e' ancora libero);
        - l'importazione di una biblioteca di Calibre a server acceso:
          ogni libro prende un id nuovo, e basta.
        """
        conn = self.conn
        author_id, language_id = self.author_id, self.language_id
        column_ids = {}
        for col in columns:
            column_ids[col["label"]] = conn.execute(text(
                "INSERT INTO custom_columns (library_id, label, name, datatype, display) "
                "VALUES (:lib, :label, :name, :dt, :display)"),
                {"lib": lib_id, "label": col["label"], "name": col["name"],
                 "dt": col["datatype"], "display": col["display"]}).lastrowid

        # Serie, etichette ed editori sono per biblioteca: mappe locali.
        series_ids, tag_ids, publisher_ids = {}, {}, {}

        def entity_id(table, cache, name, extra):
            key = name.casefold()
            if key not in cache:
                cols = ["library_id", "name"] + list(extra)
                cache[key] = conn.execute(text(
                    f"INSERT INTO {table} ({', '.join(cols)}) VALUES "
                    f"({', '.join(':' + c for c in cols)})"),
                    {"library_id": lib_id, "name": name, **extra}).lastrowid
            return cache[key]

        ids = {}
        for old_id in sorted(records):
            rec = records[old_id]
            new_id = conn.execute(text(
                "INSERT INTO books (id, library_id, title, title_sort, author_sort, uuid, path, "
                "pubdate, added_at, modified_at, rating, has_cover) VALUES "
                "(:id, :lib, :title, :title_sort, :author_sort, :uuid, :path, :pubdate, "
                ":added_at, :modified_at, :rating, :has_cover)"),
                {"id": old_id if keep_ids else None, "lib": lib_id, **{k: rec[k] for k in (
                    "title", "title_sort", "author_sort", "uuid", "path", "pubdate",
                    "added_at", "modified_at", "rating", "has_cover")}}).lastrowid
            ids[old_id] = new_id
            if old_addresses:
                conn.execute(text(
                    "INSERT INTO old_book_addresses (library_id, old_book_id, book_id) "
                    "VALUES (:lib, :old, :new)"), {"lib": lib_id, "old": old_id, "new": new_id})
            for pos, (name, sort, link) in enumerate(rec["authors"]):
                conn.execute(text(
                    "INSERT OR IGNORE INTO book_authors (book_id, author_id, position) "
                    "VALUES (:b, :a, :p)"), {"b": new_id, "a": author_id(name, sort, link), "p": pos})
            if rec["series"]:
                name, sort, link, index = rec["series"]
                sid = entity_id("series", series_ids, name, {"sort": sort, "link": link})
                conn.execute(text(
                    "INSERT INTO book_series (book_id, series_id, series_index) VALUES (:b, :s, :i)"),
                    {"b": new_id, "s": sid, "i": index if index is not None else 1.0})
            for name, link in rec["tags"]:
                conn.execute(text("INSERT OR IGNORE INTO book_tags (book_id, tag_id) VALUES (:b, :t)"),
                             {"b": new_id, "t": entity_id("tags", tag_ids, name, {"link": link})})
            for name, sort, link in rec["publishers"]:
                conn.execute(text(
                    "INSERT OR IGNORE INTO book_publishers (book_id, publisher_id) VALUES (:b, :p)"),
                    {"b": new_id, "p": entity_id("publishers", publisher_ids, name,
                                                 {"sort": sort, "link": link})})
            for pos, code in enumerate(rec["languages"]):
                conn.execute(text(
                    "INSERT OR IGNORE INTO book_languages (book_id, language_id, position) "
                    "VALUES (:b, :l, :p)"), {"b": new_id, "l": language_id(code), "p": pos})
            for typ, val in rec["identifiers"].items():
                conn.execute(text(
                    "INSERT INTO book_identifiers (book_id, type, value) VALUES (:b, :t, :v)"),
                    {"b": new_id, "t": typ, "v": val})
            if rec["description"] is not None:
                conn.execute(text("INSERT INTO book_descriptions (book_id, html) VALUES (:b, :h)"),
                             {"b": new_id, "h": rec["description"]})
            for fmt, (name, size) in rec["files"].items():
                conn.execute(text(
                    "INSERT INTO book_files (book_id, format, file_name, size) VALUES (:b, :f, :n, :s)"),
                    {"b": new_id, "f": fmt, "n": name, "s": size})
            for label, value in rec["custom"].items():
                conn.execute(text(
                    "INSERT INTO custom_values (book_id, column_id, v_text, v_int, v_real, v_date) "
                    "VALUES (:b, :c, :t, :i, :r, :d)"),
                    {"b": new_id, "c": column_ids[label], "t": value.get("v_text"),
                     "i": value.get("v_int"), "r": value.get("v_real"), "d": value.get("v_date")})
        if old_addresses:
            # Il contatore dei numeri della 1.x: il massimo che Calibre
            # ricorda (sqlite_sequence), che puo' superare il libro piu'
            # alto se gli ultimi sono stati eliminati. Lo leggeva solo il
            # ritorno alla 1.7, tolto il 09/12/2026: oggi non lo legge
            # nessuno. E' debito, e se ne va con la traduzione D1
            # (`old_book_addresses`) nel piano API.
            conn.execute(text(
                "INSERT INTO library_book_counters (library_id, last_old_book_id) VALUES (:lib, :n) "
                "ON CONFLICT(library_id) DO UPDATE SET last_old_book_id = excluded.last_old_book_id"),
                {"lib": lib_id, "n": max([sequence or 0] + list(records))})
        self._pagine_nei_libri(lib_id)
        return ids

    def _pagine_nei_libri(self, lib_id: int) -> None:
        """Le pagine entrate in custom_values diventano il campo del libro
        (Q42), se la colonna c'e' gia' (su un database della 1.x la aggiunge
        dopo la migrazione 37, che le copia lei). Copiate, in custom_values
        non restano (tappa 4b, come fa la migrazione 38)."""
        from .native_columns import copy_pages_to_books, drop_pages_from_custom_values
        colonne = {r[1] for r in self.conn.exec_driver_sql("PRAGMA table_info(books)")}
        if "page_count" in colonne:
            copy_pages_to_books(self.conn, lib_id)
            drop_pages_from_custom_values(self.conn, lib_id)


def _new_report(skipped=()) -> dict:
    return {"libraries": {}, "skipped_libraries": list(skipped),
            "authors_merged_by_case": 0, "author_conflicts": 0,
            "fake_pubdates_cleared": {}}


def _read_calibre_library(meta: str) -> tuple:
    """(records, colonne, sequenza, date finte) di un metadata.db, con S14 applicata."""
    cal = _open_calibre(meta)
    try:
        records = read_calibre_book_records(cal)
        columns = _custom_columns(cal)
        fake = fake_pubdate_books(cal)
        for old_id in fake:
            records[old_id]["pubdate"] = None
        row = cal.execute("SELECT seq FROM sqlite_sequence WHERE name = 'books'").fetchone()
        sequence = row[0] if row else 0
    finally:
        cal.close()
    return records, columns, sequence, fake


def import_calibre_libraries(conn, data_dir: str) -> dict:
    """
    Riempie il catalogo dai metadata.db. `conn` e' una Connection di
    SQLAlchemy dentro una transazione: o entra tutto, o niente.

    Idempotente: se il catalogo ha gia' dei libri non fa niente (e lo
    dice), cosi' una ripartenza dopo una caduta non raddoppia.
    """
    conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    if conn.execute(text("SELECT COUNT(*) FROM books")).scalar():
        return {"skipped": "catalog already filled"}

    create_translation_tables(conn)
    to_import, skipped = _libraries_to_import(conn, data_dir)
    report = _new_report(skipped)
    importer = _Importer(conn, report)
    for lib_id, meta in to_import:
        records, columns, sequence, fake = _read_calibre_library(meta)
        importer.import_library(lib_id, records, columns, sequence, old_addresses=True)
        report["libraries"][lib_id] = len(records)
        report["fake_pubdates_cleared"][lib_id] = sorted(fake.items())
    report["authors"] = len(importer.authors)
    return report


def import_one_calibre_library(conn, lib_id: int, meta: str) -> dict:
    """
    Una biblioteca di Calibre sola, in un catalogo gia' vivo: e'
    l'importazione di una biblioteca esistente (services/operations/libraries.py,
    import_library). La biblioteca non deve avere ancora libri.

    Ogni libro prende un id nuovo (`books.id`): il numero che aveva in
    Calibre in Kolibre non vale piu', e il rapporto lo traduce (`ids`,
    {numero di Calibre: id}) per chi ne avesse bisogno.
    """
    conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    if conn.execute(text("SELECT COUNT(*) FROM books WHERE library_id = :l"), {"l": lib_id}).scalar():
        raise ValueError(f"library {lib_id} already has books in the catalog")
    report = _new_report()
    records, columns, sequence, fake = _read_calibre_library(meta)
    report["ids"] = _Importer(conn, report).import_library(lib_id, records, columns, sequence)
    report["libraries"][lib_id] = len(records)
    report["fake_pubdates_cleared"][lib_id] = sorted(fake.items())
    return report


# ── La verifica ────────────────────────────────────────────────────────

def _parse_db_datetime(value):
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _parse_db_date(value):
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def read_catalog_book_records(conn, lib_id: int, by_old_number: bool = False) -> dict:
    """
    Ogni libro di una biblioteca dal catalogo, nella stessa forma di
    read_calibre_book_records, indicizzato per `books.id`.

    `by_old_number=True` (la verifica della migrazione 24, quando
    `old_book_addresses` c'e') lo indicizza invece per NUMERO DI CALIBRE,
    cosi' si confronta chiave per chiave con il metadata.db.
    """
    q = lambda sql, **p: conn.execute(text(sql), {"lib": lib_id, **p}).mappings().all()  # noqa: E731
    records, by_new, pagine = {}, {}, {}
    sql = ("SELECT o.old_book_id AS chiave, b.* FROM books b JOIN old_book_addresses o "
           "ON o.book_id = b.id WHERE b.library_id = :lib" if by_old_number
           else "SELECT b.id AS chiave, b.* FROM books b WHERE b.library_id = :lib")
    for b in q(sql):
        rec = {
            "title": b["title"], "title_sort": b["title_sort"], "author_sort": b["author_sort"],
            "uuid": b["uuid"], "path": b["path"], "pubdate": _parse_db_date(b["pubdate"]),
            "added_at": _parse_db_datetime(b["added_at"]),
            "modified_at": _parse_db_datetime(b["modified_at"]),
            "has_cover": bool(b["has_cover"]), "rating": b["rating"],
            "authors": [], "series": None, "tags": [], "publishers": [], "languages": [],
            "identifiers": {}, "description": None, "files": {}, "custom": {},
        }
        records[b["chiave"]] = rec
        by_new[b["id"]] = rec
        if "page_count" in b and b["page_count"] is not None:
            pagine[b["id"]] = b["page_count"]
    for r in q("SELECT ba.book_id, a.name, a.sort, a.link FROM book_authors ba "
               "JOIN authors a ON a.id = ba.author_id JOIN books b ON b.id = ba.book_id "
               "WHERE b.library_id = :lib ORDER BY ba.book_id, ba.position"):
        by_new[r["book_id"]]["authors"].append((r["name"], r["sort"], r["link"]))
    for r in q("SELECT bs.book_id, s.name, s.sort, s.link, bs.series_index FROM book_series bs "
               "JOIN series s ON s.id = bs.series_id JOIN books b ON b.id = bs.book_id "
               "WHERE b.library_id = :lib"):
        by_new[r["book_id"]]["series"] = (r["name"], r["sort"], r["link"], r["series_index"])
    for r in q("SELECT bt.book_id, t.name, t.link FROM book_tags bt JOIN tags t ON t.id = bt.tag_id "
               "JOIN books b ON b.id = bt.book_id WHERE b.library_id = :lib"):
        by_new[r["book_id"]]["tags"].append((r["name"], r["link"]))
    for r in q("SELECT bp.book_id, p.name, p.sort, p.link FROM book_publishers bp "
               "JOIN publishers p ON p.id = bp.publisher_id JOIN books b ON b.id = bp.book_id "
               "WHERE b.library_id = :lib"):
        by_new[r["book_id"]]["publishers"].append((r["name"], r["sort"], r["link"]))
    for r in q("SELECT bl.book_id, g.code FROM book_languages bl JOIN languages g ON g.id = bl.language_id "
               "JOIN books b ON b.id = bl.book_id WHERE b.library_id = :lib ORDER BY bl.book_id, bl.position"):
        by_new[r["book_id"]]["languages"].append(r["code"])
    for r in q("SELECT i.book_id, i.type, i.value FROM book_identifiers i JOIN books b ON b.id = i.book_id "
               "WHERE b.library_id = :lib"):
        by_new[r["book_id"]]["identifiers"][r["type"]] = r["value"]
    for r in q("SELECT d.book_id, d.html FROM book_descriptions d JOIN books b ON b.id = d.book_id "
               "WHERE b.library_id = :lib"):
        by_new[r["book_id"]]["description"] = r["html"]
    for r in q("SELECT f.book_id, f.format, f.file_name, f.size FROM book_files f "
               "JOIN books b ON b.id = f.book_id WHERE b.library_id = :lib"):
        by_new[r["book_id"]]["files"][r["format"]] = (r["file_name"], r["size"])
    for r in q("SELECT v.book_id, c.label, v.v_text, v.v_int, v.v_real, v.v_date FROM custom_values v "
               "JOIN custom_columns c ON c.id = v.column_id JOIN books b ON b.id = v.book_id "
               "WHERE b.library_id = :lib"):
        value = {k: (_parse_db_datetime(r[k]) if k == "v_date" else r[k])
                 for k in ("v_text", "v_int", "v_real", "v_date") if r[k] is not None}
        by_new[r["book_id"]]["custom"][r["label"]] = value
    # Le pagine sono un campo del libro (Q42, catalog/native_columns.py):
    # vince quello, non la copia rimasta in custom_values.
    for book_id, n in pagine.items():
        by_new[book_id]["custom"]["pages"] = {"v_int": n}
    for rec in records.values():
        rec["tags"].sort()
        rec["publishers"].sort()
    return records


def verify(conn, data_dir: str) -> dict:
    """
    Confronta ogni libro di Calibre col suo gemello nel catalogo.

    Restituisce, per biblioteca, i libri confrontati, quelli mancanti o in
    piu', e per campo quante differenze. Le differenze attese per
    costruzione si contano a parte: un autore che in un'altra biblioteca
    era scritto con altre maiuscole prende la grafia della prima (S6, S15),
    e una data di pubblicazione finta diventa vuota (S14).
    """
    conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    to_import, skipped = _libraries_to_import(conn, data_dir)
    result = {"libraries": {}, "skipped_libraries": skipped,
              "foreign_key_violations": len(conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall())}
    for lib_id, meta in to_import:
        cal = _open_calibre(meta)
        try:
            want = read_calibre_book_records(cal)
            fake = fake_pubdate_books(cal)
        finally:
            cal.close()
        have = read_catalog_book_records(conn, lib_id, by_old_number=True)
        fields = {}
        authors_case_only = 0
        pubdate_fake_cleared = 0
        examples = []
        for old_id in sorted(set(want) & set(have)):
            for field, value in want[old_id].items():
                got = have[old_id][field]
                if value == got:
                    continue
                if field == "authors" and [a[0].casefold() for a in value] == [a[0].casefold() for a in got]:
                    authors_case_only += 1
                    continue
                if field == "pubdate" and got is None and old_id in fake:
                    pubdate_fake_cleared += 1
                    continue
                fields[field] = fields.get(field, 0) + 1
                if len(examples) < 10:
                    examples.append((old_id, field))
        result["libraries"][lib_id] = {
            "calibre": len(want), "catalog": len(have),
            "missing": len(set(want) - set(have)), "extra": len(set(have) - set(want)),
            "different_fields": fields, "authors_case_only": authors_case_only,
            "pubdate_fake_cleared": pubdate_fake_cleared,
            "examples": examples,
        }
    result["clean"] = (
        result["foreign_key_violations"] == 0
        and all(not v["missing"] and not v["extra"] and not v["different_fields"]
                for v in result["libraries"].values())
    )
    return result


def run(conn, data_dir: str) -> dict:
    """La migrazione e subito la sua verifica, per il rapporto."""
    imported = import_calibre_libraries(conn, data_dir)
    return {"import": imported, "verify": verify(conn, data_dir)}


def dumps(report: dict) -> str:
    return json.dumps(report, default=str, ensure_ascii=False, indent=1)
