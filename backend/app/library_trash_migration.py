"""
Il cestino delle biblioteche (Kolibre 2.0, Q13 b). Migrazione 31.

**Da zero.** Fino alla 30 eliminare una biblioteca la toglieva da app.db,
spostava la sua cartella in `DATA_DIR/_trash_libraries/<cartella>_<secondi>`
e lasciava una «lapide»: una cartella vuota col segno `.kolibre_deleted` al
posto della vecchia, e una riga in `deleted_library_folders`. Dalla 31 una
biblioteca eliminata resta in `libraries`, con `deleted_at` e `deleted_by`,
e le letture passano dalla vista `live_libraries` (services/library_trash.py,
app/models.py). Qui:

1. **Le colonne e la vista.** `libraries.deleted_at` e `deleted_by` (verso
   `users`, ON DELETE SET NULL), e `live_libraries` con lo stesso testo dei
   modelli. Un database nuovo li riceve da `create_all`.
2. **Le lapidi se ne vanno.** La tabella `deleted_library_folders` si toglie;
   in ogni cartella di `LIBRARIES_DIR` si toglie il segno, e la cartella con
   lui se dentro non c'era nient'altro (e non e' di una biblioteca
   registrata). Una cartella con altro dentro resta com'e', senza il segno: i
   file veri non si toccano.
3. **Le voci del cestino vecchio diventano biblioteche nel cestino**
   (risposta a Q13). Per ogni cartella di `_trash_libraries`:
   - **dove va la cartella:** in `LIBRARIES_DIR`, col suo nome di prima se e'
     libero (nessuna biblioteca, viva o nel cestino, lo usa, sul disco non
     c'e' niente, e non e' il nome di una pagina del sito); altrimenti col
     nome della voce (`<cartella>_<secondi>`), che e' unico. Cosi' il
     ripristino non deve spostare niente: la biblioteca nel cestino ha gia'
     la sua cartella, come tutte;
   - **il nome:** quello che il ripristino vecchio inventava (la cartella,
     con gli spazi e la maiuscola), con la data se e' gia' preso;
   - **il proprietario:** il fondatore (proprietario e permessi di prima non
     li sapeva nessuno: il cestino vecchio non li teneva); il ripristino e'
     suo;
   - **`deleted_at`:** i secondi nel nome della voce (o la data della
     cartella, se il nome non li porta); `deleted_by` vuoto;
   - **il catalogo:** dal file del catalogo che l'eliminazione della 2.0
     scriveva nella cartella, o dal suo `metadata.db` (catalog/
     library_snapshot.restore_library, la stessa lettura dell'importazione).
     Se non si legge, la biblioteca entra nel cestino vuota e il rapporto lo
     dice: la cartella e' comunque al suo posto, coi file.
   La cartella vuota `_trash_libraries` si toglie.

**Idempotente:** le colonne si aggiungono se mancano, la vista se manca, e
la seconda volta non ci sono piu' ne' lapidi ne' voci.

**Debito** (retrocompatibilita'): i passi 2 e 3, e la lettura del file del
catalogo in library_snapshot.restore_library, servono solo a chi arriva da
prima della 31. Quando la 31 sara' girata su tutti gli impianti (oggi: uno),
si possono togliere insieme; la voce 31 resta nel registro, ridotta al passo 1.
"""

import json
import os
import shutil
import time
from datetime import datetime
from typing import Optional

from sqlalchemy import inspect, text

from . import config, database
from .logging_utils import log_message

#: Il segno della lapide, com'era (calibre/connection.py, fino alla 30).
OLD_MARKER = ".kolibre_deleted"
#: Il cestino vecchio, dentro DATA_DIR.
OLD_TRASH = "_trash_libraries"


def _columns(conn, table: str) -> set:
    return {r[1] for r in conn.exec_driver_sql(f"PRAGMA table_info({table})")}


def ensure_columns_and_view(conn) -> bool:
    """Passo 1. Torna True se ha aggiunto le colonne."""
    from .models import LIVE_LIBRARIES_VIEW_SQL
    added = False
    cols = _columns(conn, "libraries")
    if "deleted_at" not in cols:
        conn.exec_driver_sql("ALTER TABLE libraries ADD COLUMN deleted_at DATETIME")
        added = True
    if "deleted_by" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE libraries ADD COLUMN deleted_by INTEGER REFERENCES users (id) ON DELETE SET NULL")
        added = True
    conn.exec_driver_sql(LIVE_LIBRARIES_VIEW_SQL)
    return added


#: Il file in cui la 31 annota che cosa ha fatto SUL DISCO (cartelle-lapide
#: tolte, segni tolti, voci del cestino vecchio spostate e dove). Il
#: database si puo' rimettere da una copia; il disco no: questo file e' il
#: registro di che cosa e' cambiato. Lo leggeva il ritorno alla 1.7, tolto
#: il 09/12/2026; resta come registro.
ANNOTAZIONE = "migrazione-31-dischi-{}.json"


def _annota(report: dict, percorso: Optional[str]) -> Optional[str]:
    """Riscrive l'annotazione con quello che il disco ha subito finora."""
    tocchi = {
        "tombstone_folders_removed": report["tombstone_folders_removed"],
        "markers_removed_from_folders_with_content": report["markers_removed_from_folders_with_content"],
        "old_trash": [{"entry": v["entry"], "folder_name": v["folder_name"]} for v in report["old_trash"]],
    }
    if not any(tocchi.values()):
        return percorso
    if percorso is None:
        percorso = os.path.join(config.DATA_DIR, ANNOTAZIONE.format(time.strftime("%Y%m%d-%H%M%S")))
    tmp = percorso + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(tocchi, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, percorso)
    return percorso


def _drop_tombstones(conn, report: dict) -> None:
    """Passo 2."""
    tables = set(inspect(conn).get_table_names())
    if "deleted_library_folders" in tables:
        report["tombstone_rows"] = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM deleted_library_folders").scalar()
        conn.exec_driver_sql("DROP TABLE deleted_library_folders")
    registered = {r[0] for r in conn.exec_driver_sql("SELECT folder_name FROM libraries")}
    root = config.LIBRARIES_DIR
    if not os.path.isdir(root):
        return
    for name in sorted(os.listdir(root)):
        folder = os.path.join(root, name)
        marker = os.path.join(folder, OLD_MARKER)
        if os.path.islink(folder) or not os.path.isfile(marker):
            continue
        if os.listdir(folder) == [OLD_MARKER] and name not in registered:
            os.remove(marker)
            os.rmdir(folder)
            report["tombstone_folders_removed"].append(name)
        else:
            os.remove(marker)
            report["markers_removed_from_folders_with_content"].append(name)


def _deleted_at(entry: str, path: str) -> datetime:
    _folder, _, seconds = entry.rpartition("_")
    if seconds.isdigit():
        try:
            return datetime.utcfromtimestamp(int(seconds))
        except (OverflowError, OSError, ValueError):
            pass
    return datetime.utcfromtimestamp(os.path.getmtime(path))


def _free_folder(conn, entry: str) -> str:
    """La cartella della biblioteca: il nome di prima se libero, altrimenti
    quello della voce (con un numero, se anche quello fosse preso)."""
    from .services.link_condivisibile import nome_riservato
    taken = {r[0] for r in conn.exec_driver_sql("SELECT folder_name FROM libraries")}

    def free(name: str) -> bool:
        return (bool(name) and name not in taken and not nome_riservato(name)
                and not os.path.lexists(config.library_path(name)))

    original = entry.rpartition("_")[0] if entry.rpartition("_")[2].isdigit() else entry
    if free(original):
        return original
    candidate, n = entry, 1
    while not free(candidate):
        n += 1
        candidate = f"{entry}_{n}"
    return candidate


def _free_name(conn, base: str, deleted_at: datetime) -> str:
    """Il nome, con la data se e' gia' preso; il confronto non bada alle
    maiuscole (due biblioteche «viva» e «Viva» si confonderebbero)."""
    taken = {r[0].lower() for r in conn.exec_driver_sql("SELECT name FROM libraries")}
    if base.lower() not in taken:
        return base
    candidate, n = f"{base} ({deleted_at.date().isoformat()})", 1
    while candidate.lower() in taken:
        n += 1
        candidate = f"{base} ({deleted_at.date().isoformat()}, {n})"
    return candidate


def _founder(conn) -> Optional[int]:
    return conn.exec_driver_sql("SELECT id FROM users WHERE is_founder = 1 ORDER BY id LIMIT 1").scalar()


def _bring_in(entry: str, report: dict) -> None:
    """Passo 3, per una voce."""
    from .catalog import library_snapshot
    trash_path = os.path.join(config.DATA_DIR, OLD_TRASH, entry)
    deleted_at = _deleted_at(entry, trash_path)
    with database.engine.connect() as conn:
        folder_name = _free_folder(conn, entry)
        base = (entry.rpartition("_")[0] if entry.rpartition("_")[2].isdigit() else entry) or entry
        name = _free_name(conn, base.replace("_", " ").capitalize(), deleted_at)
    target = config.library_path(folder_name)
    os.makedirs(config.LIBRARIES_DIR, exist_ok=True)
    shutil.move(trash_path, target)
    voce = {"entry": entry, "folder_name": folder_name, "name": name,
            "deleted_at": deleted_at.isoformat(timespec="seconds"), "books": 0, "catalog_error": None}
    try:
        with database.engine.begin() as conn:
            sort_order = (conn.exec_driver_sql("SELECT MAX(sort_order) FROM libraries").scalar() or 0) + 1
            lib_id = conn.execute(text(
                "INSERT INTO libraries (name, folder_name, path, sort_order, owner_id, created_at, "
                "deleted_at, deleted_by) VALUES (:n, :f, :p, :s, :o, :c, :d, NULL)"),
                {"n": name, "f": folder_name, "p": target, "s": sort_order, "o": _founder(conn),
                 "c": datetime.utcnow(), "d": deleted_at}).lastrowid
            voce["library_id"] = lib_id
    except BaseException:
        # Il database non ha la biblioteca: la cartella torna nel cestino
        # vecchio, e la migrazione cade (si riprova al prossimo avvio).
        if os.path.lexists(target) and not os.path.lexists(trash_path):
            shutil.move(target, trash_path)
        raise
    # Il catalogo in una transazione sua: se non si legge, se ne va solo lui,
    # e la biblioteca resta nel cestino, vuota, con la cartella e i file.
    # Il file del catalogo di una voce scritta dalla 2.0 lo toglie chi lo
    # legge (restore_library): qui si rimette, perche' la 31 non deve togliere
    # niente dal disco.
    snapshot = os.path.join(target, library_snapshot.SNAPSHOT_NAME)
    byte_dello_snapshot = open(snapshot, "rb").read() if os.path.isfile(snapshot) else None
    try:
        with database.engine.begin() as conn:
            letto = library_snapshot.restore_library(conn, lib_id, target)
        voce["books"] = sum((letto.get("libraries") or {}).values())
    except Exception as exc:  # noqa: BLE001 — la biblioteca entra vuota, e lo si dice
        voce["catalog_error"] = str(exc)[:300]
        log_message("warning", "system",
                    f"Migration 31: the catalog of the old trash entry '{entry}' could not be read: {exc}")
    if byte_dello_snapshot is not None and not os.path.exists(snapshot):
        with open(snapshot, "wb") as fh:
            fh.write(byte_dello_snapshot)
    report["old_trash"].append(voce)


def run() -> dict:
    """La migrazione 31. Vedi la testa del modulo."""
    report = {"columns_added": False, "tombstone_rows": 0, "tombstone_folders_removed": [],
              "markers_removed_from_folders_with_content": [], "old_trash": [], "disk_notes": None}
    if "libraries" not in set(inspect(database.engine).get_table_names()):
        return report
    with database.engine.begin() as conn:
        report["columns_added"] = ensure_columns_and_view(conn)
        _drop_tombstones(conn, report)
    annotazione = _annota(report, None)
    old_trash = os.path.join(config.DATA_DIR, OLD_TRASH)
    if os.path.isdir(old_trash):
        for entry in sorted(os.listdir(old_trash)):
            if os.path.isdir(os.path.join(old_trash, entry)) and not os.path.islink(os.path.join(old_trash, entry)):
                _bring_in(entry, report)
                annotazione = _annota(report, annotazione)
        try:
            if not os.listdir(old_trash):
                os.rmdir(old_trash)
        except OSError:
            pass
    report["disk_notes"] = os.path.basename(annotazione) if annotazione else None
    if report["tombstone_rows"] or report["tombstone_folders_removed"] or report["old_trash"]:
        log_message("info", "system", f"Migration 31 (library trash): {report}")
    return report
