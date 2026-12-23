"""
Quali scritture su metadata.db cambiano i metadati che stanno anche nel
file EPUB, e su quali libri.

**Perche' esiste** (30/11/2026, piano «metadati nel file EPUB», fase 3).
Quando in Kolibre cambia il titolo, un autore, una serie, ... di un libro,
il suo EPUB deve essere riscritto (services/opf_writer.py). Ogni modifica a
metadata.db passa dalla coda di scrittura (calibre/write_queue.py), quindi
e' li' che la si osserva: una volta, per tutte le rotte. Questo modulo e' la
tabella che dice, per ogni operazione della coda, quali libri tocca nei
campi che Kolibre scrive nel file: titolo (e ordinamento), autori (e
ordinamento), tag, serie e numero, editore, data di pubblicazione, lingue,
ISBN, descrizione.

Non contano, per decisione presa (M1): valutazione, colonne
personalizzate (`#…`, comprese le pagine), copertina, data di aggiunta,
identificatori che non sono l'ISBN, formati, percorsi.

Sta in `calibre/` e non in `services/` perche' e' conoscenza sulle
operazioni della coda e sullo schema di metadata.db; chi accoda i libri da
allineare (services/epub_aligner.py) la usa da fuori.

Due funzioni, una per momento:
  * `books_before(library_path, op_type, payload)` gira PRIMA
    dell'operazione e serve solo dove dopo non si potrebbe piu' sapere: il
    rinomino di un'entita' (`rinomina_entita`) sposta i libri dal nome
    vecchio al nuovo, e dopo i libri «del nome vecchio» non esistono piu';
  * `books_after(op_type, payload, result, before_state)` gira DOPO e torna
    gli id dei libri da allineare (vuoto: l'operazione non tocca il file).
"""

import os
import sqlite3
from typing import List, Optional

from ..catalog.direct_access import catalog_connection, catalog_library_id

# I campi di `update_book` che finiscono nel file. `path`, `has_cover`,
# `timestamp` e le colonne `#…` no.
UPDATE_BOOK_FIELDS = frozenset({"title", "author", "series_index", "pubdate", "sort", "author_sort"})

# I campi di `bulk_update_books` che finiscono nel file (le sue chiavi sono
# quelle del PUT su un libro). `rating`, `timestamp` e le `#…` no.
BULK_FIELDS = frozenset({"title", "author", "series", "series_index", "publisher", "language",
                         "description", "pubdate"})

# Le operazioni che toccano un libro solo, sempre nei campi del file.
_SINGLE_BOOK_OPS = frozenset({"set_book_tags", "set_book_series", "set_publisher", "set_language",
                              "set_languages", "set_comments"})

def _is_isbn(id_type) -> bool:
    return isinstance(id_type, str) and id_type.strip().lower() == "isbn"


def books_before(library_path: str, op_type: str, payload: dict) -> Optional[List[int]]:
    """I libri da ricordare prima dell'operazione (solo `rinomina_entita`)."""
    if op_type != "rinomina_entita":
        return None
    tipo = (payload or {}).get("tipo")
    if tipo not in _CATALOG_ENTITIES:
        return None
    names = [(n or "").strip() for n in (payload.get("da") or [])]
    names = [n for n in names if n]
    if not names:
        return []
    return _books_before_in_catalog(library_path, tipo, names)


# Le tabelle delle entita' rinominabili, nel catalogo in app.db
# (app/catalog/models.py): tutte e quattro sono campi del file. Gli autori
# sono di tutte le biblioteche (S6), serie, tag ed editori di una.
_CATALOG_ENTITIES = {
    "autori": ("authors", "book_authors", "author_id"),
    "serie": ("series", "book_series", "series_id"),
    "tag": ("tags", "book_tags", "tag_id"),
    "editori": ("publishers", "book_publishers", "publisher_id"),
}


def _books_before_in_catalog(library_path: str, tipo: str, names: List[str]) -> Optional[List[int]]:
    """
    `books_before` sul catalogo in app.db (Kolibre 2.0): i libri DI
    QUESTA biblioteca legati a quei nomi, col loro id (`books.id`, dal
    cambio dell'id). Nella 1.x si apriva il
    metadata.db della biblioteca; durante F2 i due rami convivevano
    dietro l'interruttore KOLIBRE_CATALOG, tolto alla fine della fase.
    """
    table, link, key = _CATALOG_ENTITIES[tipo]
    placeholders = ",".join("?" * len(names))
    try:
        with catalog_connection() as conn:
            lib_id = catalog_library_id(conn, os.path.basename(os.path.normpath(library_path)))
            if lib_id is None:
                return None
            # Lo stesso confronto ESATTO del rinomino (COLLATE BINARY sopra
            # il NOCASE della colonna). Gli autori non hanno una biblioteca:
            # la si prende dal libro.
            rows = conn.execute(
                f"SELECT DISTINCT b.id FROM {link} l "
                f"JOIN {table} t ON t.id = l.{key} "
                f"JOIN live_books b ON b.id = l.book_id "
                f"WHERE b.library_id = ? AND t.name COLLATE BINARY IN ({placeholders})",
                [lib_id, *names],
            ).fetchall()
            return sorted(r[0] for r in rows)
    except sqlite3.Error:
        return None


def books_after(op_type: str, payload: dict, result, before_state) -> List[int]:
    """Gli id dei libri i cui metadati nel file sono da riallineare."""
    payload = payload or {}
    if op_type == "insert_book":
        # Un libro nuovo: i metadati scelti all'importazione vanno nel file
        # (fase 3, punto 5). Il file arriva dopo, con add_format: per questo
        # chi crea un libro lo tiene fermo (epub_aligner.holding) finche' ha
        # finito.
        return [int(result)] if isinstance(result, int) else []
    if op_type in _SINGLE_BOOK_OPS:
        return [int(payload["book_id"])] if payload.get("book_id") is not None else []
    if op_type == "update_book":
        fields = payload.get("fields") or {}
        if any(k in UPDATE_BOOK_FIELDS for k in fields):
            return [int(payload["book_id"])]
        return []
    if op_type == "set_cover":
        # La copertina va nel file solo con la casella accesa (tappa M7b):
        # l'allineatore lo sa da get_file_metadata; se e' spenta, il file
        # risulta allineato e non si riscrive.
        return [int(payload["book_id"])] if payload.get("book_id") is not None else []
    if op_type == "set_identifier":
        if _is_isbn(payload.get("id_type")):
            return [int(payload["book_id"])]
        return []
    if op_type == "set_identifiers":
        # Solo se l'insieme nuovo porta un ISBN: togliere l'ISBN da
        # metadata.db non lo toglie dal file (un campo vuoto non cancella).
        if any(_is_isbn(k) and v for k, v in (payload.get("identifiers") or {}).items()):
            return [int(payload["book_id"])]
        return []
    if op_type == "bulk_update_books":
        fields = payload.get("fields") or {}
        if any(k in BULK_FIELDS for k in fields) or payload.get("tags_add") or payload.get("tags_remove"):
            return [int(b) for b in (payload.get("book_ids") or [])]
        return []
    if op_type == "rinomina_entita":
        if not before_state:
            return []
        if isinstance(result, dict) and not (result.get("rinominate") or result.get("unite")):
            return []
        return list(before_state)
    if op_type == "add_format":
        # Un EPUB che arriva dopo, a un libro che c'era gia' (un libro solo
        # scheda che prende il file, un formato nuovo dal plugin Calibre):
        # nasce con i metadati di chi l'ha fatto, non con quelli di Kolibre.
        # Gli altri formati non hanno un OPF da scrivere.
        if (payload.get("fmt") or "").upper() == "EPUB" and payload.get("book_id") is not None:
            return [int(payload["book_id"])]
        return []
    return []
