"""
Il cambio dell'id dei libri (Kolibre 2.0, tappa F3+F4, blocco D1).
Migrazione 30.

**Da zero.** Fino alla 1.x un libro era una coppia: la cartella della sua
biblioteca e il suo numero dentro quella biblioteca (il numero di Calibre).
Ogni dato della lettura — sessioni, note, posizioni, copie sui lettori,
misure — indicava il libro con quella coppia, e il database non poteva
controllarla: era cosi' che nascevano le righe appese. Dalla migrazione 24 i
libri stanno nel catalogo di app.db con un id unico in tutto Kolibre, e
`old_book_addresses` traduce la coppia vecchia nell'id. Qui ogni tabella che
usa la coppia si ricostruisce con `book_id` → books, una chiave esterna
vera con la sua cascata, e la traduzione se ne va.

**Le tabelle nuove sono descritte qui, non da models.py.** Una migrazione
non deve cambiare quando cambiano i modelli: la forma nuova di ogni tabella
nasce dalla forma che la tabella ha alla versione 29 (le colonne, i tipi,
le chiavi esterne, gli indici), con la coppia sostituita da `book_id` come
dice `SPECS`. I modelli di models.py devono poi dire la stessa cosa: lo
controlla la prova «un database nuovo e' uguale a uno migrato».

**Le copie sui lettori** (`device_books`). La riga tiene sempre il nome che
la copia ha SUL LETTORE (`device_key_library`, `device_key_number`,
`device_key_format`), accanto al libro. Se il nome sul lettore non e' quello
giusto, il server manda un cambio di nome (`moves[]`); se il libro non c'e'
piu', la rimozione usa il nome del lettore. Per questo il libro e' facoltativo
(ON DELETE SET NULL): la riga deve sopravvivere al libro finche' il lettore
non ha tolto il file. Le colonne `move_from_*` di F2 confluiscono qui. Dopo
la migrazione ogni copia a bordo ha come nome sul lettore quello vecchio, e
passa in `pending_move` (M2 del piano), tranne quelle il cui numero vecchio
coincide gia' con l'id nuovo.

**Le righe che non portano a nessun libro** (misura M1 del piano: sulla copia
vera del 02/12 sono le misure di libri che non ci sono piu', qualche sessione
e posizione di libri eliminati, e 44 note nel cestino): le derivate si
scartano, le note vanno nel file delle note senza libro, e tutto si conta nel
rapporto.

**Prima di toccare niente** si fa una copia coerente di app.db in
`DATA_DIR/prima-del-cambio-id-<data e ora>/`: e' il punto da cui riparte il
ritorno personale alla 1.7 (Q3). Se la coda dei file (`pending_calibre_writes`)
non e' vuota la migrazione si rifiuta: i suoi lavori portano i numeri vecchi
dentro il JSON.

**Il cestino dei libri** (blocco D10): la 30 aggiunge anche
`books.deleted_at` e la vista `live_books` (`ensure_book_trash`), gli
stessi che un database nuovo riceve dai modelli.

**Idempotente:** se `device_books` ha gia' `book_id` (un database nato dai
modelli nuovi, o una migrazione gia' fatta) non fa niente, salvo il cestino
dei libri se manca (le copie del banco hanno fatto girare la 30 prima che
il cestino ci fosse).
"""

import os
import re
import sqlite3
import time
from typing import Optional

from . import config, database
from .logging_utils import log_message

#: Gli stati di una copia che sta sul lettore (il file e' a bordo). Le altre
#: (`pending_send`, `send_failed`, `removed_by_device`) sul lettore non ci sono.
ON_DEVICE = ("synced", "pending_replace", "delete_declined", "pending_delete", "pending_move")
#: Gli stati che diventano `pending_move` se il nome sul lettore non e' quello
#: giusto (services/device_moves.py, MOVABLE_STATUSES).
MOVABLE = ("synced", "pending_replace", "delete_declined")

# Ogni voce: la tabella, le coppie (cartella, numero) da sostituire e come.
#   pairs: (colonna della cartella, colonna del numero, colonna nuova,
#           obbligatoria, ON DELETE). Colonna nuova None = la coppia si toglie.
#   user_not_null: `user_id` diventa obbligatorio, con CASCADE (U3).
#   senza_libro: che cosa fare di una riga che ha un numero ma nessun libro:
#           "scarta" o "vuoto" (resta, col libro vuoto). Le note: "file".
#   extra_fk: chiavi esterne nuove su colonne che restano.
SPECS = [
    {"table": "device_books",
     "pairs": [("library", "calibre_book_id", "book_id", False, "SET NULL")],
     "senza_libro": "vuoto", "drop": ["move_from_library", "move_from_calibre_book_id", "move_from_format"]},
    {"table": "device_conflicts",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta", "extra_fk": [("device_book_id", "device_books", "CASCADE")]},
    {"table": "device_file_requests",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta", "extra_fk": [("device_book_id", "device_books", "SET NULL")]},
    {"table": "device_flagged_books",
     "pairs": [("candidate_library", "candidate_calibre_book_id", "candidate_book_id", False, "SET NULL"),
               ("pending_action_library", "pending_action_calibre_book_id", "pending_action_book_id",
                False, "SET NULL")],
     "senza_libro": "vuoto"},
    {"table": "reading_positions",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta", "user_not_null": True},
    {"table": "highlights",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "file"},
    {"table": "device_stats_purges",
     "pairs": [("library", "calibre_book_id", None, False, None)],
     "senza_libro": "vuoto"},
    {"table": "reading_sessions",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta"},
    {"table": "web_vocabulary_entries",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta"},
    {"table": "epub_da_allineare",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta"},
    {"table": "book_text_stats",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta"},
    {"table": "book_reading_coverage",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta", "user_not_null": True},
    {"table": "suggerimenti_rifiutati",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta"},
    {"table": "decisioni_di_appunti",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta"},
    {"table": "qualita_libri",
     "pairs": [("library", "calibre_book_id", "book_id", True, "CASCADE")],
     "senza_libro": "scarta"},
    {"table": "letture_di_pagina",
     "pairs": [("library", "calibre_book_id", "book_id", False, "CASCADE")],
     "senza_libro": "scarta"},
    {"table": "duplicati_distinti",
     "pairs": [("library_a", "book_a", "book_a", True, "CASCADE"),
               ("library_b", "book_b", "book_b", True, "CASCADE")],
     "senza_libro": "scarta"},
]

#: Le tabelle della traduzione, che dopo non servono piu'.
TRANSLATION_TABLES = ("old_book_addresses", "library_book_counters")


def _q(nome: str) -> str:
    return '"' + nome.replace('"', '""') + '"'


def _colonne(conn, tabella: str) -> list:
    return list(conn.execute(f"PRAGMA table_info({_q(tabella)})"))


def gia_fatto(conn) -> bool:
    nomi = {r[1] for r in _colonne(conn, "device_books")}
    return "book_id" in nomi or "calibre_book_id" not in nomi


def _copia_prima(percorso_db: str) -> str:
    base = os.path.join(config.DATA_DIR, "prima-del-cambio-id-" + time.strftime("%Y%m%d-%H%M%S"))
    dest, n = base, 1
    while os.path.exists(dest):
        n += 1
        dest = f"{base}-{n}"
    os.makedirs(dest)
    src = sqlite3.connect(percorso_db)
    dst = sqlite3.connect(os.path.join(dest, "app.db"))
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()
    return dest


def _nuova_definizione(conn, spec: dict) -> tuple:
    """
    (CREATE TABLE della tabella nuova, elenco delle colonne nuove, elenco delle
    espressioni SELECT dalla vecchia, indici da ricreare).
    """
    tabella = spec["table"]
    info = _colonne(conn, tabella)
    pairs = spec["pairs"]
    lib_cols = {p[0]: p for p in pairs}
    num_cols = {p[1]: p for p in pairs}
    drop = set(spec.get("drop", []))
    user_not_null = spec.get("user_not_null", False)

    definizioni, nuove, select = [], [], []
    pk = []
    for _cid, nome, tipo, notnull, default, pkpos in info:
        if nome in drop:
            continue
        if nome in lib_cols:
            p = lib_cols[nome]
            if p[2] is None:
                continue
            # La colonna nuova prende il posto della cartella; se ha lo stesso
            # nome del numero (book_a), il numero non si ripete sotto.
            definizioni.append(f"{_q(p[2])} INTEGER" + (" NOT NULL" if p[3] else ""))
            nuove.append(p[2])
            select.append(f"o_{p[2]}.book_id")
            continue
        if nome in num_cols:
            continue
        riga = f"{_q(nome)} {tipo}"
        obbligatoria = notnull or (nome == "user_id" and user_not_null)
        if obbligatoria:
            riga += " NOT NULL"
        if default is not None:
            riga += f" DEFAULT {default}"
        definizioni.append(riga)
        nuove.append(nome)
        select.append(f"t.{_q(nome)}")
        if pkpos:
            pk.append((pkpos, nome))
    if tabella == "device_books":
        for nome, tipo in (("device_key_library", "VARCHAR"), ("device_key_number", "INTEGER"),
                           ("device_key_format", "VARCHAR")):
            definizioni.append(f"{_q(nome)} {tipo}")
            nuove.append(nome)
            select.append("NULL")  # si scrivono dopo, con la loro regola
    if pk:
        definizioni.append("PRIMARY KEY (" + ", ".join(_q(n) for _p, n in sorted(pk)) + ")")

    # I vincoli UNIQUE della tabella (origine «u»), con la coppia sostituita.
    def sostituisci(cols):
        fuori, visti = [], set()
        for c in cols:
            if c in lib_cols or c in num_cols:
                p = lib_cols.get(c) or num_cols.get(c)
                if p[2] is None:
                    continue
                c = p[2]
            if c in drop:
                continue
            if c not in visti:
                fuori.append(c)
                visti.add(c)
        return fuori

    indici = []
    for _seq, nome_i, unico, origine, parziale in conn.execute(f"PRAGMA index_list({_q(tabella)})"):
        cols = [r[2] for r in conn.execute(f"PRAGMA index_info({_q(nome_i)})")]
        nuove_cols = sostituisci(cols)
        if not nuove_cols:
            continue
        if origine == "u":
            definizioni.append("UNIQUE (" + ", ".join(_q(c) for c in nuove_cols) + ")")
        elif origine == "c":
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?",
                               (nome_i,)).fetchone()[0]
            dove = ""
            m = re.search(r"\)\s*(WHERE\s.*)$", sql or "", re.S | re.I)
            if m:
                dove = " " + m.group(1).strip()
            nuovo_nome = nome_i
            for vecchia, p in list(lib_cols.items()) + list(num_cols.items()):
                if p[2]:
                    nuovo_nome = nuovo_nome.replace(f"_{vecchia}", f"_{p[2]}")
            indici.append((nuovo_nome, bool(unico), nuove_cols, dove))

    # Le chiavi esterne: quelle che ci sono, user_id con CASCADE se diventa
    # obbligatorio, quelle nuove della specifica, e i libri.
    fks = {}
    for _id, _seq, verso, da, a, _upd, on_delete, _match in conn.execute(
            f"PRAGMA foreign_key_list({_q(tabella)})"):
        if da in drop or da in lib_cols or da in num_cols:
            continue
        if da == "user_id" and user_not_null:
            on_delete = "CASCADE"
        fks[da] = (verso, a, on_delete)
    for da, verso, on_delete in spec.get("extra_fk", []):
        fks[da] = (verso, "id", on_delete)
    for p in pairs:
        if p[2]:
            fks[p[2]] = ("books", "id", p[4])
    for da, (verso, a, on_delete) in fks.items():
        clausola = f"FOREIGN KEY({_q(da)}) REFERENCES {_q(verso)} ({_q(a)})"
        if on_delete and on_delete.upper() != "NO ACTION":
            clausola += f" ON DELETE {on_delete}"
        definizioni.append(clausola)

    # Gli indici sulle colonne nuove, per le ricerche per libro.
    nomi_indici = {i[0] for i in indici}
    for p in pairs:
        if p[2] and not any(i[2] == [p[2]] for i in indici):
            nome_i = f"ix_{tabella}_{p[2]}"
            if nome_i not in nomi_indici:
                indici.append((nome_i, False, [p[2]], ""))
    # Due indici con le stesse colonne dopo la sostituzione: ne resta uno.
    unici, viste = [], set()
    for ind in indici:
        chiave = (ind[1], tuple(ind[2]), ind[3])
        if chiave in viste:
            continue
        viste.add(chiave)
        unici.append(ind)

    create = f"CREATE TABLE {_q(tabella + '__nuova')} (\n\t" + ",\n\t".join(definizioni) + "\n)"
    return create, nuove, select, unici


def _join_dei_libri(spec: dict) -> str:
    pezzi = []
    for lib, num, nuova, _obbl, _od in spec["pairs"]:
        if not nuova:
            continue
        pezzi.append(
            f"LEFT JOIN libraries l_{nuova} ON l_{nuova}.folder_name = t.{_q(lib)} "
            f"LEFT JOIN old_book_addresses o_{nuova} ON o_{nuova}.library_id = l_{nuova}.id "
            f"AND o_{nuova}.old_book_id = t.{_q(num)}")
    return " ".join(pezzi)


def _senza_libro(spec: dict) -> str:
    """La condizione SQL di una riga senza libro: per una colonna obbligatoria
    qualunque riga che non porta a un libro, per una facoltativa una riga che
    ha un numero e non porta a un libro."""
    pezzi = []
    for _lib, num, nuova, obbligatoria, _od in spec["pairs"]:
        if not nuova:
            continue
        if obbligatoria:
            # Anche un numero vuoto: la colonna nuova non lo ammette.
            pezzi.append(f"(o_{nuova}.book_id IS NULL)")
        else:
            pezzi.append(f"(t.{_q(num)} IS NOT NULL AND o_{nuova}.book_id IS NULL)")
    return " OR ".join(pezzi) if pezzi else "0"


def _note_nel_file(conn, rapporto: dict) -> None:
    """Le note che non portano a nessun libro vanno nel file delle note senza
    libro (lo stesso modo della migrazione 28), poi si tolgono."""
    righe = conn.execute(
        "SELECT h.id, h.library, h.calibre_book_id, d.name, h.text, h.comment, h.chapter, h.page, "
        "h.color, h.created_at, h.deleted_at, h.id_durevole FROM highlights h "
        "LEFT JOIN devices d ON d.id = h.device_id "
        "LEFT JOIN libraries l ON l.folder_name = h.library "
        "LEFT JOIN old_book_addresses o ON o.library_id = l.id AND o.old_book_id = h.calibre_book_id "
        "WHERE o.book_id IS NULL ORDER BY h.library, h.calibre_book_id, h.page, h.id").fetchall()
    rapporto["notes_without_book"] = len(righe)
    if not righe:
        return
    # Lo scrittore del file e' comune con la 28 (D10): services/note_senza_libro.py.
    from .services import note_senza_libro
    percorso = note_senza_libro.scrivi(
        ["Kolibre: notes without a book (migration 30, the change of book ids).",
         "These notes belonged to books that are no longer in the catalog (most were",
         "in the bin after the book was deleted). Their text is kept here.", ""],
        note_senza_libro.raggruppa(
            righe,
            chiave=lambda r: (r[1], r[2]),
            titolo=lambda r: [f"Book: {r[1]} #{r[2]} (no longer in the catalog)"],
            nota=lambda r: {"device": r[3], "text": r[4], "comment": r[5], "chapter": r[6],
                            "page": r[7], "colour": r[8], "created": r[9], "deleted": r[10],
                            "durable_id": r[11]}))
    rapporto["notes_file"] = os.path.basename(percorso)
    conn.execute("DELETE FROM highlights WHERE id IN (" + ",".join(str(r[0]) for r in righe) + ")")


def _nomi_sul_lettore(conn, rapporto: dict) -> None:
    """Le copie sui lettori: il nome che hanno sul lettore, e `pending_move`
    dove quel nome non e' quello giusto (M2)."""
    # Il nome sul lettore: quello di un trasloco in corso (move_from_*), o il
    # numero vecchio. Solo per le copie che sul lettore ci sono.
    segni = ",".join("?" for _ in ON_DEVICE)
    conn.execute(
        f"UPDATE device_books__nuova SET device_key_library = v.k_lib, device_key_number = v.k_num, "
        f"device_key_format = v.k_fmt FROM (SELECT id, "
        f"COALESCE(move_from_library, library) AS k_lib, "
        f"CASE WHEN move_from_library IS NOT NULL THEN move_from_calibre_book_id ELSE calibre_book_id END AS k_num, "
        f"CASE WHEN move_from_library IS NOT NULL THEN COALESCE(move_from_format, format) ELSE format END AS k_fmt "
        f"FROM device_books WHERE status IN ({segni})) AS v WHERE device_books__nuova.id = v.id",
        ON_DEVICE)
    # Il nome giusto: (cartella della biblioteca del libro, id, formato).
    segni_m = ",".join("?" for _ in MOVABLE)
    cambiano = conn.execute(
        f"UPDATE device_books__nuova SET status = 'pending_move' WHERE status IN ({segni_m}) "
        f"AND book_id IS NOT NULL AND EXISTS (SELECT 1 FROM books b JOIN libraries l ON l.id = b.library_id "
        f"WHERE b.id = device_books__nuova.book_id AND NOT (l.folder_name = device_books__nuova.device_key_library "
        f"AND b.id = device_books__nuova.device_key_number "
        f"AND device_books__nuova.format = device_books__nuova.device_key_format))", MOVABLE).rowcount
    rapporto["device_copies_to_rename"] = cambiano or 0
    rapporto["device_copies_without_book"] = conn.execute(
        "SELECT COUNT(*) FROM device_books__nuova WHERE book_id IS NULL").fetchone()[0]


def ensure_book_trash(conn) -> bool:
    """
    Il cestino dei libri (blocco D10, piano 8.9 e 8.11): la colonna
    `books.deleted_at` e la vista `live_books`, con lo stesso testo dei
    modelli (app/catalog/models.py). Idempotente; torna True se ha aggiunto
    la colonna. Fuori dalla transazione delle tabelle: una colonna nullable
    e una vista, che al giro dopo si rifanno se mancano.
    """
    from .catalog.models import LIVE_BOOKS_VIEW_SQL

    aggiunta = False
    if "deleted_at" not in {r[1] for r in _colonne(conn, "books")}:
        conn.execute("ALTER TABLE books ADD COLUMN deleted_at DATETIME")
        aggiunta = True
    conn.execute(LIVE_BOOKS_VIEW_SQL)
    return aggiunta


def switch_book_ids() -> dict:
    """La migrazione 30. Vedi la testa del modulo."""
    percorso_db = database.engine.url.database
    rapporto = {"tables": {}, "copy_before": None}
    # Le connessioni del motore non devono tenere niente aperto mentre si
    # ricostruiscono le tabelle.
    database.engine.dispose()
    conn = sqlite3.connect(percorso_db, isolation_level=None, timeout=30)
    try:
        tabelle = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "books" in tabelle:
            ensure_book_trash(conn)
        if "device_books" not in tabelle or gia_fatto(conn):
            return {"skipped": "already on book ids"}
        if "old_book_addresses" not in tabelle:
            raise RuntimeError("Migration 30 needs old_book_addresses (migration 24) and it is missing.")
        if "pending_calibre_writes" in tabelle and conn.execute(
                "SELECT COUNT(*) FROM pending_calibre_writes WHERE resolved_at IS NULL").fetchone()[0]:
            raise RuntimeError(
                "Migration 30: the file write queue (pending_calibre_writes) is not empty. Its jobs carry "
                "the old book numbers. Start the previous version until the queue drains, then retry.")

        rapporto["copy_before"] = _copia_prima(percorso_db)

        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN")
        try:
            _note_nel_file(conn, rapporto)
            for spec in SPECS:
                tabella = spec["table"]
                if tabella not in tabelle:
                    continue
                create, nuove, select, indici = _nuova_definizione(conn, spec)
                join = _join_dei_libri(spec)
                prima = conn.execute(f"SELECT COUNT(*) FROM {_q(tabella)}").fetchone()[0]
                senza = conn.execute(
                    f"SELECT COUNT(*) FROM {_q(tabella)} t {join} WHERE {_senza_libro(spec)}").fetchone()[0]
                conn.execute(create)
                dove = f"WHERE NOT ({_senza_libro(spec)})" if spec["senza_libro"] in ("scarta", "file") else ""
                conn.execute(
                    f"INSERT INTO {_q(tabella + '__nuova')} ({', '.join(_q(c) for c in nuove)}) "
                    f"SELECT {', '.join(select)} FROM {_q(tabella)} t {join} {dove}")
                if tabella == "duplicati_distinti":
                    conn.execute(
                        "UPDATE duplicati_distinti__nuova SET chiave = "
                        "MIN(book_a, book_b) || '|' || MAX(book_a, book_b)")
                if tabella == "device_books":
                    _nomi_sul_lettore(conn, rapporto)
                dopo = conn.execute(f"SELECT COUNT(*) FROM {_q(tabella + '__nuova')}").fetchone()[0]
                rapporto["tables"][tabella] = {"before": prima, "without_book": senza, "after": dopo}
                conn.execute(f"DROP TABLE {_q(tabella)}")
                conn.execute(f"ALTER TABLE {_q(tabella + '__nuova')} RENAME TO {_q(tabella)}")
                for nome_i, unico, cols, dove_i in indici:
                    conn.execute(
                        f"CREATE {'UNIQUE ' if unico else ''}INDEX {_q(nome_i)} ON {_q(tabella)} "
                        f"({', '.join(_q(c) for c in cols)}){dove_i}")
            for t in TRANSLATION_TABLES:
                if t in tabelle:
                    conn.execute(f"DROP TABLE {_q(t)}")
            rotte = conn.execute("PRAGMA foreign_key_check").fetchall()
            if rotte:
                raise RuntimeError(f"Migration 30: {len(rotte)} foreign key violations, first: {rotte[:5]}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()
    log_message("info", "system", f"Migration 30 (book ids): {rapporto}")
    return rapporto


def foreign_key_violations(percorso_db: Optional[str] = None) -> list:
    """Per le prove e il rapporto: le violazioni delle chiavi esterne."""
    conn = sqlite3.connect(percorso_db or database.engine.url.database)
    try:
        return conn.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        conn.close()
