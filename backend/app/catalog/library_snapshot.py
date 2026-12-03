"""
Il catalogo di UNA biblioteca dentro la sua cartella: per eliminarla e
ripristinarla, e per importarne una di Calibre (Kolibre 2.0, fase F2).

**Da zero.** Nella 1.x eliminare una biblioteca voleva dire spostarne la
cartella nel cestino: dentro c'era il `metadata.db`, cioe' tutto il
catalogo, e il ripristino rimetteva la cartella al suo posto e la
registrava di nuovo. Nella 2.0 il catalogo sta in app.db, e la cartella da
sola non lo contiene piu' (il `metadata.opf` accanto a ogni libro arriva con
l'esportazione, in F5). Quindi:

- **all'eliminazione** il catalogo della biblioteca si scrive in un file,
  `kolibre-catalog.json`, DENTRO la sua cartella, che va nel cestino con
  lei; poi si toglie da app.db;
- **al ripristino** si rilegge quel file e si reimporta, con gli stessi id
  dei libri (`books.id`, che non si riusano mai: sono ancora liberi). Le
  copie sui lettori, che tengono il nome del libro, lo ritrovano;
- **all'importazione di una biblioteca di Calibre** si legge il suo
  `metadata.db`, come fa la migrazione 24 per tutte.

Il file ha la stessa forma dei record della migrazione (id → record),
cosi' l'importatore e' uno solo (import_calibre._Importer).

**Il formato 2** (cambio dell'id, blocco D-base, 03/12/2026): le chiavi dei
record sono gli id del catalogo. Nel formato 1 erano i numeri di Calibre
per biblioteca (la traduzione D1 di F2), che dopo la migrazione 30 non
dicono piu' quale libro: un file del formato 1 (scritto solo dai rami di
lavoro di F2, mai da una versione rilasciata) si rifiuta con un errore.

**Le schede degli autori** (C4b di F3, 02/12/2026). La scheda di Wikipedia
di un autore punta all'autore del catalogo (ON DELETE CASCADE): eliminata
la biblioteca, gli autori che avevano libri solo li' se ne vanno, e le loro
schede con loro. Il file porta quindi anche quelle schede, con le biografie
(`author_cards`), e il ripristino le rimette sull'autore ricreato. Quelle
degli autori con libri anche altrove non si toccano e non si salvano: sono
vive. Le foto restano su disco (all'eliminazione nessuno le cancella),
quindi la scheda ripristinata le ritrova. Un file senza `author_cards`
(scritto prima di questa voce) si ripristina senza schede, come prima.
"""

import json
import os
from datetime import date, datetime

from sqlalchemy import text

from . import import_calibre
from ..services import author_cards

SNAPSHOT_NAME = "kolibre-catalog.json"
_FORMAT = 2


# ── Il catalogo in un file ────────────────────────────────────────────────

def _jsonable(rec: dict) -> dict:
    out = dict(rec)
    for k in ("pubdate", "added_at", "modified_at"):
        if isinstance(out[k], (date, datetime)):
            out[k] = out[k].isoformat()
    out["custom"] = {
        label: {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in val.items()}
        for label, val in rec["custom"].items()
    }
    return out


def _from_json(rec: dict) -> dict:
    out = dict(rec)
    out["pubdate"] = date.fromisoformat(rec["pubdate"]) if rec.get("pubdate") else None
    for k in ("added_at", "modified_at"):
        out[k] = datetime.fromisoformat(rec[k]) if rec.get(k) else None
    out["authors"] = [tuple(a) for a in rec["authors"]]
    out["series"] = tuple(rec["series"]) if rec.get("series") else None
    out["tags"] = [tuple(t) for t in rec["tags"]]
    out["publishers"] = [tuple(p) for p in rec["publishers"]]
    out["files"] = {fmt: tuple(v) for fmt, v in rec["files"].items()}
    out["custom"] = {
        label: {k: (datetime.fromisoformat(v) if k == "v_date" and v else v) for k, v in val.items()}
        for label, val in rec["custom"].items()
    }
    return out


def export_library(conn, lib_id: int) -> dict:
    """Il catalogo di una biblioteca come dizionario JSON."""
    records = import_calibre.read_catalog_book_records(conn, lib_id)
    columns = [dict(r._mapping) for r in conn.execute(text(
        "SELECT label, name, datatype, display FROM custom_columns WHERE library_id = :l ORDER BY id"),
        {"l": lib_id})]
    return {
        "format": _FORMAT,
        "columns": columns,
        "records": {str(book_id): _jsonable(rec) for book_id, rec in records.items()},
        # Le date delle schede viaggiano come le scrive SQLite (testo), e
        # tornano tali e quali: niente da convertire.
        "author_cards": author_cards.cards_only_in_library(_raw(conn), lib_id),
        # I libri che erano nel cestino dei libri (`books.deleted_at`), con la
        # loro data: senza, il ripristino della biblioteca li rimetterebbe
        # vivi, e un libro eliminato tornerebbe da solo (D10, 03/12/2026).
        # Il testo e' quello che scrive SQLite: torna tale e quale.
        "in_trash": {str(r[0]): r[1] for r in conn.execute(text(
            "SELECT id, deleted_at FROM books WHERE library_id = :l AND deleted_at IS NOT NULL"),
            {"l": lib_id})},
    }


def _raw(conn):
    """
    La connessione sqlite3 sotto quella di SQLAlchemy, nella stessa
    transazione: le funzioni delle schede (services/author_cards.py) parlano
    sqlite3, perche' le usa anche la porta del catalogo dentro la sua.
    """
    return conn.connection.dbapi_connection


def write_snapshot(conn, lib_id: int, folder: str) -> str:
    percorso = os.path.join(folder, SNAPSHOT_NAME)
    with open(percorso, "w", encoding="utf-8") as fh:
        json.dump(export_library(conn, lib_id), fh, ensure_ascii=False)
    return percorso


# ── Togliere e rimettere ──────────────────────────────────────────────────

def remove_library(conn, lib_id: int) -> int:
    """
    Toglie dal catalogo i libri di una biblioteca e tutto cio' che e' suo.
    Le chiavi esterne si accendono qui: la cancellazione dei libri porta via
    da sola formati, legami, valori, impronte e i dati che puntano ai libri. Gli autori sono di
    tutte le biblioteche: se ne vanno solo quelli rimasti senza libri da
    nessuna parte. Restituisce quanti libri ha tolto.
    """
    conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    libri = conn.execute(text("SELECT COUNT(*) FROM books WHERE library_id = :l"), {"l": lib_id}).scalar()
    conn.execute(text("DELETE FROM books WHERE library_id = :l"), {"l": lib_id})
    for tabella in ("series", "tags", "publishers", "custom_columns"):
        conn.execute(text(f"DELETE FROM {tabella} WHERE library_id = :l"), {"l": lib_id})
    conn.execute(text("DELETE FROM authors WHERE id NOT IN (SELECT author_id FROM book_authors)"))
    return libri


def restore_library(conn, lib_id: int, folder: str) -> dict:
    """
    Rimette nel catalogo una biblioteca dalla sua cartella: dal file del
    catalogo se c'e' (una biblioteca della 2.0 eliminata), altrimenti dal
    suo metadata.db (una biblioteca di Calibre, o eliminata con la 1.x).
    Il file, letto, si toglie: il catalogo e' di nuovo in app.db.
    """
    snapshot = os.path.join(folder, SNAPSHOT_NAME)
    if os.path.exists(snapshot):
        with open(snapshot, encoding="utf-8") as fh:
            dati = json.load(fh)
        if dati.get("format") != _FORMAT:
            raise ValueError(f"Unknown catalog file format: {dati.get('format')!r}")
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        report = import_calibre._new_report()
        records = {int(book_id): _from_json(rec) for book_id, rec in dati["records"].items()}
        import_calibre._Importer(conn, report).import_library(
            lib_id, records, dati["columns"], keep_ids=True)
        report["libraries"][lib_id] = len(records)
        # Chi era nel cestino ci torna, con la sua data: i 30 giorni
        # continuano da dove erano.
        for book_id, quando in (dati.get("in_trash") or {}).items():
            conn.execute(text("UPDATE books SET deleted_at = :q WHERE id = :i"),
                         {"q": quando, "i": int(book_id)})
        report["in_trash"] = len(dati.get("in_trash") or {})
        report["author_cards"] = author_cards.restore_cards(_raw(conn), dati.get("author_cards", []))
        os.remove(snapshot)
        return report
    meta = os.path.join(folder, "metadata.db")
    if os.path.exists(meta):
        return import_calibre.import_one_calibre_library(conn, lib_id, meta)
    return {"libraries": {lib_id: 0}}
