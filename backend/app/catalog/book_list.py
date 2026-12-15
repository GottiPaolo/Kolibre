"""
L'elenco dei libri di `/api/v1/books` (tappa 2 del piano API, sezione 3.5).

**Da zero.** L'elenco dei libri e' la risposta piu' grossa del server: su una
biblioteca da 50.000 libri, chiederli tutti costa secondi e decine di
megabyte. La rotta vecchia (`GET /api/kolibre/books`, tolta con lo stacco
della 7a) ordinava su una colonna sola e costruiva ogni libro intero (otto
sottoquery per riga) prima di tagliare la pagina. Qui il lavoro si fa in due fasi:

  1. **gli id della pagina**: una query sola che filtra (la ricerca e' quella
     di sempre, catalog/door_query.py), ordina su piu' colonne in SQL e
     taglia con `LIMIT/OFFSET`. Non legge niente che non serva a ordinare;
  2. **i libri della pagina**: solo per quegli id, poche query a lotti
     (autori, serie, tag, editori, lingue, identificatori, file, colonne
     personalizzate, qualita', lettura di chi chiede).

**L'ordinamento** e' una lista `campo:direzione` separata da virgole
(`author:asc,series:asc,series_index:asc,title:asc`). I vuoti vanno sempre
in fondo, in tutti e due i versi; alla fine c'e' sempre `id`, cosi' due
pagine di fila non perdono e non ripetono libri. I campi sono in `SORT_FIELDS`;
`custom:<etichetta>` ordina per una colonna personalizzata.

Il libro che esce ha la forma `Book` di schemas_v1.py: niente descrizione
(si legge dal dettaglio, tappa 3), istanti in UTC con la Z, date di
calendario `YYYY-MM-DD`.
"""

from datetime import datetime
from typing import Optional

from ..calibre.connection import READ_FLAG_COLUMN_LABEL
from ..istanti import istante_z
from . import door_query
from .native_columns import native_column

DEFAULT_SORT = "created_at:desc"
MAX_LIMIT = 500


class SortError(ValueError):
    """Un campo di ordinamento che non c'e', o una direzione che non si capisce."""


def _sort_fields(user_id: Optional[int]) -> dict:
    """Campo -> espressione SQL (su `b`, la vista dei libri vivi)."""
    uid = int(user_id) if user_id is not None else -1
    return {
        "id": "b.id",
        "title": "b.title_sort COLLATE NOCASE",
        "author": "b.author_sort COLLATE NOCASE",
        "created_at": "b.added_at",
        "updated_at": "b.modified_at",
        "pub_date": "b.pubdate",
        # La valutazione di chi guarda (10.4), non `books.rating`.
        "rating": door_query.rating_of_viewer(user_id),
        "page_count": "b.page_count",
        "series": "(SELECT s.name FROM book_series l JOIN series s ON s.id = l.series_id "
                  "WHERE l.book_id = b.id) COLLATE NOCASE",
        "series_index": "(SELECT l.series_index FROM book_series l WHERE l.book_id = b.id)",
        "publisher": "(SELECT p.name FROM book_publishers l JOIN publishers p ON p.id = l.publisher_id "
                     "WHERE l.book_id = b.id ORDER BY l.rowid LIMIT 1) COLLATE NOCASE",
        "language": "(SELECT g.code FROM book_languages l JOIN languages g ON g.id = l.language_id "
                    "WHERE l.book_id = b.id ORDER BY l.position LIMIT 1)",
        "size": "(SELECT SUM(f.size) FROM book_files f WHERE f.book_id = b.id)",
        "quality_score": "(SELECT q.punteggio FROM qualita_libri q WHERE q.book_id = b.id)",
        "reading_progress": f"(SELECT rp.percentage FROM reading_positions rp "
                            f"WHERE rp.book_id = b.id AND rp.user_id = {uid})",
        "last_read_at": f"(SELECT rp.updated_at FROM reading_positions rp "
                        f"WHERE rp.book_id = b.id AND rp.user_id = {uid})",
        "read": f"(SELECT 1 FROM user_books ub WHERE ub.book_id = b.id AND ub.user_id = {uid} "
                f"AND ub.read = 1)",
    }


def parse_sort(sort: Optional[str], user_id: Optional[int], custom_columns: dict) -> list:
    """
    La lista `campo:direzione` in espressioni SQL `(espressione, "ASC"|"DESC")`.
    `custom_columns` e' {etichetta: id della colonna}. Solleva SortError.
    """
    campi = _sort_fields(user_id)
    risultato = []
    for pezzo in (sort or DEFAULT_SORT).split(","):
        pezzo = pezzo.strip()
        if not pezzo:
            continue
        # La direzione e' dopo l'ULTIMO «:»: `custom:umore:asc` ne ha due.
        nome, _, verso = pezzo.rpartition(":")
        if not nome or nome == "custom":
            nome, verso = pezzo, "asc"
        nome, verso = nome.strip(), (verso.strip().lower() or "asc")
        if verso not in ("asc", "desc"):
            raise SortError(f"Unknown sort direction '{verso}' for '{nome}': use asc or desc")
        if nome.startswith("custom:"):
            etichetta = nome[len("custom:"):]
            if etichetta == READ_FLAG_COLUMN_LABEL:
                espressione = campi["read"]
            elif native_column(etichetta):
                espressione = f"b.{native_column(etichetta)}"
            elif etichetta in custom_columns:
                espressione = (f"(SELECT COALESCE(x.v_text, x.v_int, x.v_real, x.v_date) FROM custom_values x "
                               f"WHERE x.book_id = b.id AND x.column_id = {int(custom_columns[etichetta])})")
            else:
                raise SortError(f"Unknown custom column '{etichetta}' in this library")
        elif nome in campi:
            espressione = campi[nome]
        else:
            raise SortError(f"Unknown sort field '{nome}'")
        risultato.append((espressione, verso.upper()))
    return risultato


def list_book_ids(conn, library_id: int, *, user_id: Optional[int], q: str = "", sort: Optional[str] = None,
                  limit: int = 100, offset: int = 0, include_total: bool = True) -> tuple:
    """
    La prima fase: gli id della pagina, in ordine, e il totale (o None).
    `conn` e' una connessione al catalogo (direct_access.catalog_connection).
    """
    colonne = {r["label"]: r["id"] for r in conn.execute(
        "SELECT id, label FROM custom_columns WHERE library_id = ?", (library_id,))}
    ordine = parse_sort(sort, user_id, colonne)
    dove, parametri = "WHERE b.library_id = ?", [library_id]
    if q and q.strip():
        per_la_ricerca = {etichetta: {"id": i} for etichetta, i in colonne.items()}
        if READ_FLAG_COLUMN_LABEL in per_la_ricerca:
            per_la_ricerca[READ_FLAG_COLUMN_LABEL]["user_id"] = int(user_id) if user_id is not None else -1
        filtro, par = door_query.where_da_query(q, per_la_ricerca, user_id)
        if filtro:
            dove += f" AND {filtro}"
            parametri += par
    # I vuoti in fondo nei due versi: prima «e' vuoto?», poi il valore.
    order_by = ", ".join(f"({e}) IS NULL, {e} {verso}" for e, verso in ordine)
    ultimo_verso = ordine[-1][1] if ordine else "ASC"
    order_by = (order_by + ", " if order_by else "") + f"b.id {ultimo_verso}"
    ids = [r[0] for r in conn.execute(
        f"SELECT b.id FROM live_books b {dove} ORDER BY {order_by} LIMIT ? OFFSET ?",
        parametri + [int(limit), int(offset)])]
    totale = None
    if include_total:
        totale = conn.execute(f"SELECT COUNT(*) FROM live_books b {dove}", parametri).fetchone()[0]
    return ids, totale


def _z(valore) -> Optional[str]:
    """Un istante del database come lo vogliono le rotte v1
    (istanti.istante_z). Le query a mano lo ricevono come testo."""
    if isinstance(valore, str):
        try:
            valore = datetime.fromisoformat(valore.replace("Z", "+00:00"))
        except ValueError:
            return None
    return istante_z(valore)


def _day(valore) -> Optional[str]:
    if not valore:
        return None
    return str(valore)[:10]


def hydrate(conn, ids: list, *, library_slug: str, library_name: str, user_id: Optional[int],
            with_description: bool = False) -> list:
    """La seconda fase: i libri della pagina, nell'ordine degli id. Con
    `with_description` anche la descrizione (il dettaglio di un libro):
    nell'elenco no, perche' da sola pesa piu' di tutto il resto."""
    if not ids:
        return []
    segnaposto = ",".join("?" * len(ids))
    libri = {}
    for r in conn.execute(
            f"SELECT id, uuid, title, title_sort, author_sort, pubdate, added_at, modified_at, "
            f"has_cover, page_count FROM live_books WHERE id IN ({segnaposto})", ids):
        libri[r["id"]] = {
            "id": r["id"], "uuid": r["uuid"], "library_slug": library_slug, "library_name": library_name,
            "title": r["title"], "title_sort": r["title_sort"], "authors": [], "author_sort": r["author_sort"],
            "series": None, "series_index": None, "tags": [], "publisher": None, "languages": [],
            "identifiers": {}, "rating": None, "pub_date": _day(r["pubdate"]),
            "page_count": r["page_count"], "quality_score": None, "formats": [],
            "has_cover": bool(r["has_cover"]),
            # Nullo senza copertina (sosta 2): un indirizzo che risponde 404
            # non serve a nessuno. `v` cambia quando cambia il libro: la
            # miniatura si tiene in cache.
            "cover_thumbnail_url": (
                f"/api/v1/books/{r['id']}/cover/thumbnail?v="
                + "".join(ch for ch in str(r["modified_at"] or "") if ch.isdigit())
                if r["has_cover"] else None),
            "read": False, "reading_progress": None, "last_read_at": None, "custom_fields": {},
            "created_at": _z(r["added_at"]), "updated_at": _z(r["modified_at"]),
        }

    def righe(sql, extra=()):
        return conn.execute(sql.format(ids=segnaposto), list(extra) + ids)

    for r in righe("SELECT l.book_id, a.name FROM book_authors l JOIN authors a ON a.id = l.author_id "
                   "WHERE l.book_id IN ({ids}) ORDER BY l.book_id, l.position"):
        libri[r[0]]["authors"].append(r[1])
    for r in righe("SELECT l.book_id, s.name, l.series_index FROM book_series l JOIN series s "
                   "ON s.id = l.series_id WHERE l.book_id IN ({ids})"):
        libri[r[0]]["series"], libri[r[0]]["series_index"] = r[1], r[2]
    for r in righe("SELECT l.book_id, t.name FROM book_tags l JOIN tags t ON t.id = l.tag_id "
                   "WHERE l.book_id IN ({ids}) ORDER BY l.book_id, l.rowid"):
        libri[r[0]]["tags"].append(r[1])
    for r in righe("SELECT l.book_id, p.name FROM book_publishers l JOIN publishers p "
                   "ON p.id = l.publisher_id WHERE l.book_id IN ({ids}) ORDER BY l.book_id, l.rowid"):
        if libri[r[0]]["publisher"] is None:
            libri[r[0]]["publisher"] = r[1]
    for r in righe("SELECT l.book_id, g.code FROM book_languages l JOIN languages g ON g.id = l.language_id "
                   "WHERE l.book_id IN ({ids}) ORDER BY l.book_id, l.position"):
        libri[r[0]]["languages"].append(r[1])
    for r in righe("SELECT book_id, type, value FROM book_identifiers WHERE book_id IN ({ids}) ORDER BY id"):
        libri[r[0]]["identifiers"].setdefault(r[1], r[2])
    for r in righe("SELECT book_id, format, size FROM book_files WHERE book_id IN ({ids}) ORDER BY id"):
        libri[r[0]]["formats"].append({"format": r[1], "size_bytes": r[2]})
    if with_description:
        for libro in libri.values():
            libro["description"] = None
        for r in righe("SELECT book_id, html FROM book_descriptions WHERE book_id IN ({ids})"):
            libri[r[0]]["description"] = r[1]
    for r in righe("SELECT book_id, punteggio FROM qualita_libri WHERE book_id IN ({ids})"):
        libri[r[0]]["quality_score"] = r[1]
    if user_id is not None:
        for r in righe("SELECT book_id, percentage, updated_at FROM reading_positions "
                       "WHERE user_id = ? AND book_id IN ({ids})", (int(user_id),)):
            libri[r[0]]["reading_progress"], libri[r[0]]["last_read_at"] = r[1], _z(r[2])
        for r in righe("SELECT book_id FROM user_books WHERE user_id = ? AND read = 1 AND book_id IN ({ids})",
                       (int(user_id),)):
            libri[r[0]]["read"] = True
        # La valutazione di chi guarda (10.4), con le mezze stelle.
        for r in righe("SELECT book_id, rating FROM user_books WHERE user_id = ? AND rating > 0 "
                       "AND book_id IN ({ids})", (int(user_id),)):
            libri[r[0]]["rating"] = r[1] / 2
    # Le colonne personalizzate della biblioteca, tranne quelle che sono
    # campi veri (le pagine, Q42) o per persona («Letto», 6.9): quelle
    # stanno gia' nei loro campi.
    for r in righe("SELECT v.book_id, c.label, c.datatype, v.v_text, v.v_int, v.v_real, v.v_date "
                   "FROM custom_values v JOIN custom_columns c ON c.id = v.column_id "
                   "WHERE v.book_id IN ({ids})"):
        etichetta = r[1]
        if native_column(etichetta) or etichetta == READ_FLAG_COLUMN_LABEL:
            continue
        if r[2] == "datetime":
            valore = _z(r[6])
        elif r[2] == "bool":
            valore = bool(r[4]) if r[4] is not None else None
        elif r[2] in ("int", "rating"):
            valore = r[4]
        elif r[2] == "float":
            valore = r[5]
        else:
            valore = r[3]
        libri[r[0]]["custom_fields"][etichetta] = valore
    return [libri[i] for i in ids if i in libri]
