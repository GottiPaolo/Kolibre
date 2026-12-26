import os
import sqlite3
from collections import defaultdict
from datetime import date, datetime
from typing import Optional

from sqlalchemy.orm import Session

from .. import config, models
from ..calibre.library import CalibreLibrary
from ..calibre.functions import string_to_authors
from ..calibre.connection import PAGE_COUNT_COLUMN_LABEL
from . import user_books
from .opf_writer import _norm_date

# **Il libro e' `books.id`** (cambio dell'id, blocco D2, 03/12/2026). Fino
# alla migrazione 30 ogni copertura e conteggio di caratteri diceva il libro
# con la coppia (biblioteca, numero di Calibre); ora l'id e' unico in tutto
# Kolibre, e le chiavi sono l'id da solo.
#
# **Le sessioni non ci sono piu'** (A7j, 26/12/2026): la loro costruzione
# dai depositi dei lettori, la cache delle statistiche e i riassunti che la
# riempivano sono stati tolti con le tabelle `reading_sessions` e
# `stats_cache`. Le statistiche di lettura il frontend le calcola dalle righe
# di lettura (GET /api/v1/readings). Qui restano i libri letti, la
# panoramica della biblioteca, il conteggio dei caratteri e la cucitura dei
# depositi. (La copertura, `book_reading_coverage`, e' andata via con loro.)

# Quanti tag portarsi dietro per libro: oltre i primi, i tag di un libro
# sono quasi sempre dettagli. Fino ad A7j (26/12/2026) la mappa finiva in
# ogni riga di sessione della cache delle statistiche, e il limite la
# teneva piccola.
_MAX_TAG_PER_LIBRO = 3


def _decennio(pubdate) -> str:
    """'1867-09-14...' -> '1860'. Serve per raggruppare per epoca di
    pubblicazione senza che ogni anno faccia gruppo a se'.

    L'anno e' quello del giorno LOCALE (opf_writer._norm_date): dalla
    decisione D4 la data esce come la mezzanotte locale in UTC, e il 1°
    gennaio 1950 arriva come «1949-12-31 23:00:00+00:00» — le prime quattro
    cifre lo mettevano negli anni Quaranta."""
    if not pubdate:
        return None
    locale = _norm_date(pubdate)
    if locale is None:
        return None
    anno = str(locale.year) if isinstance(locale, date) else str(pubdate)[:4]
    if not anno.isdigit():
        return None
    return f"{int(anno) // 10 * 10}"


def _book_meta_map(library: str) -> dict:
    """
    id del libro (books.id) -> metadati, per ogni libro della biblioteca,
    con una sola CalibreLibrary.list_books() — same batched-lookup shape as
    devices/management.py's own _build_book_titles, kept as a separate copy (not a
    shared import) so this module stays decoupled from the devices package, same
    reasoning that file's own docstring already gives for its twin in
    annotations.py.

    La legge `libri_letti`. Fino ad A7j (26/12/2026) serviva anche alle
    righe di sessione della cache delle statistiche, che portavano serie,
    tag, lingua ed editore come dimensioni dei grafici.
    """
    try:
        lib = CalibreLibrary(config.library_path(library))
        meta = {}
        for b in lib.list_books():
            tags = b.get("tags") or []
            meta[b["id"]] = {
                "title": b["title"],
                "author": b["author"] or "Unknown Author",
                "pages": b.get(f"#{PAGE_COUNT_COLUMN_LABEL}"),
                # Joined (not just the first) — a handful of books carry more
                # than one format (epub+pdf) and dropping the rest would
                # under-count them in the chart builder's "format" group-by.
                "format": ", ".join(sorted(b.get("formats") or [])) or "Sconosciuto",
                "series": b.get("series"),
                "tags": tags[:_MAX_TAG_PER_LIBRO],
                "language": b.get("language"),
                "publisher": b.get("publisher"),
                "decade": _decennio(b.get("pubdate")),
                # «Letto» (6.9) e la valutazione (10.4) non stanno qui: sono
                # di una persona, e questa mappa e' della biblioteca. Si
                # leggono da `user_books` (services/user_books.py).
            }
        return meta
    except Exception:
        # Una biblioteca momentaneamente illeggibile (un disco che non
        # risponde): nessun libro, invece di un errore.
        return {}


# L'ambito "tutte le biblioteche", scritto cosi' nel parametro `library`.
#
# Un asterisco e non una parola perche' non puo' collidere con il nome di
# una cartella: e' l'unico modo di dire "tutte" senza dover aggiungere un
# parametro a ogni endpoint e a ogni chiamata del browser.
#
# Perche' serva: le statistiche erano legate a UNA biblioteca, e in un
# impianto reale la lettura e il catalogo stanno in posti diversi — 1.703
# sessioni nella biblioteca personale, 5.843 libri nel magazzino. Il menu'
# costringeva a scegliere fra una storia ricca e un catalogo ricco, e
# non esisteva nessun numero che rispondesse a "quanto ho letto in vita
# mia". Resta un'OPZIONE e non il comportamento predefinito: le due
# biblioteche sono due usi diversi del programma, e la separazione serve.
AMBITO_TUTTE = "*"


def _anno(data_iso) -> int | None:
    """L'anno da una data che puo' essere solo un anno, e puo' essere a.C."""
    if not data_iso:
        return None
    testo = str(data_iso).strip()
    negativo = testo.startswith("-")
    if negativo:
        testo = testo[1:]
    cifre = testo[:4]
    if not cifre.isdigit():
        return None
    return -int(cifre) if negativo else int(cifre)


def _elenco(campo) -> list:
    """I campi di AuthorMetadata che portano piu' valori separati da "; "."""
    if not campo:
        return []
    return [v.strip() for v in str(campo).split(";") if v.strip()]


def _primo_elenco(campo):
    valori = _elenco(campo)
    return valori[0] if valori else None


def libri_letti(db: Session, utente) -> dict:
    """
    I libri spuntati come letti, con l'anagrafica di chi li ha scritti.

    **Perche' un endpoint a se'.** Le righe di lettura dicono quanto hai
    letto, non se hai FINITO. "Finito" e' la spunta `letto` sul libro, cioe'
    un fatto del catalogo — e su dati reali i due insiemi non coincidevano
    nemmeno per approssimazione: 131 libri spuntati, 109 libri con almeno una
    sessione di lettura. Un conteggio di "libri letti" costruito dalle
    letture risponderebbe a un'altra domanda e lo farebbe sembrare la stessa.

    **Senza ambito di biblioteca**, di proposito: quanti libri ho letto in vita
    mia non e' una proprieta' di una cartella. Si guardano tutte quelle che
    l'utente puo' leggere.

    L'anagrafica (nascita, nazionalita', genere) arriva da `AuthorMetadata`, che
    il recupero online riempie: su una storia di lettura reale, dei 75 autori
    letti ne conosce 66 per
    la nascita e 67 per nazionalita' e genere — abbastanza per un grafico, non
    abbastanza per tacere su quanti mancano, che e' il motivo per cui
    `senza_anagrafica` viene restituito.

    Di un libro a piu' mani si guarda il PRIMO autore. Una data di nascita non
    si puo' mediare, e attribuire il libro a tutti e tre lo conterebbe tre
    volte in un istogramma che dice "libri".
    """
    from . import author_cards
    anagrafica = author_cards.cards_by_name(db)
    libri = []
    senza = set()
    # Le biblioteche che QUESTA persona puo' leggere, come il docstring
    # dichiara da sempre: il codice invece le prendeva tutte, e un utente con
    # una sola biblioteca condivisa riceveva titolo, autore e anagrafica di
    # ogni libro spuntato «letto» nelle biblioteche private di chiunque altro.
    from . import permessi
    for folder in [b.folder_name for b in permessi.biblioteche_visibili(db, utente)]:
        meta_della_cartella = _book_meta_map(folder)
        # «Letto» e valutazioni di questa persona (6.9, 10.4), non della
        # biblioteca.
        letti = user_books.read_ids(db, utente.id, meta_della_cartella.keys())
        voti = user_books.ratings_of(db, utente.id, letti)
        for book_id, meta in meta_della_cartella.items():
            if book_id not in letti:
                continue
            autori = string_to_authors(meta.get("author") or "")
            primo = autori[0] if autori else "Unknown Author"
            a = anagrafica.get(primo)
            if a is None or not a.birth_date:
                senza.add(primo)
            libri.append({
                "library": folder,
                "book_id": book_id,
                "title": meta.get("title") or "Sconosciuto",
                "author": primo,
                "autori": autori,
                "pages": meta.get("pages") or 0,
                "decade": meta.get("decade"),
                "language": meta.get("language"),
                "rating": user_books.whole_stars(voti[book_id]) if voti.get(book_id) else None,
                "author_birth_year": _anno(a.birth_date) if a else None,
                "author_death_year": _anno(a.death_date) if a else None,
                "author_gender": (a.gender if a else None) or None,
                # Nazionalita' e occupazioni sono liste separate da "; ".
                # Della nazionalita' si prende la PRIMA: Wikidata ne da' spesso
                # piu' d'una (chi ha cambiato paese, e chi e' nato in uno stato
                # che non esiste piu'), e contarle tutte moltiplicherebbe il
                # libro per quante sono. Delle occupazioni si tengono tutte,
                # perche' li' la molteplicita' e' il dato: un filosofo che e'
                # anche romanziere e' entrambe le cose, e un istogramma delle
                # occupazioni conta occupazioni, non libri.
                "author_nationality": _primo_elenco(a.nationality) if a else None,
                "author_occupations": _elenco(a.occupations) if a else [],
            })
    libri.sort(key=lambda b: (b["author"].lower(), b["title"].lower()))
    return {
        "libri": libri,
        "totale": len(libri),
        "senza_anagrafica": sorted(senza),
    }


def registra_conteggio_testo(db, book_id: int, file_path: str, fmt: str) -> None:
    """
    Registra caratteri e parole di un libro, se il formato lo permette.

    Va chiamata dove si contano gia' le pagine stimate: il testo viene
    estratto comunque per quello, e prima veniva buttato via. E' il
    conteggio che trasforma una frazione di libro letta in caratteri letti
    — l'unica misura di lettura confrontabile fra libri, dispositivi e
    impostazioni di carattere diverse.

    Silenziosa se il file non si legge o e' un formato senza testo
    estraibile (PDF): meglio nessun dato che un dato inventato, e chi legge
    il conteggio sa gia' gestirne l'assenza ricadendo sulla percentuale.

    Il commit lo fa il chiamante, come per il resto di questo modulo.
    """
    from . import page_counter

    try:
        stats = page_counter.text_stats(file_path, fmt)
    except Exception:
        return
    if not stats:
        return
    riga = db.query(models.BookTextStats).filter(models.BookTextStats.book_id == book_id).first()
    if riga:
        riga.chars = stats["chars"]
        riga.words = stats["words"]
        riga.computed_at = datetime.utcnow()
    else:
        db.add(models.BookTextStats(book_id=book_id, chars=stats["chars"], words=stats["words"]))


def _byte_leggibili(n: int) -> str:
    """Stessa resa di formatBytes nel browser, per non cambiare i numeri
    sotto gli occhi di chi li stava guardando."""
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def _in_percento_sul_massimo(conteggi: dict, limite: int = None, etichetta: str = "label") -> list:
    """Le barre sono in proporzione alla PIU' ALTA, non al totale: e' quello
    che le rende leggibili quando una categoria domina le altre."""
    massimo = max(conteggi.values()) if conteggi else 1
    massimo = max(1, massimo)
    voci = sorted(conteggi.items(), key=lambda kv: (-kv[1], kv[0].casefold()))
    if limite:
        voci = voci[:limite]
    return [
        {etichetta: nome, "count": n, "percent": round(n * 100 / massimo)}
        for nome, n in voci
    ]


def panoramica_biblioteca(library: str, byte_grezzi: bool = False, user_id: Optional[int] = None,
                          db: Optional[Session] = None) -> dict:
    """Tutto quello che serve alla scheda "Statistiche Libreria", contato qui
    invece che nel browser.

    Le valutazioni sono quelle di `user_id` (10.4), lette con `db`: senza
    persona, tutti i libri sono «senza valutazione».

    Con `byte_grezzi` lo spazio dei formati e degli autori esce in byte
    (`size_bytes`) invece che gia' scritto per chi legge (`bytesLabel`): e'
    la forma della rotta v1 (api/stats_v1.py), dove a formattare e' il
    client. Senza, la forma di sempre."""

    def spazio(n: int) -> dict:
        return {"size_bytes": n} if byte_grezzi else {"bytesLabel": _byte_leggibili(n)}

    try:
        libri = CalibreLibrary(config.library_path(library)).list_books()
    except Exception:
        return {"total_books": 0}
    voti = user_books.ratings_of(db, user_id, [b["id"] for b in libri]) if db is not None else {}

    formati, spazio_formato = defaultdict(int), defaultdict(int)
    autori_volumi, autori_pagine, autori_spazio = defaultdict(int), defaultdict(int), defaultdict(int)
    serie, lingue, tag = defaultdict(int), defaultdict(int), defaultdict(int)
    valutazioni = {"5": 0, "4": 0, "3": 0, "2": 0, "1": 0, "Unrated": 0}
    lunghezze = {"Corto (< 150 pag)": 0, "Medio (150-400 pag)": 0, "Lungo (> 400 pag)": 0}
    autori_distinti = set()
    completezza = 0

    for b in libri:
        nomi = string_to_authors(b.get("author") or "") or ["Unknown Author"]
        autori_distinti.add(b.get("author") or "")
        dimensione = b.get("size") or 0
        pagine = b.get(f"#{PAGE_COUNT_COLUMN_LABEL}") or 0

        for fmt in b.get("formats") or []:
            formati[fmt] += 1
            spazio_formato[fmt] += dimensione
        for nome in nomi:
            autori_volumi[nome] += 1
            autori_spazio[nome] += dimensione
            if pagine:
                autori_pagine[nome] += pagine
        if b.get("series"):
            serie[b["series"]] += 1
        lingue[b.get("language") or "Sconosciuta"] += 1
        for t in b.get("tags") or []:
            tag[t] += 1

        voto = user_books.whole_stars(voti[b["id"]]) if voti.get(b["id"]) else 0
        if 1 <= voto <= 5:
            valutazioni[str(voto)] += 1
        else:
            valutazioni["Unrated"] += 1

        if pagine:
            if pagine < 150:
                lunghezze["Corto (< 150 pag)"] += 1
            elif pagine <= 400:
                lunghezze["Medio (150-400 pag)"] += 1
            else:
                lunghezze["Lungo (> 400 pag)"] += 1

        # Quattro campi, un quarto ciascuno. Nel browser il quarto
        # controllava `b.isbn`, un campo che l'elenco libri non ha mai
        # esposto: l'ISBN vive dentro `identifiers`. La clausola non poteva
        # quindi mai segnare, e la percentuale era tappata al 75% anche su
        # un libro con i metadati completi. Era stata lasciata cosi' per
        # mostrare lo stesso numero della vecchia interfaccia Vue, che non
        # c'e' piu': qui guarda l'ISBN vero.
        campi = 0
        if (b.get("description") or "").strip():
            campi += 1
        if b.get("tags"):
            campi += 1
        if b.get("series"):
            campi += 1
        if (b.get("identifiers") or {}).get("isbn"):
            campi += 1
        completezza += campi / 4 * 100

    totale_formati = sum(formati.values()) or 1
    totale_byte = sum(spazio_formato.values()) or 1
    massimo_spazio_autore = max(autori_spazio.values(), default=1) or 1

    return {
        "total_books": len(libri),
        "unique_authors": len(autori_distinti),
        "unique_series": len(serie),
        "metadata_percent": round(completezza / len(libri)) if libri else 0,
        # La distribuzione dei formati e' l'unica in percentuale sul TOTALE
        # e non sul massimo: e' una torta, e le fette devono fare cento.
        "formats": [
            {"format": f, "count": n, "percent": round(n * 100 / totale_formati)}
            for f, n in sorted(formati.items(), key=lambda kv: -kv[1])
        ],
        "format_storage": [
            {"format": f, **spazio(b), "percent": round(b * 100 / totale_byte)}
            for f, b in sorted(spazio_formato.items(), key=lambda kv: -kv[1])
        ],
        "top_authors": _in_percento_sul_massimo(autori_volumi, 10, "name"),
        "top_series": _in_percento_sul_massimo(serie, 10, "name"),
        "page_buckets": [
            {"label": k, "count": v, "percent": round(v * 100 / max(1, max(lunghezze.values())))}
            for k, v in lunghezze.items()
        ],
        "author_pages": [
            {"name": v["name"], "pages": v["count"], "percent": v["percent"]}
            for v in _in_percento_sul_massimo(autori_pagine, 10, "name")
        ],
        "author_storage": [
            {"name": nome, **spazio(b), "percent": round(b * 100 / massimo_spazio_autore)}
            for nome, b in sorted(autori_spazio.items(), key=lambda kv: -kv[1])[:10]
        ],
        "ratings": [
            {"label": k, "count": v, "percent": round(v * 100 / max(1, max(valutazioni.values())))}
            for k, v in valutazioni.items()
        ],
        "languages": _in_percento_sul_massimo(lingue),
        "tags": _in_percento_sul_massimo(tag, 10),
    }


# ── Statistiche in salita, solo le righe nuove ───────────────────────────
#
# Fino al 28/09/2026 ogni sincronizzazione caricava `statistics.sqlite3`
# intero: 659 KB misurati su un Kindle reale, 10.822 righe che vanno dal
# febbraio 2025, per riportare quello che era successo dall'ultima volta —
# **una riga**, in una giornata normale.
#
# Ora il dispositivo chiede fin dove il server e' arrivato e manda solo le
# righe successive. Misurato sullo stesso file: un giorno 29 byte, una
# settimana di lettura vera 397. Fra le 118 e le ventimila volte piu'
# leggero a seconda di quanto si e' letto.
#
# **Il file resta il deposito.** Le righe non finiscono da qualche altra
# parte: vengono cucite dentro lo stesso `statistics.sqlite3` conservato per
# quel dispositivo, e da li' in poi non cambia niente — l'elaborazione, il
# riprocesso quando una biblioteca viene riscansionata, i backup scaricabili
# leggono tutti quel file come prima. Sostituire il trasporto non doveva
# significare cambiare il modello.
#
# **L'idempotenza e' di KOReader, non nostra**: `page_stat_data` ha
# `UNIQUE (id_book, page, start_time)`, quindi un `INSERT OR IGNORE` rende
# innocuo rimandare due volte le stesse righe — ed e' il motivo per cui la
# finestra di sovrapposizione qui sotto costa zero.

# Quanto si torna indietro rispetto all'ultima riga conosciuta.
#
# Non e' prudenza generica: KOReader scrive una riga quando la pagina viene
# LASCIATA, e un dispositivo puo' restare spento in mezzo. Chiedere
# "start_time > l'ultimo che ho" rischierebbe di saltare una riga scritta in
# ritardo ma datata prima. Un giorno di sovrapposizione costa qualche decina
# di righe che l'INSERT OR IGNORE butta via da sola.
FINESTRA_SOVRAPPOSIZIONE = 86400


def stato_statistiche(db_path: str) -> dict:
    """Da dove il dispositivo deve ripartire, e con cosa confrontarsi."""
    if not os.path.exists(db_path) or os.path.getsize(db_path) == 0:
        return {"disponibile": False, "da": 0, "righe": 0, "somma_durate": 0}
    try:
        conn = sqlite3.connect(db_path)
        try:
            righe, somma, massimo = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(duration), 0), COALESCE(MAX(start_time), 0) "
                "FROM page_stat_data"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        # Un deposito illeggibile non e' un errore da propagare: e' un
        # dispositivo che deve rimandare tutto, ed e' esattamente quello che
        # "non disponibile" gli dice di fare.
        return {"disponibile": False, "da": 0, "righe": 0, "somma_durate": 0}
    return {
        "disponibile": righe > 0,
        "da": max(0, massimo - FINESTRA_SOVRAPPOSIZIONE),
        "righe": righe,
        "somma_durate": somma,
    }


_COLONNE_LIBRO = ("id", "title", "authors", "notes", "last_open", "highlights",
                  "pages", "series", "language", "md5", "total_read_time",
                  "total_read_pages")


def cuci_statistiche(db_path: str, libri: list, righe: list, totali: dict) -> dict:
    """
    Cuce le righe nuove dentro il deposito e dice se il conto torna.

    Il controllo d'integrita' non e' un di piu': il dispositivo dichiara
    quante righe e quanta durata ha in TUTTA la sua tabella, e dopo la
    cucitura i due numeri devono coincidere. Se non coincidono il deposito ha
    un buco — un dispositivo ripristinato da un backup, un file rifatto da
    zero, una sincronizzazione andata persa mesi fa — e l'unica risposta
    onesta e' chiedere il file intero. Meglio una salita da 659 KB ogni tanto
    che una statistica che diverge in silenzio.
    """
    esito = {"righe_aggiunte": 0, "risincronizza": False, "motivo": None}
    if not os.path.exists(db_path) or os.path.getsize(db_path) == 0:
        esito.update(risincronizza=True, motivo="nessun_deposito")
        return esito

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        colonne_presenti = {r[1] for r in cur.execute("PRAGMA table_info(book)")}
        colonne = [c for c in _COLONNE_LIBRO if c in colonne_presenti]
        segnaposto = ", ".join("?" * len(colonne))
        for libro in libri:
            if not isinstance(libro, dict) or libro.get("id") is None:
                continue
            cur.execute(
                f"INSERT OR IGNORE INTO book ({', '.join(colonne)}) VALUES ({segnaposto})",
                [libro.get(c) for c in colonne],
            )

        prima = cur.execute("SELECT COUNT(*) FROM page_stat_data").fetchone()[0]
        da_inserire = [
            tuple(r[:5]) for r in righe
            if isinstance(r, (list, tuple)) and len(r) >= 5
            and all(isinstance(v, int) for v in r[:5])
        ]
        cur.executemany(
            "INSERT OR IGNORE INTO page_stat_data "
            "(id_book, page, start_time, duration, total_pages) VALUES (?, ?, ?, ?, ?)",
            da_inserire,
        )
        dopo, somma = cur.execute(
            "SELECT COUNT(*), COALESCE(SUM(duration), 0) FROM page_stat_data"
        ).fetchone()
        conn.commit()
        esito["righe_aggiunte"] = dopo - prima
    except sqlite3.Error as exc:
        conn.rollback()
        esito.update(risincronizza=True, motivo=f"deposito_illeggibile: {exc}")
        return esito
    finally:
        conn.close()

    righe_dichiarate = totali.get("righe")
    somma_dichiarata = totali.get("somma_durate")
    if isinstance(righe_dichiarate, int) and dopo != righe_dichiarate:
        esito.update(risincronizza=True, motivo=f"righe {dopo} contro {righe_dichiarate}")
    elif isinstance(somma_dichiarata, int) and somma != somma_dichiarata:
        esito.update(risincronizza=True, motivo=f"durate {somma} contro {somma_dichiarata}")
    return esito
