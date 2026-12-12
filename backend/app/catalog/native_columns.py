"""
Le colonne personalizzate che sono, in realta', campi veri di Kolibre (Q42,
tappa 2 del piano API).

**Da zero.** Una biblioteca ha colonne personalizzate, come in Calibre: i
loro valori stanno in `custom_values`, e la webapp le mostra, le filtra e le
ordina tutte allo stesso modo. Una di queste e' di Kolibre stesso: `pages`,
le pagine stimate dal server, che servono all'elenco, alle statistiche, al
catalogo del lettore. Un dato cosi' centrale non puo' stare in una tabella
generica a chiave-valore: non si ordina in SQL senza un join per riga, non
ha un tipo, e ogni lettura deve sapere che c'e'. Dalla tappa 2 sta in
`books.page_count`.

**Il nome con cui viaggia resta `#pages`.** La colonna personalizzata resta
definita, e la porta del catalogo (catalog/door_*.py) la serve dal campo
vero: il sito, le statistiche e il catalogo per il lettore leggono `#pages`
come prima, e il campo che arriva al lettore (`server_pages`) non cambia.
Una scrittura di `#pages` va nel campo vero.

Fino alla tappa 4b i valori di prima restavano anche in `custom_values`,
senza che nessuno li leggesse: li ha tolti la migrazione 38, e
l'importazione da Calibre non ce li lascia piu'.
"""

#: Etichetta della colonna personalizzata -> colonna di `books`.
NATIVE_COLUMNS = {"pages": "page_count"}


def native_column(label) -> "str | None":
    """La colonna di `books` che serve questa colonna personalizzata, o None."""
    return NATIVE_COLUMNS.get((label or "").lstrip("#"))


def copy_pages_to_books(conn, library_id=None) -> int:
    """
    Le pagine di `custom_values` (colonna `pages`) in `books.page_count`, per
    i libri che non le hanno ancora. La usano la migrazione 37 e
    l'importazione di una biblioteca di Calibre, che le porta in
    `custom_values` come ogni altra colonna. `conn` e' una connessione
    sqlite3 o SQLAlchemy (`exec_driver_sql`). Torna quante righe ha scritto.
    """
    sql = (
        "UPDATE books SET page_count = ("
        "  SELECT COALESCE(v.v_int, CAST(v.v_real AS INTEGER)) FROM custom_values v "
        "  JOIN custom_columns c ON c.id = v.column_id "
        "  WHERE c.label = 'pages' AND c.library_id = books.library_id AND v.book_id = books.id) "
        "WHERE page_count IS NULL AND EXISTS ("
        "  SELECT 1 FROM custom_values v JOIN custom_columns c ON c.id = v.column_id "
        "  WHERE c.label = 'pages' AND c.library_id = books.library_id AND v.book_id = books.id "
        "  AND COALESCE(v.v_int, v.v_real) IS NOT NULL)"
    )
    params = ()
    if library_id is not None:
        sql += " AND library_id = ?"
        params = (int(library_id),)
    esegui = getattr(conn, "exec_driver_sql", None) or conn.execute
    return esegui(sql, params).rowcount


def drop_pages_from_custom_values(conn, library_id=None) -> int:
    """
    Toglie i valori della colonna personalizzata `pages` da `custom_values`
    (di una biblioteca sola con `library_id`), dopo `copy_pages_to_books`:
    il campo vero e' `books.page_count`. La definizione della colonna resta.
    Torna quante righe ha tolto.
    """
    sql = ("DELETE FROM custom_values WHERE column_id IN "
           "(SELECT id FROM custom_columns WHERE label = 'pages'")
    params = ()
    if library_id is not None:
        sql += " AND library_id = ?"
        params = (int(library_id),)
    sql += ")"
    esegui = getattr(conn, "exec_driver_sql", None) or conn.execute
    return esegui(sql, params).rowcount
