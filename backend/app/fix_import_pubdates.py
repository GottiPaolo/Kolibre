"""
**Dalla 2.0 non vale piu'** (Kolibre 2.0, fine di F2). Questo comando
legge e scrive il `metadata.db` di ogni biblioteca; con il catalogo in
app.db quel file non e' piu' quello che il server legge (la migrazione 24
l'ha gia' copiato nel catalogo e messo da parte), e correggerlo non
cambierebbe niente di quello che il server mostra. Resta qui come registro
di che cosa e' stato fatto e perche'; lanciato, si ferma subito e lo dice.
(Durante F2 si fermava solo con l'interruttore `KOLIBRE_CATALOG=app`
acceso; l'interruttore e' stato tolto alla fine della fase.)

La data di pubblicazione della scheda, quando e' il giorno dell'importazione,
si corregge con quella che dice il file EPUB (A2, approvata il
30/11/2026).

    docker compose exec backend python3 -m backend.app.fix_import_pubdates
    docker compose exec backend python3 -m backend.app.fix_import_pubdates --conferma
    ... --library NOME   (solo quella biblioteca)

**Senza `--conferma` non scrive niente**: conta, mostra esempi e si ferma.

────────────────────────────────────────────────────────────────────────────
DA ZERO: CHE PROBLEMA RISOLVE
────────────────────────────────────────────────────────────────────────────

In una scheda di Calibre ci sono due date: quando il libro e' entrato in
biblioteca (`timestamp`, «Aggiunto») e quando e' stato pubblicato
(`pubdate`). Calibre, e chi importa come lui, quando la data di
pubblicazione non la sa ci mette il giorno dell'importazione. Sulle schede
di una biblioteca vera succede a migliaia di libri: in tutta una biblioteca ogni libro
risulta «pubblicato» nel settembre 2026. Spesso il file EPUB la data vera
ce l'ha (`<dc:date>` nell'OPF), ma non era mai stata letta.

Con A1-a quella data finta non si scrive piu' nel file. Questo comando fa
l'altra meta': la scheda prende la data del file.

────────────────────────────────────────────────────────────────────────────
CHI SI TOCCA
────────────────────────────────────────────────────────────────────────────

Un libro si corregge solo se valgono tutte queste cose:
  * ha un EPUB;
  * nella scheda la data di pubblicazione e' lo STESSO GIORNO di
    `timestamp` (nel fuso locale, opf_writer.catalog_pubdate: la regola di
    A1-a, la stessa del file), oppure e' un giorno finto di A1-d: di
    quest'anno e condiviso da piu' di 20 schede della biblioteca
    (01/12/2026);
  * il file ha una data, che non e' la «non definita» di Calibre e non e'
    anch'essa il giorno dell'importazione o un giorno finto.
Tutto il resto non si tocca: una scheda con una data vera resta com'e'
anche se il file dice altro (e' la scheda che vince, sempre).

**Come si scrive.** Il giorno del file si salva come lo salva Calibre: la
mezzanotte locale (KOLIBRE_TIMEZONE, predefinito Europe/Rome) in UTC, per
esempio il 9 marzo 2017 diventa «2017-03-08 23:00:00+00:00». Cosi' il
programma Calibre e Kolibre mostrano lo stesso giorno, e il confronto di
A1-b lo trova allineato al file: nessun EPUB si riscrive per questo.

**Fuori dalla coda di scrittura del server**, come recover_epub_covers: la
coda ha l'osservatore che accoda i libri da allineare, e qui non si vuole
riscrivere nessun file (il primo allineamento e' un'altra decisione, con
il suo comando). Ogni scrittura e' una transazione breve.

**Una copia di metadata.db prima di scrivere**, per ogni biblioteca in cui
c'e' qualcosa da fare, con l'API di backup di sqlite (il database e' in
WAL): accanto all'originale, col giorno nel nome.

**Idempotente**: dopo la scrittura la scheda ha una data che non e' piu'
il giorno dell'importazione, quindi un secondo giro non la trova.
"""

import argparse
import os
import random
import sqlite3
import sys
from datetime import date, datetime, timezone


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
    from backend.app.services import opf_writer                 # noqa: E402
else:
    from . import config, database, models
    from .calibre.library import CALIBRE_DOOR
    from .logging_utils import log_message
    from .services import opf_writer

# Il comando lavora sul metadata.db di ogni biblioteca, sempre: `survey` e
# `write_fixes` devono aprire la porta di Calibre, non quella del catalogo
# (che non ha `_connect` e non e' il file da correggere). E' main() che si
# ferma; le due funzioni restano provabili.
CalibreLibrary = CALIBRE_DOOR

FORMAT = "EPUB"


def calibre_value(day: date) -> str:
    """Il giorno come lo salva Calibre: la mezzanotte locale, in UTC.

    L'anno sempre a quattro cifre (A22, 01/12/2026): `strftime("%Y")` su
    Linux non riempie gli anni sotto il mille, e il 1000 di un libro e'
    diventato «999-12-31 23:10:04», che nessuno sa piu' rileggere. (Le
    ore strane vengono dall'ora solare locale che la libreria dei fusi usa
    per Roma prima del 1893: +0:49:56. Si rilegge giusto, nel fuso locale,
    come il giorno di partenza.) `isoformat` riempie sempre a quattro."""
    mezzanotte = datetime(day.year, day.month, day.day, tzinfo=opf_writer._local_zone())
    return mezzanotte.astimezone(timezone.utc).replace(microsecond=0).isoformat(sep=" ")


def survey(library_path: str) -> dict:
    """
    Che cosa c'e' da fare in una biblioteca, senza fare niente. Lo usano il
    giro a vuoto e quello vero.

    Torna `fixes` (book_id, titolo, data della scheda, giorno del file,
    valore da scrivere) e i conteggi: `checked` (EPUB guardati),
    `import_day` (schede con la data dell'importazione), `no_file_date`
    (di quelle, il file non ha una data utile: restano).
    """
    lib = CalibreLibrary(library_path)
    conn = lib._connect()
    try:
        dates = {r["id"]: (r["pubdate"], r["timestamp"])
                 for r in conn.execute("SELECT id, pubdate, timestamp FROM books")}
    finally:
        conn.close()
    # A1-d (01/12/2026): anche i giorni finti, di quest'anno e
    # condivisi da troppe schede, si correggono col file come il giorno
    # dell'importazione. Si contano prima di scrivere niente.
    fake_days = opf_writer.fake_pubdate_days(p for p, _ in dates.values())
    fixes = []
    checked = import_day = no_file_date = 0
    for book in lib.list_books():
        if FORMAT not in {(f or "").upper() for f in (book.get("formats") or [])}:
            continue
        pubdate, timestamp = dates.get(book["id"], (None, None))
        epub_path = lib.get_format_file_path(book["id"], FORMAT)
        if not epub_path:
            continue
        checked += 1
        if not pubdate or opf_writer._norm_date(pubdate) is None:
            continue
        if opf_writer.catalog_pubdate(pubdate, timestamp, fake_days) is not None:
            continue
        import_day += 1
        nel_file = (opf_writer.read_metadata(epub_path) or {}).get("pubdate")
        if (not isinstance(nel_file, date) or nel_file == opf_writer._norm_date(timestamp)
                or nel_file in fake_days):
            no_file_date += 1
            continue
        fixes.append({"book_id": book["id"], "title": book.get("title") or "",
                      "catalog": pubdate, "file_day": nel_file, "value": calibre_value(nel_file)})
    return {"checked": checked, "import_day": import_day, "no_file_date": no_file_date, "fixes": fixes}


def backup_metadata_db(library_path: str) -> str:
    source = os.path.join(library_path, "metadata.db")
    target = f"{source}.prima-delle-date-dal-file-{datetime.utcnow():%Y%m%d-%H%M%S}"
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


def write_fixes(library_path: str, fixes: list) -> tuple:
    """La scrittura vera. Torna (scritte, fallite)."""
    lib = CalibreLibrary(library_path)
    written, failed = 0, []
    for fix in fixes:
        try:
            lib.update_book(fix["book_id"], {"pubdate": fix["value"]})
            written += 1
        except Exception as e:
            failed.append((fix, str(e)))
    return written, failed


def main(argv=None, out=print) -> int:
    """Si ferma sempre (vedi la testa del modulo): con il catalogo in app.db
    questo comando lavorerebbe su un file che il server non legge piu'."""
    out("This one-off command works on each library's metadata.db, which the "
        "server no longer reads since Kolibre 2.0 (the catalog lives in "
        "app.db): nothing was done.")
    return 2


def run_on_metadata_dbs(argv=None, out=print) -> int:
    """
    Il comando com'era nella 1.x, sui metadata.db: resta come registro, e
    lo chiama solo la prova le_date_dell_importazione_dal_file (che
    costruisce le biblioteche con la porta di Calibre). `main` non ci
    arriva piu'.
    """
    pezzi = argparse.ArgumentParser(
        prog="python3 -m backend.app.fix_import_pubdates",
        description="Corregge la data di pubblicazione delle schede che hanno "
                    "il giorno dell'importazione, prendendola dal file EPUB.")
    pezzi.add_argument("--library", metavar="NOME", help="Solo questa biblioteca (nome di cartella).")
    pezzi.add_argument("--conferma", action="store_true",
                       help="Scrive le date. Senza, dice solo cosa farebbe.")
    pezzi.add_argument("--esempi", type=int, default=10, help="Quanti esempi mostrare (10).")
    scelte = pezzi.parse_args(argv)

    db = database.SessionLocal()
    try:
        names = [r.folder_name for r in db.query(models.LiveLibrary).order_by(models.LiveLibrary.folder_name).all()]
    finally:
        db.close()
    if scelte.library:
        if scelte.library not in names:
            out(f"    La biblioteca '{scelte.library}' non c'e'.")
            return 2
        names = [scelte.library]

    esito = 0
    random.seed(0)
    for name in names:
        library_path = config.library_path(name)
        try:
            s = survey(library_path)
        except Exception as e:
            out(f"\n    SALTATA la biblioteca '{name}': non si apre ({type(e).__name__})")
            continue
        fixes = s["fixes"]
        out(f"\n    {name}: EPUB guardati {s['checked']}, schede col giorno dell'importazione "
            f"o con un giorno finto {s['import_day']}, da correggere col file {len(fixes)}, "
            f"il file non ha una data utile {s['no_file_date']} (restano)")
        for fix in random.sample(fixes, min(scelte.esempi, len(fixes))):
            out(f"      {fix['book_id']}  {fix['title'][:60]}  scheda {str(fix['catalog'])[:10]} -> "
                f"{fix['file_day'].isoformat()}")
        if not fixes or not scelte.conferma:
            continue
        out(f"    copia del database: {backup_metadata_db(library_path)}")
        written, failed = write_fixes(library_path, fixes)
        log_message("info", "metadata",
                    f"Publication dates taken from the EPUB in library '{name}': "
                    f"{written} written, {len(failed)} failed")
        out(f"    date scritte: {written}")
        for fix, motivo in failed:
            out(f"    NON scritta {fix['book_id']}: {motivo}")
            esito = 1
    if not scelte.conferma:
        out("\n    Giro a vuoto: non e' stato scritto niente. Per farlo davvero:  --conferma\n")
    return esito


if __name__ == "__main__":
    raise SystemExit(main())
