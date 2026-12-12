"""
Se il legame fra il server e i lettori regge, e dove non regge.

**Il guasto che questo modulo cerca, spiegato da zero.** Un lettore e il
server devono poter dire «lo stesso libro». Dal 06/10/2026 lo fanno per
nome — biblioteca, numero (dalla 2.0 l'id del libro), formato — che e' immune a qualunque
riscrittura. Ma prima lo facevano confrontando un'**impronta** del file, un
campionamento a salti dei suoi byte, e quell'impronta resta come rete per
tutto quello che il nome non copre: un libro consegnato prima di quella data,
un file che sta solo sul lettore, un messaggio da un plugin vecchio.

Quella rete si logora in silenzio. Quando un EPUB si riscrive (l'indice
salvato dall'editor; fino al 24/11/2026 anche il conteggio pagine
incorporato) e l'impronta registrata non viene rifatta, descrive una
versione del file che non esiste piu'. Il lettore manda una nota, il server
non riconosce il libro, e la nota diventa orfana. **Nessuno se ne accorge**:
non c'e' un errore, c'e' un dato che non arriva.

Il 04/11/2026 su questo impianto erano 2 impronte su 8251 (il 04/10 erano
130: la differenza l'hanno fatta le riscritture di massa e il difetto
d'ordine corretto lo stesso giorno). Due su ottomila sembra niente, ma sono
due libri che perdono le note di chi li legge, e per saperlo bisognava che
scrivessi uno script a mano.

**Perche' si lancia a mano e non si conta sempre.** Misurare un'impronta
vuol dire aprire il file: 8217 file in 24 secondi, misurati. La pagina
Interventi conta le sue voci a ogni apertura, e 24 secondi di lettura disco
per aprire una pagina sarebbero inaccettabili — e inutili, perche' questo
non cambia da solo fra un'apertura e l'altra. Quindi: un controllo che si
chiede, con il suo avanzamento, e un risultato che resta.

**Tre categorie, e si riparano in modi diversi** — l'ordine e' quello di
quanto e' sicuro intervenire:

1. `da_ricalcolare` — l'impronta registrata non descrive il file che c'e'.
   Si ripara **dal lato server**: si rifa' il conto e si archivia la
   vecchia, cosi' un lettore che aveva scaricato la copia precedente
   continua a riconoscersi. Non tocca niente fuori dal server, quindi e'
   sempre reversibile.
2. `non_riconoscibili` — un libro che un lettore dichiara di avere, e la cui
   impronta di consegna non si risolve piu' in nessun modo. **Questo modulo
   non lo ripara**: la riparazione passerebbe dal dispositivo, e quella
   decisione e' rinviata (vedi il backlog, «quanto si puo' toccare sul
   dispositivo»). Si dice, e basta: e' il caso che perde dati, e sapere che
   esiste vale piu' che ripararlo male.
3. `senza_file` — righe che parlano di un file che non c'e' piu'. Innocue
   per il riconoscimento, ma gonfiano il conto e nascondono le altre due
   categorie. Si possono dimenticare.

**Lo stato sta nella coda dei lavori** (dalla tappa 1b del piano API). Il
controllo e' il lavoro `interventions.check_device_health`, corsia `bulk`
(vedi services/system_jobs.py): legge ogni file di ogni biblioteca, e' un
lavoro sulle biblioteche intere. Mentre gira scrive il suo stato parziale
nella sua riga (`result_json`), e alla fine lo stato finale. `stato()` legge
l'ultima riga di quel tipo, con la forma di sempre (StatoDelLegame): la
pagina Interventi non cambia, e l'ultimo controllo non si perde piu' a un
riavvio. Prima era un thread con lo stato in memoria.
"""

import hashlib
import os
import threading
import time
from typing import Optional

from .. import database, models, config
from ..istanti import quando
from ..calibre.library import CalibreLibrary
from ..logging_utils import log_message
from . import book_hash_service, book_records, fingerprints, jobs, system_jobs

# Lo stesso campionamento di KOReader: 1024 byte a offset che crescono per
# potenze di quattro. Rifatto qui e non preso da koreader_hash perche'
# questo modulo deve poter dire che l'impronta registrata e' SBAGLIATA, e
# chiedere la risposta giusta alla stessa funzione che l'ha prodotta non
# dimostrerebbe niente.
_PASSO = 1024
_SALTI = range(-1, 11)


def impronta_del_file(percorso: str) -> Optional[str]:
    try:
        with open(percorso, "rb") as f:
            md5 = hashlib.md5()
            for i in _SALTI:
                f.seek(_PASSO << (2 * i) if i >= 0 else 0)
                pezzo = f.read(_PASSO)
                if not pezzo:
                    break
                md5.update(pezzo)
            return md5.hexdigest()
    except OSError:
        return None


#: Tiene insieme il controllo «ce n'e' gia' uno?» e la messa in coda.
_lock = threading.Lock()

#: Ogni quanto, al massimo, il controllo scrive il suo stato parziale nella
#: riga: ottomila file in ventiquattro secondi non sono ottomila scritture.
_CHECKPOINT_SECONDS = 1.0

#: Le chiavi con gli elenchi: si copiano, non si condividono.
_ELENCHI = ("da_ricalcolare", "non_riconoscibili", "senza_file", "biblioteche_illeggibili")


def _stato_vuoto() -> dict:
    """Lo stato di un controllo mai partito."""
    return {
        "in_corso": False,
        "totale": 0,
        "fatti": 0,
        "biblioteca": None,
        # Le tre categorie, ognuna con le sue righe: non solo il conteggio,
        # perche' «due impronte sbagliate» non si ripara, «questi due libri» si'.
        "da_ricalcolare": [],
        "non_riconoscibili": [],
        "senza_file": [],
        # Una biblioteca che non si apre non dice NIENTE sui suoi libri, ed e' la
        # stessa regola di libri_scomparsi: un disco scollegato non deve far
        # dichiarare rotto tutto quello che contiene.
        "biblioteche_illeggibili": [],
        "iniziato": None,
        "finito": None,
    }


#: Le chiavi che il gestore scrive nella riga del lavoro.
_CHIAVI_DEL_LAVORO = ("totale", "fatti", "biblioteca") + _ELENCHI


def stato() -> dict:
    """
    Lo stato dell'ultimo controllo, letto dalla coda: in corso vuol dire in
    attesa o in lavorazione, `iniziato` e' quando e' stato chiesto, `finito`
    quando ha finito.
    """
    s = _stato_vuoto()
    job = system_jobs.latest(system_jobs.DEVICE_HEALTH)
    if job is None:
        return s
    scritto = system_jobs.read_state(job)
    for chiave in _CHIAVI_DEL_LAVORO:
        if chiave in scritto:
            s[chiave] = list(scritto[chiave]) if chiave in _ELENCHI else scritto[chiave]
    in_corso = job.status in jobs.ACTIVE
    s["in_corso"] = in_corso
    s["iniziato"] = quando(job.created_at)
    s["finito"] = None if in_corso else quando(job.finished_at)
    if not in_corso:
        s["biblioteca"] = None
    return s


def per_chi(db, utente, s: dict) -> dict:
    """
    Lo stato del controllo come lo puo' vedere `utente` (11/12/2026).

    **Perche'.** Il controllo gira una volta per tutto il server e scrive un
    documento solo: titoli e percorsi dei libri di tutte le biblioteche, nomi
    dei lettori e percorsi sui lettori di tutte le persone. Chi non e'
    amministratore (o fondatore) ne vede soltanto le voci delle biblioteche
    che legge e dei lettori suoi; anche i conteggi (`totale`, `fatti`) sono
    rifatti sulle sue biblioteche, perche' quelli di tutto il server direbbero
    quante voci altrui ci sono. Si filtra quando si legge: la rotta vecchia,
    quella di /api/v1 e /api/v1/jobs passano tutte da qui.
    """
    if s is None or utente is None or utente.is_admin or utente.is_founder:
        return s
    from . import permessi
    visibili = {b.folder_name for b in permessi.biblioteche_visibili(db, utente)}
    miei = {d.id for d in db.query(models.Device.id).filter(models.Device.user_id == utente.id)}
    v = dict(s)
    for chiave in ("da_ricalcolare", "senza_file"):
        if chiave in v:
            v[chiave] = [x for x in (v[chiave] or []) if x.get("library") in visibili]
    if "non_riconoscibili" in v:
        v["non_riconoscibili"] = [x for x in (v["non_riconoscibili"] or []) if x.get("device_id") in miei]
    if "biblioteche_illeggibili" in v:
        v["biblioteche_illeggibili"] = [n for n in (v["biblioteche_illeggibili"] or []) if n in visibili]
    if v.get("biblioteca") not in visibili:
        v["biblioteca"] = None
    if "totale" in v:
        totale = int(v.get("totale") or 0)
        fatti = int(v.get("fatti") or 0)
        miei_totale = sum(len(fingerprints.live_of_library(db, n)) for n in visibili)
        v["totale"] = miei_totale
        v["fatti"] = round(fatti * miei_totale / totale) if totale else 0
    return v


def lavoro_per_chi(db, utente, dato: dict) -> dict:
    """Un lavoro `interventions.check_device_health` serializzato
    (jobs.serialize) come lo puo' vedere `utente`: il risultato filtrato con
    `per_chi`, le biblioteche del payload solo le sue, e il messaggio di
    avanzamento (il nome della biblioteca in corso) solo se e' sua."""
    if dato.get("kind") != system_jobs.DEVICE_HEALTH or utente is None or utente.is_admin or utente.is_founder:
        return dato
    from . import permessi
    visibili = {b.folder_name for b in permessi.biblioteche_visibili(db, utente)}
    v = dict(dato)
    if isinstance(v.get("result"), dict):
        v["result"] = per_chi(db, utente, v["result"])
    if isinstance(v.get("payload"), dict) and "libraries" in v["payload"]:
        v["payload"] = {**v["payload"], "libraries": [n for n in v["payload"]["libraries"] or [] if n in visibili]}
    if v.get("progress_message") not in visibili:
        v["progress_message"] = None
    if isinstance(v.get("result"), dict) and "totale" in v["result"]:
        v["progress_current"], v["progress_total"] = v["result"]["fatti"], v["result"]["totale"]
    return v


def avvia(nomi_biblioteche: list, user_id=None) -> bool:
    """
    Mette in coda il controllo. Torna False se ce n'e' gia' uno in corso — e
    la guardia sta qui, non nella pagina: due schede del browser aperte sulla
    stessa pagina non devono poter far partire due giri sugli stessi file.
    """
    return avvia_lavoro(nomi_biblioteche, user_id=user_id) is not None


def avvia_lavoro(nomi_biblioteche: list, user_id=None) -> Optional[int]:
    """
    Come `avvia`, ma torna l'id del lavoro messo in coda, o None se ce n'era
    gia' uno in corso. Serve alla rotta v1, che risponde 202 col lavoro
    (api/interventions_v1.py); la rotta vecchia passa da `avvia`.
    """
    with _lock:
        if jobs.active(system_jobs.DEVICE_HEALTH):
            return None
        return system_jobs.check_device_health(list(nomi_biblioteche), user_id=user_id)


class _Giro:
    """Lo stato di un controllo in corso, e il modo di scriverlo nella riga
    del lavoro senza farlo a ogni file."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.s = {"totale": 0, "fatti": 0, "biblioteca": None,
                  "da_ricalcolare": [], "non_riconoscibili": [], "senza_file": [],
                  "biblioteche_illeggibili": []}
        self._ultima = 0.0

    def salva(self, subito: bool = False) -> None:
        adesso = time.monotonic()
        if not subito and adesso - self._ultima < _CHECKPOINT_SECONDS:
            return
        self._ultima = adesso
        system_jobs.save_state(self.ctx.job_id, self.s)
        self.ctx.progress(self.s["fatti"], self.s["totale"], self.s["biblioteca"])
        # Fra un passo e l'altro: un annullamento chiesto dalla coda arriva qui.
        self.ctx.check()


def run_job(ctx) -> dict:
    """Il gestore di `interventions.check_device_health`, nel lavoratore
    della corsia `bulk`. Torna lo stato finale, che il motore scrive nella
    riga."""
    nomi = list(ctx.payload.get("libraries") or [])
    giro = _Giro(ctx)
    giro.salva(subito=True)
    db = database.SessionLocal()
    try:
        _controlla_le_impronte(db, nomi, giro)
        _controlla_i_lettori(db, giro)
    finally:
        db.close()
    s = giro.s
    s["biblioteca"] = None
    log_message(
        "info", "devices",
        f"Reader-link check: {len(s['da_ricalcolare'])} fingerprints to redo, "
        f"{len(s['non_riconoscibili'])} books that cannot be recognised, "
        f"{len(s['senza_file'])} rows with no file",
    )
    return s


def _controlla_le_impronte(db, nomi: list, giro: _Giro) -> None:
    stato_ = giro.s
    righe_per_biblioteca = {}
    for nome in nomi:
        righe_per_biblioteca[nome] = fingerprints.live_of_library(db, nome)
    stato_["totale"] = sum(len(v) for v in righe_per_biblioteca.values())
    giro.salva(subito=True)

    for nome, righe in righe_per_biblioteca.items():
        stato_["biblioteca"] = nome
        giro.salva(subito=True)
        try:
            lib = CalibreLibrary(config.library_path(nome))
            titoli = {b["id"]: b.get("title") for b in lib.list_books()}
        except Exception:
            # Non si afferma niente sui libri di una biblioteca che non si
            # apre, e si dice che non si e' potuto guardare.
            stato_["biblioteche_illeggibili"].append(nome)
            stato_["fatti"] += len(righe)
            continue

        for bh in righe:
            percorso = lib.get_format_file_path(bh.book_id, bh.format or "EPUB")
            if not percorso or not os.path.exists(percorso):
                stato_["senza_file"].append({
                    "book_id": bh.book_id, "library": nome,
                    "format": bh.format,
                    "title": titoli.get(bh.book_id),
                    "in_biblioteca": bh.book_id in titoli,
                })
                stato_["fatti"] += 1
                giro.salva()
                continue
            vera = impronta_del_file(percorso)
            if vera and vera != bh.file_hash:
                stato_["da_ricalcolare"].append({
                    "book_id": bh.book_id, "library": nome,
                    "format": bh.format,
                    "title": titoli.get(bh.book_id),
                    "registrata": bh.file_hash, "vera": vera,
                    # Una riga «verificata» che sbaglia e' peggio di una
                    # forzata a mano da un accoppiamento: quella e'
                    # sbagliata per scelta, questa mente.
                    "verified": bool(bh.verified),
                })
            stato_["fatti"] += 1
            giro.salva()


def _controlla_i_lettori(db, giro: _Giro) -> None:
    """I libri che un lettore dice di avere, e che il server non sa piu' nominare.

    **Perche' NON si chiama il risolutore con `device_id`.** Il risolutore ha
    tre livelli, e il terzo e' «l'impronta che risulta consegnata a QUESTO
    dispositivo», cioe' il campo di questa riga. Interrogarlo cosi' vuol dire
    chiedergli se la riga conferma sé stessa: risponde sempre si', e un
    controllo costruito in quel modo non trova mai niente — era il primo
    difetto di questo modulo, trovato dalla sua prova, dopo che su 317 righe
    vere ne aveva dichiarate zero da sistemare.

    Si guardano quindi i due livelli che vengono da FUORI: l'impronta viva del
    file e quelle archiviate. Se nessuno dei due riconosce l'impronta, quella
    riga si regge solo su sé stessa — funziona finche' non viene ricostruita, e
    merita di essere nominata.

    Una riga senza impronta di consegna non e' un guasto: vuol dire che non le
    e' mai servita.
    """
    righe = db.query(models.DeviceBook).filter(
        models.DeviceBook.status == "synced",
        models.DeviceBook.delivery_hash.isnot(None),
    ).all()
    nomi_dispositivi = {d.id: d.name for d in db.query(models.Device).all()}
    da_dire = [r for r in righe if not fingerprints.is_known(db, r.delivery_hash)]
    cartelle = book_records.libraries_of(db, [r.book_id for r in da_dire])
    for r in da_dire:
        giro.s["non_riconoscibili"].append({
            "id": r.id, "device_id": r.device_id,
            "device_name": nomi_dispositivi.get(r.device_id),
            # Il libro (books.id) e la sua biblioteca, solo come
            # informazione; vuoti se il libro non c'e' piu'.
            "book_id": r.book_id, "library": cartelle.get(r.book_id),
            "format": r.format, "device_path": r.device_path,
            "delivery_hash": r.delivery_hash,
            # L'identita' c'e' quasi sempre, e cambia il significato della
            # riga: con lei il libro si riconosce comunque per nome (la
            # copia sul lettore porta il suo nome, `device_key_*`), e
            # l'impronta che non risolve e' un difetto di contabilita',
            # non una perdita di dati. Dalla migrazione 30 il nome porta a
            # un libro solo se la riga ha ancora il suo libro.
            "ha_identita": r.book_id is not None,
        })


def _id_della_voce(v) -> Optional[int]:
    """L'id del libro (books.id) di una voce mandata dalla pagina, o None."""
    try:
        return int(v.get("book_id"))
    except (TypeError, ValueError, AttributeError):
        return None


def ricalcola(db, voci: list) -> dict:
    """
    Rifa' le impronte indicate, archiviando la vecchia.

    Ricontrolla ogni voce invece di fidarsi di quello che la pagina ha
    mandato: fra il controllo e il clic possono passare minuti, e un file
    puo' essere cambiato di nuovo. Una voce che ormai e' a posto non si
    tocca e si conta a parte, perche' «rifatte 5 su 7» con 2 gia' a posto e'
    un esito diverso da «rifatte 5, 2 fallite».

    Ogni voce dice il libro con `book_id` (e il formato): la biblioteca la
    sa il catalogo, e un `library` mandato dalla pagina non conta.
    """
    rifatte, gia_a_posto, non_riuscite = 0, 0, []
    cartelle = book_records.libraries_of(db, [_id_della_voce(v) for v in voci])
    per_biblioteca = {}
    for v in voci:
        per_biblioteca.setdefault(cartelle.get(_id_della_voce(v)), []).append(v)

    for nome, elenco in per_biblioteca.items():
        try:
            if nome is None:
                raise LookupError("book not in the catalogue")
            lib = CalibreLibrary(config.library_path(nome))
        except Exception:
            non_riuscite.extend(str(v.get("book_id")) for v in elenco)
            continue
        for v in elenco:
            cid, fmt = _id_della_voce(v), (v.get("format") or "EPUB")
            percorso = lib.get_format_file_path(cid, fmt)
            if not percorso or not os.path.exists(percorso):
                non_riuscite.append(str(cid))
                continue
            vera = impronta_del_file(percorso)
            riga = fingerprints.live(db, cid, fmt)
            if not vera or not riga:
                non_riuscite.append(str(cid))
                continue
            if riga.file_hash == vera:
                gia_a_posto += 1
                continue
            # Passa da upsert_book_hash e non da una scrittura diretta: e' lui
            # che fa storica la vecchia impronta, ed e'
            # esattamente la cosa che era mancata quando queste righe si sono
            # rotte.
            book_hash_service.upsert_book_hash(db, cid, fmt, percorso)
            rifatte += 1
    db.commit()
    if rifatte:
        log_message("info", "devices",
                    f"Fingerprints redone by the reader-link check: {rifatte}")
    # Lo stato dell'ultimo controllo non descrive piu' la realta' per le
    # voci rifatte: si tolgono, cosi' la pagina non ripropone un'azione gia'
    # fatta.
    if rifatte:
        _togli_dallo_stato("da_ricalcolare", voci)
    return {"rifatte": rifatte, "gia_a_posto": gia_a_posto, "non_riuscite": non_riuscite}


def dimentica_righe_senza_file(db, voci: list) -> dict:
    """
    Toglie le impronte vive che parlano di un file che non c'e' (le
    storiche restano: un lettore puo' avere ancora quella copia).

    Ricontrolla, come sopra: una riga il cui file e' RICOMPARSO non si
    cancella. Succede per davvero — una biblioteca su un disco esterno che
    torna collegato.
    """
    tolte, tornate = 0, 0
    cartelle = book_records.libraries_of(db, [_id_della_voce(v) for v in voci])
    for v in voci:
        cid, fmt = _id_della_voce(v), (v.get("format") or "EPUB")
        nome = cartelle.get(cid)
        if nome is None:
            # Un libro che il catalogo non ha: nessun file da cercare, e
            # nessuna impronta viva da togliere (se ne va col libro).
            continue
        try:
            lib = CalibreLibrary(config.library_path(nome))
            percorso = lib.get_format_file_path(cid, fmt)
        except Exception:
            # Biblioteca illeggibile: non si cancella niente. Un disco
            # scollegato non e' un libro scomparso.
            continue
        if percorso and os.path.exists(percorso):
            tornate += 1
            continue
        if fingerprints.drop_live(db, cid, fmt):
            tolte += 1
    db.commit()
    if tolte:
        _togli_dallo_stato("senza_file", voci)
    return {"tolte": tolte, "tornate": tornate}


def _togli_dallo_stato(chiave: str, voci: list) -> None:
    """Toglie dall'elenco `chiave` dell'ultimo controllo le voci appena
    sistemate, nella riga del suo lavoro."""
    job = system_jobs.latest(system_jobs.DEVICE_HEALTH)
    scritto = system_jobs.read_state(job)
    if not scritto or chiave not in scritto:
        return
    fatte = {(_id_della_voce(v), v.get("format")) for v in voci}
    scritto[chiave] = [x for x in scritto[chiave] if (x["book_id"], x["format"]) not in fatte]
    system_jobs.save_state(job.id, scritto)
