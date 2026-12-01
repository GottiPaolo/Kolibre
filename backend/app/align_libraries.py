"""
Il primo allineamento dei metadati negli EPUB, biblioteca per biblioteca.

    docker compose exec backend python3 -m backend.app.align_libraries
    docker compose exec backend python3 -m backend.app.align_libraries --library NOME
    docker compose exec backend python3 -m backend.app.align_libraries --library NOME --conferma
    docker compose exec backend python3 -m backend.app.align_libraries --elimina-copia CARTELLA

**Senza `--conferma` non scrive niente**: per ogni biblioteca dice quanti
EPUB cambierebbero, quanti si saltano e quanti conflitti con i lettori si
aprirebbero, e si ferma. Il primo giro lo si legge, il secondo lo si fa.

────────────────────────────────────────────────────────────────────────────
DA ZERO: CHE PROBLEMA RISOLVE
────────────────────────────────────────────────────────────────────────────

Dal 30/11/2026 Kolibre scrive dentro ogni EPUB (nel suo OPF) i metadati che
ha in metadata.db: titolo, autori, serie, tag, editore, data, lingue, ISBN,
descrizione (services/opf_writer.py, piano «metadati nel file EPUB»). Ogni
modifica fatta da Kolibre accoda da sola il libro da riallineare
(services/epub_aligner.py). Ma i libri che esistevano gia' hanno ancora
nel file i metadati di quando sono entrati, e quelli cambiati con Calibre
desktop pure. Questo comando e' il primo giro: confronta ogni EPUB con
metadata.db e riscrive quelli diversi. E' la funzione `enqueue_library` del
riallineatore, con intorno quello che serve a farla su una biblioteca vera.

────────────────────────────────────────────────────────────────────────────
IL GIRO A VUOTO: COSA DICE
────────────────────────────────────────────────────────────────────────────

Per biblioteca:
  * gli EPUB guardati, quanti cambierebbero, quanti sono gia' allineati;
  * i **protetti** (DRM o firmati: lo scrittore non li tocca mai) e gli
    **illeggibili**, che restano come sono;
  * le **copie sui lettori** dei libri che cambierebbero (`device_books`,
    file a bordo). Ognuna, a file riscritto, diventa un conflitto nel
    registro dei conflitti (services/device_conflicts.py): la copia del
    lettore non e' piu' uguale a quella del server. Il comando dice quante
    se ne potranno **sovrascrivere** tenendo note e posizione, cioe' quante
    hanno gli stessi capitoli del file riscritto:
      - copia uguale al file di adesso: i capitoli restano gli stessi per
        costruzione (lo scrittore cambia solo l'OPF e lo verifica), quindi
        si potra';
      - copia gia' diversa da quella del server: dipende dall'impronta dei
        capitoli gia' registrata per quella copia — uguale, diversa o
        sconosciuta («da verificare»: il lettore la mandera' al server, se
        sa farlo);
      - una sovrascrivibile su un lettore senza il plugin 1.0.6 si potra'
        fare solo dopo l'aggiornamento del plugin: lo si conta a parte;
      - una copia di cui il server non conosce l'impronta non apre nessun
        conflitto (non si sa che copia sia): si conta a parte.

E in fondo le copie di sicurezza esistenti (vedi sotto).

────────────────────────────────────────────────────────────────────────────
CON --conferma: LA COPIA DEGLI ORIGINALI, POI LA CODA
────────────────────────────────────────────────────────────────────────────

**Prima di toccare qualunque cosa, la copia degli originali** (decisione di
Paolo M5). Gli EPUB che cambieranno si copiano in

    <DATA_DIR>/original-epubs-before-alignment-<biblioteca>-<giorno-ora>/

fuori dall'albero delle biblioteche, con i percorsi relativi alla
biblioteca. Ogni copia si verifica (dimensione e SHA-256 contro
l'originale); se una sola non torna il comando si ferma e **non accoda
niente**. Dentro la cartella c'e' un file segno (`MARKER_NAME`) con
l'elenco dei file e l'esito della verifica: e' quello che permette di
riconoscerla dopo. Ogni `--conferma` fa la sua copia dei file che sta per
cambiare.

**Poi accoda, e basta: a riscrivere i file e' il server.** Il comando gira
nel contenitore accanto al server, ma in un altro processo. La chiusura che
impedisce a due scrittori di riscrivere lo stesso file nello stesso momento
vive nel processo del server (opf_writer e la coda del riallineatore), e
la coda di scrittura di metadata.db (che ridichiara il peso del file dopo
la riscrittura) pure: un secondo lavoratore qui dentro potrebbe riscrivere
un file mentre il server riscrive lo stesso. Quindi il comando mette le
righe nella tabella `epub_da_allineare` di app.db (che i due processi
condividono) e poi guarda la tabella finche' le righe di quei libri non
sono sparite, stampando l'avanzamento. Il lavoratore del server non sa
che qualcuno ha accodato da fuori: si sveglia da se' al piu' tardi dopo
`epub_aligner.IDLE_WAKE_SECONDS` (cinque minuti). Se per `--attesa-massima`
minuti non sparisce nessuna riga, il comando smette di aspettare e lo dice:
le righe restano in coda e il server le fara' (anche dopo un riavvio).
`--non-aspettare` accoda ed esce.

Un libro che lo scrittore salta (firmato, OPF che non si modifica con
sicurezza) esce dalla coda e lo dice il registro del server. Un libro che
fallisce resta in coda e si ritenta; dopo `epub_aligner.MAX_ATTEMPTS`
tentativi resta li' e il comando lo elenca.

**Idempotente**: dopo l'allineamento i file dicono quello che dice
metadata.db, e un secondo giro trova zero libri da cambiare.

────────────────────────────────────────────────────────────────────────────
LE COPIE DEGLI ORIGINALI VANNO TOLTE
────────────────────────────────────────────────────────────────────────────

Paolo vuole essere sicuro che la copia sparisca, una volta guardato che
tutto e' andato bene. Per questo:
  * ogni giro del comando, a vuoto o no, elenca le copie esistenti con
    peso ed eta', e dice come toglierle;
  * `--elimina-copia CARTELLA` toglie una copia, ma solo dopo aver
    ricontrollato che sia proprio una copia fatta da questo comando: una
    cartella diretta di DATA_DIR, col nome giusto e col file segno dentro.
    Qualunque altra cartella si rifiuta;
  * all'avvio, il server scrive un avviso nel registro finche' esiste una
    copia piu' vecchia di `STALE_DAYS` giorni (main.py).

────────────────────────────────────────────────────────────────────────────
L'ORDINE SULL'IMPIANTO DI PAOLO
────────────────────────────────────────────────────────────────────────────

Prima le biblioteche senza copie sui lettori, per ultima quella con le
copie sui lettori: i conflitti si aprono solo li', e conviene arrivarci
avendo visto il comando funzionare sulle altre. Il comando non conosce i
nomi: lo ricava dai numeri, e nel giro a vuoto stampa l'ordine consigliato.
Senza `--library`, `--conferma` le fa tutte in quell'ordine; con
`--library` una sola, che e' il modo consigliato (una, si guarda, la
successiva).
"""

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional


def _prepara_i_percorsi() -> None:
    qui = os.path.dirname(os.path.abspath(__file__))
    radice = os.path.dirname(os.path.dirname(qui))
    if radice not in sys.path:
        sys.path.insert(0, radice)


if __package__ in (None, ""):
    _prepara_i_percorsi()
    from backend.app import config, database, models                    # noqa: E402
    from backend.app.calibre.library import CalibreLibrary              # noqa: E402
    from backend.app.logging_utils import log_message                   # noqa: E402
    from backend.app.services import (                                  # noqa: E402
        chapter_fingerprint, device_conflicts, epub_aligner, koreader_hash)
else:
    from . import config, database, models
    from .calibre.library import CalibreLibrary
    from .logging_utils import log_message
    from .services import chapter_fingerprint, device_conflicts, epub_aligner, koreader_hash

FORMAT = "EPUB"
BACKUP_PREFIX = "original-epubs-before-alignment-"
MARKER_NAME = ".kolibre-original-epubs-backup.json"
MARKER_KIND = "kolibre-epub-alignment-backup"
# Dopo quanti giorni il server ricorda all'avvio che una copia e' ancora li'.
STALE_DAYS = 14
# Ogni quanto si guarda la coda, e dopo quanto senza progressi si smette.
POLL_SECONDS = 10.0
DEFAULT_STALL_MINUTES = 15.0


class BackupError(Exception):
    """La copia degli originali non e' riuscita o non torna: non si accoda."""


# ── Che cosa cambierebbe ─────────────────────────────────────────────────

def library_names(db) -> List[str]:
    return [r.folder_name for r in db.query(models.Library).order_by(models.Library.folder_name).all()]


def survey(db, library: str) -> dict:
    """
    Che cosa farebbe il comando su una biblioteca, senza fare niente. Lo
    usano il giro a vuoto e quello vero, cosi' quello che si legge e quello
    che si fa coincidono.
    """
    scan = epub_aligner.enqueue_library(library, dry_run=True)
    library_path = config.library_path(library)
    lib = CalibreLibrary(library_path)
    books = {}
    for book_id in scan["book_ids"]:
        path = lib.get_format_file_path(book_id, FORMAT)
        if path:
            books[book_id] = path
    return {"library": library, "library_path": library_path, "scan": scan, "books": books,
            "devices": device_copies(db, library, books)}


def _same_chapters(db, row, device, library: str, book_id: int, path: str, current_md5: Optional[str],
                   current_fp: Optional[str]) -> str:
    """
    I capitoli della copia del lettore contro quelli che il file avra' dopo
    la riscrittura (gli stessi di adesso: lo scrittore cambia solo l'OPF e
    lo verifica). Stessa risposta di device_conflicts.compute_chapters.
    """
    if row.delivery_hash == current_md5:
        verdict = device_conflicts.CHAPTERS_SAME if current_fp else device_conflicts.CHAPTERS_UNKNOWN
    else:
        device_fp = device_conflicts.fingerprint_of_hash(db, library, book_id, FORMAT, row.delivery_hash)
        if not device_fp or not current_fp:
            return device_conflicts.CHAPTERS_UNKNOWN
        verdict = (device_conflicts.CHAPTERS_SAME if device_fp == current_fp
                   else device_conflicts.CHAPTERS_DIFFERENT)
    if verdict == device_conflicts.CHAPTERS_SAME and device is not None \
            and device_conflicts._note_in_nav(db, device.user_id, library, book_id, FORMAT):
        return device_conflicts.CHAPTERS_DIFFERENT
    return verdict


def device_copies(db, library: str, books: Dict[int, str]) -> dict:
    """
    Le copie sui lettori dei libri che cambierebbero, e che cosa diventano
    (vedi il docstring del modulo).
    """
    counts = {"copies": 0, "conflicts": 0, "already_open": 0, "overwritable": 0,
              "overwritable_needs_plugin": 0, "different": 0, "unknown": 0, "no_hash": 0}
    if not books:
        return counts
    rows = db.query(models.DeviceBook).filter(
        models.DeviceBook.library == library,
        models.DeviceBook.calibre_book_id.in_(list(books)),
        models.DeviceBook.format == FORMAT,
        models.DeviceBook.status.in_(device_conflicts.HOLDING_STATUSES),
    ).all()
    current = {}
    devices = {}
    for row in rows:
        counts["copies"] += 1
        if not row.delivery_hash:
            counts["no_hash"] += 1
            continue
        path = books[row.calibre_book_id]
        if row.calibre_book_id not in current:
            current[row.calibre_book_id] = (koreader_hash.partial_md5(path),
                                            chapter_fingerprint.chapter_fingerprint(path))
        md5, fp = current[row.calibre_book_id]
        device = devices.setdefault(row.device_id, db.get(models.Device, row.device_id))
        counts["conflicts"] += 1
        if device_conflicts.open_conflict_for(db, row.id) is not None:
            counts["already_open"] += 1
        verdict = _same_chapters(db, row, device, library, row.calibre_book_id, path, md5, fp)
        if verdict == device_conflicts.CHAPTERS_SAME:
            counts["overwritable"] += 1
            if device is None or device_conflicts.CAP_REPLACE not in device_conflicts.capabilities_of(device):
                counts["overwritable_needs_plugin"] += 1
        elif verdict == device_conflicts.CHAPTERS_DIFFERENT:
            counts["different"] += 1
        else:
            counts["unknown"] += 1
    return counts


# ── La copia degli originali ─────────────────────────────────────────────

def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _copy_file(source: str, target: str) -> None:
    """Una copia (separata perche' le prove la possano guastare)."""
    shutil.copy2(source, target)


def _write_marker(folder: str, data: dict) -> None:
    tmp = os.path.join(folder, MARKER_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(folder, MARKER_NAME))


def make_backup(library: str, library_path: str, books: Dict[int, str],
                now: Optional[datetime] = None) -> str:
    """
    Copia gli EPUB `books` (id -> percorso) in una cartella nuova sotto
    DATA_DIR e verifica ogni copia. Torna la cartella; solleva BackupError
    se lo spazio non basta o una copia non torna. Il file segno si scrive
    PRIMA di copiare (con `verified: false`), cosi' anche una copia a meta'
    si puo' togliere con `--elimina-copia`; diventa `verified: true` solo a
    verifica finita.
    """
    now = now or datetime.utcnow()
    needed = sum(os.path.getsize(p) for p in books.values())
    free = shutil.disk_usage(config.DATA_DIR).free
    if needed * 1.1 + 50 * 1024 * 1024 > free:
        raise BackupError(f"not enough disk space for the backup: {needed} bytes needed, {free} free")
    folder = os.path.join(config.DATA_DIR, f"{BACKUP_PREFIX}{library}-{now:%Y%m%d-%H%M%S}")
    os.makedirs(folder, exist_ok=False)
    files = [{"book_id": book_id, "path": os.path.relpath(path, library_path)}
             for book_id, path in sorted(books.items())]
    marker = {"kind": MARKER_KIND, "library": library, "created_at": now.isoformat(timespec="seconds"),
              "verified": False, "files": files}
    _write_marker(folder, marker)
    for entry in files:
        source = books[entry["book_id"]]
        target = os.path.join(folder, entry["path"])
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _copy_file(source, target)
    for entry in files:
        source = books[entry["book_id"]]
        target = os.path.join(folder, entry["path"])
        size, digest = os.path.getsize(source), _sha256(source)
        if not os.path.exists(target) or os.path.getsize(target) != size or _sha256(target) != digest:
            raise BackupError(f"the backup copy of book {entry['book_id']} ({entry['path']}) does not match "
                              f"the original: nothing queued, backup left in {folder}")
        entry.update({"size": size, "sha256": digest})
    marker["verified"] = True
    _write_marker(folder, marker)
    return folder


def _folder_size(folder: str) -> int:
    total = 0
    for root, _dirs, names in os.walk(folder):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _read_marker(folder: str) -> Optional[dict]:
    try:
        with open(os.path.join(folder, MARKER_NAME), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("kind") == MARKER_KIND else None


def list_backups(now: Optional[datetime] = None) -> List[dict]:
    """Le copie fatte da questo comando che sono ancora in DATA_DIR."""
    now = now or datetime.utcnow()
    out = []
    try:
        names = sorted(os.listdir(config.DATA_DIR))
    except OSError:
        return out
    for name in names:
        folder = os.path.join(config.DATA_DIR, name)
        if not name.startswith(BACKUP_PREFIX) or not os.path.isdir(folder):
            continue
        marker = _read_marker(folder)
        if marker is None:
            continue
        try:
            created = datetime.fromisoformat(marker.get("created_at") or "")
        except ValueError:
            created = datetime.utcfromtimestamp(os.path.getmtime(folder))
        out.append({"name": name, "path": folder, "library": marker.get("library"),
                    "created_at": created, "age_days": (now - created).total_seconds() / 86400,
                    "size": _folder_size(folder), "files": len(marker.get("files") or []),
                    "verified": bool(marker.get("verified"))})
    return out


def stale_backups(days: float = STALE_DAYS, now: Optional[datetime] = None) -> List[dict]:
    return [b for b in list_backups(now) if b["age_days"] > days]


def warn_about_stale_backups() -> None:
    """All'avvio del server (main.py): una riga di avviso per copia vecchia."""
    for b in stale_backups():
        log_message("warning", "metadata",
                    f"The backup of the original EPUBs '{b['name']}' is {int(b['age_days'])} days old "
                    f"({b['size'] // (1024 * 1024)} MB): once the alignment is checked, delete it with "
                    f"the align_libraries command (option shown by its --help) and the name {b['name']}")


def delete_backup(name: str) -> str:
    """
    Toglie una copia fatta da questo comando. Solleva ValueError, senza
    toccare niente, se `name` non e' una cartella diretta di DATA_DIR col
    nome giusto e col file segno dentro.
    """
    data_dir = os.path.realpath(config.DATA_DIR)
    folder = os.path.realpath(name if os.path.isabs(name) else os.path.join(data_dir, name))
    if os.path.dirname(folder) != data_dir:
        raise ValueError(f"'{name}' is not a folder directly inside {data_dir}")
    if not os.path.basename(folder).startswith(BACKUP_PREFIX) or not os.path.isdir(folder) \
            or os.path.islink(folder):
        raise ValueError(f"'{name}' is not a backup folder made by this command")
    if _read_marker(folder) is None:
        raise ValueError(f"'{name}' has no {MARKER_NAME} marker: not a backup made by this command, "
                         f"not deleted")
    shutil.rmtree(folder)
    return folder


# ── L'attesa del server ──────────────────────────────────────────────────

def wait_for_queue(library: str, book_ids, *, poll: float = POLL_SECONDS,
                   stall_seconds: float = DEFAULT_STALL_MINUTES * 60,
                   out: Callable[[str], None] = print, sleep: Callable[[float], None] = time.sleep,
                   clock: Callable[[], float] = time.monotonic) -> dict:
    """
    Guarda la coda finche' le righe di questi libri non sono sparite (o
    restano solo quelle arrivate al massimo dei tentativi), stampando
    l'avanzamento. Si ferma dopo `stall_seconds` senza progressi.
    """
    ids = {int(b) for b in book_ids}
    total = len(ids)
    last_left, last_change = None, clock()
    while True:
        rows = [r for r in epub_aligner.pending(library) if r["calibre_book_id"] in ids]
        active = [r for r in rows if r["attempts"] < epub_aligner.MAX_ATTEMPTS]
        given_up = [r for r in rows if r["attempts"] >= epub_aligner.MAX_ATTEMPTS]
        left = len(active)
        if left != last_left:
            retrying = sum(1 for r in active if r["attempts"])
            out(f"      fatti {total - len(rows)} di {total}, in coda {left}"
                + (f" (di cui {retrying} da ritentare)" if retrying else ""))
            last_left, last_change = left, clock()
        if left == 0:
            return {"done": total - len(rows), "given_up": given_up, "stalled": False}
        if clock() - last_change > stall_seconds:
            return {"done": total - len(rows), "given_up": given_up, "stalled": True, "left": left}
        sleep(poll)


# ── Il comando ───────────────────────────────────────────────────────────

def _mb(n: int) -> str:
    return f"{n / (1024 * 1024):.1f} MB"


def print_survey(s: dict, out=print) -> None:
    scan, dev = s["scan"], s["devices"]
    out(f"  Biblioteca «{s['library']}»")
    out(f"    EPUB guardati: {scan['checked']}")
    out(f"    da riscrivere: {scan['differing']}   (gia' allineati: {scan['aligned']}, "
        f"protetti DRM/firmati: {scan['protected']}, illeggibili: {scan['unreadable']})")
    conflicts = scan.get("isbn_conflicts") or []
    if conflicts:
        # A1-g (Paolo 01/12/2026): l'ISBN non si scrive, si guarda a mano.
        out(f"    ISBN diversi fra scheda e file, tutti e due validi (non si scrivono, da guardare): "
            f"{len(conflicts)}")
        for c in conflicts:
            out(f"      {c['book_id']}  {c['title'][:60]}  scheda {c['catalog']}  file {c['file']}")
    if not dev["copies"]:
        out("    copie sui lettori dei libri da riscrivere: nessuna")
        return
    out(f"    copie sui lettori dei libri da riscrivere: {dev['copies']}")
    out(f"      conflitti con i lettori: {dev['conflicts']}"
        + (f" (di cui gia' aperti: {dev['already_open']})" if dev["already_open"] else ""))
    out(f"        sovrascrivibili tenendo note e posizione: {dev['overwritable']}"
        + (f", di cui {dev['overwritable_needs_plugin']} solo dopo l'aggiornamento del plugin al 1.0.6"
           if dev["overwritable_needs_plugin"] else ""))
    out(f"        non sovrascrivibili (capitoli diversi): {dev['different']}")
    out(f"        da verificare (capitoli della copia sconosciuti): {dev['unknown']}")
    if dev["no_hash"]:
        out(f"      copie di cui il server non conosce l'impronta (nessun conflitto): {dev['no_hash']}")


def recommended_order(surveys: List[dict]) -> List[str]:
    """Prima le biblioteche senza copie sui lettori, poi per numero di copie."""
    return [s["library"] for s in sorted(surveys, key=lambda s: (s["devices"]["copies"], s["library"]))]


def print_backups(out=print) -> None:
    backups = list_backups()
    if not backups:
        return
    out()
    out(f"    COPIE DEGLI ORIGINALI ancora presenti ({len(backups)}): vanno tolte quando "
        f"l'allineamento e' controllato")
    for b in backups:
        out(f"      {b['name']}  {_mb(b['size'])}, {b['files']} file, {b['age_days']:.0f} giorni"
            + ("" if b["verified"] else "  (VERIFICA NON FINITA)"))
    out("      per toglierne una:  --elimina-copia <cartella>")


def main(argv=None, out=print) -> int:
    pezzi = argparse.ArgumentParser(
        prog="python3 -m backend.app.align_libraries",
        description="Scrive nei file EPUB i metadati che sono in metadata.db, biblioteca per "
                    "biblioteca. Senza --conferma dice solo cosa farebbe.")
    pezzi.add_argument("--library", metavar="NOME", help="Solo questa biblioteca (nome di cartella).")
    pezzi.add_argument("--conferma", action="store_true",
                       help="Copia gli originali, li verifica e accoda i libri al server.")
    pezzi.add_argument("--non-aspettare", action="store_true",
                       help="Con --conferma: accoda ed esce, senza aspettare che il server finisca.")
    pezzi.add_argument("--attesa-massima", type=float, default=DEFAULT_STALL_MINUTES, metavar="MINUTI",
                       help="Dopo quanti minuti senza progressi si smette di aspettare (default 15).")
    pezzi.add_argument("--elimina-copia", metavar="CARTELLA",
                       help="Toglie una copia degli originali fatta da questo comando.")
    scelte = pezzi.parse_args(argv)

    out()
    if scelte.elimina_copia:
        try:
            folder = delete_backup(scelte.elimina_copia)
        except ValueError as e:
            out(f"    RIFIUTATO: {e}\n")
            return 2
        log_message("info", "metadata", f"Backup of the original EPUBs deleted: {folder}")
        out(f"    tolta: {folder}")
        print_backups(out)
        out()
        return 0

    db = database.SessionLocal()
    try:
        names = library_names(db)
        if scelte.library:
            if scelte.library not in names:
                out(f"    La biblioteca '{scelte.library}' non c'e'. Ci sono: {', '.join(names) or 'nessuna'}\n")
                return 2
            names = [scelte.library]
        surveys = []
        for name in names:
            try:
                surveys.append(survey(db, name))
            except Exception as e:
                out(f"  SALTATA la biblioteca '{name}': non si apre ({e})")
    finally:
        db.close()

    for s in surveys:
        print_survey(s, out)
        out()
    if len(surveys) > 1:
        out(f"    ordine consigliato (prima quelle senza copie sui lettori): "
            f"{', '.join(recommended_order(surveys))}")

    if not scelte.conferma:
        print_backups(out)
        out()
        out("    Giro a vuoto: non e' stato scritto niente.")
        out("    Per farlo davvero:  --library <nome> --conferma\n")
        return 0

    by_name = {s["library"]: s for s in surveys}
    exit_code = 0
    for name in recommended_order(surveys):
        s = by_name[name]
        if not s["books"]:
            out(f"    «{name}»: niente da riscrivere.")
            continue
        out(f"    «{name}»: copia degli originali di {len(s['books'])} EPUB...")
        try:
            folder = make_backup(name, s["library_path"], s["books"])
        except (BackupError, OSError) as e:
            out(f"    FERMO: {e}")
            out("    Non e' stato accodato niente.\n")
            print_backups(out)
            return 1
        out(f"      copia verificata: {folder}")
        enqueued = epub_aligner.enqueue(name, list(s["books"]))
        log_message("info", "metadata",
                    f"EPUB alignment of library '{name}' requested from the command line: {enqueued} books "
                    f"queued, originals backed up in {folder}")
        out(f"      accodati: {enqueued}. A riscriverli e' il server (si sveglia entro "
            f"{int(epub_aligner.IDLE_WAKE_SECONDS // 60)} minuti).")
        if scelte.non_aspettare:
            continue
        result = wait_for_queue(name, s["books"], stall_seconds=scelte.attesa_massima * 60, out=out)
        if result["stalled"]:
            out(f"      NESSUN PROGRESSO da {scelte.attesa_massima:g} minuti: il server gira? "
                f"Le {result['left']} righe restano in coda e le fara' lui.")
            exit_code = 1
        for row in result["given_up"]:
            out(f"      NON scritto {name}/{row['calibre_book_id']} dopo {row['attempts']} tentativi: "
                f"{row['last_error']}")
            exit_code = 1
    print_backups(out)
    out()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
