"""
La porta del catalogo, i metodi del gruppo «reads» (fase F2, blocco B1).
Ogni metodo ha lo stesso nome, gli stessi argomenti e la stessa risposta del
suo gemello in calibre/library.py.

**Da zero.** Il gemello legge il `metadata.db` della biblioteca; qui si
leggono le tabelle del catalogo in app.db, ristrette alla biblioteca della
porta (`self.library_id`). Le query ricalcano quelle di Calibre una per una
(stessi alias, stesso ordine delle colonne, stessi ordinamenti), cosi' i due
file si confrontano a occhio e i dizionari escono con le chiavi nello stesso
ordine.

**I numeri.** Il numero di un libro e' `books.id` del catalogo, lo stesso
dentro e fuori dalla porta (dalla migrazione 30). Ogni metodo che riceve un
libro controlla che sia di questa biblioteca (`_own_id`): un libro di
un'altra biblioteca risponde come un libro che non c'e'. Ordinare «per id»
vuol dire per `books.id`.

**Le date.** Il catalogo tiene istanti senza fuso (UTC) e la data di
pubblicazione come GIORNO; Calibre tiene stringhe, scritte in cinque forme
diverse a seconda di chi le ha scritte. Qui escono in una forma sola:
- `timestamp`: «AAAA-MM-GG HH:MM:SS+00:00» (con i microsecondi solo se ci
  sono), la forma con cui Calibre li scrive;
- `last_modified`: sempre coi microsecondi, come li scrive `_now_iso`;
- `pubdate` (decisione D4): la mezzanotte locale del giorno
  (KOLIBRE_TIMEZONE) in UTC, «AAAA-MM-GG HH:MM:SS+00:00», cioe' la forma
  che Calibre scrive per una data senza ora;
- le colonne personalizzate di tipo data: il giorno solo («AAAA-MM-GG»,
  come le scrive Kolibre) se l'istante e' una mezzanotte, se no l'istante
  col fuso.
Lo stesso giorno, quindi, in una forma che puo' differire da quella che
c'era nel metadata.db: e' l'unica differenza di risposta voluta.
"""

import json
import os
import time
from datetime import date, datetime, timezone
from typing import Optional

from ..calibre.functions import authors_to_string
from ..calibre.connection import READ_FLAG_COLUMN_LABEL
from . import door_query
from .native_columns import native_column

#: «Letto» vale per persona (6.9): l'etichetta della colonna che la porta
#: legge da `user_books` quando sa chi chiede.
_PER_USER_LABEL = READ_FLAG_COLUMN_LABEL

# I giorni di pubblicazione finti per biblioteca (A1-d), con l'impronta di
# app.db (e del suo WAL) del momento in cui si sono contati: come la cache
# gemella in calibre/library.py, che guardava metadata.db.
_FAKE_DAYS_CACHE: dict = {}


# Il percorso provvisorio di un libro appena creato (door_writes) esce vuoto,
# come lo direbbe Calibre: una regola sola, quella delle scritture.
from .door_writes import stored_path as _stored_path  # noqa: E402


# ── Le date nella forma di Calibre ─────────────────────────────────────

def _parse_instant(value) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _instant(value, microseconds: bool = False) -> Optional[str]:
    """Un istante del catalogo (UTC senza fuso) come lo scrive Calibre."""
    dt = _parse_instant(value)
    if dt is None:
        return None
    spec = "microseconds" if (microseconds or dt.microsecond) else "seconds"
    return dt.replace(tzinfo=timezone.utc).isoformat(sep=" ", timespec=spec)


def _local_zone():
    # Lo stesso fuso con cui la migrazione ha preso il giorno
    # (import_calibre.calibre_day → opf_writer._norm_date): la mezzanotte
    # resa qui, riletta da li', torna lo stesso giorno.
    from ..services.opf_writer import _local_zone as zone
    return zone()


def _pubdate(value, zone=None) -> Optional[str]:
    """Il giorno di pubblicazione come la mezzanotte locale in UTC (D4)."""
    if value is None or value == "":
        return None
    day = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    midnight = datetime(day.year, day.month, day.day, tzinfo=zone or _local_zone())
    try:
        return midnight.astimezone(timezone.utc).isoformat(sep=" ")
    except OverflowError:
        # L'anno 1, dove la mezzanotte di Roma in UTC cadrebbe prima
        # dell'inizio del calendario di Python.
        return midnight.replace(tzinfo=timezone.utc).isoformat(sep=" ")


def _custom_date(value) -> Optional[str]:
    """Il valore di una colonna personalizzata di tipo data. La regola e'
    la stessa di door_query.CUSTOM_VALUE_AS_TEXT."""
    dt = _parse_instant(value)
    if dt is None:
        return None
    if (dt.hour, dt.minute, dt.second, dt.microsecond) == (0, 0, 0, 0):
        return dt.date().isoformat()
    return _instant(dt)


def _custom_value(datatype: str, row):
    """Il valore tipizzato di una riga di custom_values, dalla colonna in cui
    la mette la migrazione (import_calibre._custom_value): interi, spunte e
    valutazioni in `v_int`, reali in `v_real`, date in `v_date`, il resto in
    `v_text`. Una riga scritta nella colonna sbagliata e' un errore di chi
    scrive, e qui vale vuoto come in quella giusta."""
    if row is None:
        return None
    if datatype in ("bool", "int", "rating"):
        return row["v_int"]
    if datatype == "float":
        return row["v_real"]
    if datatype == "datetime":
        return _custom_date(row["v_date"])
    return row["v_text"]


class DoorReads:
    """Le letture della porta del catalogo."""

    # ------------------------------------------------------------------
    # Gli elenchi
    # ------------------------------------------------------------------

    def list_books(self) -> list[dict]:
        """La stessa cache del gemello (_LIST_BOOKS_CACHE, cinque secondi,
        chiave `self.db_path`): le scritture la svuotano con
        dimentica_lista_libri(self.db_path), per tutte e due le porte."""
        # Importato qui e non in cima:
        # calibre/library.py importa questa porta mentre si carica.
        from ..calibre import library as calibre_library

        calibre_library.purge_expired_book_lists()
        cached = calibre_library._LIST_BOOKS_CACHE.get(self.db_path)
        if cached is not None and (
            time.monotonic() - cached[0]
        ) < calibre_library._LIST_BOOKS_CACHE_TTL_SECONDS:
            return list(cached[1])

        books = self._list_books_uncached()
        calibre_library._LIST_BOOKS_CACHE[self.db_path] = (time.monotonic(), books)
        return list(books)

    def _list_books_uncached(self) -> list[dict]:
        lib_id = self.library_id
        with self._conn() as conn:
            rows = conn.execute(
                self._books_select_sql() + " WHERE b.library_id = ? ORDER BY b.id",
                (lib_id,),
            ).fetchall()
            return self._build_books(conn, rows)

    def _books_select_sql(self) -> str:
        """
        La SELECT dei libri, nell'ordine delle colonne del gemello (cosi'
        ogni dizionario ha le chiavi nello stesso ordine).
        """
        return f"""
                SELECT b.id AS id, b.title, b.path, b.added_at AS timestamp,
                       COALESCE((SELECT series_index FROM book_series WHERE book_id = b.id), 1.0)
                           AS series_index,
                       b.has_cover, b.title_sort, b.author_sort, b.uuid, b.pubdate,
                       b.modified_at AS last_modified,
                       (SELECT GROUP_CONCAT(name, '{self._ID_PAIR_SEP}') FROM (
                            SELECT a.name AS name FROM book_authors ba
                            JOIN authors a ON a.id = ba.author_id
                            WHERE ba.book_id = b.id ORDER BY ba.position)) AS author_str,
                       (SELECT name FROM series WHERE id = (
                            SELECT series_id FROM book_series WHERE book_id = b.id LIMIT 1)) AS series,
                       (SELECT GROUP_CONCAT(name, ', ') FROM tags
                            WHERE id IN (SELECT tag_id FROM book_tags WHERE book_id = b.id)) AS tag_str,
                       (SELECT name FROM publishers WHERE id = (
                            SELECT publisher_id FROM book_publishers WHERE book_id = b.id
                            ORDER BY rowid LIMIT 1)) AS publisher,
                       (SELECT code FROM languages WHERE id = (
                            SELECT language_id FROM book_languages WHERE book_id = b.id
                            ORDER BY position LIMIT 1)) AS language,
                       NULL AS rating_raw,
                       (SELECT GROUP_CONCAT(type || '{self._ID_KV_SEP}' || value, '{self._ID_PAIR_SEP}')
                            FROM book_identifiers WHERE book_id = b.id) AS identifiers_str,
                       (SELECT html FROM book_descriptions WHERE book_id = b.id) AS description,
                       (SELECT COALESCE(SUM(size), 0) FROM book_files WHERE book_id = b.id) AS dimensione
                FROM live_books b
                """

    def _custom_columns(self, conn) -> list:
        return conn.execute(
            "SELECT id, label, datatype FROM custom_columns WHERE library_id = ? ORDER BY id",
            (self.library_id,),
        ).fetchall()

    def _build_books(self, conn, rows, solo_ids: "Optional[list]" = None) -> list[dict]:
        """Da righe grezze ai dizionari completi, come il gemello. `solo_ids`
        restringe le query di contorno ai libri della
        pagina; senza, tutta la biblioteca."""
        custom_cols = self._custom_columns(conn)
        if solo_ids is not None:
            dove = f"book_id IN ({','.join('?' * len(solo_ids))})"
            parametri = list(solo_ids)
        else:
            dove = "book_id IN (SELECT id FROM live_books WHERE library_id = ?)"
            parametri = [self.library_id]

        formats_by_book: dict = {}
        for r in conn.execute(
            f"SELECT book_id, format, file_name AS name, size FROM book_files WHERE {dove} ORDER BY id",
            parametri,
        ):
            formats_by_book.setdefault(r["book_id"], []).append(
                {"book": r["book_id"], "format": r["format"], "name": r["name"], "size": r["size"]})

        custom_values_by_col: dict = {c["id"]: {} for c in custom_cols}
        datatypes = {c["id"]: c["datatype"] for c in custom_cols}
        # Le colonne che sono campi veri (`pages` -> books.page_count, Q42):
        # i loro valori vengono dal libro, non da custom_values.
        native = {c["id"]: native_column(c["label"]) for c in custom_cols if native_column(c["label"])}
        da_custom = [c for c in custom_cols if c["id"] not in native]
        if da_custom:
            for r in conn.execute(
                f"SELECT book_id, column_id, v_text, v_int, v_real, v_date FROM custom_values "
                f"WHERE {dove} AND column_id IN ({','.join(str(int(c['id'])) for c in da_custom)})",
                parametri,
            ):
                custom_values_by_col[r["column_id"]].setdefault(
                    r["book_id"], _custom_value(datatypes[r["column_id"]], r))
        for col_id, campo in native.items():
            dove_libri = dove.replace("book_id IN", "id IN", 1)
            for r in conn.execute(
                f"SELECT id, {campo} AS valore FROM live_books WHERE {dove_libri} AND {campo} IS NOT NULL",
                parametri,
            ):
                custom_values_by_col[col_id][r["id"]] = r["valore"]

        zone = _local_zone()
        books = []
        for row in rows:
            book = dict(row)
            book_id = book["id"]
            book["path"] = _stored_path(book["path"])
            book["timestamp"] = _instant(book["timestamp"])
            book["pubdate"] = _pubdate(book["pubdate"], zone)
            book["last_modified"] = _instant(book["last_modified"], microseconds=True)
            author_str = book.pop("author_str")
            book["author"] = authors_to_string(author_str.split(self._ID_PAIR_SEP)) if author_str else None
            tag_str = book.pop("tag_str")
            book["tags"] = [t.strip() for t in tag_str.split(",")] if tag_str else []
            # La valutazione e' di una persona (10.4) e la porta non sa chi
            # guarda: qui resta vuota, la mette la rotta
            # (services/user_books.overlay_rating). `books.rating`, quella
            # di una volta, non si legge piu'.
            book.pop("rating_raw")
            book["rating"] = None
            identifiers_str = book.pop("identifiers_str")
            book["identifiers"] = (
                dict(pair.split(self._ID_KV_SEP, 1) for pair in identifiers_str.split(self._ID_PAIR_SEP))
                if identifiers_str else {}
            )
            formats = formats_by_book.get(book_id, [])
            book["formats"] = [f["format"] for f in formats]
            book["size"] = sum(f["size"] for f in formats)
            book["cover_path"] = (
                os.path.join(self.path, book["path"], "cover.jpg")
                if book["has_cover"] and book["path"] else None
            )
            for col in custom_cols:
                book[f"#{col['label']}"] = custom_values_by_col[col["id"]].get(book_id)
            books.append(book)
        return books

    # Le colonne su cui ordinare, come nel gemello (_ORDINAMENTI). I nomi
    # dei libri e degli autori si ordinano senza maiuscole: in Calibre
    # `sort` e `author_sort` sono COLLATE NOCASE, qui no.
    _ORDINAMENTI = {
        "title": "b.title_sort COLLATE NOCASE",
        "author": "b.author_sort COLLATE NOCASE",
        "series": "series",
        "date_added": "b.added_at",
        "pubdate": "b.pubdate",
        "last_modified": "b.modified_at",
        "id": "b.id",
        "size": "dimensione",
        "series_index": "series_index",
    }

    def count_books(self) -> int:
        lib_id = self.library_id
        with self._conn() as conn:
            return conn.execute(
                "SELECT COUNT(*) AS c FROM live_books WHERE library_id = ?", (lib_id,)
            ).fetchone()["c"]

    def _search_filter(self, conn, q: str, user_id: Optional[int] = None) -> tuple:
        """(WHERE completo, parametri): la biblioteca piu' la ricerca.
        Con `user_id`, «Letto» (6.9) e la valutazione (10.4) sono quelli di
        questa persona."""
        dove, parametri = "WHERE b.library_id = ?", [self.library_id]
        if q and q.strip():
            colonne_custom = {
                r["label"]: {"id": r["id"]} for r in self._custom_columns(conn)
            }
            if user_id is not None and _PER_USER_LABEL in colonne_custom:
                colonne_custom[_PER_USER_LABEL]["user_id"] = int(user_id)
            filtro, par = door_query.where_da_query(q, colonne_custom, user_id)
            if filtro:
                dove += f" AND {filtro}"
                parametri += par
        return dove, parametri

    def list_books_page(
        self, limit: int, offset: int = 0, sort: str = "date_added",
        order: str = "desc", q: str = "", user_id: Optional[int] = None,
    ) -> tuple:
        """Una pagina di libri, filtrata e ordinata da SQLite: (libri,
        totale). Il linguaggio di ricerca e' quello di query_sql, con le
        foglie sulle tabelle del catalogo (door_query).

        Con `user_id` si filtra e si ordina anche per «Letto» di quella
        persona (6.9): `sort="#letto"` mette prima i letti, poi gli altri,
        come la tabella quando ordina da se' (un non letto e' un valore
        vuoto, e i vuoti vanno in fondo nei due versi). Il valore nei libri
        lo mette la rotta (services/user_books.overlay_read_flag)."""
        if sort == f"#{_PER_USER_LABEL}" and user_id is not None:
            colonna = (f"(SELECT 1 FROM user_books ub WHERE ub.book_id = b.id "
                       f"AND ub.user_id = {int(user_id)} AND ub.read = 1)")
        elif sort == "rating":
            # La valutazione di chi guarda (10.4); senza persona, nessuna.
            colonna = door_query.rating_of_viewer(user_id)
        else:
            colonna = self._ORDINAMENTI.get(sort, self._ORDINAMENTI["date_added"])
        direzione = "DESC" if str(order).lower() == "desc" else "ASC"
        with self._conn() as conn:
            dove, parametri = self._search_filter(conn, q, user_id)
            totale = conn.execute(
                f"SELECT COUNT(*) AS c FROM live_books b {dove}", parametri
            ).fetchone()["c"]
            # NULLS LAST a mano, come nel gemello; a parita', l'id.
            rows = conn.execute(
                f"{self._books_select_sql()} {dove} "
                f"ORDER BY ({colonna} IS NULL), {colonna} {direzione}, b.id {direzione} "
                f"LIMIT ? OFFSET ?",
                parametri + [int(limit), max(0, int(offset))],
            ).fetchall()
            return self._build_books(conn, rows, solo_ids=[r["id"] for r in rows]), totale

    # I campi multivalore del Navigatore, sulle tabelle del catalogo: (legame,
    # colonna del legame, tabella, colonna del valore).
    _CAMPI_MULTIVALORE = {
        "tags": ("book_tags", "tag_id", "tags", "name"),
        "author": ("book_authors", "author_id", "authors", "name"),
        "publisher": ("book_publishers", "publisher_id", "publishers", "name"),
        "language": ("book_languages", "language_id", "languages", "code"),
    }
    # In Calibre i nomi (e i codici delle lingue, e i formati) sono COLLATE
    # NOCASE: raggruppano senza maiuscole e, a parita' di libri, escono in
    # quell'ordine. Nel catalogo i nomi lo sono gia' (models.NOCASE), i
    # codici delle lingue e i formati no: lo si dice qui.

    # La colonna di custom_values in cui sta il valore, per tipo.
    _COLONNA_DEL_VALORE = {"bool": "v_int", "int": "v_int", "rating": "v_int", "float": "v_real"}

    def valori_dei_campi(self, q: str = "", limite_per_campo: int = 500,
                         user_id: Optional[int] = None) -> dict:
        """{chiave_campo: [{valore, libri}, ...]} sui libri che corrispondono
        a `q`, come il gemello: stesse chiavi, stesso ordine, stessi tagli.
        Con `user_id`, «Letto» (6.9) e la valutazione (10.4) si contano per
        quella persona."""
        limite = int(limite_per_campo)
        with self._conn() as conn:
            colonne_custom = self._custom_columns(conn)
            dove, parametri = self._search_filter(conn, q, user_id)
            selezionati = f"SELECT b.id FROM live_books b {dove}"
            risultato = {}

            def conta(chiave, sql, extra=()):
                righe = conn.execute(sql, list(extra) + parametri).fetchall()
                risultato[chiave] = [
                    {"valore": str(r["valore"]), "libri": r["libri"]}
                    for r in righe if r["valore"] not in (None, "")
                ]

            for chiave, (legame, colonna_legame, tabella, colonna_valore) in self._CAMPI_MULTIVALORE.items():
                conta(chiave, f"""
                    SELECT v.{colonna_valore} AS valore, COUNT(*) AS libri
                    FROM {legame} l JOIN {tabella} v ON v.id = l.{colonna_legame}
                    WHERE l.book_id IN ({selezionati})
                    GROUP BY v.{colonna_valore} COLLATE NOCASE ORDER BY libri DESC LIMIT {limite}
                """)
            conta("series", f"""
                SELECT s.name AS valore, COUNT(*) AS libri
                FROM book_series l JOIN series s ON s.id = l.series_id
                WHERE l.book_id IN ({selezionati})
                GROUP BY s.name ORDER BY libri DESC LIMIT {limite}
            """)
            conta("formats", f"""
                SELECT d.format AS valore, COUNT(*) AS libri FROM book_files d
                WHERE d.book_id IN ({selezionati})
                GROUP BY d.format COLLATE NOCASE ORDER BY libri DESC LIMIT {limite}
            """)
            # La valutazione di chi guarda (10.4), da `user_books`: un libro
            # che non ha valutato non ha la riga. Senza persona, nessuna.
            conta("rating", f"""
                SELECT CASE WHEN r.rating % 2 = 0 THEN r.rating / 2 ELSE r.rating / 2.0 END AS valore,
                       COUNT(*) AS libri
                FROM user_books r
                WHERE r.user_id = ? AND r.rating IS NOT NULL AND r.book_id IN ({selezionati})
                GROUP BY r.rating ORDER BY valore DESC LIMIT 10
            """, extra=(int(user_id) if user_id is not None else -1,))

            for col in colonne_custom:
                if col["datatype"] == "datetime":
                    continue
                campo = native_column(col["label"])
                if campo:
                    conta(f"#{col['label']}", f"""
                        SELECT b.{campo} AS valore, COUNT(*) AS libri FROM live_books b
                        WHERE b.{campo} IS NOT NULL AND b.id IN ({selezionati})
                        GROUP BY b.{campo} ORDER BY libri DESC LIMIT {limite}
                    """)
                    continue
                if col["label"] == _PER_USER_LABEL and user_id is not None:
                    conta(f"#{col['label']}", f"""
                        SELECT 1 AS valore, COUNT(*) AS libri FROM user_books x
                        WHERE x.user_id = ? AND x.read = 1 AND x.book_id IN ({selezionati})
                        HAVING COUNT(*) > 0
                    """, extra=(int(user_id),))
                    continue
                colonna = self._COLONNA_DEL_VALORE.get(col["datatype"], "v_text")
                conta(f"#{col['label']}", f"""
                    SELECT v.{colonna} AS valore, COUNT(*) AS libri FROM custom_values v
                    WHERE v.column_id = ? AND v.book_id IN ({selezionati})
                    GROUP BY v.{colonna} ORDER BY libri DESC LIMIT {limite}
                """, extra=(col["id"],))
            return risultato

    # ------------------------------------------------------------------
    # Un libro
    # ------------------------------------------------------------------

    def get_identifiers(self, book_id: int) -> dict:
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            if own_id is None:
                return {}
            rows = conn.execute(
                "SELECT type, value FROM book_identifiers WHERE book_id = ? ORDER BY id", (own_id,)
            ).fetchall()
            return {r["type"]: r["value"] for r in rows}

    def get_book(self, book_id: int) -> Optional[dict]:
        """La riga del libro con le colonne della tabella `books` di Calibre,
        nello stesso ordine (era un `SELECT *`)."""
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            if own_id is None:
                return None
            row = conn.execute(
                "SELECT b.title, b.title_sort, b.added_at, b.pubdate, "
                "COALESCE(s.series_index, 1.0) AS series_index, b.author_sort, b.path, b.uuid, "
                "b.has_cover, b.modified_at FROM live_books b "
                "LEFT JOIN book_series s ON s.book_id = b.id WHERE b.id = ?",
                (own_id,),
            ).fetchone()
            return {
                "id": own_id,
                "title": row["title"],
                "sort": row["title_sort"],
                "timestamp": _instant(row["added_at"]),
                "pubdate": _pubdate(row["pubdate"]),
                "series_index": row["series_index"],
                "author_sort": row["author_sort"],
                "path": _stored_path(row["path"]),
                "uuid": row["uuid"],
                "has_cover": row["has_cover"],
                "last_modified": _instant(row["modified_at"], microseconds=True),
            }

    @staticmethod
    def _authors_of(conn, book_id: int) -> list:
        return [r["name"] for r in conn.execute(
            "SELECT a.name FROM book_authors ba JOIN authors a ON a.id = ba.author_id "
            "WHERE ba.book_id = ? ORDER BY ba.position", (book_id,))]

    def get_book_author(self, book_id: int) -> Optional[str]:
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            if own_id is None:
                return None
            names = self._authors_of(conn, own_id)
            return authors_to_string(names) if names else None

    def list_book_paths(self) -> set:
        """Le cartelle dei libri della biblioteca, ANCHE di quelli nel
        cestino: «Riscansiona» le usa per sapere che cosa e' gia' nel
        catalogo, e la cartella di un libro nel cestino non deve rinascere
        come libro nuovo."""
        lib_id = self.library_id
        with self._conn() as conn:
            rows = conn.execute(
                # anche-nel-cestino: la cartella di un libro nel cestino e' occupata
                "SELECT path FROM books WHERE library_id = ? AND path != ''", (lib_id,)
            ).fetchall()
            return {r["path"] for r in rows if _stored_path(r["path"])}

    def get_formats(self, book_id: int) -> list[dict]:
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            if own_id is None:
                return []
            return self._get_formats(conn, own_id)

    @staticmethod
    def _get_formats(conn, book_id: int) -> list[dict]:
        """I formati di un libro, con le chiavi del gemello: format, size, name."""
        rows = conn.execute(
            "SELECT format, size, file_name AS name FROM book_files WHERE book_id = ? ORDER BY id",
            (book_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_format_file_path(self, book_id: int, fmt: str) -> Optional[str]:
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            if own_id is None:
                return None
            book_row = conn.execute("SELECT path FROM live_books WHERE id = ?", (own_id,)).fetchone()
            if not book_row or not _stored_path(book_row["path"]):
                return None
            data_row = conn.execute(
                "SELECT file_name FROM book_files WHERE book_id = ? AND format = ?",
                (own_id, fmt.upper()),
            ).fetchone()
            if not data_row:
                return None
            file_path = os.path.join(self.path, book_row["path"], f"{data_row['file_name']}.{fmt.lower()}")
            return file_path if os.path.exists(file_path) else None

    def get_file_metadata(self, book_id: int, with_cover: bool = False) -> Optional[dict]:
        """
        I metadati che Kolibre scrive dentro l'EPUB (chiavi di
        services/opf_writer.py, FIELDS), come il gemello. I tag nell'ordine
        in cui sono stati legati al libro (il rowid del legame, come `l.id`
        in Calibre); autori e lingue nel loro ordine.

        `with_cover`: anche il percorso della copertina di Kolibre, perche'
        vada nel file. Solo quando una persona l'ha chiesto per la copertina
        che stava applicando (la casella di M7b, che vale per quella volta:
        `cover` nei campi del lavoro di allineamento). Senza, `cover_path` e'
        vuoto e lo scrittore lascia la copertina che il file ha.
        """
        from ..services.opf_writer import catalog_pubdate

        fake_days = self.fake_pubdate_days()
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            if own_id is None:
                return None
            row = conn.execute(
                "SELECT title, title_sort, author_sort, pubdate, added_at FROM live_books WHERE id = ?",
                (own_id,),
            ).fetchone()
            tags = [r["name"] for r in conn.execute(
                "SELECT t.name FROM book_tags l JOIN tags t ON t.id = l.tag_id "
                "WHERE l.book_id = ? ORDER BY l.rowid", (own_id,))]
            series = conn.execute(
                "SELECT s.name, l.series_index FROM book_series l JOIN series s ON s.id = l.series_id "
                "WHERE l.book_id = ?", (own_id,)).fetchone()
            publisher = conn.execute(
                "SELECT p.name FROM book_publishers l JOIN publishers p ON p.id = l.publisher_id "
                "WHERE l.book_id = ? ORDER BY l.rowid", (own_id,)).fetchone()
            languages = [r["code"] for r in conn.execute(
                "SELECT g.code FROM book_languages l JOIN languages g ON g.id = l.language_id "
                "WHERE l.book_id = ? ORDER BY l.position", (own_id,))]
            isbn = conn.execute(
                "SELECT value FROM book_identifiers WHERE book_id = ? AND lower(type) = 'isbn' "
                "ORDER BY id", (own_id,)).fetchone()
            comments = conn.execute(
                "SELECT html FROM book_descriptions WHERE book_id = ?", (own_id,)).fetchone()
            # I dati dell'edizione (metadati M1) che dalla tappa M7 vanno
            # anche nel file, quelli con un posto nativo nell'EPUB
            # e che si leggono giusti (services/opf_writer.py, FIELDS): titolo
            # e lingua originali, prima pubblicazione e collana restano solo
            # in Kolibre.
            edizione = conn.execute(
                "SELECT subtitle FROM book_editions WHERE book_id = ?", (own_id,)).fetchone()
            contributori = [{"name": r["name"], "role": r["role"]} for r in conn.execute(
                "SELECT name, role FROM book_contributors WHERE book_id = ? ORDER BY position, id", (own_id,))]
            from ..services.opf_writer import SOURCE_ID_TYPES
            segnaposto = ",".join("?" * len(SOURCE_ID_TYPES))
            # Solo quelli trovati dalle fonti di Kolibre (decisione 2 del
            # 23/12/2026): la provenienza per tipo, «identifiers:sbn», con una
            # fonte che non sia la mano. Quelli venuti da Calibre restano nel
            # catalogo e non rendono il file «diverso».
            identificatori = {r["type"].lower(): r["value"] for r in conn.execute(
                f"SELECT i.type, i.value FROM book_identifiers i JOIN book_field_sources s "
                "ON s.book_id = i.book_id AND s.field = 'identifiers:' || lower(i.type) AND s.source != 'hand' "
                f"WHERE i.book_id = ? AND lower(i.type) IN ({segnaposto}) ORDER BY i.id", (own_id, *SOURCE_ID_TYPES))}
            campo = lambda k: edizione[k] if edizione is not None else None  # noqa: E731
            # La copertina, solo se chiesta per questa scrittura (M7b).
            copertina = None
            if with_cover:
                vivo = conn.execute("SELECT path, has_cover FROM live_books WHERE id = ?", (own_id,)).fetchone()
                if vivo and vivo["has_cover"]:
                    copertina = self._cover_fs_path(_stored_path(vivo["path"]))
            return {
                "cover_path": copertina,
                "subtitle": campo("subtitle"),
                "contributors": contributori,
                "source_ids": identificatori,
                "title": row["title"],
                "title_sort": row["title_sort"],
                "authors": self._authors_of(conn, own_id),
                "author_sort": row["author_sort"],
                "tags": tags,
                "series": series["name"] if series else None,
                "series_index": series["series_index"] if series else None,
                "publisher": publisher["name"] if publisher else None,
                "pubdate": catalog_pubdate(_pubdate(row["pubdate"]), _instant(row["added_at"]), fake_days),
                "languages": languages,
                "isbn": isbn["value"] if isbn else None,
                "description": comments["html"] if comments else None,
            }

    def fake_pubdate_days(self) -> set:
        """
        I giorni di pubblicazione finti della biblioteca (A1-d), tenuti
        finche' app.db (e il suo WAL) non cambia, come il gemello teneva
        quelli di metadata.db: l'allineamento li chiede per ogni libro.
        app.db cambia piu' spesso di un metadata.db (ci sono anche sessioni
        e note), quindi la cache scade piu' spesso: costa un ricalcolo, non
        un risultato sbagliato.
        """
        from ..services.opf_writer import fake_pubdate_days
        from .door import app_db_path

        db = app_db_path()
        stamp = []
        for name in (db, db + "-wal"):
            try:
                st = os.stat(name)
                stamp.append((st.st_mtime_ns, st.st_size))
            except OSError:
                stamp.append(None)
        key = (tuple(stamp), datetime.now(timezone.utc).year)
        cached = _FAKE_DAYS_CACHE.get(self.db_path)
        if cached and cached[0] == key:
            return cached[1]
        lib_id = self.library_id
        with self._conn() as conn:
            # Il giorno e' gia' un giorno: _norm_date lo prende com'e'.
            days = fake_pubdate_days(
                date.fromisoformat(str(r["pubdate"])[:10]) for r in conn.execute(
                    "SELECT pubdate FROM live_books WHERE library_id = ? AND pubdate IS NOT NULL", (lib_id,)))
        _FAKE_DAYS_CACHE[self.db_path] = (key, days)
        return days

    def get_description(self, book_id: int) -> Optional[str]:
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            if own_id is None:
                return None
            row = conn.execute("SELECT html FROM book_descriptions WHERE book_id = ?", (own_id,)).fetchone()
            return row["html"] if row else None

    def get_cover_path(self, book_id: int) -> Optional[str]:
        with self._conn() as conn:
            own_id = self._own_id(conn, book_id)
            if own_id is None:
                return None
            row = conn.execute("SELECT path, has_cover FROM live_books WHERE id = ?", (own_id,)).fetchone()
            if not row or not row["has_cover"]:
                return None
            return self._cover_fs_path(_stored_path(row["path"]))

    def _cover_fs_path(self, relative_book_path: str) -> Optional[str]:
        if not relative_book_path:
            return None
        cover_fs_path = os.path.join(self.path, relative_book_path, "cover.jpg")
        return cover_fs_path if os.path.exists(cover_fs_path) else None

    # ------------------------------------------------------------------
    # Le colonne personalizzate
    # ------------------------------------------------------------------

    def _column(self, conn, label: str):
        return conn.execute(
            "SELECT id, datatype FROM custom_columns WHERE library_id = ? AND label = ?",
            (self.library_id, label),
        ).fetchone()

    def get_custom_column_value(self, book_id: int, label: str):
        with self._conn() as conn:
            col = self._column(conn, label)
            if not col:
                return None
            own_id = self._own_id(conn, book_id)
            if own_id is None:
                return None
            campo = native_column(label)
            if campo:
                riga = conn.execute(f"SELECT {campo} FROM live_books WHERE id = ?", (own_id,)).fetchone()
                return riga[0] if riga else None
            row = conn.execute(
                "SELECT v_text, v_int, v_real, v_date FROM custom_values WHERE book_id = ? AND column_id = ?",
                (own_id, col["id"]),
            ).fetchone()
            return _custom_value(col["datatype"], row)

    def get_custom_column_values(self, label: str, book_ids=None) -> dict:
        """Il valore di UNA colonna per molti libri, {id: valore}, solo
        dei libri di questa biblioteca. `book_ids` None vuol dire tutti; un elenco vuoto torna {}
        senza aprire niente, come il gemello."""
        if book_ids is not None and not book_ids:
            return {}
        with self._conn() as conn:
            col = self._column(conn, label)
            if not col:
                return {}
            campo = native_column(label)
            if campo:
                dove, parametri = "", [self.library_id]
                if book_ids is not None:
                    ids = list(book_ids)
                    dove = f" AND id IN ({','.join('?' * len(ids))})"
                    parametri += ids
                return {r[0]: r[1] for r in conn.execute(
                    f"SELECT id, {campo} FROM live_books WHERE library_id = ? AND {campo} IS NOT NULL" + dove,
                    parametri)}
            dove, parametri = "", [col["id"], self.library_id]
            if book_ids is not None:
                ids = list(book_ids)
                dove = f" AND b.id IN ({','.join('?' * len(ids))})"
                parametri += ids
            valori = {}
            for r in conn.execute(
                "SELECT b.id, v.v_text, v.v_int, v.v_real, v.v_date FROM custom_values v "
                "JOIN live_books b ON b.id = v.book_id "
                "WHERE v.column_id = ? AND b.library_id = ?" + dove,
                parametri,
            ):
                valori.setdefault(r["id"], _custom_value(col["datatype"], r))
            return valori

    def list_custom_columns(self) -> list[dict]:
        lib_id = self.library_id
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, label, name, datatype, display FROM custom_columns "
                "WHERE library_id = ? ORDER BY id", (lib_id,),
            ).fetchall()
            cols = []
            for r in rows:
                col = dict(r)
                try:
                    col["display"] = json.loads(col["display"]) if col["display"] else {}
                except (TypeError, ValueError):
                    col["display"] = {}
                cols.append(col)
            return cols
