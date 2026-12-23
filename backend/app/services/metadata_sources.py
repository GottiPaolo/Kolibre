"""
Il registro delle fonti dei metadati e chi le interroga (piano dei metadati,
tappa M2, 22/12/2026).

**Da zero.** Una «fonte» e' un catalogo o un servizio esterno che conosce i
libri: Open Library, Google Books, Wikidata, e dalla tappa M3 il catalogo
delle biblioteche italiane (SBN) e le altre biblioteche nazionali. Il modo
di interrogarla sta in services/metadata_scraper.py; qui c'e' quello che
serve per usarne tante insieme:

  * **il contratto** di ogni fonte (`Fonte`): che cos'e', in quali lingue e'
    forte, quali campi sa dare, se le serve una chiave e se c'e', quante
    richieste regge, la pagina del libro sulla fonte, e un **caso di
    prova**: un libro noto che deve trovare;
  * **l'ordine** (decisione D10 del 22/12): le fonti si interrogano
    una dopo l'altra, prima quelle forti nella lingua del libro, poi le
    altre nell'ordine delle impostazioni; ci si ferma appena il candidato
    migliore ha tutti i campi (D3: tutti tranne il numero di pagine).
    Ogni fonte ha il suo tempo massimo, la ricerca intera un tetto;
  * **la cache** di ogni fonte, per CACHE_GIORNI: la stessa domanda alla
    stessa fonte non si rifa'. Si tengono le risposte, mai gli errori;
  * **il limite di richieste**: fra due richieste alla stessa fonte passa
    almeno il suo intervallo, per non farsi bloccare;
  * **la salute**: dopo FALLIMENTI_PER_LA_PAUSA errori, blocchi o risposte
    lente di fila la fonte si mette in pausa da se' per PAUSA_MINUTI, e le
    ricerche la saltano dicendolo; ogni giorno la manutenzione la prova
    con il suo caso di prova. Lo stato si vede nelle impostazioni e come
    avviso durante la ricerca (D11);
  * **le impostazioni**: ogni fonte si accende e si spegne, e si ordina.

**Niente codice scaricato.** Al contrario di Calibre, che aggiorna le sue
fonti scaricando ed eseguendo codice, una fonte nuova o corretta arriva con
una versione nuova di Kolibre.

**Il registro del server** dice per ogni ricerca com'e' andata ogni fonte
(metadati M0): stati, conteggi e millisecondi, mai titoli ne' autori.
"""

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait as futures_wait
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Optional

from ..logging_utils import log_message

#: Dopo quanti fallimenti di fila una fonte va in pausa da se', e per quanto.
FALLIMENTI_PER_LA_PAUSA = 5
PAUSA_MINUTI = 60
#: Quanti giorni vale la risposta di una fonte a una domanda.
CACHE_GIORNI = 7
#: Il tetto della ricerca intera, in secondi: le fonti sono una dopo
#: l'altra, e chi aspetta e' una persona davanti alla pagina.
TETTO_DELLA_RICERCA = 30.0

#: I campi che, pieni nel candidato migliore, fermano la ricerca (D3: tutti
#: tranne il numero di pagine; i campi dell'opera arrivano con M3).
CAMPI_CHE_FERMANO = ("title", "author", "isbn", "publisher", "language", "pubdate",
                     "description", "tags", "cover_url")

#: Gli stati del registro che contano come un fallimento della fonte.
_FALLIMENTI = {"error", "blocked", "slow"}

IMPOSTAZIONE = "metadata_sources"


@dataclass
class Fonte:
    """Il contratto di una fonte dei metadati."""
    #: Il nome stabile nell'API e nelle impostazioni.
    key: str
    #: Il nome che si mostra, e che sta in `source` dei candidati.
    name: str
    #: `catalog` (il catalogo di una biblioteca), `api` (un servizio).
    kind: str
    #: Dove e' forte: codici di lingua (ISO 639-2). Vuoto: dappertutto
    #: allo stesso modo.
    languages: tuple
    #: I campi che sa dare (i nomi dei candidati).
    fields: tuple
    #: `edition` se descrive le edizioni, `work` se descrive le opere.
    level: str
    #: La ricerca per titolo e autore: (titolo, autore) -> candidati. Il
    #: suo esito lo trova nel thread (metadata_scraper._esito_corrente).
    cerca: Callable
    #: La ricerca per ISBN, se la fonte la sa fare: (isbn) -> candidati.
    #: Quando il libro ha un ISBN si prova prima questa (tappa M3).
    cerca_isbn: Optional[Callable] = None
    #: Secondi da lasciare fra due richieste.
    intervallo: float = 1.0
    #: Il tempo massimo di una ricerca, in secondi.
    tempo_massimo: float = 15.0
    needs_key: bool = False
    #: (db) -> bool: se la chiave c'e'. Senza chiave la fonte e' «non
    #: configurata», non rotta.
    configurata: Optional[Callable] = None
    #: La pagina del libro sulla fonte, da un candidato: (identificatori) -> url.
    pagina: Optional[Callable] = None
    #: Il caso di prova: un libro noto, e quanti campi deve trovare almeno.
    prova: dict = field(default_factory=dict)
    #: Le impostazioni proprie della fonte (dalla tappa M3: la chiave di
    #: Google), come elenco di {key, type, label}: il sito ne fa il modulo.
    settings: tuple = ()


def _scraper():
    from . import metadata_scraper
    return metadata_scraper


def _cataloghi():
    from . import metadata_cataloghi
    return metadata_cataloghi


# Le fonti passano dagli attributi del modulo al momento della chiamata
# (`_scraper()._search_open_library`), non dalle funzioni catturate qui: le
# prove sostituiscono quegli attributi con fonti finte.
FONTI = [
    Fonte(
        key="open_library", name="Open Library", kind="catalog", languages=("eng",), level="edition",
        fields=("title", "author", "isbn", "publisher", "language", "pubdate", "tags", "cover_url"),
        cerca=lambda t, a: _scraper()._search_open_library(t, a), intervallo=1.0,
        pagina=lambda ids: (f"https://openlibrary.org/books/{ids['openlibrary']}" if ids.get("openlibrary") else None),
        prova={"title": "Bukharin and the Bolshevik Revolution", "author": "Stephen F. Cohen", "min_fields": 4},
    ),
    Fonte(
        key="google_books", name="Google Books", kind="api", languages=(), level="edition",
        fields=("title", "author", "isbn", "publisher", "language", "pubdate", "description", "tags", "cover_url"),
        cerca=lambda t, a: _scraper()._search_google_books(t, a), intervallo=0.5,
        pagina=lambda ids: (f"https://books.google.com/books?id={ids['google']}" if ids.get("google") else None),
        prova={"title": "The Name of the Rose", "author": "Umberto Eco", "min_fields": 4},
    ),
    Fonte(
        key="wikidata", name="Wikidata", kind="api", languages=(), level="work",
        fields=("title", "author", "original_title", "original_language", "first_published", "tags"),
        cerca=lambda t, a: _scraper()._search_wikidata(t, a), intervallo=1.0,
        pagina=lambda ids: (f"https://www.wikidata.org/wiki/{ids['wikidata']}" if ids.get("wikidata") else None),
        prova={"title": "The Name of the Rose", "author": "Umberto Eco", "min_fields": 2},
    ),
    # Le biblioteche (tappa M3, services/metadata_cataloghi.py): descrivono
    # l'edizione che hanno in mano, coi traduttori e la collana.
    Fonte(
        key="sbn", name="SBN", kind="catalog", languages=("ita",), level="edition",
        fields=("title", "subtitle", "author", "contributors", "isbn", "publisher", "language", "pubdate",
                "collection", "collection_number", "original_title", "original_language"),
        cerca=lambda t, a: _cataloghi().cerca_sbn(t, a),
        cerca_isbn=lambda i: _cataloghi().cerca_sbn_isbn(i), intervallo=1.0,
        prova={"title": "Gomorra", "author": "Roberto Saviano", "min_fields": 4},
    ),
    Fonte(
        key="bnf", name="BnF", kind="catalog", languages=("fra", "fre"), level="edition",
        fields=("title", "subtitle", "author", "contributors", "isbn", "publisher", "language", "pubdate",
                "collection", "collection_number", "original_title", "original_language", "tags"),
        cerca=lambda t, a: _cataloghi().cerca_sru("BnF", t, a),
        cerca_isbn=lambda i: _cataloghi().cerca_sru_isbn("BnF", i), intervallo=1.0,
        pagina=lambda ids: None,
        prova={"title": "Madame Bovary", "author": "Flaubert", "min_fields": 4},
    ),
    Fonte(
        key="dnb", name="DNB", kind="catalog", languages=("deu", "ger"), level="edition",
        fields=("title", "subtitle", "author", "contributors", "isbn", "publisher", "language", "pubdate",
                "collection", "collection_number", "original_title", "original_language"),
        cerca=lambda t, a: _cataloghi().cerca_sru("DNB", t, a),
        cerca_isbn=lambda i: _cataloghi().cerca_sru_isbn("DNB", i), intervallo=1.0,
        pagina=lambda ids: (f"https://d-nb.info/{ids['dnb']}" if ids.get("dnb") else None),
        prova={"title": "Die Verwandlung", "author": "Kafka", "min_fields": 4},
    ),
    Fonte(
        key="loc", name="Library of Congress", kind="catalog", languages=("eng",), level="edition",
        fields=("title", "subtitle", "author", "contributors", "isbn", "publisher", "language", "pubdate",
                "collection", "collection_number", "original_title", "original_language", "description",
                "tags"),
        cerca=lambda t, a: _cataloghi().cerca_sru("Library of Congress", t, a),
        cerca_isbn=lambda i: _cataloghi().cerca_sru_isbn("Library of Congress", i), intervallo=1.0,
        pagina=lambda ids: (f"https://lccn.loc.gov/{ids['lccn']}" if ids.get("lccn") else None),
        prova={"title": "Bukharin and the Bolshevik Revolution", "author": "Cohen", "min_fields": 4},
    ),
]


def per_chiave(key: str) -> Optional[Fonte]:
    return next((f for f in FONTI if f.key == key), None)


# ── Le impostazioni ──────────────────────────────────────────────────────

def leggi_impostazioni(db) -> list:
    """Le fonti nell'ordine delle impostazioni: [{key, enabled}], tutte (una
    fonte nuova, che le impostazioni non conoscono, va in fondo accesa)."""
    from . import app_settings
    valore = app_settings.get_setting(db, IMPOSTAZIONE, {"order": [], "disabled": []})
    ordine = [k for k in valore.get("order") or [] if per_chiave(k)]
    ordine += [f.key for f in FONTI if f.key not in ordine]
    spente = set(valore.get("disabled") or [])
    return [{"key": k, "enabled": k not in spente} for k in ordine]


def scrivi_impostazioni(db, voci: list) -> list:
    """Scrive l'ordine e le accese: `voci` e' [{key, enabled}] nell'ordine
    voluto; le fonti che mancano restano dopo, come erano. Una chiave che
    non c'e': ValueError. Conferma."""
    from . import app_settings
    sconosciute = [v.get("key") for v in voci if not per_chiave(v.get("key") or "")]
    if sconosciute:
        raise ValueError(f"unknown metadata sources: {', '.join(map(str, sconosciute))}")
    attuali = {v["key"]: v["enabled"] for v in leggi_impostazioni(db)}
    ordine = list(dict.fromkeys(v["key"] for v in voci))
    for k in attuali:
        if k not in ordine:
            ordine.append(k)
    accese = {**attuali, **{v["key"]: bool(v.get("enabled", attuali.get(v["key"], True))) for v in voci}}
    app_settings.set_setting(db, IMPOSTAZIONE, {"order": ordine, "disabled": [k for k in ordine if not accese[k]]})
    return leggi_impostazioni(db)


# ── La salute ────────────────────────────────────────────────────────────

def _riga_di_salute(db, key: str, crea: bool = True):
    from .. import models
    riga = db.get(models.MetadataSourceHealth, key)
    if riga is None and crea:
        riga = models.MetadataSourceHealth(source=key, consecutive_failures=0)
        db.add(riga)
    return riga


def stato_di_salute(riga, adesso: Optional[datetime] = None) -> str:
    """ok, failing (qualche fallimento di fila), paused, broken (l'ultimo
    caso di prova non e' andato), unknown (mai usata)."""
    adesso = adesso or datetime.utcnow()
    if riga is None:
        return "unknown"
    if riga.paused_until is not None and riga.paused_until > adesso:
        return "paused"
    if riga.last_check_ok is False:
        return "broken"
    if riga.consecutive_failures:
        return "failing"
    if riga.last_ok_at is None and riga.last_check_ok is None:
        return "unknown"
    return "ok"


def segna_esito(db, key: str, stato: str, adesso: Optional[datetime] = None) -> None:
    """Il conto della salute dopo una risposta della fonte (stato del
    registro: found, empty, error, quota, slow, blocked). Non conferma."""
    adesso = adesso or datetime.utcnow()
    riga = _riga_di_salute(db, key)
    if stato in ("found", "empty"):
        riga.consecutive_failures = 0
        riga.last_ok_at = adesso
        return
    if stato == "quota":
        # La quota del giorno non e' un guasto: si riprova piu' tardi.
        riga.last_failure, riga.last_failure_at = stato, adesso
        return
    if stato in _FALLIMENTI:
        riga.consecutive_failures = (riga.consecutive_failures or 0) + 1
        riga.last_failure, riga.last_failure_at = stato, adesso
        if riga.consecutive_failures >= FALLIMENTI_PER_LA_PAUSA:
            riga.paused_until = adesso + timedelta(minutes=PAUSA_MINUTI)
            riga.consecutive_failures = 0
            log_message("warning", "metadata", f"Source {key} paused for {PAUSA_MINUTI} minutes after "
                        f"{FALLIMENTI_PER_LA_PAUSA} failures in a row")


def salute(db, key: str) -> dict:
    """La salute di una fonte nella forma dell'API (istanti come datetime)."""
    riga = _riga_di_salute(db, key, crea=False)
    return {
        "state": stato_di_salute(riga),
        "consecutive_failures": (riga.consecutive_failures if riga else 0) or 0,
        "paused_until": riga.paused_until if riga else None,
        "last_ok_at": riga.last_ok_at if riga else None,
        "last_failure_at": riga.last_failure_at if riga else None,
        "last_failure": riga.last_failure if riga else None,
        "last_check_at": riga.last_check_at if riga else None,
        "last_check_ok": riga.last_check_ok if riga else None,
        "last_check_fields": riga.last_check_fields if riga else None,
    }


def configurata(db, fonte: Fonte) -> bool:
    return fonte.configurata(db) if fonte.configurata else True


# ── La cache ─────────────────────────────────────────────────────────────

def chiave_della_domanda(*parti) -> str:
    """L'impronta di una domanda: la domanda in chiaro non si tiene."""
    testo = json.dumps([" ".join(str(p or "").lower().split()) for p in parti], ensure_ascii=False)
    return hashlib.sha256(testo.encode("utf-8")).hexdigest()


def leggi_cache(db, key: str, domanda: str, adesso: Optional[datetime] = None):
    from .. import models
    adesso = adesso or datetime.utcnow()
    riga = db.query(models.MetadataSourceCache).filter(
        models.MetadataSourceCache.source == key, models.MetadataSourceCache.query_key == domanda,
        models.MetadataSourceCache.expires_at > adesso).first()
    if riga is None:
        return None
    try:
        dati = json.loads(riga.result_json)
    except ValueError:
        return None
    return dati if isinstance(dati, list) else None


def scrivi_cache(db, key: str, domanda: str, risultati: list, adesso: Optional[datetime] = None) -> None:
    from .. import models
    adesso = adesso or datetime.utcnow()
    riga = db.query(models.MetadataSourceCache).filter(
        models.MetadataSourceCache.source == key, models.MetadataSourceCache.query_key == domanda).first()
    if riga is None:
        riga = models.MetadataSourceCache(source=key, query_key=domanda)
        db.add(riga)
    riga.result_json = json.dumps(risultati, ensure_ascii=False)
    riga.fetched_at = adesso
    riga.expires_at = adesso + timedelta(days=CACHE_GIORNI)


def pulisci_cache(db, adesso: Optional[datetime] = None) -> int:
    """Toglie le risposte scadute; torna quante. Non conferma."""
    from .. import models
    adesso = adesso or datetime.utcnow()
    return db.query(models.MetadataSourceCache).filter(
        models.MetadataSourceCache.expires_at <= adesso).delete(synchronize_session=False)


# ── Il limite di richieste ───────────────────────────────────────────────

_ultima_richiesta: dict = {}
_lucchetto_del_limite = threading.Lock()


def aspetta_il_turno(fonte: Fonte) -> None:
    """Aspetta che dall'ultima richiesta a questa fonte sia passato il suo
    intervallo, e prende il turno."""
    with _lucchetto_del_limite:
        adesso = time.monotonic()
        prossimo = _ultima_richiesta.get(fonte.key, 0.0) + fonte.intervallo
        attesa = max(0.0, prossimo - adesso)
        _ultima_richiesta[fonte.key] = adesso + attesa
    if attesa:
        time.sleep(attesa)


# ── L'ordine ─────────────────────────────────────────────────────────────

def ordine_per_il_libro(voci: list, lingua: str = "") -> list:
    """Le fonti accese nell'ordine per questo libro: prima quelle forti
    nella sua lingua, poi le altre, ciascun gruppo nell'ordine delle
    impostazioni (D10)."""
    accese = [per_chiave(v["key"]) for v in voci if v["enabled"] and per_chiave(v["key"])]
    lingua = (lingua or "").lower()
    if not lingua:
        return accese
    return [f for f in accese if lingua in f.languages] + [f for f in accese if lingua not in f.languages]


def pieno(candidato: Optional[dict]) -> bool:
    return bool(candidato) and all(candidato.get(c) for c in CAMPI_CHE_FERMANO)


# ── La ricerca ───────────────────────────────────────────────────────────

def _con_db(funzione, *argomenti, predefinito=None):
    """Una lettura o una scrittura della cache, della salute o delle
    impostazioni: se il database non risponde la ricerca va avanti senza
    (il registro lo dice), non fallisce."""
    from .. import database
    db = database.SessionLocal()
    try:
        valore = funzione(db, *argomenti)
        db.commit()
        return valore
    except Exception as exc:
        db.rollback()
        log_message("warning", "metadata", f"Metadata sources bookkeeping skipped: {type(exc).__name__}")
        return predefinito
    finally:
        db.close()


def interroga(fonte: Fonte, esito, titolo: str, autore: str, misura, isbn: str = "") -> list:
    """Una fonte, con la cache, il turno e il tempo massimo. Torna i
    candidati; lo stato va in `esito`. `misura` e' la funzione del thread
    (metadata_scraper._misura), che tiene l'esito a portata della fonte.

    Con un `isbn`, una fonte che sa cercare per ISBN si prova prima cosi';
    se non trova niente, per titolo e autore (tappa M3)."""
    if isbn and fonte.cerca_isbn is not None:
        per_isbn = _interroga_una_domanda(fonte, esito, chiave_della_domanda("isbn", isbn), misura,
                                          lambda _t, _a: fonte.cerca_isbn(isbn), titolo, autore)
        if per_isbn or esito.stato_del_registro(fonte.name) not in ("found", "empty") or not (titolo or "").strip():
            return per_isbn
    return _interroga_una_domanda(fonte, esito, chiave_della_domanda("title-author", titolo, autore), misura,
                                  fonte.cerca, titolo, autore)


def _interroga_una_domanda(fonte: Fonte, esito, domanda: str, misura, cerca, titolo: str, autore: str) -> list:
    in_cache = _con_db(leggi_cache, fonte.key, domanda)
    if in_cache is not None:
        esito.avvia(fonte.name)
        esito.chiudi(fonte.name, len(in_cache))
        esito.segna_cache(fonte.name)
        return in_cache
    aspetta_il_turno(fonte)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        esito.avvia(fonte.name)
        futuro = pool.submit(misura, esito, fonte.name, cerca, titolo, autore)
        # Il tetto di ogni fonte non supera quello dello scraper
        # (_HARD_DEADLINE_SECONDS), che le prove abbassano.
        tempo = min(fonte.tempo_massimo, _scraper()._HARD_DEADLINE_SECONDS)
        fatti, _ = futures_wait({futuro}, timeout=tempo)
        if futuro not in fatti:
            esito.segna(fonte.name, "lenta", f"did not answer within {tempo:.0f} seconds")
            risultati = []
        else:
            try:
                risultati = futuro.result()
            except Exception as exc:
                log_message("warning", "metadata", f"{fonte.name} search crashed: {type(exc).__name__}")
                esito.segna(fonte.name, "errore", "unreachable")
                risultati = []
    finally:
        # Non si aspetta un thread fermo: finisce da solo, e scrive solo
        # nell'esito di questa ricerca, che nessuno legge piu'.
        pool.shutdown(wait=False)
    stato = esito.stato_del_registro(fonte.name)
    _con_db(segna_esito, fonte.key, stato)
    if stato in ("found", "empty"):
        _con_db(scrivi_cache, fonte.key, domanda, risultati)
    return risultati


def fonti_da_interrogare(esito, lingua: str = "") -> list:
    """Le fonti di questa ricerca, in ordine. Quelle in pausa e quelle
    senza chiave non si interrogano, e l'esito lo dice."""
    voci = _con_db(leggi_impostazioni, predefinito=[{"key": f.key, "enabled": True} for f in FONTI])
    scelte = []
    for fonte in ordine_per_il_libro(voci, lingua):
        stato = _con_db(lambda db, k: stato_di_salute(_riga_di_salute(db, k, crea=False)), fonte.key,
                        predefinito="unknown")
        if stato == "paused":
            esito.avvia(fonte.name)
            esito.segna(fonte.name, "pausa", "paused after repeated failures", registro="paused")
            continue
        if not _con_db(configurata, fonte, predefinito=True):
            esito.avvia(fonte.name)
            esito.segna(fonte.name, "non_configurata", "no API key configured", registro="not_configured")
            continue
        scelte.append(fonte)
    return scelte


def controlla(db, fonte: Fonte, adesso: Optional[datetime] = None) -> dict:
    """Il caso di prova di una fonte, adesso: la fonte deve trovare il
    libro noto con almeno `min_fields` campi. Scrive la salute (non
    conferma) e torna {ok, fields}. Salta la cache e il conto dei
    fallimenti della ricerca: misura la fonte com'e' oggi."""
    from .metadata_scraper import EsitoRicerca, _misura
    adesso = adesso or datetime.utcnow()
    esito = EsitoRicerca()
    aspetta_il_turno(fonte)
    try:
        risultati = _misura(esito, fonte.name, fonte.cerca, fonte.prova.get("title", ""),
                            fonte.prova.get("author", ""))
    except Exception as exc:
        log_message("warning", "metadata", f"{fonte.name} check crashed: {type(exc).__name__}")
        risultati = []
    campi = max((sum(1 for c in CAMPI_CHE_FERMANO if r.get(c)) for r in risultati), default=0)
    ok = campi >= int(fonte.prova.get("min_fields", 1))
    riga = _riga_di_salute(db, fonte.key)
    riga.last_check_at, riga.last_check_ok, riga.last_check_fields = adesso, ok, campi
    if ok:
        riga.last_ok_at = adesso
    log_message("info", "metadata", f"Check of source {fonte.key}: {'ok' if ok else 'failed'}, {campi} fields")
    return {"ok": ok, "fields": campi}


#: Una fonte si controlla ogni giorno se e' stata usata in questi giorni:
#: una fonte che nessuno usa non ha bisogno del controllo (e un server
#: appena nato, o una prova, non va in rete per niente).
GIORNI_DI_USO_PER_IL_CONTROLLO = 7


def controlla_tutte(db, adesso: Optional[datetime] = None) -> dict:
    """Il controllo del giorno: il caso di prova delle fonti accese,
    configurate e usate negli ultimi GIORNI_DI_USO_PER_IL_CONTROLLO giorni.
    Torna {fonte: {ok, fields}}."""
    adesso = adesso or datetime.utcnow()
    soglia = adesso - timedelta(days=GIORNI_DI_USO_PER_IL_CONTROLLO)
    fatti = {}
    for fonte in ordine_per_il_libro(leggi_impostazioni(db)):
        riga = _riga_di_salute(db, fonte.key, crea=False)
        usata = riga is not None and any(t is not None and t > soglia
                                         for t in (riga.last_ok_at, riga.last_failure_at))
        if usata and configurata(db, fonte):
            fatti[fonte.key] = controlla(db, fonte, adesso)
            db.commit()
    return fatti


def manutenzione_del_giorno() -> dict:
    """Il passo della manutenzione del giorno (services/system_jobs.py): la
    cache scaduta via, poi il controllo delle fonti usate."""
    from .. import database
    db = database.SessionLocal()
    try:
        tolte = pulisci_cache(db)
        db.commit()
        controllate = controlla_tutte(db)
        return {"cache_pruned": tolte, "checked": {k: v["ok"] for k, v in controllate.items()}}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
