"""
Lo storico di KOReader nelle righe di lettura (statistiche T3, dicembre 2026).

**Da zero.** Ogni lettore KOReader tiene le sue statistiche in
`statistics.sqlite3`: una riga per pagina letta (`page_stat_data`: libro,
pagina, istante, durata, pagine del libro), da anni. Il server ne conserva
una copia per lettore (services/deposits.py). Dal plugin (formato 1 e 2) le
letture arrivano come righe di lettura, ma solo dal giorno in cui il plugin
ha cominciato a misurarle (`fonti_di_lettura.primo_giorno_plugin`). Qui lo
storico di prima entra in `righe_di_lettura`, con `origine =
koreader_import`, cosi' la tabella ha tutta la storia di ogni lettore.

**Le regole** (piano del 16/12/2026, decisioni di pm del 21/12):

1. **Solo prima del plugin.** Entra una riga di KOReader solo se il suo
   istante e' **prima** della prima riga del plugin di quella fonte (`<`,
   non `<=`): dopo, le stesse letture le ha gia' misurate il plugin, e
   sommarle sarebbe un doppio conteggio. Il confine e' l'istante esatto, non
   il giorno: una lettura di KOReader dello stesso giorno ma prima del
   plugin e' storia, e non si perde.
2. **Il libro per impronta** (`book.md5` di KOReader e' l'impronta parziale
   di Kolibre), come `stats_service._resolve_book_identities`. Se lo stesso
   file e' in piu' biblioteche vince il libro di cui quel lettore ha la
   copia (6.1).
3. **I libri che non sono in Kolibre non entrano**: restano nel file, che
   non si tocca (N8, la pagina «Letture fuori biblioteca»).
4. **Nessun doppio conteggio fra lettori.** Chi sincronizza
   `statistics.sqlite3` fra due lettori ha le stesse righe in due copie. Una
   riga si salta se la stessa persona ne ha gia' una importata con lo stesso
   file, la stessa pagina e lo stesso istante, da qualunque fonte. **Il file
   e' l'impronta, non il libro risolto**: lo stesso file su due lettori puo'
   risolversi in due libri (uno dei due ha la copia in un'altra
   biblioteca, regola 2), ed e' comunque la stessa lettura (trovato dalla
   prova lo_storico_di_koreader, 21/12/2026). Il rapporto dice quante per
   ogni coppia di fonti.

**Le righe in comune fra due fonti** della stessa persona (stessa impronta,
pagina e istante: lo stesso file sincronizzato, per esempio con Syncthing)
si contano e basta, nel rapporto: dicono se il caso esiste. Non spostano
nessun confine (decisione del 21/12/2026: «NON voglio questa feature per ora»).

**Le fonti** sono quelle dei lettori vivi (la copia in `backups/<id>/`) e
quelle dei lettori eliminati (la copia messa da parte in
`backups/eliminati/...`, Q94). Una fonte viva senza `primo_giorno_plugin`
non si importa ancora: il confine non si sa. Una fonte eliminata senza
primo giorno si importa tutta: righe del plugin non ne arriveranno piu'.

**Un file che non si apre** o non e' una copia di statistiche non ferma
niente: si salta, e il rapporto e il registro dicono quale e perche'
(pm, 21/12/2026).

**I conti tornano, riga per riga.** Per ogni fonte: righe di KOReader
prima del confine = importate + gia' presenti (la stessa fonte, una
seconda volta) + doppie di un'altra fonte + fuori biblioteca. Se non
tornano, `importa` solleva.
"""

import os
import sqlite3
import time
from collections import Counter
from datetime import datetime
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import config


class ContiCheNonTornano(RuntimeError):
    """La verifica di una fonte letta non torna: niente si scrive."""


def copia_della_fonte(fonte) -> Optional[str]:
    """Il percorso della copia `statistics.sqlite3` di una fonte, o None."""
    if fonte["device_id"] is not None:
        percorso = os.path.join(config.BACKUPS_DIR, str(fonte["device_id"]), "statistics.sqlite3")
        return percorso if os.path.isfile(percorso) else None
    cartella = fonte["copia_statistiche"]
    if not cartella:
        return None
    base = os.path.join(config.BACKUPS_DIR, cartella)
    for radice, _cartelle, file in os.walk(base):
        if "statistics.sqlite3" in file:
            return os.path.join(radice, "statistics.sqlite3")
    return None


def _epoch(quando) -> Optional[int]:
    if quando is None:
        return None
    if isinstance(quando, str):
        quando = datetime.fromisoformat(quando[:26])
    import calendar
    return calendar.timegm(quando.utctimetuple())


def _leggi_la_copia(percorso: str, confine: Optional[int]):
    """Le righe di KOReader prima del confine: (id_libro, md5, istante, durata,
    pagina, pagine). Solleva sqlite3.Error se il file non si legge."""
    conn = sqlite3.connect(f"file:{percorso}?mode=ro&immutable=1", uri=True)
    try:
        tabelle = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"book", "page_stat_data"} <= tabelle:
            raise sqlite3.DatabaseError("not a KOReader statistics database")
        sql = ("SELECT p.id_book, b.md5, p.start_time, p.duration, p.page, p.total_pages "
               "FROM page_stat_data p LEFT JOIN book b ON b.id = p.id_book")
        if confine is not None:
            return conn.execute(sql + " WHERE p.start_time < ? ORDER BY p.start_time", (confine,)).fetchall()
        return conn.execute(sql + " ORDER BY p.start_time").fetchall()
    finally:
        conn.close()


def _il_libro(db: Session, md5: Optional[str], device_id: Optional[int], cache: dict) -> Optional[int]:
    """Il libro di un'impronta (regola 2), o None se non e' in Kolibre."""
    if not md5:
        return None
    if md5 not in cache:
        from . import book_hash_service
        trovati = book_hash_service.resolve_book_identities(db, md5, device_id=device_id)
        scelto = trovati[0] if trovati else None
        if len(trovati) > 1 and device_id is not None:
            sul_lettore = {r[0] for r in db.execute(
                text("SELECT book_id FROM device_books WHERE device_id = :d"), {"d": device_id})}
            for b in trovati:
                if b in sul_lettore:
                    scelto = b
                    break
        cache[md5] = scelto
    return cache[md5]


def _chiavi_importate(db: Session, user_id: int) -> dict:
    """{(impronta, pagina, istante): fonte} delle righe gia' importate della persona."""
    righe = db.execute(text(
        "SELECT impronta, pagina, istante, fonte_id FROM righe_di_lettura "
        "WHERE user_id = :u AND origine = 'koreader_import'"), {"u": user_id})
    return {(m, p, _epoch(i)): f for m, p, i, f in righe}


def importa_una_fonte(db: Session, fonte, scrivi: bool = True, solo_impronta: Optional[str] = None) -> dict:
    """
    Importa lo storico di una fonte (un dict con le colonne di
    `fonti_di_lettura`). Con `scrivi=False` conta soltanto. Non fa commit.
    Con `solo_impronta` guarda solo le righe di quel file: e' «questo e' il
    libro X» delle letture fuori biblioteca (A7i), che deve far entrare lo
    storico di quel file e di nessun altro; i conti tornano su quelle righe.
    Torna il rapporto della fonte; `skipped` dice perche' una fonte non si e'
    letta. Solleva ContiCheNonTornano se i conti di un file letto non tornano.
    """
    rapporto = {"source": fonte["id"], "device": fonte["device_id"], "skipped": None,
                "before_plugin": 0, "imported": 0, "already_there": 0, "duplicates_of": {},
                "outside_library": 0, "same_moment": 0}
    confine = _epoch(fonte["primo_giorno_plugin"])
    if confine is None and fonte["eliminata_il"] is None:
        rapporto["skipped"] = "no_plugin_day_yet"
        return rapporto
    percorso = copia_della_fonte(fonte)
    if not percorso:
        rapporto["skipped"] = "no_statistics_copy"
        return rapporto
    try:
        righe = _leggi_la_copia(percorso, confine)
    except sqlite3.Error as exc:
        rapporto["skipped"] = f"unreadable: {type(exc).__name__}"
        return rapporto

    if solo_impronta is not None:
        righe = [r for r in righe if r[1] == solo_impronta]
    rapporto["before_plugin"] = len(righe)
    gia = _chiavi_importate(db, fonte["user_id"])
    cache: dict = {}
    doppie = Counter()
    nuove = []
    adesso = datetime.utcnow()
    for _id_libro, md5, istante, durata, pagina, pagine in righe:
        libro = _il_libro(db, md5, fonte["device_id"], cache)
        if libro is None:
            rapporto["outside_library"] += 1
            continue
        chiave = (md5, pagina, int(istante))
        di_chi = gia.get(chiave)
        if di_chi == fonte["id"]:
            rapporto["already_there"] += 1
            continue
        if di_chi is not None:
            doppie[di_chi] += 1
            continue
        gia[chiave] = fonte["id"]
        nuove.append({
            "fonte_id": fonte["id"], "user_id": fonte["user_id"], "istante": datetime.utcfromtimestamp(int(istante)),
            "durata": max(int(durata or 0), 0), "book_id": libro, "impronta": md5,
            "pagina": pagina, "pagine": pagine, "ricevuta_il": adesso,
        })
    rapporto["duplicates_of"] = {str(f): n for f, n in sorted(doppie.items())}

    if scrivi and nuove:
        prima = db.execute(text(
            "SELECT COUNT(*) FROM righe_di_lettura WHERE fonte_id = :f AND origine = 'koreader_import'"),
            {"f": fonte["id"]}).scalar()
        db.execute(text(
            "INSERT OR IGNORE INTO righe_di_lettura (fonte_id, user_id, n, tipo, istante, durata, book_id, impronta,"
            " pagina, pagine, origine, formato, ricevuta_il) "
            "VALUES (:fonte_id, :user_id, NULL, 'page', :istante, :durata, :book_id, :impronta,"
            " :pagina, :pagine, 'koreader_import', 1, :ricevuta_il)"), nuove)
        dopo = db.execute(text(
            "SELECT COUNT(*) FROM righe_di_lettura WHERE fonte_id = :f AND origine = 'koreader_import'"),
            {"f": fonte["id"]}).scalar()
        rapporto["imported"] = dopo - prima
        # La chiave unica delle righe senza numero e' (fonte, origine, tipo,
        # istante, pagina): due libri della stessa copia con la stessa pagina
        # allo stesso istante ne fanno entrare uno solo. Si contano a parte.
        rapporto["same_moment"] = len(nuove) - rapporto["imported"]
    elif not scrivi:
        rapporto["imported"] = len(nuove)

    conti = (rapporto["imported"] + rapporto["already_there"] + sum(doppie.values())
             + rapporto["outside_library"] + rapporto["same_moment"])
    if conti != rapporto["before_plugin"]:
        raise ContiCheNonTornano(
            f"KOReader import, source {fonte['id']}: {rapporto['before_plugin']} rows before the plugin, "
            f"but imported + already there + duplicates + outside the library = {conti}")
    return rapporto


def _le_fonti(db: Session, solo: Optional[int] = None) -> list:
    # Le fonti dei browser (T4) non hanno uno storico di KOReader: senza
    # questo filtro finirebbero fra le saltate, «no_statistics_copy».
    sql = ("SELECT id, user_id, device_id, primo_giorno_plugin, eliminata_il, copia_statistiche "
           "FROM fonti_di_lettura WHERE tipo != 'web'")
    parametri = {}
    if solo is not None:
        sql += " AND id = :id"
        parametri["id"] = solo
    sql += " ORDER BY id"
    return [dict(r._mapping) for r in db.execute(text(sql), parametri)]


def importa(db: Session, scrivi: bool = True, solo: Optional[int] = None,
            solo_impronta: Optional[str] = None) -> dict:
    """
    Importa lo storico di tutte le fonti (o di una sola, `solo`; o di un
    file solo, `solo_impronta`, vedi importa_una_fonte). Non fa commit. Torna {"sources": [rapporto per fonte], "skipped": [...],
    "seconds": ...}. Le fonti saltate si scrivono anche nel registro.
    """
    from ..logging_utils import log_message
    inizio = time.monotonic()
    fonti = []
    saltate = []
    coppie = _righe_in_comune(db)
    for fonte in _le_fonti(db, solo):
        r = importa_una_fonte(db, fonte, scrivi=scrivi, solo_impronta=solo_impronta)
        fonti.append(r)
        if r["skipped"] and r["skipped"] != "no_plugin_day_yet":
            saltate.append({"source": r["source"], "reason": r["skipped"]})
            if scrivi:
                log_message("warning", "stats",
                            f"KOReader import: source {r['source']} skipped: {r['skipped']}")
    return {"sources": fonti, "skipped": saltate, "pairs": coppie,
            "seconds": round(time.monotonic() - inizio, 2)}


def _chiavi_della_copia(percorso: str) -> Optional[set]:
    """{(impronta, pagina, istante)} di tutta la copia, o None se non si legge."""
    try:
        conn = sqlite3.connect(f"file:{percorso}?mode=ro&immutable=1", uri=True)
        try:
            return {(m, p, int(t)) for m, p, t in conn.execute(
                "SELECT b.md5, p.page, p.start_time FROM page_stat_data p JOIN book b ON b.id = p.id_book "
                "WHERE b.md5 IS NOT NULL")}
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _righe_in_comune(db: Session) -> list:
    """Per ogni coppia di fonti della stessa persona: quante righe hanno in
    comune le loro copie (stessa impronta, pagina e istante). Solo una
    misura, per il rapporto: non cambia che cosa si importa."""
    chiavi = {}
    for f in _le_fonti(db):
        percorso = copia_della_fonte(f)
        k = _chiavi_della_copia(percorso) if percorso else None
        if k is not None:
            chiavi[f["id"]] = (f["user_id"], k)
    coppie = []
    ids = sorted(chiavi)
    for x, a in enumerate(ids):
        for b in ids[x + 1:]:
            if chiavi[a][0] == chiavi[b][0]:
                comuni = len(chiavi[a][1] & chiavi[b][1])
                if comuni:
                    coppie.append({"sources": [a, b], "common": comuni})
    return coppie
