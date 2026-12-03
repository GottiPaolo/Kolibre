"""
La migrazione a vuoto: gira su una copia dei database, mai sui dati veri.

    python3 -m backend.app.migra_a_vuoto --dati /data --rapporto rapporto.md
    python3 -m backend.app.migra_a_vuoto --dati /data --rapporto rapporto.md --tieni /tmp/prova

**A che cosa serve (piano della 2.0, fase F0, e sezione 10.3).** La 2.0
cambia il catalogo con tre migrazioni grandi (24, 25 e 26), automatiche
all'avvio. Prima di farle girare sui dati di qualcuno vanno provate decine
di volte su copie fresche, ciascuna con lo stesso rapporto: questo comando
e' quella prova. In F0 le migrazioni nuove non esistono ancora, quindi il
comando fa girare quelle di oggi (su una copia gia' al corrente non fanno
niente) e prepara tutto il resto: la copia, i controlli e i conteggi prima
e dopo, e la prova del nove.

**Che cosa copia.** Solo i database, che sono cio' che una migrazione
tocca, e le foto degli autori (che la migrazione delle schede guarda): `app.db` (con il suo WAL), il `metadata.db` di ogni biblioteca con
l'eventuale segno di biblioteca eliminata, e i depositi dei lettori
(`backups/<id>/statistics.sqlite3`). I file dei libri no: sono 36 GB
su un'istanza vera, e la 2.0 non li sposta (scelta S4). La copia va in
una cartella temporanea che a fine giro si toglie, a meno di `--tieni`.

**La prova del nove.** Le sessioni dei lettori sono un derivato: vengono
tutte dai depositi. Il comando le toglie dalla copia, rilegge i depositi e
confronta riga per riga quelle ricalcolate con quelle che c'erano. Sulla
1.7 dice quanto il ricalcolo riproduce gia' oggi; dopo la 2.0, che la
rimappatura dei libri non ha perso niente. Le sessioni del sito (`web`)
non hanno un deposito e restano fuori dalla prova.

**La prova del nove e il cambio dell'id** (migrazione 30, blocco D2,
03/12/2026). Il codice che ricalcola parla con `books.id`, quindi il
ricalcolo puo' girare solo dopo la 30: senza `--in-prova` (finche' la 30 e'
in prova) la prova del nove si salta e il rapporto lo dice. Le sessioni «di
prima» si fotografano invece PRIMA della 30, appena dopo la 29, con il
libro tradotto in `books.id` da `old_book_addresses` (che la 30 toglie): cosi'
il confronto vede anche le sessioni che la 30 scarta perche' il loro libro
non c'e' piu', e le conta fra quelle dei libri eliminati. La chiave e'
(lettore, biblioteca, libro, inizio, durata, pagine), con la biblioteca per
id e il libro per books.id.

**Il codice d'uscita.** 1 se un controllo d'integrita' fallisce o se una
migrazione cade; 0 altrimenti, anche con differenze nella prova del nove,
che il rapporto elenca e che si leggono a mano.
"""

import argparse
import collections
import glob
import os
import shutil
import sqlite3
import sys
import tempfile
import time


def _copia_database(sorgente: str, dest: str) -> dict:
    """
    Copia i soli database, file per file, con il loro WAL se c'e'.

    **Sulla sorgente non si apre niente**, nemmeno in sola lettura: sqlite,
    aperto con `mode=ro` su un database in WAL, crea comunque `-wal` e
    `-shm` accanto al file (la prova la_migrazione_a_vuoto.py l'ha visto
    succedere). Si copiano i byte, e si apre solo la copia: alla prima
    apertura sqlite rimette dentro il WAL. Per questo la sorgente deve
    essere ferma (un'istanza spenta o una copia di sicurezza): i file di
    un database acceso, copiati uno dopo l'altro, possono non andare
    d'accordo fra loro.
    """
    copiati = {"app": 0, "metadata": 0, "depositi": 0}

    def copia(da: str, a: str) -> None:
        os.makedirs(os.path.dirname(a), exist_ok=True)
        shutil.copyfile(da, a)
        if os.path.exists(da + "-wal"):
            shutil.copyfile(da + "-wal", a + "-wal")

    copia(os.path.join(sorgente, "app.db"), os.path.join(dest, "app.db"))
    copiati["app"] = 1
    for meta in sorted(glob.glob(os.path.join(sorgente, "libraries", "*", "metadata.db"))):
        cartella = os.path.basename(os.path.dirname(meta))
        copia(meta, os.path.join(dest, "libraries", cartella, "metadata.db"))
        segno = os.path.join(os.path.dirname(meta), ".kolibre_deleted")
        if os.path.exists(segno):
            shutil.copy2(segno, os.path.join(dest, "libraries", cartella, ".kolibre_deleted"))
        copiati["metadata"] += 1
    # Per la migrazione 31 (il cestino delle biblioteche): le lapidi senza
    # metadata.db (una cartella vuota col segno), e del cestino vecchio
    # (`_trash_libraries`) i soli file del catalogo di ogni voce, che la 31
    # legge. I file dei libri no, come sopra.
    copiati["lapidi"] = 0
    for segno in sorted(glob.glob(os.path.join(sorgente, "libraries", "*", ".kolibre_deleted"))):
        cartella = os.path.basename(os.path.dirname(segno))
        if not os.path.exists(os.path.join(dest, "libraries", cartella, ".kolibre_deleted")):
            os.makedirs(os.path.join(dest, "libraries", cartella), exist_ok=True)
            shutil.copy2(segno, os.path.join(dest, "libraries", cartella, ".kolibre_deleted"))
            copiati["lapidi"] += 1
    copiati["cestino_vecchio"] = 0
    for voce in sorted(glob.glob(os.path.join(sorgente, "_trash_libraries", "*"))):
        if not os.path.isdir(voce) or os.path.islink(voce):
            continue
        a = os.path.join(dest, "_trash_libraries", os.path.basename(voce))
        os.makedirs(a, exist_ok=True)
        if os.path.exists(os.path.join(voce, "metadata.db")):
            copia(os.path.join(voce, "metadata.db"), os.path.join(a, "metadata.db"))
        if os.path.exists(os.path.join(voce, "kolibre-catalog.json")):
            shutil.copyfile(os.path.join(voce, "kolibre-catalog.json"), os.path.join(a, "kolibre-catalog.json"))
        copiati["cestino_vecchio"] += 1
    for dep in sorted(glob.glob(os.path.join(sorgente, "backups", "*", "statistics.sqlite3"))):
        lettore = os.path.basename(os.path.dirname(dep))
        copia(dep, os.path.join(dest, "backups", lettore, "statistics.sqlite3"))
        copiati["depositi"] += 1
    # Le foto degli autori (pochi MB): la migrazione delle schede (C4 di
    # F3) le guarda per dire quali si ritrovano. Non le tocca.
    foto = os.path.join(sorgente, "authors")
    if os.path.isdir(foto):
        shutil.copytree(foto, os.path.join(dest, "authors"))
        copiati["foto_autori"] = len(os.listdir(foto))
    return copiati


def _integrita(dest: str) -> list:
    """(file relativo, esito) per ogni database della copia."""
    esiti = []
    for f in [os.path.join(dest, "app.db")] + sorted(
        glob.glob(os.path.join(dest, "libraries", "*", "metadata.db"))
    ) + sorted(glob.glob(os.path.join(dest, "backups", "*", "statistics.sqlite3"))):
        c = sqlite3.connect(f)
        esito = c.execute("PRAGMA integrity_check").fetchone()[0]
        c.close()
        esiti.append((os.path.relpath(f, dest), esito))
    return esiti


def _censimento(dest: str) -> dict:
    """Righe per tabella di app.db, e libri per biblioteca (per id)."""
    c = sqlite3.connect(os.path.join(dest, "app.db"))
    tabelle = [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    righe = {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tabelle}
    biblioteche = {}
    ha_catalogo = "books" in righe
    for lib_id, cartella in c.execute("SELECT id, folder_name FROM libraries ORDER BY id"):
        meta = os.path.join(dest, "libraries", cartella, "metadata.db")
        if ha_catalogo and righe["books"]:
            # Dopo la migrazione 24 i libri sono nel catalogo.
            biblioteche[lib_id] = c.execute(
                "SELECT COUNT(*) FROM books WHERE library_id = ?", (lib_id,)).fetchone()[0]
        elif os.path.exists(meta):
            m = sqlite3.connect(meta)
            biblioteche[lib_id] = m.execute("SELECT COUNT(*) FROM books").fetchone()[0]
            m.close()
    c.close()
    return {"righe": righe, "biblioteche": biblioteche}


# La chiave di una sessione nella prova del nove: tutto cio' che il
# ricalcolo deve riprodurre. Niente id di riga, che cambia per costruzione.
# Il libro e' books.id: dal cambio dell'id (migrazione 30) la sessione e'
# (utente, libro, inizio), e la biblioteca e' quella del libro.
_CHIAVE = ("device_id", "library_id", "book_id", "start_time", "duration", "pages_read")

#: La migrazione del cambio dell'id: le sessioni «di prima» si fotografano
#: appena prima di lei (vedi il docstring del modulo).
CAMBIO_ID = 30


def _colonne(db, tabella: str) -> set:
    from sqlalchemy import text
    return {r[1] for r in db.execute(text(f'PRAGMA table_info("{tabella}")'))}


def _sessioni_dei_lettori(db) -> collections.Counter:
    """
    Le sessioni dei lettori come multinsieme di chiavi. La biblioteca si
    scrive col suo id e non con il nome della cartella, che nel rapporto
    non deve comparire.

    Due forme dello schema. Dopo la 30 il libro e' `book_id` e la
    biblioteca e' quella del libro. Prima (la 29) la sessione ha la coppia
    (cartella, numero di Calibre), che si traduce in books.id con
    `old_book_addresses`; una coppia senza traduzione (un libro che il
    catalogo non ha) resta col libro vuoto.

    L'istante si legge al secondo (i primi 19 caratteri): il deposito non
    ha di meglio, e una riga scritta senza i microsecondi «.000000» non e'
    una sessione diversa.
    """
    from sqlalchemy import text
    if "book_id" in _colonne(db, "reading_sessions"):
        righe = db.execute(text(
            "SELECT s.device_id, b.library_id, s.book_id, substr(s.start_time, 1, 19), s.duration, s.pages_read "
            "FROM reading_sessions s LEFT JOIN books b ON b.id = s.book_id "
            "WHERE s.source = 'koreader'"))
    else:
        righe = db.execute(text(
            "SELECT s.device_id, l.id, o.book_id, substr(s.start_time, 1, 19), s.duration, s.pages_read "
            "FROM reading_sessions s LEFT JOIN libraries l ON l.folder_name = s.library "
            "LEFT JOIN old_book_addresses o ON o.library_id = l.id AND o.old_book_id = s.calibre_book_id "
            "WHERE s.source = 'koreader'"))
    return collections.Counter(tuple(r) for r in righe)


def _fotografia(database) -> collections.Counter:
    """Le sessioni dei lettori adesso, con una sessione sua."""
    db = database.SessionLocal()
    try:
        return _sessioni_dei_lettori(db)
    finally:
        db.close()


def _ordinabile(chiave: tuple) -> tuple:
    return tuple((x is not None, str(x) if x is not None else "") for x in chiave)


#: Le categorie delle sessioni perse, nell'ordine in cui si assegnano. Ogni
#: sessione persa finisce in UNA sola categoria (la prima che le si addice):
#: le somme tornano sempre col totale delle perse. Prima (F0) si contavano
#: due misure che si sovrapponevano, e una riga contata in tutte e due ha
#: fatto scrivere due volte una spiegazione sbagliata (4 + 2 + 2 invece di
#: 3 + 2 + 3; riconciliazione del 03/12/2026, rapporto F0).
CATEGORIE_DELLE_PERSE = (
    ("stesso_file_su_piu_libri",
     "the same file recorded on more than one book (same device and start, one row in the deposit)"),
    ("libro_eliminato", "book no longer in the catalog"),
    ("su_un_altro_libro", "recomputed on another book (same device and start)"),
    ("niente_nel_deposito", "no recomputed session at that start: the deposit cannot rebuild it"),
)


def classifica_le_perse(solo_prima, prima, dopo, vivi) -> list:
    """
    [(sessione, categoria)] per ogni sessione persa, UNA categoria ciascuna,
    nell'ordine di CATEGORIE_DELLE_PERSE. `solo_prima`, `prima` e `dopo` sono
    Counter di chiavi `_CHIAVE` (lettore, biblioteca, libro, inizio, durata,
    pagine); `vivi` gli id dei libri nel catalogo.
    """
    istanti_prima = collections.Counter()
    for k, n in prima.items():
        istanti_prima[(k[0], k[3])] += n
    istanti_dopo = {(k[0], k[3]) for k in dopo}
    fuori = []
    for k in sorted(solo_prima, key=_ordinabile):
        for _ in range(solo_prima[k]):
            if istanti_prima[(k[0], k[3])] > 1:
                cat = "stesso_file_su_piu_libri"
            elif k[2] not in vivi:
                cat = "libro_eliminato"
            elif (k[0], k[3]) in istanti_dopo:
                cat = "su_un_altro_libro"
            else:
                cat = "niente_nel_deposito"
            fuori.append((k, cat))
    return fuori


def _prova_del_nove(db, prima: collections.Counter) -> dict:
    """`prima`: le sessioni fotografate prima della 30 (_sessioni_dei_lettori)."""
    from sqlalchemy import text
    from .services import stats_service

    if "book_id" not in _colonne(db, "reading_sessions"):
        # Il codice del ricalcolo parla con books.id: sullo schema di prima
        # della 30 non puo' girare.
        return {"saltata": f"the schema is before migration {CAMBIO_ID} (run with --in-prova)"}
    # Le sessioni orfane non ci sono piu' (N2, F3 blocco C6): le letture di
    # un libro estraneo restano nel deposito, e il ricalcolo le conta in
    # `sessions_skipped_unresolved`.
    db.execute(text("DELETE FROM reading_sessions WHERE source = 'koreader'"))
    db.commit()
    t0 = time.monotonic()
    esito = stats_service.reprocess_all_device_backups(db)
    db.commit()
    durata = time.monotonic() - t0
    dopo = _sessioni_dei_lettori(db)
    solo_prima = prima - dopo
    solo_dopo = dopo - prima
    per_lettore = collections.Counter()
    for chiave, n in solo_prima.items():
        per_lettore[(chiave[0], "lost")] += n
    for chiave, n in solo_dopo.items():
        per_lettore[(chiave[0], "new")] += n
    # Ogni sessione persa in UNA categoria (classifica_le_perse). Dalla 30
    # «nel catalogo» vuol dire un books.id che c'e': una sessione
    # fotografata prima della 30 senza traduzione ha il libro vuoto.
    vivi = {r[0] for r in db.execute(text("SELECT id FROM books"))}
    perse = classifica_le_perse(solo_prima, prima, dopo, vivi)
    return {
        "perse": perse,
        "prima": sum(prima.values()), "dopo": sum(dopo.values()),
        "uguali": sum((prima & dopo).values()),
        "solo_prima": sum(solo_prima.values()), "solo_dopo": sum(solo_dopo.values()),
        "per_lettore": dict(per_lettore),
        "ricalcolo": esito, "secondi": round(durata, 1),
        # Una chiave puo' avere dei None (la biblioteca di una sessione che
        # non e' piu' registrata): senza `key` l'ordinamento cade.
        "esempi_solo_prima": sorted(solo_prima, key=_ordinabile)[:20],
        "esempi_solo_dopo": sorted(solo_dopo, key=_ordinabile)[:20],
    }


def _sezione_del_catalogo(esito: dict, secondi: float) -> list:
    """Le righe del rapporto per la migrazione 24 (import e verifica)."""
    L = []
    imp, ver = esito.get("import", {}), esito.get("verify", {})
    if "skipped" in imp:
        L.append(f"Import skipped: {imp['skipped']}.")
    else:
        L.append(f"Imported in {secondi} s: {sum(imp['libraries'].values())} books in "
                 f"{len(imp['libraries'])} libraries, {imp['authors']} authors. Authors merged "
                 f"across libraries by case: {imp['authors_merged_by_case']}; same author with "
                 f"different sort or link: {imp['author_conflicts']}.")
    if imp.get("skipped_libraries"):
        L.append("Libraries skipped: " + ", ".join(f"{i} ({why})" for i, why in imp["skipped_libraries"]) + ".")
    L.append(f"\n**Verification: {'CLEAN' if ver.get('clean') else 'DIFFERENCES'}.** "
             f"Foreign key violations: {ver.get('foreign_key_violations')}.\n")
    L.append("| library | Calibre | catalog | missing | extra | different fields | authors case only | fake pubdates cleared |")
    L.append("|---|---|---|---|---|---|---|---|")
    for lib, v in ver.get("libraries", {}).items():
        campi = ", ".join(f"{k} {n}" for k, n in sorted(v["different_fields"].items())) or "—"
        L.append(f"| {lib} | {v['calibre']} | {v['catalog']} | {v['missing']} | {v['extra']} | "
                 f"{campi} | {v['authors_case_only']} | {v.get('pubdate_fake_cleared', 0)} |")
    finte = imp.get("fake_pubdates_cleared") or {}
    if any(finte.values()):
        L.append("\nBooks whose fake publication date became empty (S14), by library id "
                 "and old book id:\n")
        for lib, libri in finte.items():
            if libri:
                L.append(f"- library {lib}: {len(libri)} books")
                L += [f"    {old}  {titolo}" for old, titolo in libri]
    esempi = [(lib, e) for lib, v in ver.get("libraries", {}).items() for e in v["examples"]]
    if esempi:
        L.append("\nFirst differences (library, old book id, field):\n")
        L += [f"    {lib}, {old}, {campo}" for lib, (old, campo) in esempi[:20]]
    L.append("")
    return L


def _sezione_generica(esito, secondi: float, liste_contate: bool = False) -> list:
    """
    Le righe del rapporto per una migrazione che non e' il catalogo: il
    suo esito cosi' com'e', una riga per chiave (le liste e i dizionari
    annidati in JSON). Serve alle migrazioni di F3 in prova, che
    restituiscono ciascuna i suoi conteggi.
    """
    import json
    L = [f"Done in {secondi} s.\n"]
    if not isinstance(esito, dict):
        return L + [f"- result: {esito!r}", ""]
    for chiave, valore in esito.items():
        if liste_contate and isinstance(valore, list):
            # Le liste di una migrazione dell'avvio sono esempi (la 25 vi
            # mette le schede doppie, coi nomi degli autori): nel rapporto
            # basta quante sono.
            valore = f"{len(valore)} items"
        elif isinstance(valore, (dict, list)):
            valore = json.dumps(valore, ensure_ascii=False, default=str)
        L.append(f"- {chiave}: {valore}")
    return L + [""]


def righe_della_prova_del_nove(p: dict) -> list:
    """Le righe del rapporto per la prova del nove (gia' fatta, non saltata)."""
    L = []
    L.append(f"- before (taken just before migration {CAMBIO_ID}): {p['prima']} sessions; "
             f"recomputed: {p['dopo']} ({p['secondi']} s)")
    L.append(f"- identical: {p['uguali']}; only before (lost): {p['solo_prima']}; only after (new): {p['solo_dopo']}")
    conti = collections.Counter(cat for _k, cat in p["perse"])
    L.append(f"- the lost ones, each in ONE category (they add up to {p['solo_prima']}):")
    for cat, spiegazione in CATEGORIE_DELLE_PERSE:
        L.append(f"  - {conti.get(cat, 0)}: {spiegazione}")
    L.append(f"- sessions of books outside the library, left in the deposits: "
             f"{p['ricalcolo'].get('sessions_skipped_unresolved')}")
    L.append(f"- recompute summary: {p['ricalcolo']}")
    if p["per_lettore"]:
        L.append("- per device: " + ", ".join(
            f"device {d} {k} {n}" for (d, k), n in sorted(p["per_lettore"].items())))
    if p["perse"]:
        L.append("\nSessions lost, with their category (" + ", ".join(_CHIAVE) + "):\n")
        L += [f"    {k}  {cat}" for k, cat in p["perse"][:40]]
    if p["esempi_solo_dopo"]:
        L.append("\nFirst sessions new:\n")
        L += [f"    {e}" for e in p["esempi_solo_dopo"]]
    return L


def _scrivi_rapporto(percorso: str, r: dict) -> None:
    L = []
    L.append(f"# Dry-run migration report — {r['quando']}\n")
    L.append(f"Source: `{r['sorgente']}` (read only). Working copy: databases and author photos.\n")
    c = r["copiati"]
    L.append(f"Copied: app.db, {c['metadata']} metadata.db, {c['depositi']} device deposits, "
             f"{c.get('foto_autori', 0)} author photos.\n")
    L.append("## Integrity\n")
    L.append("| database | before | after |\n|---|---|---|")
    dopo = dict(r["integrita_dopo"])
    for f, e in r["integrita_prima"]:
        # I nomi delle cartelle delle biblioteche non escono dal rapporto.
        nome = f if not f.startswith("libraries/") else "libraries/…/metadata.db"
        L.append(f"| {nome} | {e} | {dopo.get(f, '—')} |")
    L.append("\n## Migrations\n")
    L.append(f"Schema version before: {r['versione_prima']}, after: {r['versione_dopo']}.")
    if r["migrazioni_cadute"]:
        L.append(f"**FAILED:** {r['migrazioni_cadute']}")
    L.append(f"Registered migrations above 23: {r['nuove'] or 'none yet (F0)'}.\n")
    for m in r.get("applicate", []):
        # Ogni voce applicata col suo rapporto: il catalogo (la 24) ha la
        # sua forma, le altre (F3: schede, impronte, ...) quella generica.
        # Fino al 02/12 si scriveva solo la 24, e le migrazioni di F3 non
        # comparivano nel rapporto (trovato dal blocco C4a/C4b).
        if m["esito"] is None:
            continue
        L.append(f"## Migration {m['numero']}: {m['titolo']}\n")
        if isinstance(m["esito"], dict) and "import" in m["esito"]:
            L += _sezione_del_catalogo(m["esito"], m["secondi"])
        else:
            # Le liste (per esempio gli autori della 25) solo come conteggio.
            L += _sezione_generica(m["esito"], m["secondi"], liste_contate=True)
    for m in r.get("in_prova", []):
        L.append(f"## Migration {m['numero']} (on trial): {m['titolo']}\n")
        if "caduta" in m:
            L.append(f"**FAILED:** {m['caduta']}\n")
            continue
        if isinstance(m["esito"], dict) and "import" in m["esito"]:
            L += _sezione_del_catalogo(m["esito"], m["secondi"])
        else:
            L += _sezione_generica(m["esito"], m["secondi"])
    L.append("## Books per library (by id)\n")
    L.append("| library | before | after |\n|---|---|---|")
    for lib, n in r["censimento_prima"]["biblioteche"].items():
        L.append(f"| {lib} | {n} | {r['censimento_dopo']['biblioteche'].get(lib, '—')} |")
    L.append("\n## Rows per table in app.db\n")
    L.append("| table | before | after |\n|---|---|---|")
    rp, rd = r["censimento_prima"]["righe"], r["censimento_dopo"]["righe"]
    for t in sorted(set(rp) | set(rd)):
        segno = "" if rp.get(t) == rd.get(t) else " ←"
        L.append(f"| {t} | {rp.get(t, '—')} | {rd.get(t, '—')}{segno} |")
    p = r["prova"]
    L.append("\n## The cross-check: device sessions recomputed from the deposits\n")
    if "saltata" in p:
        L.append(f"Skipped: {p['saltata']}.")
        with open(percorso, "w", encoding="utf-8") as fh:
            fh.write("\n".join(L) + "\n")
        return
    L += righe_della_prova_del_nove(p)
    with open(percorso, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the pending migrations on a copy of the databases.")
    ap.add_argument("--dati", required=True, help="the data folder to copy (never written)")
    ap.add_argument("--rapporto", required=True, help="where to write the report (Markdown)")
    ap.add_argument("--tieni", help="keep the migrated copy in this folder instead of a temporary one")
    # Le migrazioni «in prova» girano solo se chieste: la 30 (il cambio
    # dell'id) cambia le tabelle della lettura, e finche' il codice non e'
    # passato alle chiavi nuove la prova del nove, che lo usa, non potrebbe
    # girare dopo di lei.
    ap.add_argument("--in-prova", action="store_true",
                    help="also run the migrations on trial (migrations.IN_PROVA)")
    args = ap.parse_args(argv)

    sorgente = os.path.abspath(args.dati)
    if args.tieni:
        dest = os.path.abspath(args.tieni)
        if os.path.exists(dest) and os.listdir(dest):
            print(f"{dest} is not empty: refusing to write there", file=sys.stderr)
            return 1
        os.makedirs(dest, exist_ok=True)
    else:
        dest = tempfile.mkdtemp(prefix="kolibre_migra_")

    # La configurazione si legge all'import: l'ambiente va preparato PRIMA
    # di importare qualunque modulo dell'applicazione, altrimenti il
    # comando lavorerebbe sul database vero.
    os.environ["DATA_DIR"] = dest
    os.environ["DATABASE_URL"] = f"sqlite:///{dest}/app.db"

    r = {"sorgente": sorgente, "quando": time.strftime("%Y-%m-%d %H:%M")}
    try:
        print("Copying the databases…")
        r["copiati"] = _copia_database(sorgente, dest)
        r["integrita_prima"] = _integrita(dest)
        r["censimento_prima"] = _censimento(dest)

        from . import database, migrations
        r["versione_prima"] = migrations.current_version()
        r["migrazioni_cadute"] = None
        # Le migrazioni dell'avvio. Dalla fine di F2 c'e' anche la 24 (il
        # catalogo): il suo rapporto (importazione e verifica) va nel
        # rapporto di questo comando, come quando era «in prova».
        r["applicate"] = []
        prima = collections.Counter()
        try:
            # In due tempi: fino alla 29, la fotografia delle sessioni (con
            # la traduzione degli id, che la 30 toglie), poi il resto. Cosi'
            # vale anche quando la 30 sara' entrata nelle migrazioni
            # dell'avvio.
            tutte = migrations.MIGRATIONS
            migrations.MIGRATIONS = [voce for voce in tutte if voce[0] < CAMBIO_ID]
            try:
                applicate = migrations.apply_pending()
            finally:
                migrations.MIGRATIONS = tutte
            prima = _fotografia(database)
            applicate += migrations.apply_pending()
            r["applicate"] = [
                {"numero": n, "titolo": t, "esito": esito, "secondi": s}
                for n, t, esito, s in applicate
            ]
        except Exception as exc:  # noqa: BLE001 — si scrive nel rapporto
            r["migrazioni_cadute"] = repr(exc)
        r["versione_dopo"] = migrations.current_version()
        r["nuove"] = [n for n, *_ in migrations.MIGRATIONS if n > 23]

        # Le migrazioni della 2.0 ancora in prova: girano solo qui.
        r["in_prova"] = []
        for numero, titolo, fn in (getattr(migrations, "IN_PROVA", []) if args.in_prova else []):
            print(f"Migration {numero} (on trial): {titolo}…")
            t0 = time.monotonic()
            try:
                esito = fn()
                r["in_prova"].append({"numero": numero, "titolo": titolo, "esito": esito,
                                      "secondi": round(time.monotonic() - t0, 1)})
            except Exception as exc:  # noqa: BLE001 — si scrive nel rapporto
                r["in_prova"].append({"numero": numero, "titolo": titolo, "caduta": repr(exc)})
                r["migrazioni_cadute"] = f"{numero}: {exc!r}"

        print("Recomputing the device sessions from the deposits…")
        db = database.SessionLocal()
        try:
            r["prova"] = _prova_del_nove(db, prima)
        finally:
            db.close()
        database.engine.dispose()

        r["integrita_dopo"] = _integrita(dest)
        r["censimento_dopo"] = _censimento(dest)
        _scrivi_rapporto(args.rapporto, r)
        print(f"Report written to {args.rapporto}")
        p = r["prova"]
        if "saltata" in p:
            print(f"Cross-check skipped: {p['saltata']}")
        else:
            print(f"Sessions: {p['prima']} before, {p['dopo']} recomputed, "
                  f"{p['solo_prima']} lost, {p['solo_dopo']} new")
        integre = all(e == "ok" for _, e in r["integrita_prima"] + r["integrita_dopo"])
        return 0 if integre and not r["migrazioni_cadute"] else 1
    finally:
        if not args.tieni:
            shutil.rmtree(dest, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
