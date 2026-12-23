"""
Book metadata enrichment: Open Library + Google Books, queried in parallel
and then merged/scored in the same spirit as Calibre's own multi-source
"identify" (parallel plugin queries with a shared wait budget, cross-source
merge keyed on ISBN, relevance scoring) — see calibre's real debug log for
why Amazon/Goodreads/Edelweiss are NOT reproduced here even though Calibre
queries them too: Amazon has no public API (Calibre's own plugin falls back
to scraping Google/Bing search-result pages for it, fragile and a real risk
of the scraping IP getting rate-limited); Goodreads likewise has no public
API (Calibre's Goodreads plugin is a third-party HTML scraper); Edelweiss's
own Calibre plugin, per Calibre's own log line, "currently returns random
books for search queries" — i.e. even Calibre doesn't get real value from
it. Open Library and Google Books are the only sources here that are free,
keyless, AND have a real supported JSON API.
"""

import re
import ssl
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, wait as futures_wait

import httpx

from ..calibre.functions import autori_distinti
from ..logging_utils import log_message
from . import immagini_remote
from . import isbn as isbn_comune

# A per-request `timeout=` kwarg on httpx.get only bounds the read/write/pool
# phases reliably — the connect phase (which includes DNS resolution) can
# still hang past it under some network conditions (observed: 20+ seconds to
# a provider that was actually unreachable from this host). An explicit
# httpx.Timeout with its own `connect` bound, PLUS a hard wall-clock deadline
# on the futures below, is what actually guarantees this returns promptly.
_REQUEST_TIMEOUT = httpx.Timeout(connect=3.0, read=8.0, write=5.0, pool=5.0)
# Raised from 10.0: with the retry below, a source that fails once and
# succeeds on the second attempt needs headroom beyond one full
# _REQUEST_TIMEOUT cycle to actually benefit from that retry.
_HARD_DEADLINE_SECONDS = 15.0

# Observed live on this server's network: connections to these hosts are
# intermittently flaky (TLS handshake timeouts / resets that come and go
# from one attempt to the next, not tied to any request content) — cause
# not fully pinned down (network path, not this app), but a smaller TLS
# ClientHello (capped at TLS 1.2, no HTTP/2 in ALPN — neither provider needs
# h2 anyway) measurably improves the odds of a given attempt succeeding, so
# it costs nothing to always use it. Retrying once (_get_with_retry) is the
# other half of the mitigation: on this kind of intermittent failure, a
# second attempt frequently succeeds where the first one didn't.
_SMALL_CLIENTHELLO_SSL_CONTEXT = ssl.create_default_context()
_SMALL_CLIENTHELLO_SSL_CONTEXT.maximum_version = ssl.TLSVersion.TLSv1_2
_SMALL_CLIENTHELLO_SSL_CONTEXT.set_alpn_protocols(["http/1.1"])


# Wikimedia CHIEDE un User-Agent che dica chi sei e come contattarti, e i
# suoi servizi rispondono 403 a un client generico (httpx si presenta come
# "python-httpx/x.y"): senza questa riga la ricerca su Wikidata non tornava
# mai niente, e falliva in silenzio perche' il codice logga e restituisce una
# lista vuota. E' anche la cosa giusta da fare verso un servizio gratuito.
_USER_AGENT = "Kolibre/1.0 (self-hosted personal library; https://github.com/kolibre)"


def _get_with_retry(url: str, params: dict, attempts: int = 2, timeout=None) -> httpx.Response:
    last_exc = None
    for attempt in range(attempts):
        try:
            return httpx.get(url, params=params, timeout=timeout or _REQUEST_TIMEOUT,
                             headers={"User-Agent": _USER_AGENT},
                             verify=_SMALL_CLIENTHELLO_SSL_CONTEXT)
        except Exception as exc:
            last_exc = exc
            if attempt < attempts - 1:
                time.sleep(0.5)
    raise last_exc


def _normalize_isbn(isbn: str | None) -> str | None:
    if not isbn:
        return None
    digits = re.sub(r"[^0-9Xx]", "", isbn).upper()
    return digits or None


def _normalize_pubdate(raw: str | None) -> str | None:
    """Google Books gives varying precision ("1983", "2012-10", or
    "2012-10-25") — keep whatever precision is actually available instead
    of always collapsing to just the year, padding to a full date so it's
    a valid value for Calibre's pubdate column."""
    if not raw:
        return None
    if len(raw) >= 10:
        return raw[:10]
    if len(raw) == 7:
        return f"{raw}-01"
    if len(raw) == 4 and raw.isdigit():
        return f"{raw}-01-01"
    return None


# Come e' andata una fonte, per poterlo DIRE invece di lasciare una lista
# vuota a significare tre cose diverse: "non ha trovato niente", "e' a quota
# esaurita" e "non ha risposto in tempo". Erano indistinguibili, ed e' la
# meta' del "fatica spesso a scaricare dati utili" riscontrato in uso:
# Google Books senza chiave API risponde 429 per giorni interi, e finora la
# finestra si limitava a mostrare pochi risultati senza spiegare perche'.
#
# **Un esito per ricerca** (metadati M0, 22/12/2026). Fino a qui l'esito era
# un dizionario del modulo, svuotato all'inizio di ogni ricerca: due
# ricerche nello stesso momento (le rotte girano in thread) si mescolavano
# gli esiti, e una fonte oltre il tempo massimo, che continua a girare in
# sottofondo, scriveva il suo nella ricerca DOPO. Ora ogni ricerca ha il
# suo EsitoRicerca; la fonte lo riceve (`esito=`) o lo trova nel thread che
# la esegue (`_nel_thread`), cosi' le fonti finte delle prove, che prendono
# solo titolo e autore, restano valide.

_nel_thread = threading.local()


class EsitoRicerca:
    """Com'e' andata ogni fonte in una ricerca: lo stato per l'API (`ok`,
    `errore`, `quota`, `lenta`), e per il registro anche quanti risultati
    ha dato, in quanti millisecondi, e se ha risposto ma vuota o bloccata."""

    def __init__(self):
        self._fonti: dict = {}
        self._lock = threading.Lock()
        self.inizio = time.monotonic()

    def avvia(self, fonte: str) -> None:
        with self._lock:
            self._fonti[fonte] = {"stato": "ok", "dettaglio": "", "registro": None,
                                  "inizio": time.monotonic(), "ms": None, "risultati": None}

    def segna(self, fonte: str, stato: str, dettaglio: str = "", registro: str | None = None) -> None:
        with self._lock:
            voce = self._fonti.setdefault(fonte, {"stato": "ok", "dettaglio": "", "registro": None,
                                                  "inizio": time.monotonic(), "ms": None, "risultati": None})
            # «lenta» e' definitivo: la fonte ha gia' perso il suo turno, e
            # quello che fa dopo non cambia com'e' andata questa ricerca.
            if voce["stato"] == "lenta":
                return
            voce["stato"], voce["dettaglio"], voce["registro"] = stato, dettaglio, registro

    def chiudi(self, fonte: str, risultati: int) -> None:
        with self._lock:
            voce = self._fonti.get(fonte)
            if voce is None or voce["stato"] == "lenta":
                return
            voce["ms"] = int((time.monotonic() - voce["inizio"]) * 1000)
            voce["risultati"] = risultati

    def segna_cache(self, fonte: str) -> None:
        """La risposta viene dalla cache della fonte: nel registro si vede."""
        with self._lock:
            if fonte in self._fonti:
                self._fonti[fonte]["cache"] = True

    def segna_campi(self, fonte: str, candidati: list) -> None:
        """Quanti campi ha trovato la fonte: quelli pieni del suo candidato
        migliore (la griglia delle fonti, D8, tappa M5)."""
        with self._lock:
            if fonte in self._fonti:
                self._fonti[fonte]["campi"] = max((sum(1 for c in CAMPI_CONTATI if x.get(c)) for x in candidati),
                                                  default=0)

    def per_api(self) -> list:
        """Le fonti nella forma che si tiene in cache e si mostra."""
        with self._lock:
            return [{"nome": nome, "stato": v["stato"], "dettaglio": v["dettaglio"],
                     "campi": v.get("campi") or 0, "risultati": v.get("risultati") or 0}
                    for nome, v in self._fonti.items()]

    def stato_del_registro(self, fonte: str) -> str:
        """found, empty, error, quota, slow o blocked."""
        v = self._fonti[fonte]
        if v["registro"]:
            return v["registro"]
        if v["stato"] == "ok":
            return "found" if v["risultati"] else "empty"
        return {"errore": "error", "quota": "quota", "lenta": "slow"}.get(v["stato"], v["stato"])

    def riga(self) -> str:
        """Una riga del registro: solo nomi delle fonti, stati, conteggi e
        millisecondi. Mai un titolo, un autore o un ISBN."""
        with self._lock:
            parti = []
            for nome, v in self._fonti.items():
                chiave = re.sub(r"[^a-z0-9]+", "_", nome.lower()).strip("_")
                ms = f"{v['ms']}ms" if v["ms"] is not None else "-"
                cache = "(cache)" if v.get("cache") else ""
                parti.append(f"{chiave}={self.stato_del_registro(nome)}/{v['risultati'] or 0}/{ms}{cache}")
            return " ".join(parti)


#: I campi che la griglia delle fonti conta per ogni fonte (D3: tutti tranne
#: il numero di pagine; D8: «il numero di campi trovati»).
CAMPI_CONTATI = ("title", "subtitle", "author", "contributors", "isbn", "publisher", "language", "pubdate",
                 "collection", "collection_number", "original_title", "original_language", "first_published",
                 "description", "tags", "cover_url")


def _esito_corrente(esito: "EsitoRicerca | None") -> EsitoRicerca:
    if esito is not None:
        return esito
    trovato = getattr(_nel_thread, "esito", None)
    # Una fonte chiamata da sola (dalle prove, o da un ripiego): un esito
    # suo, che nessuno legge.
    return trovato if trovato is not None else EsitoRicerca()


def _errore_breve(exc: Exception) -> str:
    """Il tipo dell'errore, non il suo testo: il testo di un errore di httpx
    porta l'indirizzo della richiesta, e l'indirizzo porta il titolo."""
    return type(exc).__name__


def _stato_http(esito: EsitoRicerca, fonte: str, status: int) -> None:
    if status == 429:
        esito.segna(fonte, "quota", f"answered {status}")
    elif status == 403:
        esito.segna(fonte, "errore", f"answered {status}", registro="blocked")
    else:
        esito.segna(fonte, "errore", f"answered {status}")


# I campi che search.json deve restituire. Senza `fields` Open Library ne
# manda un insieme suo, che dal 2026 non comprende piu' l'ISBN ne' il codice
# dell'edizione (verificato il 22/12/2026). E una riga di search.json e'
# un'OPERA: il suo `isbn` e' l'elenco degli ISBN di TUTTE le edizioni, e il
# primo e' un'edizione qualsiasi (per «Il nome della rosa» un'edizione
# inglese). Con `editions.*` Open Library aggiunge l'edizione che meglio
# corrisponde alla ricerca, e i dati dell'edizione si prendono da li'.
_OL_FIELDS = ",".join([
    "key", "title", "subtitle", "author_name", "first_publish_year", "subject", "cover_i",
    "editions", "editions.key", "editions.title", "editions.subtitle", "editions.isbn",
    "editions.publisher", "editions.publish_date", "editions.language", "editions.cover_i",
])


def _primo(valori):
    return (valori or [None])[0] if isinstance(valori, list) else valori


def _isbn_preferito(valori) -> str | None:
    """Di una lista di ISBN dello stesso libro, il 13 se c'e'."""
    validi = [v for v in (valid_isbn(x) for x in (valori or [])) if v]
    return next((v for v in validi if len(v) == 13), validi[0] if validi else None)


def _search_open_library(title: str, author: str, esito: "EsitoRicerca | None" = None) -> list:
    esito = _esito_corrente(esito)
    try:
        params = {"title": title, "limit": 5, "fields": _OL_FIELDS}
        if author:
            params["author"] = author
        resp = _get_with_retry("https://openlibrary.org/search.json", params)
        if resp.status_code != 200:
            _stato_http(esito, "Open Library", resp.status_code)
            return []
        results = []
        for d in resp.json().get("docs", [])[:5]:
            ed = _primo(((d.get("editions") or {}).get("docs")) or []) or {}
            isbn = _isbn_preferito(ed.get("isbn"))
            identifiers = {"isbn": isbn} if isbn else {}
            olid = (ed.get("key") or "").rsplit("/", 1)[-1]
            if olid:
                identifiers["openlibrary"] = olid
            cover_i = ed.get("cover_i") or d.get("cover_i")
            # L'anno dell'edizione quando c'e'; quello dell'opera (la prima
            # pubblicazione) solo se Open Library un'edizione non la da'.
            pubdate = _pubdate_from_open_library(_primo(ed.get("publish_date")))
            if pubdate is None and d.get("first_publish_year"):
                pubdate = f"{d['first_publish_year']}-01-01"
            results.append({
                "source": "Open Library",
                "title": ed.get("title") or d.get("title"),
                # Gli autori si separano con « & », come li vuole Calibre e
                # come l'API li divide (string_to_authors): con la virgola
                # due autori diventavano uno solo (tappa M6).
                "author": " & ".join(d.get("author_name") or []),
                "isbn": isbn,  # kept for older callers; identifiers below is the full multi-type set
                "identifiers": identifiers,
                "description": None,
                "tags": (d.get("subject") or [])[:5],
                # Editore e lingua sono dell'edizione: dall'opera sarebbero
                # quelli di un'edizione qualsiasi.
                "publisher": _primo(ed.get("publisher")),
                "language": _primo(ed.get("language")),
                "pubdate": pubdate,
                "pubdate_year": int(pubdate[:4]) if pubdate else None,
                "cover_url": f"https://covers.openlibrary.org/b/id/{cover_i}-L.jpg" if cover_i else None,
            })
        return results
    except Exception as exc:
        # Broader than httpx.HTTPError on purpose: a 200 with a body whose
        # shape changed (Open Library has done this before) throws a plain
        # KeyError/TypeError here, not an httpx error — and that used to
        # propagate all the way up through the ThreadPoolExecutor future and
        # 500 the whole search (crashing Google Books' results too, even
        # when THEY came back fine). One provider misbehaving must only cost
        # that provider's results.
        log_message("warning", "metadata", f"Open Library search failed: {_errore_breve(exc)}")
        esito.segna("Open Library", "errore", "unreachable")
        return []


# ── Il ripiego «feeds» di Google Books (23/11/2026) ──────────────────────
#
# E' COSI' che Calibre scarica i metadati senza chiave (risposta a una domanda precisa):
# non l'API ufficiale (googleapis.com/books/v1, che senza chiave risponde
# 429 in permanenza) ma il vecchio endpoint GData, deprecato da piu' di un
# decennio e tenuto in vita di fatto — Calibre ci si appoggia da sempre, e
# l'altra sua arma e' lo scraping delle pagine di Amazon, che qui NON si
# imita (un inseguimento continuo del loro HTML). Misurato sul campione
# della biblioteca vera: 16/20 ISBN trovati, 11/11 fra gli italiani —
# contro i 3/20 di Open Library.
#
# E' un ripiego DICHIARATO: campi piu' poveri (la descrizione spesso manca)
# e nessuna garanzia di futuro. La chiave API resta la strada solida: con
# la chiave questo codice non viene nemmeno interpellato.
_FEEDS_URL = "https://books.google.com/books/feeds/volumes"
_FEEDS_NS = {"a": "http://www.w3.org/2005/Atom", "dc": "http://purl.org/dc/terms"}


def _google_feeds_entries(query: str, max_results: int = 5) -> list:
    r = _get_with_retry(_FEEDS_URL, {"q": query, "max-results": max_results})
    r.raise_for_status()
    return ET.fromstring(r.content).findall("a:entry", _FEEDS_NS)


def _meta_from_feeds_entry(entry) -> dict:
    autori = [x.text for x in entry.findall("dc:creator", _FEEDS_NS) if x.text]
    isbn = None
    for ident in entry.findall("dc:identifier", _FEEDS_NS):
        v = valid_isbn((ident.text or "").replace("ISBN:", ""))
        if v:
            isbn = v
            if len(v) == 13:
                break  # si preferisce il 13, quando la entry porta entrambi
    thumb = None
    for link in entry.findall("a:link", _FEEDS_NS):
        if "thumbnail" in (link.get("rel") or ""):
            thumb = _https(link.get("href"))
            break
    return {
        "title": entry.findtext("a:title", namespaces=_FEEDS_NS),
        "author": " & ".join(autori_distinti(autori)) or None,
        "pubdate": _normalize_pubdate(entry.findtext("dc:date", namespaces=_FEEDS_NS)),
        "description": entry.findtext("dc:description", namespaces=_FEEDS_NS),
        "cover_url": thumb,
        "isbn": isbn,
        "tags": [x.text for x in entry.findall("dc:subject", _FEEDS_NS) if x.text][:5],
        "publisher": entry.findtext("dc:publisher", namespaces=_FEEDS_NS),
    }


def _google_feeds_by_isbn(isbn: str):
    """Un ISBN sul vecchio feeds, senza chiave. None se non lo conosce o
    non risponde: mai un motivo per non creare la voce vuota."""
    try:
        entries = _google_feeds_entries(f"isbn:{isbn}", max_results=1)
        if not entries:
            return None
        meta = _meta_from_feeds_entry(entries[0])
        # La fonte: serve al comando «Scarica copertina» per dire da dove
        # viene la copertina che propone.
        meta["source"] = "Google Books"
        return meta if meta.get("title") else None
    except Exception as e:
        log_message("warning", "metadata", f"Google feeds ISBN lookup failed: {_errore_breve(e)}")
        return None


def _search_google_feeds(title: str, author: str):
    """La ricerca titolo+autore sul vecchio feeds, nella stessa forma dei
    candidati dell'API ufficiale: e' il ramo che parte quando la v1
    risponde 429 e una chiave non c'e'. None se il feeds non risponde, una
    lista (anche vuota) se risponde: chi chiama deve poter dire «errore»
    invece di «quota»."""
    try:
        q = f"intitle:{title}"
        if author:
            q += f" inauthor:{author}"
        results = []
        for entry in _google_feeds_entries(q, max_results=5):
            m = _meta_from_feeds_entry(entry)
            if not m.get("title"):
                continue
            identifiers = {"isbn": m["isbn"]} if m.get("isbn") else {}
            results.append({
                "source": "Google Books",
                "title": m["title"],
                "author": m.get("author") or "",
                "isbn": m.get("isbn"),
                "identifiers": identifiers,
                "description": m.get("description"),
                "tags": m.get("tags") or [],
                "publisher": m.get("publisher"),
                "language": None,
                "pubdate": m.get("pubdate"),
                "cover_url": m.get("cover_url"),
            })
        return results
    except Exception as e:
        log_message("warning", "metadata", f"Google feeds search failed: {_errore_breve(e)}")
        return None


def chiave_google_books() -> str:
    """La chiave dell'API di Google Books, se chi installa ne ha messa una
    (`GOOGLE_BOOKS_API_KEY` nel .env, tappa M3 del piano dei metadati, D5).
    Sta nell'ambiente e non nelle impostazioni: e' un segreto, e nessuna
    rotta la legge o la scrive. Si legge a ogni ricerca: cambiarla vuole
    solo il riavvio del container che ricrea l'ambiente."""
    import os
    return (os.environ.get("GOOGLE_BOOKS_API_KEY") or "").strip()


def _search_google_books(title: str, author: str, esito: "EsitoRicerca | None" = None) -> list:
    esito = _esito_corrente(esito)
    try:
        q = f"intitle:{title}"
        if author:
            q += f"+inauthor:{author}"
        params = {"q": q, "maxResults": 5}
        chiave = chiave_google_books()
        if chiave:
            params["key"] = chiave
        resp = _get_with_retry("https://www.googleapis.com/books/v1/volumes", params)
        if resp.status_code == 429 and chiave:
            # Con la chiave il 429 e' la SUA quota del giorno: si dice, e si
            # ripiega comunque sul feeds per questa ricerca.
            ripiego = _search_google_feeds(title, author)
            esito.segna("Google Books", "ok" if ripiego else "quota",
                        "the API key's daily quota is used up" + (", answered by the legacy feeds" if ripiego else ""))
            return ripiego or []
        if resp.status_code == 429:
            # Il trucco di Calibre (23/11/2026): la quota anonima dell'API
            # ufficiale e' condivisa a livello mondiale ed esaurita in
            # permanenza, quindi sul 429 si ripiega sul vecchio endpoint
            # feeds, che la quota non la conosce. Vedi _FEEDS_URL. (La
            # chiave API personale e' stata provata e poi tolta lo stesso
            # 23/11 per scelta: il ripiego basta, da rivalutare
            # in futuro.)
            ripiego = _search_google_feeds(title, author)
            if ripiego:
                esito.segna("Google Books", "ok", "via the legacy feeds endpoint (no API key)")
                return ripiego
            if ripiego is None:
                esito.segna("Google Books", "errore",
                            "the anonymous daily quota is used up and the legacy feeds did not answer")
                return []
            # Se anche il ripiego non da' niente va detto, invece di far
            # sembrare la fonte vuota.
            esito.segna("Google Books", "quota",
                        "the anonymous daily quota is used up and the legacy feeds found nothing")
            return []
        if resp.status_code != 200:
            _stato_http(esito, "Google Books", resp.status_code)
            return []
        results = []
        for item in resp.json().get("items", []):
            info = item.get("volumeInfo", {})
            isbn = None
            for ident in info.get("industryIdentifiers", []) or []:
                if ident.get("type") in ("ISBN_13", "ISBN_10"):
                    isbn = ident.get("identifier")
                    break
            identifiers = {"isbn": isbn} if isbn else {}
            if item.get("id"):
                identifiers["google"] = item["id"]
            pubdate = _normalize_pubdate(info.get("publishedDate"))
            results.append({
                "source": "Google Books",
                "title": info.get("title"),
                "author": " & ".join(info.get("authors") or []),
                "isbn": isbn,  # kept for older callers; identifiers below is the full multi-type set
                "identifiers": identifiers,
                "description": info.get("description"),
                "tags": (info.get("categories") or [])[:5],
                "publisher": info.get("publisher"),
                "language": info.get("language"),
                "pubdate": pubdate,
                "pubdate_year": int(pubdate[:4]) if pubdate else None,
                "cover_url": (info.get("imageLinks") or {}).get("thumbnail"),
            })
        return results
    except Exception as exc:
        # Prima l'eccezione lasciava la fonte a «ok»: una fonte rotta
        # sembrava una fonte che non conosce il libro.
        log_message("warning", "metadata", f"Google Books search failed: {_errore_breve(exc)}")
        esito.segna("Google Books", "errore", "unreachable")
        return []


# Wikidata come terza fonte, e la piu' importante delle tre per questa
# biblioteca.
#
# Le altre due interrogano per EDIZIONE e sono entrambe zoppe qui: Open
# Library e' fortemente anglosassone (misurato su dati reali: 9 edizioni
# trovate su 40, prima pubblicazione al 5%) e Google Books senza chiave API
# ha una quota anonima per indirizzo IP che si esaurisce — al 24/09/2026
# risponde 429 anche da qui, quindi una delle due fonti e' di fatto assente.
#
# Wikidata interroga l'OPERA, che e' l'oggetto giusto per le tre cose che
# mancavano davvero: prima pubblicazione (P577), lingua originale (P407) e
# genere (P136). Su queste, misurate sugli autori gia' agganciati, la
# copertura e' 96%, 99% e 71%. E non ha quota.
#
# La query combina la ricerca testuale di MediaWiki (dentro SPARQL, via
# wikibase:mwapi) con il filtro "e' un'opera scritta": senza il filtro la
# ricerca per titolo restituisce anche persone, film e riviste omonime.
_WIKIDATA_SPARQL = """
SELECT ?item ?itemLabel ?pub ?langLabel ?langCode ?origTitle ?genreLabel
       (GROUP_CONCAT(DISTINCT ?authLabel; separator=" & ") AS ?authors) WHERE {
  SERVICE wikibase:mwapi {
    bd:serviceParam wikibase:api "EntitySearch" .
    bd:serviceParam wikibase:endpoint "www.wikidata.org" .
    bd:serviceParam mwapi:search %(titolo)s .
    bd:serviceParam mwapi:language "it" .
    ?item wikibase:apiOutputItem mwapi:item .
  }
  ?item wdt:P31/wdt:P279* wd:Q47461344 .
  OPTIONAL { ?item wdt:P577 ?pub }
  OPTIONAL { ?item wdt:P407 ?lang . OPTIONAL { ?lang wdt:P219 ?langCode } }
  OPTIONAL { ?item wdt:P1476 ?origTitle }
  OPTIONAL { ?item wdt:P136 ?genre }
  OPTIONAL { ?item wdt:P50 ?auth . ?auth rdfs:label ?authLabel . FILTER(LANG(?authLabel) = "it") }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "it,en". }
} GROUP BY ?item ?itemLabel ?pub ?langLabel ?langCode ?origTitle ?genreLabel LIMIT 10
"""


def _sparql_stringa(valore: str) -> str:
    """Una stringa SPARQL con le virgolette al posto giusto.

    Non e' pignoleria: un titolo con un apice o una virgoletta — "L'errore di
    Cartesio" — romperebbe la query, e un titolo e' testo che arriva dai
    metadati di un libro, cioe' da fuori.
    """
    pulito = (valore or "").replace("\\", "").replace('"', " ").replace("\n", " ")
    return '"' + pulito.strip()[:120] + '"'


def _search_wikidata(title: str, author: str, esito: "EsitoRicerca | None" = None) -> list:
    esito = _esito_corrente(esito)
    try:
        resp = _get_with_retry(
            "https://query.wikidata.org/sparql",
            {"query": _WIKIDATA_SPARQL % {"titolo": _sparql_stringa(title)}, "format": "json"},
            # Una query SPARQL ragiona, non serve un file: 8 secondi di
            # lettura (il valore buono per un'API REST) la tagliano a meta'.
            timeout=httpx.Timeout(connect=3.0, read=20.0, write=5.0, pool=5.0),
        )
        if resp.status_code != 200:
            log_message("warning", "metadata", f"Wikidata answered {resp.status_code}")
            _stato_http(esito, "Wikidata", resp.status_code)
            return []
        risultati = []
        for b in resp.json().get("results", {}).get("bindings", [])[:10]:
            def v(chiave):
                return (b.get(chiave) or {}).get("value") or None
            qid = (v("item") or "").rsplit("/", 1)[-1] or None
            data = v("pub")
            risultati.append({
                "source": "Wikidata",
                "title": v("itemLabel"),
                "author": v("authors") or "",
                "isbn": None,
                "identifiers": {"wikidata": qid} if qid else {},
                "description": None,
                # Il genere di Wikidata e' inserito a mano da volontari e
                # sbaglia ("L'errore di Cartesio" risulta di genere
                # "Neolitico"): va bene come tag proposto, che una persona
                # conferma o no, non come dato da applicare al buio.
                "tags": [v("genreLabel")] if v("genreLabel") else [],
                # Un'OPERA non ha un editore: ce l'hanno le sue edizioni.
                "publisher": None,
                # Dalla tappa M3 i valori dell'opera vanno nei campi
                # dell'opera: la lingua in cui e' scritta e' la lingua
                # ORIGINALE, la data e' la PRIMA pubblicazione, il titolo
                # (P1476) e' il titolo originale. Prima finivano in
                # `language` e `pubdate`, cioe' in quelli dell'edizione, e
                # applicarli metteva a un'edizione italiana del 2009 la
                # lingua russa e l'anno 1959.
                "language": None,
                "pubdate": None,
                "pubdate_year": None,
                "original_title": v("origTitle"),
                "original_language": (v("langCode") or "").lower() or None,
                "first_published": int(data[:4]) if data and data[:4].isdigit() else None,
                # Wikidata ha le immagini (P18) ma sono ritratti dell'autore o
                # frontespizi storici molto piu' spesso che copertine: meglio
                # nessuna copertina che una sbagliata.
                "cover_url": None,
                # Quello che distingue questa fonte dalle altre due: qui i
                # valori sono dell'OPERA, non dell'edizione posseduta. Chi
                # sceglie deve poterlo sapere.
                "livello": "opera",
            })
        return risultati
    except Exception as exc:
        log_message("warning", "metadata", f"Wikidata search failed: {_errore_breve(exc)}")
        esito.segna("Wikidata", "errore", "unreachable")
        return []


def _https(url):
    """Le copertine si servono in https o non si vedono.

    Google Books restituisce le miniature con schema `http://`: su una pagina
    servita in https il browser le blocca come contenuto misto, in silenzio —
    l'immagine risulta semplicemente assente, ed e' uno dei motivi per cui la
    finestra dei metadati "non mostra le copertine". Gli stessi URL rispondono
    benissimo in https.
    """
    if isinstance(url, str) and url.startswith("http://"):
        return "https://" + url[len("http://"):]
    return url


def _misura(esito: EsitoRicerca, fonte: str, funzione, *argomenti):
    """Esegue una fonte nel thread del pool, con l'esito della SUA ricerca
    a portata (`_nel_thread`) e il tempo e i risultati contati."""
    _nel_thread.esito = esito
    esito.avvia(fonte)
    try:
        risultati = funzione(*argomenti) or []
    finally:
        _nel_thread.esito = None
    esito.chiudi(fonte, len(risultati))
    return risultati


def _search_by_isbn(isbn: str, rif: str = "-") -> list:
    """L'ISBN del libro come una fonte in piu' della ricerca della scheda
    (S6, 22/12/2026): la stessa strada dell'ingest (Open Library api/books,
    poi il feeds di Google, nelle due forme), in forma di candidato."""
    meta = fetch_metadata_by_isbn([isbn], rif=rif).get(isbn)
    if not meta or not meta.get("title"):
        return []
    return [{
        "source": meta.get("source") or "Open Library",
        "title": meta.get("title"),
        "author": meta.get("author") or "",
        "isbn": isbn,
        "identifiers": {"isbn": isbn},
        "description": meta.get("description"),
        "tags": meta.get("tags") or [],
        "publisher": meta.get("publisher"),
        "language": meta.get("language"),
        "pubdate": meta.get("pubdate"),
        "pubdate_year": int(meta["pubdate"][:4]) if meta.get("pubdate") else None,
        "cover_url": meta.get("cover_url"),
    }]


def search_book_metadata(title: str, author: str = "", esito: "EsitoRicerca | None" = None,
                         rif: str = "-", isbn: str = "", lingua: str = "") -> list:
    """
    I candidati migliori per primi. Le fonti si interrogano **una dopo
    l'altra** (decisione D10, tappa M2 del piano dei metadati): prima la
    ricerca per l'ISBN del libro se ce l'ha (S6), poi le fonti accese del
    registro (services/metadata_sources.py), prima quelle forti nella
    lingua del libro (`lingua`). Ci si ferma appena il candidato migliore ha
    tutti i campi. Ogni fonte ha il suo tempo massimo, la cache, il turno
    fra le richieste; una fonte in pausa o senza chiave si salta e l'esito
    lo dice.

    I candidati di tutte le fonti si uniscono per edizione (per ISBN, o per
    titolo e autore quando l'ISBN non c'e'), e si ordinano: chi ha l'ISBN
    del libro, poi chi somiglia di piu' e chi ha piu' fonti d'accordo.

    `esito` raccoglie com'e' andata ogni fonte (uno nuovo se non lo si
    passa); `rif` dice nel registro per chi si cercava («book 12»): mai il
    titolo.
    """
    from . import metadata_sources
    esito = esito if esito is not None else EsitoRicerca()
    isbn = valid_isbn(isbn) or ""
    risultati: list = []

    def unisci() -> list:
        # L'unione e l'ordine stanno in services/metadata_unione.py (M4).
        from . import metadata_unione
        for c in risultati:
            c["cover_url"] = _https(c.get("cover_url"))
        return metadata_unione.unisci([dict(c) for c in risultati], title, author, isbn)

    if isbn:
        per_isbn = metadata_sources.Fonte(
            key="isbn", name="ISBN", kind="api", languages=(), fields=(), level="edition",
            cerca=lambda _t, _a: _search_by_isbn(isbn, rif), intervallo=0.0)
        trovati = _interroga_senza_registro(per_isbn, esito, title, author)
        esito.segna_campi(per_isbn.name, trovati)
        risultati.extend(trovati)
    fermata = False
    for fonte in metadata_sources.fonti_da_interrogare(esito, lingua):
        # Senza titolo (una voce da ISBN appena arrivata, tappa M6) una fonte
        # che sa cercare solo per titolo non ha niente da cercare: si salta.
        if not (title or "").strip() and not (isbn and fonte.cerca_isbn is not None):
            continue
        if metadata_sources.pieno((unisci() or [None])[0]):
            fermata = True
            break
        if time.monotonic() - esito.inizio > metadata_sources.TETTO_DELLA_RICERCA:
            log_message("info", "metadata", f"Search by title and author ({rif}): "
                        f"{metadata_sources.TETTO_DELLA_RICERCA:.0f}s reached, the remaining sources are skipped")
            break
        trovati = metadata_sources.interroga(fonte, esito, title, author, _misura, isbn)
        esito.segna_campi(fonte.name, trovati)
        risultati.extend(trovati)

    merged = unisci()
    for c in merged:
        c.pop("_merged_from", None)
    ms = int((time.monotonic() - esito.inizio) * 1000)
    log_message("info", "metadata",
                f"Search by title and author ({rif}): {len(merged)} candidates in {ms}ms"
                f"{' (stopped: all fields found)' if fermata else ''}; {esito.riga()}")
    return merged


def _interroga_senza_registro(fonte, esito, title, author) -> list:
    """La ricerca per ISBN: fuori dal registro delle fonti (non ha cache,
    salute ne' impostazioni sue: e' Open Library e Google per ISBN, che
    hanno gia' le loro), ma con il suo tempo massimo e il suo esito."""
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        esito.avvia(fonte.name)
        futuro = pool.submit(_misura, esito, fonte.name, fonte.cerca, title, author)
        fatti, _ = futures_wait({futuro}, timeout=_HARD_DEADLINE_SECONDS)
        if futuro not in fatti:
            esito.segna(fonte.name, "lenta", f"did not answer within {_HARD_DEADLINE_SECONDS:.0f} seconds")
            return []
        try:
            return futuro.result()
        except Exception as exc:
            log_message("warning", "metadata", f"{fonte.name} search crashed: {_errore_breve(exc)}")
            esito.segna(fonte.name, "errore", "unreachable")
            return []
    finally:
        pool.shutdown(wait=False)


def cerca_metadati_con_esito(title: str, author: str = "", limite: int = 5, rif: str = "-",
                             isbn: str = "", lingua: str = "") -> dict:
    """I candidati piu' com'e' andata ogni fonte.

    Serve a distinguere "questo libro non e' in nessun catalogo" da "una
    delle tre fonti oggi non risponde": due situazioni che dall'elenco dei
    risultati sono identiche, e che chiedono cose diverse a chi guarda.
    """
    esito = EsitoRicerca()
    candidati = search_book_metadata(title, author, esito=esito, rif=rif, isbn=isbn, lingua=lingua)
    from . import metadata_unione
    # La sicurezza si giudica su tutti i candidati, non solo sui primi.
    return {"candidates": candidati[:limite], "fonti": esito.per_api(),
            "confidence": metadata_unione.sicurezza(candidati, valid_isbn(isbn) or "")}


# ── Ricerca per ISBN (22/11/2026: le schede fantasma) ────────────────────
#
# Serve all'importazione per ISBN della pagina Ingest: una o piu' schede
# SENZA file, coi metadati scaricati da Open Library. Solo Open Library, per
# scelta: Google Books senza chiave API risponde 429 «quota del
# giorno esaurita» sia da casa sia dal server (misurato il 22/11), e
# Wikidata e' cronicamente oltre i 15 secondi. L'endpoint usato e'
# `api/books` con `jscmd=data`: accetta un LOTTO di ISBN in una chiamata
# sola e torna gli autori gia' risolti in nomi.

# Quanti ISBN per chiamata. Open Library non dichiara un limite; 20 tiene
# l'indirizzo corto e una risposta di dimensione prevedibile.
_ISBN_BATCH_SIZE = 20


def valid_isbn(isbn: str | None) -> str | None:
    """L'ISBN normalizzato (solo cifre, X finale ammessa) se la cifra di
    controllo torna, altrimenti None. Si accettano ISBN-10 e ISBN-13.

    Il controllo non e' pignoleria: l'ISBN diventa un identificatore della
    scheda e il criterio del «ce l'hai gia'» — una stringa qualsiasi li'
    dentro inquinerebbe entrambi. Chi vuole una scheda su cui l'ISBN non
    torna la crea senza ISBN e la compila a mano.
    """
    normalizzato = _normalize_isbn(isbn)
    if not normalizzato:
        return None
    if len(normalizzato) == 13 and normalizzato.isdigit():
        somma = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(normalizzato))
        return normalizzato if somma % 10 == 0 else None
    if len(normalizzato) == 10 and normalizzato[:9].isdigit():
        somma = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(normalizzato))
        return normalizzato if somma % 11 == 0 else None
    return None


def isbn_match_key(isbn: str | None) -> str | None:
    """
    La forma con cui due ISBN si CONFRONTANO per dire «stesso libro» (voce
    3.8, 08/12/2026): un ISBN valido diventa il suo ISBN-13 senza trattini
    (un ISBN-10 e' «978» + le sue prime nove cifre + una cifra di controllo
    nuova, come fa l'agenzia ISBN), cosi' 8804620811 e 9788804620815 sono
    uguali. Uno che non torna si confronta cosi' com'e', ripulito (solo
    cifre e X): non e' convertibile, ma due copie della stessa stringa
    rotta restano la stessa stringa. None per un valore vuoto.

    **E' un confronto, non una normalizzazione dei dati**: quello che si
    salva (nelle voci di ingest, negli identificatori) resta come arriva.
    """
    tredici = _isbn13(isbn)
    if tredici:
        return tredici
    return _normalize_isbn(isbn)


def _pubdate_from_open_library(raw: str | None) -> str | None:
    """Open Library scrive date umane («October 1, 1988», «1988»): si tiene
    l'anno, che e' l'unica parte sempre affidabile, nel formato pieno che
    la colonna pubdate di Calibre vuole."""
    if not raw:
        return None
    anno = re.search(r"\b(\d{4})\b", raw)
    return f"{anno.group(1)}-01-01" if anno else None


def fetch_metadata_by_isbn(isbns: list, rif: str = "-") -> dict:
    """I metadati di uno o piu' ISBN: Open Library in lotti, poi — per i
    suoi buchi — il vecchio feeds di Google (il trucco di Calibre).

    L'ordine non e' estetico (23/11/2026, misurato sulla biblioteca vera):
    Open Library conosce 3 ISBN su 20 del campione (2/11 italiani), il
    feeds 16/20 (11/11 italiani), e l'API ufficiale senza chiave risponde
    429 in permanenza. Quindi: prima la fonte libera e documentata, poi il
    ripiego che non promette niente ma trova quasi tutto. (La chiave API
    personale e' stata provata e tolta lo stesso 23/11, per scelta.)

    Torna {isbn normalizzato: dict | None}: None vuol dire «nessuna fonte
    lo conosce» (il chiamante crea comunque la voce vuota, per scelta
    del 22/11). Il dict porta title, author (piu' autori uniti con
    ' & ', come li vuole Calibre), pubdate, description (da Google quando
    c'e': Open Library non la da') e cover_url, quando ci sono.

    **Le due forme** (metadati M0, 22/12/2026): ogni ISBN si chiede a 10 e
    a 13 cifre, perche' una fonte puo' conoscere l'edizione con una forma
    sola e non convertire da se'. La risposta resta sotto l'ISBN com'e'
    arrivato. `rif` dice nel registro per chi si cercava («ingest item 7»).
    """
    esito = EsitoRicerca()
    esiti = {}
    lista = list(isbns)
    esito.avvia("Open Library")
    for inizio in range(0, len(lista), _ISBN_BATCH_SIZE):
        lotto = lista[inizio:inizio + _ISBN_BATCH_SIZE]
        # Per ogni ISBN le sue forme, nell'ordine: prima quella arrivata.
        forme = {isbn: _le_due_forme(isbn) for isbn in lotto}
        chiavi = [f"ISBN:{f}" for isbn in lotto for f in forme[isbn]]
        try:
            r = _get_with_retry("https://openlibrary.org/api/books",
                                {"bibkeys": ",".join(dict.fromkeys(chiavi)), "jscmd": "data", "format": "json"})
            r.raise_for_status()
            dati = r.json()
        except Exception as e:
            log_message("warning", "metadata", f"Open Library ISBN lookup failed: {_errore_breve(e)}")
            esito.segna("Open Library", "errore", "unreachable")
            for isbn in lotto:
                esiti[isbn] = None
            continue
        for isbn in lotto:
            d = next((dati.get(f"ISBN:{f}") for f in forme[isbn]
                      if isinstance(dati.get(f"ISBN:{f}"), dict) and dati[f"ISBN:{f}"].get("title")), None)
            if d is None:
                esiti[isbn] = None
                continue
            autori = [a.get("name") for a in d.get("authors") or [] if isinstance(a, dict) and a.get("name")]
            cover = d.get("cover") or {}
            esiti[isbn] = {
                "title": d.get("title"),
                "author": " & ".join(autori_distinti(autori)) or None,
                "pubdate": _pubdate_from_open_library(d.get("publish_date")),
                "description": None,
                "cover_url": _https(cover.get("large") or cover.get("medium") or cover.get("small")),
                "source": "Open Library",
            }
    esito.chiudi("Open Library", sum(1 for v in esiti.values() if v))
    # I buchi di Open Library li colma il vecchio feeds, il trucco di
    # Calibre: e' l'unica strada verso Google rimasta senza chiave.
    buchi = [isbn for isbn in lista if esiti.get(isbn) is None]
    if buchi:
        esito.avvia("Google Books feeds")
        for isbn in buchi:
            for forma in _le_due_forme(isbn):
                esiti[isbn] = _google_feeds_by_isbn(forma)
                if esiti[isbn] is not None:
                    break
        esito.chiudi("Google Books feeds", sum(1 for i in buchi if esiti.get(i)))
    ms = int((time.monotonic() - esito.inizio) * 1000)
    log_message("info", "metadata", f"Search by ISBN ({rif}): {sum(1 for v in esiti.values() if v)}"
                f"/{len(lista)} found in {ms}ms; {esito.riga()}")
    return esiti


def _le_due_forme(isbn: str) -> list:
    """L'ISBN com'e' arrivato e, se e' valido e ce l'ha, l'altra sua forma."""
    forme = [isbn]
    v = valid_isbn(isbn)
    if v:
        altra = isbn_comune.da_10_a_13(v) if len(v) == 10 else isbn_comune.da_13_a_10(v)
        if altra and altra != isbn:
            forme.append(altra)
    return forme


def download_cover(url: str | None):
    """La copertina come bytes, o None: per una scheda senza file la
    copertina e' un di piu', mai un motivo per far fallire la creazione."""
    if not url:
        return None
    try:
        r = _get_with_retry(url, {})
        r.raise_for_status()
        return r.content if r.content else None
    except Exception as e:
        log_message("warning", "metadata", f"Cover download failed: {_errore_breve(e)}")
        return None


# ── Copertine per ISBN (26/11/2026) ──────────────────────────────────────
#
# **Il buco**: `api/books` di Open Library da' la copertina solo quando la
# scheda dell'edizione la collega, e molte edizioni non lo fanno anche se
# Open Library l'immagine ce l'ha. Il servizio delle copertine si interroga
# per ISBN direttamente: `covers.openlibrary.org/b/isbn/<isbn>-L.jpg`.
# Con `?default=false` risponde 404 quando non ce l'ha, invece del
# quadratino vuoto di ripiego che altrimenti diventerebbe una «copertina».
#
# Si scarica con `immagini_remote.scarica_immagine` e non con
# `download_cover`: l'indirizzo per ISBN RIMANDA (302) a quello per id e da
# li' all'archivio, e `download_cover` i rimandi non li segue.
# scarica_immagine li segue a mano ricontrollando ogni salto (niente rete di
# casa), e controlla dimensione, tipo e che l'immagine si apra davvero.


def openlibrary_cover_url(isbn: str) -> str:
    return f"https://covers.openlibrary.org/b/isbn/{isbn}-L.jpg?default=false"


def scarica_immagine_verificata(url: str | None):
    """I bytes dell'immagine, o None: un 404, un tipo sbagliato o un
    indirizzo della rete locale qui sono tutti «nessuna copertina»."""
    if not url:
        return None
    try:
        contenuto, _ext = immagini_remote.scarica_immagine(url)
        return contenuto
    except Exception as e:
        # L'HTTPException di FastAPI porta il motivo in .detail.
        log_message("info", "metadata", f"No cover at the address tried: {getattr(e, 'detail', _errore_breve(e))}")
        return None


def scarica_copertina_da_isbn(isbn: str):
    """Il ripiego di Open Library per ISBN: bytes o None (404 compreso)."""
    return scarica_immagine_verificata(openlibrary_cover_url(isbn))


def _copertina_internet_archive(isbn: str) -> str | None:
    """L'indirizzo della copertina di Internet Archive per un ISBN, o None:
    il primo libro dell'archivio con quell'ISBN (in una delle due forme), e
    la sua immagine (`archive.org/services/img/<id>`)."""
    try:
        forme = " OR ".join(_le_due_forme(isbn))
        r = _get_with_retry("https://archive.org/advancedsearch.php",
                            {"q": f"isbn:({forme})", "fl[]": "identifier", "rows": 1, "output": "json"})
        if r.status_code != 200:
            return None
        documenti = ((r.json() or {}).get("response") or {}).get("docs") or []
        ident = documenti[0].get("identifier") if documenti else None
        return f"https://archive.org/services/img/{ident}" if ident else None
    except Exception as e:
        log_message("info", "metadata", f"Internet Archive cover lookup failed: {_errore_breve(e)}")
        return None


def _isbn13(isbn: str | None) -> str | None:
    """ISBN-10 e ISBN-13 dello stesso libro si confrontano sul 13."""
    v = valid_isbn(isbn)
    if not v or len(v) == 13:
        return v
    return isbn_comune.da_10_a_13(v)


def trova_copertina_per_isbn(isbn: str, title: str = "", author: str = "") -> dict | None:
    """La prima copertina che si scarica davvero per questo ISBN, o None.

    L'ordine: Open Library per ISBN (`api/books`, o il vecchio feeds di
    Google quando Open Library l'ISBN non lo conosce), poi il servizio
    delle copertine di Open Library per ISBN, poi il feeds di Google per
    ISBN, e per ultime le fonti della ricerca metadati (titolo e autore),
    tenendo SOLO i candidati con lo stesso ISBN: la copertina di un'altra
    edizione e' proprio l'errore che l'ISBN serve a evitare.

    Ogni indirizzo si prova scaricandolo, perche' la risposta deve poter
    dire «non c'e'» invece di proporre un'immagine rotta. Non salva niente:
    torna {"cover_url", "source"}, e il salvataggio passa da apply-metadata
    quando la persona preme «Salva».
    """
    provati: set = set()

    def prova(url, fonte):
        url = _https(url)
        if not url or url in provati:
            return None
        provati.add(url)
        if scarica_immagine_verificata(url) is None:
            return None
        return {"cover_url": url, "source": fonte}

    meta = fetch_metadata_by_isbn([isbn]).get(isbn) or {}
    trovata = prova(meta.get("cover_url"), meta.get("source") or "Open Library")
    if trovata:
        return trovata
    trovata = prova(openlibrary_cover_url(isbn), "Open Library")
    if trovata:
        return trovata
    # Internet Archive (tappa M3): le scansioni dei libri che presta hanno
    # la copertina, per ISBN nelle due forme.
    trovata = prova(_copertina_internet_archive(isbn), "Internet Archive")
    if trovata:
        return trovata
    if meta.get("source") != "Google Books":
        feeds = _google_feeds_by_isbn(isbn) or {}
        trovata = prova(feeds.get("cover_url"), "Google Books")
        if trovata:
            return trovata
    if title:
        cercato = _isbn13(isbn)
        for c in search_book_metadata(title, author, rif="cover lookup"):
            if c.get("cover_url") and _isbn13(c.get("isbn")) == cercato:
                trovata = prova(c["cover_url"], c.get("source") or "")
                if trovata:
                    return trovata
    return None
