"""
**Dalla 2.0 non vale piu'** (Kolibre 2.0, fine di F2). Questo comando
legge e scrive il `metadata.db` di ogni biblioteca; con il catalogo in
app.db quel file non e' piu' quello che il server legge (la migrazione 24
l'ha gia' copiato nel catalogo e messo da parte), e correggerlo non
cambierebbe niente di quello che il server mostra. Resta qui come registro
di che cosa e' stato fatto e perche'; lanciato, si ferma subito e lo dice.
(Durante F2 si fermava solo con l'interruttore `KOLIBRE_CATALOG=app`
acceso; l'interruttore e' stato tolto alla fine della fase.)

Le copertine rimaste dentro l'EPUB perche' il loro href era codificato, o
perche' l'OPF era scritto in forma insolita.

    docker compose exec backend python3 -m backend.app.recover_epub_covers
    docker compose exec backend python3 -m backend.app.recover_epub_covers --conferma

**Senza `--conferma` non scrive niente**: elenca i libri colpiti, li conta e
si ferma. Il primo giro lo si legge, il secondo lo si fa.

────────────────────────────────────────────────────────────────────────────
DA ZERO: CHE PROBLEMA RISOLVE
────────────────────────────────────────────────────────────────────────────

Quando un EPUB entra in Kolibre dalla cartella di ingest, la copertina si
prende da dentro il file (`metadata_parser.parse_epub_metadata`): l'OPF dice
quale immagine e' la copertina con un **href**, e l'href si apre nello zip.
Ma gli href di un EPUB sono URL: un'immagine che nello zip si chiama
`copertina (1).jpg` compare nell'OPF come `copertina%20%281%29.jpg`. Fino al
26/11/2026 l'href si usava cosi' com'era, la lettura non trovava il file e il
libro entrava **senza copertina**, in silenzio: in griglia la copertina
generata (`cover_builder`), che non e' un dato ma un ripiego visivo.

Lo stesso difetto aveva fatto contare 1 pagina a «Intelligenza e
pregiudizio» (commit 42b6404); corretto per la copertina con
`services/epub_paths.py`. I libri nuovi entrano giusti. Questo comando
ripara quelli gia' entrati.

────────────────────────────────────────────────────────────────────────────
CHI E' COLPITO, E CHI NO
────────────────────────────────────────────────────────────────────────────

Un libro si tocca solo se valgono **tutte** queste cose:

  * **non ha una copertina vera**: in Calibre `has_cover` e' spento, o
    `cover.jpg` nella sua cartella non c'e' (e' la stessa domanda che fa
    `CalibreLibrary.get_cover_path`, cioe' quella che decide se il sito
    serve la copertina vera o quella generata). **Un libro con la sua
    copertina non si tocca mai**, anche se il suo EPUB ne ha un'altra: puo'
    averla messa qualcuno a mano, o un recupero di metadati;
  * ha un EPUB, e l'OPF indica una copertina con un `%` nell'href;
  * il codice di prima **non** la trovava (l'href grezzo nello zip non
    c'e') e quello di adesso **si'**: e' esattamente il difetto, non un
    libro senza copertina per altre ragioni.

**Il secondo difetto** (30/11/2026, libro 1302 di «libreria»): l'OPF
dichiara il prefisso `opf:` ma scrive `<manifest>` e `<item>` senza, cioe'
fuori dal namespace OPF (vedi services/opf_xml.py). Il codice di prima
cercava `.//opf:manifest/opf:item` e non trovava la voce della copertina;
quello di adesso guarda solo il nome dell'elemento. Un libro e' colpito da
questo se, oltre a non avere una copertina vera: l'OPF e' in forma
insolita, la voce della copertina NON sta nel namespace OPF (il codice di
prima non la vedeva), e il file della copertina nello zip c'e'.

────────────────────────────────────────────────────────────────────────────
COME SCRIVE
────────────────────────────────────────────────────────────────────────────

**Con le stesse funzioni dell'importazione**: i byte dell'immagine da
`parse_epub_metadata`, e la scrittura con `CalibreLibrary.set_cover`, che
salva `cover.jpg` nella cartella del libro e accende `has_cover` (e' quello
che fa l'operazione `set_cover` della coda di scrittura quando si conferma
un libro in ingest).

**Una copia di metadata.db prima di scrivere**, per ogni biblioteca in cui
c'e' qualcosa da fare, con l'API di backup di SQLite invece di `cp`: il
database e' in WAL e una copia del file fatta mentre il server gira puo'
essere a meta'. La copia sta accanto all'originale, col giorno nel nome.

Il comando scrive **fuori dalla coda di scrittura del server** (che vive
nel suo processo): ogni scrittura e' una transazione breve, con l'attesa di
30 s che ogni connessione a metadata.db ha gia'. L'elenco dei libri che il
server tiene in memoria si rinfresca da se' alla scadenza.

**Idempotente**: dopo la scrittura il libro ha la sua copertina vera, quindi
un secondo giro non lo trova piu'.
"""

import argparse
import base64
import os
import sqlite3
import sys
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime


def _prepara_i_percorsi() -> None:
    qui = os.path.dirname(os.path.abspath(__file__))
    radice = os.path.dirname(os.path.dirname(qui))
    if radice not in sys.path:
        sys.path.insert(0, radice)


if __package__ in (None, ""):
    _prepara_i_percorsi()
    from backend.app import config, database, models            # noqa: E402
    from backend.app.calibre.library import CALIBRE_DOOR        # noqa: E402
    from backend.app.logging_utils import log_message           # noqa: E402
    from backend.app.services import metadata_parser            # noqa: E402
    from backend.app.services.epub_paths import find_in_zip     # noqa: E402
    from backend.app.services.opf_xml import OPF_URI, unusual_opf_form  # noqa: E402
else:
    from . import config, database, models
    from .calibre.library import CALIBRE_DOOR
    from .logging_utils import log_message
    from .services import metadata_parser
    from .services.epub_paths import find_in_zip
    from .services.opf_xml import OPF_URI, unusual_opf_form

# Il comando lavora sul metadata.db di ogni biblioteca, sempre: `collect` e
# `write_covers` devono aprire la porta di Calibre, non quella del catalogo.
# E' main() che si ferma; le due funzioni restano provabili.
CalibreLibrary = CALIBRE_DOOR


def encoded_cover_href(epub_path: str):
    """
    L'href della copertina se questo EPUB e' colpito dal difetto, o None.

    Colpito vuol dire: href con `%`, il nome grezzo nello zip non c'e' (il
    codice di prima falliva) e quello decodificato si' (il codice di adesso
    la trova). Un EPUB illeggibile non e' colpito: non si scrive su un
    dubbio.
    """
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            opf_path = metadata_parser.find_opf_path(z)
            if not opf_path:
                return None
            href = metadata_parser.find_cover_href(ET.fromstring(z.read(opf_path)))
            if not href or "%" not in href:
                return None
            opf_dir = os.path.dirname(opf_path)
            # Il percorso esattamente come lo costruiva il codice di prima.
            old_path = os.path.normpath(os.path.join(opf_dir, href)).replace("\\", "/")
            try:
                z.getinfo(old_path)
                return None   # la trovava gia': non e' questo il difetto
            except KeyError:
                pass
            return href if find_in_zip(z, opf_dir, href) else None
    except Exception:
        return None


def unusual_opf_cover_href(epub_path: str):
    """
    L'href della copertina se questo EPUB e' colpito dal secondo difetto
    (OPF in forma insolita), o None. Come sopra, un EPUB illeggibile non e'
    colpito.
    """
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            opf_path = metadata_parser.find_opf_path(z)
            if not opf_path:
                return None
            raw = z.read(opf_path)
            root = ET.fromstring(raw)
            if unusual_opf_form(root, raw) is None:
                return None
            href = metadata_parser.find_cover_href(root)
            if not href:
                return None
            # Il codice di prima vedeva solo le voci nel namespace OPF: se la
            # voce della copertina c'e' li', la trovava gia'.
            if any(item.get("href") == href for item in root.iter(f"{{{OPF_URI}}}item")):
                return None
            return href if find_in_zip(z, os.path.dirname(opf_path), href) else None
    except Exception:
        return None


def collect(db) -> dict:
    """
    Che cosa c'e' da fare, senza fare niente. Lo usano il giro a vuoto e
    quello vero, cosi' quello che si legge e quello che si fa coincidono.
    """
    hits, unreadable = [], []
    examined = with_cover = 0
    for row in db.query(models.LiveLibrary).order_by(models.LiveLibrary.folder_name).all():
        path = row.path or config.library_path(row.folder_name)
        try:
            lib = CalibreLibrary(path)
            books = lib.list_books()
        except Exception as e:
            # Qui non si cancella niente: una biblioteca che non si apre si
            # salta e si dichiara, le altre si riparano lo stesso.
            unreadable.append((row.folder_name, str(e)))
            continue
        for book in books:
            if "EPUB" not in (book.get("formats") or []):
                continue
            examined += 1
            if lib.get_cover_path(book["id"]):
                with_cover += 1
                continue
            epub_path = lib.get_format_file_path(book["id"], "EPUB")
            if not epub_path:
                continue
            href, reason = encoded_cover_href(epub_path), "encoded href"
            if not href:
                href, reason = unusual_opf_cover_href(epub_path), "unusual OPF"
            if href:
                hits.append({"library": row.folder_name, "library_path": path,
                             "book_id": book["id"], "title": book.get("title") or "",
                             "epub_path": epub_path, "href": href, "reason": reason})
    return {"hits": hits, "unreadable": unreadable,
            "examined": examined, "with_cover": with_cover}


def backup_metadata_db(library_path: str) -> str:
    """Copia coerente di metadata.db con l'API di backup di sqlite (non `cp`:
    il database e' in WAL)."""
    source = os.path.join(library_path, "metadata.db")
    target = f"{source}.prima-delle-copertine-{datetime.utcnow():%Y%m%d-%H%M%S}"
    con_source = sqlite3.connect(source)
    try:
        con_target = sqlite3.connect(target)
        try:
            con_source.backup(con_target)
        finally:
            con_target.close()
    finally:
        con_source.close()
    return target


def write_covers(hits: list) -> tuple:
    """La scrittura vera. Torna (scritte, fallite)."""
    written, failed = 0, []
    for hit in hits:
        meta = metadata_parser.parse_epub_metadata(hit["epub_path"])
        cover_bytes = meta.get("cover_bytes")
        if not cover_bytes:
            failed.append((hit, "the cover could not be read from the EPUB"))
            continue
        try:
            CalibreLibrary(hit["library_path"]).set_cover(
                hit["book_id"], base64.b64encode(cover_bytes).decode("ascii"))
            written += 1
        except Exception as e:
            failed.append((hit, str(e)))
    return written, failed


def main(argv=None) -> int:
    """Si ferma sempre (vedi la testa del modulo): con il catalogo in app.db
    questo comando lavorerebbe su un file che il server non legge piu'."""
    print("This one-off command works on each library's metadata.db, which the "
          "server no longer reads since Kolibre 2.0 (the catalog lives in "
          "app.db): nothing was done.")
    return 2


def run_on_metadata_dbs(argv=None) -> int:
    """
    Il comando com'era nella 1.x, sui metadata.db: resta come registro, e
    lo chiama solo la prova le_copertine_dagli_href_codificati (che
    costruisce le biblioteche con la porta di Calibre). `main` non ci
    arriva piu'.
    """
    pezzi = argparse.ArgumentParser(
        prog="python3 -m backend.app.recover_epub_covers",
        description="Rilegge dall'EPUB la copertina dei libri che sono "
                    "entrati senza perche' il suo href era codificato o "
                    "l'OPF era scritto in forma insolita.")
    pezzi.add_argument("--conferma", action="store_true",
                       help="Scrive le copertine. Senza, dice solo cosa farebbe.")
    scelte = pezzi.parse_args(argv)

    db = database.SessionLocal()
    try:
        raccolto = collect(db)
    finally:
        db.close()

    hits = raccolto["hits"]
    print()
    print(f"    EPUB esaminati: {raccolto['examined']}, "
          f"di cui con la loro copertina: {raccolto['with_cover']} (non si toccano)")
    for nome, errore in raccolto["unreadable"]:
        print(f"    SALTATA la biblioteca '{nome}': non si apre ({errore})")
    if not hits:
        print("    Nessun libro colpito. Niente da fare.\n")
        return 0

    print(f"    COLPITI: {len(hits)} libri senza copertina, con la copertina "
          f"dentro l'EPUB")
    for hit in hits:
        print(f"      {hit['library']}/{hit['book_id']}  {hit['title']}  "
              f"(href {hit['href']}, {hit['reason']})")

    if not scelte.conferma:
        print()
        print("    Giro a vuoto: non e' stato scritto niente.")
        print("    Per farlo davvero:  --conferma\n")
        return 0

    print()
    for library_path in sorted({h["library_path"] for h in hits}):
        print(f"    copia del database: {backup_metadata_db(library_path)}")
    written, failed = write_covers(hits)
    log_message("info", "covers",
                f"{written} cover(s) recovered from EPUBs with URL-encoded cover hrefs "
                "or an unusual OPF; "
                f"{len(failed)} failed.")
    print(f"    copertine scritte: {written}")
    for hit, motivo in failed:
        print(f"    NON scritta {hit['library']}/{hit['book_id']}: {motivo}")
    print()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
