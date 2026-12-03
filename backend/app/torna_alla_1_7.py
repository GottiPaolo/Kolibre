"""
Tornare dalla 2.0 alla 1.7: rimette al loro posto i metadata.db.

    python3 -m backend.app.torna_alla_1_7 --dati /data
    python3 -m backend.app.torna_alla_1_7 --dati /data --conferma

Si lancia a server SPENTO, prima di rimettere l'immagine della 1.7: il
comando non lo spegne da se', e con il backend acceso lavorerebbe sugli
stessi dati del server vivo. Con docker compose, nella cartella
dell'istanza:

    docker compose down
    docker compose run --rm backend python3 -m backend.app.torna_alla_1_7 --dati /data
    docker compose run --rm backend python3 -m backend.app.torna_alla_1_7 --dati /data --conferma

Senza `--conferma` dice soltanto che cosa farebbe e che cosa si perde.

**Da zero.** La migrazione 24 della 2.0 porta il catalogo dai metadata.db di
Calibre ad app.db, e mette da parte ogni metadata.db col nome
`metadata.db.kolibre-1.7`. Da quel momento il catalogo vive in app.db. La
1.7 invece legge i metadata.db. Per tornare indietro:

1. ogni `metadata.db.kolibre-1.7` torna `metadata.db`;
2. il contatore dei numeri dei libri di Calibre (`sqlite_sequence`) sale al
   numero piu' alto che la 2.0 ha dato in quella biblioteca. Senza, il primo
   libro aggiunto con la 1.7 riprenderebbe un numero gia' dato dalla 2.0, ed
   erediterebbe le sessioni e le note scritte con quel numero;
3. il percorso e i nomi dei file tornano quelli VERI: una modifica di
   titolo o autore fatta con la 2.0 ha spostato la cartella del libro su
   disco, e il metadata.db del giorno della migrazione indicherebbe una
   cartella che non c'e' piu'. Si scrivono nel metadata.db il percorso e i
   nomi che ha il catalogo (il titolo modificato invece si perde: la 1.7
   mostrera' la cartella «fuori posto», e la riparazione dei percorsi la
   rimette in ordine);
4. il rapporto dice che cosa si perde: i metadata.db sono quelli del giorno
   della migrazione, quindi i libri aggiunti con la 2.0 e le schede
   modificate dopo non ci sono. I file dei libri aggiunti restano su disco:
   «Rescan the library» della 1.7 (Impostazioni, sul server: `library_scanner`)
   li ritrova. Non «Initialize library», che sta sul lettore: errore
   corretto il 03/12/2026. Lo scanner salta le cartelle che cominciano col
   punto, quindi anche `.kolibre-in-cancellazione/` del cestino dei libri.

5. le schede degli autori (Wikipedia e Wikidata) tornano quelle della
   copia `prima-della-2.0-…` fatta dalla migrazione 24. Il blocco C4 di F3
   ha ricostruito `author_metadata` e `author_bios` legandole all'autore
   del catalogo (`author_id`) al posto del nome scritto (`author_name`):
   la 1.7 cerca le schede per nome, e senza questo passo le pagine degli
   autori non funzionerebbero. Le schede scaricate o modificate con la 2.0
   si perdono (il rapporto le conta); le foto su disco non si toccano, e
   le schede della copia le ritrovano per nome di file.

Il resto di app.db non si tocca: le sessioni, le note e le impronte usano
ancora i numeri della 1.x (fino al cambio dell'id), e la 1.7 le legge. Le
tabelle del catalogo restano dentro, e la 1.7 le ignora. La 1.7 vede anche
che lo schema e' piu' nuovo di lei e lo lascia stare (lo scrive nel
registro).

**E' un debito** (piano tecnico, sezione 14): questo comando esiste solo per
il passaggio dalla 1.7, e si toglie nella 2.1.

Questo comando vale finche' la 2.0 non ha cambiato i numeri dei libri
(il cambio dell'id, fasi F3+F4, migrazione 30): dopo, il ritorno ha bisogno
di altro — la procedura personale, che riparte dalla copia di app.db fatta
dalla 30 prima di toccare niente (`prima-del-cambio-id-…`) — e il comando si
rifiuta per primo, prima di leggere qualunque altra cosa: dopo la 30 non ci
sono piu' nemmeno le tabelle della traduzione che legge `piano`.
"""

import argparse
import glob
import os
import sqlite3
import sys

SET_ASIDE = "metadata.db.kolibre-1.7"
# Le tabelle delle schede degli autori, nell'ordine in cui si ricreano
# (le biografie puntano alla scheda).
AUTHOR_CARD_TABLES = ("author_metadata", "author_bios")


def _colonne(conn, tabella: str, schema: str = "main") -> set:
    return {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info({tabella})")}


def _copia_delle_schede(dati: str):
    """
    L'app.db della copia `prima-della-2.0-…` con le schede ancora per nome
    (`author_name`), la piu' recente. None se non c'e'.
    """
    for candidata in sorted(glob.glob(os.path.join(dati, "prima-della-2.0-*", "app.db")), reverse=True):
        c = sqlite3.connect(f"file:{candidata}?immutable=1", uri=True)
        try:
            if "author_name" in _colonne(c, "author_metadata"):
                return candidata
        except sqlite3.Error:
            pass
        finally:
            c.close()
    return None


#: Il rifiuto dopo il cambio dell'id (in inglese: arriva a chi lo lancia).
DOPO_IL_CAMBIO_ID = (
    "The book ids of this data have already been changed (Kolibre 2.0, migration 30): "
    "this command cannot take it back to 1.7. The return to 1.7 after the book-id change "
    "needs the personal procedure (it starts from the copy of app.db that migration 30 "
    "made before changing anything), "
    "not this command. Nothing changed."
)


def numeri_cambiati(dati: str) -> bool:
    """
    Se la 2.0 ha gia' cambiato gli id dei libri (migrazione 30). Si
    riconosce dalla colonna che le sessioni prendono verso il libro del
    catalogo, non da un numero di migrazione: i numeri dipendono dall'ordine
    dei blocchi. Legge soltanto lo schema, e funziona anche dove la 30 ha gia'
    tolto le tabelle della traduzione.
    """
    app = sqlite3.connect(f"file:{os.path.join(dati, 'app.db')}?mode=ro", uri=True)
    try:
        return "book_id" in {r[1] for r in app.execute("PRAGMA table_info(reading_sessions)")}
    finally:
        app.close()


def piano(dati: str) -> dict:
    app_db = os.path.join(dati, "app.db")
    app = sqlite3.connect(f"file:{app_db}?mode=ro", uri=True)
    try:
        versione = app.execute("SELECT version FROM schema_version").fetchone()[0]
        # Il cambio dell'id dei libri (F3+F4) si riconosce dalla colonna
        # che sessioni e note prendono verso il libro del catalogo, non da
        # un numero di migrazione: i numeri dipendono dall'ordine dei blocchi.
        numeri_cambiati = "book_id" in {r[1] for r in app.execute("PRAGMA table_info(reading_sessions)")}
        biblioteche = dict(app.execute("SELECT folder_name, id FROM libraries").fetchall())
        contatori = dict(app.execute("SELECT library_id, last_old_book_id FROM library_book_counters").fetchall())
        # Le schede degli autori: si rimettono solo se la 2.0 le ha legate
        # all'autore del catalogo (blocco C4 di F3).
        schede = None
        if "author_id" in _colonne(app, "author_metadata"):
            copia = _copia_delle_schede(dati)
            schede = {"copia": copia,
                      "ora": app.execute("SELECT COUNT(*) FROM author_metadata").fetchone()[0],
                      "nella_copia": None}
            if copia:
                c = sqlite3.connect(f"file:{copia}?immutable=1", uri=True)
                schede["nella_copia"] = c.execute("SELECT COUNT(*) FROM author_metadata").fetchone()[0]
                c.close()
        voci = []
        for messo in sorted(glob.glob(os.path.join(dati, "libraries", "*", SET_ASIDE))):
            cartella = os.path.basename(os.path.dirname(messo))
            lib_id = biblioteche.get(cartella)
            cal = sqlite3.connect(f"file:{messo}?immutable=1", uri=True)
            nel_file = {r[0]: r[1] for r in cal.execute("SELECT id, last_modified FROM books")}
            percorsi_file = {r[0]: r[1] for r in cal.execute("SELECT id, path FROM books")}
            nomi_file = {(r[0], r[1].upper()): r[2] for r in cal.execute("SELECT book, format, name FROM data")}
            seq = (cal.execute("SELECT seq FROM sqlite_sequence WHERE name = 'books'").fetchone() or [0])[0]
            cal.close()
            aggiunti, modificati, spostati = [], [], []
            if lib_id is not None:
                for old_id, percorso in app.execute(
                    "SELECT o.old_book_id, b.path FROM books b JOIN old_book_addresses o ON o.book_id = b.id "
                    "WHERE b.library_id = ?", (lib_id,)
                ):
                    if old_id in percorsi_file:
                        file_veri = {fmt: nome for fmt, nome in app.execute(
                            "SELECT f.format, f.file_name FROM book_files f JOIN old_book_addresses o "
                            "ON o.book_id = f.book_id WHERE o.library_id = ? AND o.old_book_id = ?",
                            (lib_id, old_id))}
                        cambiati = {fmt: nome for fmt, nome in file_veri.items()
                                    if nomi_file.get((old_id, fmt.upper())) not in (None, nome)}
                        if percorso != percorsi_file[old_id] or cambiati:
                            spostati.append((old_id, percorso, cambiati))
                for old_id, titolo, modificato in app.execute(
                    "SELECT o.old_book_id, b.title, b.modified_at FROM books b "
                    "JOIN old_book_addresses o ON o.book_id = b.id WHERE b.library_id = ?", (lib_id,)
                ):
                    if old_id not in nel_file:
                        aggiunti.append((old_id, titolo))
                    elif str(modificato or "")[:19] > str(nel_file[old_id] or "")[:19].replace("T", " "):
                        modificati.append((old_id, titolo))
            voci.append({
                "library_id": lib_id, "file": messo,
                "sequenza_calibre": seq, "contatore_2_0": contatori.get(lib_id, 0),
                "aggiunti": sorted(aggiunti), "modificati": sorted(modificati), "spostati": spostati,
            })
    finally:
        app.close()
    return {"versione": versione, "numeri_cambiati": numeri_cambiati, "biblioteche": voci,
            "schede": schede, "app_db": app_db}


def rimetti_le_schede(app_db: str, copia: str) -> None:
    """
    Sostituisce in app.db le tabelle delle schede degli autori con quelle
    della copia: stessa struttura (le istruzioni CREATE della copia, indici
    compresi) e stesse righe. Una transazione sola.
    """
    c = sqlite3.connect(f"file:{app_db}", uri=True, isolation_level=None)
    try:
        c.execute("ATTACH DATABASE ? AS prima", (f"file:{copia}?mode=ro",))
        oggetti = c.execute(
            "SELECT type, tbl_name, sql FROM prima.sqlite_master "
            "WHERE tbl_name IN (?, ?) AND sql IS NOT NULL", AUTHOR_CARD_TABLES).fetchall()
        tabelle = [t for t in AUTHOR_CARD_TABLES
                   if any(tipo == "table" and nome == t for tipo, nome, _ in oggetti)]
        c.execute("BEGIN")
        try:
            for t in reversed(AUTHOR_CARD_TABLES):
                c.execute(f"DROP TABLE IF EXISTS main.{t}")
            for t in tabelle:
                c.execute(next(sql for tipo, nome, sql in oggetti if tipo == "table" and nome == t))
                c.execute(f"INSERT INTO main.{t} SELECT * FROM prima.{t}")
            for tipo, _, sql in oggetti:
                if tipo != "table":
                    c.execute(sql)
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    finally:
        c.close()


def applica(p: dict) -> None:
    for v in p["biblioteche"]:
        cartella = os.path.dirname(v["file"])
        destinazione = os.path.join(cartella, "metadata.db")
        if os.path.exists(destinazione):
            raise RuntimeError(f"{destinazione} already exists: refusing to overwrite it")
        for coda in ("", "-wal", "-shm"):
            if os.path.exists(v["file"] + coda):
                os.replace(v["file"] + coda, destinazione + coda)
        nuovo = max(v["sequenza_calibre"], v["contatore_2_0"])
        c = sqlite3.connect(destinazione)
        # Le funzioni SQL di Calibre: i trigger di books le chiamano anche
        # su un UPDATE del solo percorso.
        from .calibre.functions import register_calibre_functions
        register_calibre_functions(c)
        with c:
            if nuovo > v["sequenza_calibre"]:
                if c.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'books'", (nuovo,)).rowcount == 0:
                    c.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('books', ?)", (nuovo,))
            for old_id, percorso, file_cambiati in v["spostati"]:
                c.execute("UPDATE books SET path = ? WHERE id = ?", (percorso, old_id))
                for fmt, nome in file_cambiati.items():
                    c.execute("UPDATE data SET name = ? WHERE book = ? AND upper(format) = ?",
                              (nome, old_id, fmt.upper()))
        c.close()
    if p["schede"] and p["schede"]["copia"]:
        rimetti_le_schede(p["app_db"], p["schede"]["copia"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Put the Calibre metadata.db files back, to run Kolibre 1.7 again.")
    ap.add_argument("--dati", required=True, help="the data folder (with the server stopped)")
    ap.add_argument("--conferma", action="store_true", help="actually do it (without: only report)")
    args = ap.parse_args(argv)

    if numeri_cambiati(os.path.abspath(args.dati)):
        print(DOPO_IL_CAMBIO_ID, file=sys.stderr)
        return 1
    p = piano(os.path.abspath(args.dati))
    if p["numeri_cambiati"]:
        print(DOPO_IL_CAMBIO_ID, file=sys.stderr)
        return 1
    if p["schede"] and not p["schede"]["copia"]:
        print("The author cards point to the 2.0 catalog authors, and no prima-della-2.0 copy "
              "with the old cards was found: 1.7 could not show the author pages. Nothing changed.",
              file=sys.stderr)
        return 1
    if not p["biblioteche"]:
        print("No metadata.db.kolibre-1.7 found: nothing to put back.")
        return 0
    for v in p["biblioteche"]:
        print(f"library {v['library_id']}: Calibre counter {v['sequenza_calibre']} -> "
              f"{max(v['sequenza_calibre'], v['contatore_2_0'])}; "
              f"{len(v['aggiunti'])} books added with 2.0 will be missing, "
              f"{len(v['modificati'])} books edited with 2.0 go back to their old metadata, "
              f"{len(v['spostati'])} books keep the folder and file names they have on disk now")
        for old_id, titolo in v["aggiunti"]:
            print(f"    added    {old_id}  {titolo}")
        for old_id, titolo in v["modificati"]:
            print(f"    edited   {old_id}  {titolo}")
    if p["schede"]:
        print(f"author cards: {p['schede']['ora']} now, {p['schede']['nella_copia']} back from "
              f"{os.path.basename(os.path.dirname(p['schede']['copia']))}; cards fetched or edited "
              f"with 2.0 will be missing (photos on disk stay)")
    if not args.conferma:
        print("\nNothing changed. Run again with --conferma to put the metadata.db files back.")
        return 0
    applica(p)
    print("\nDone. Start Kolibre 1.7; then run «Rescan the library» (Settings) on each library to find the added books' files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
