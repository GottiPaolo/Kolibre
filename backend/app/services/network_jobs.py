"""
I lavori di rete nella coda unica: gli autori da Wikipedia (tappa 1b del
piano API, voce 4).

**Da zero.** Kolibre completa le schede degli autori (biografia, ritratto,
anagrafica) chiedendo a Wikipedia e a Wikidata. Lo fa in due modi:

  * il giro su tutti gli autori che mancano, chiesto dal pulsante della
    pagina Autori (services/author_scrape_job.py);
  * gli autori appena comparsi con un libro nuovo, se l'impostazione
    «auto_wiki_scrape» e' accesa (services/author_ingest_hook.py).

Fino alla tappa 1b erano due thread: invisibili, persi a un riavvio, e
liberi di partire insieme, cioe' di raddoppiare il ritmo delle richieste
verso Wikipedia. Ora sono lavori della corsia `network`, che ha un
lavoratore solo: una richiesta alla volta verso le fonti esterne. Le pause
di cortesia fra un autore e l'altro restano, dentro il gestore.

  * `author.scrape_missing` (network; lucchetto `wikipedia`; chiave
    `authors:scrape_missing`): il giro chiesto a mano. Uno alla volta per
    tutto il server: la guardia e' in author_scrape_job.start.
  * `author.scrape_single` (network; lucchetto `wikipedia`; nessuna
    chiave): gli autori nuovi arrivati con un libro, quelli di una
    chiamata sola, con l'anagrafica Wikidata in una richiesta per tutti.

E i dizionari (tappa 3 del piano API, parte 3c):

  * `dictionary.install` (network; lucchetto `dictionary:{lingua}`; chiave
    `dictionaries:install:{lingua}`): scarica il dizionario StarDict di una
    lingua e lo installa sul server (services/stardict_service.install).
    Lo chiede `POST /api/v1/dictionaries/{language}/install`. Rifarlo da
    capo e' innocuo: l'installazione sostituisce quella che c'e'.

Il lucchetto `wikipedia` dice l'intenzione anche se un giorno la corsia
`network` avesse piu' lavoratori: i due giri verso Wikipedia non girano mai
insieme.
"""

from . import jobs

SCRAPE_MISSING = "author.scrape_missing"
SCRAPE_SINGLE = "author.scrape_single"
DICTIONARY_INSTALL = "dictionary.install"

_LOCK = "wikipedia"


def _scrape_missing(ctx) -> dict:
    from . import author_scrape_job
    return author_scrape_job.run_job(ctx)


def _scrape_single(ctx) -> dict:
    from . import author_ingest_hook
    return author_ingest_hook.run_job(ctx)


# Si possono rifare da capo dopo un riavvio: il gestore salta gli autori
# gia' provati da quando il lavoro e' stato chiesto (`last_scraped_at`).
jobs.register(SCRAPE_MISSING, "network", _scrape_missing)
jobs.register(SCRAPE_SINGLE, "network", _scrape_single)


def _dictionary_install(ctx) -> dict:
    """Scarica e installa il dizionario; un errore (la rete, un archivio
    sbagliato) fa fallire il lavoro col suo motivo, che si legge nella riga."""
    from ..logging_utils import log_message
    from . import stardict_service
    lingua = ctx.payload["language"]
    try:
        esito = stardict_service.install(lingua)
    except Exception as e:
        log_message("warning", "dictionaries", f"Job {ctx.job_id}: installing dictionary '{lingua}' failed: {e}")
        raise
    log_message("info", "dictionaries",
                f"Job {ctx.job_id}: dictionary '{lingua}' installed: {esito.get('wordcount')} words.")
    return {"language": lingua, "display_name": esito.get("display_name"),
            "book_name": esito.get("bookname"), "word_count": esito.get("wordcount")}


jobs.register(DICTIONARY_INSTALL, "network", _dictionary_install)


def dictionary_install_key(language: str) -> str:
    """La chiave di accorpamento dell'installazione di una lingua: serve
    anche a trovare il lavoro attivo (api/dictionaries_v1.py)."""
    return f"dictionaries:install:{language}"


def install_dictionary(language: str, user_id=None) -> int:
    """Mette in coda l'installazione del dizionario di questa lingua."""
    return jobs.enqueue(DICTIONARY_INSTALL, {"language": language}, user_id=user_id,
                        resource_lock=f"dictionary:{language}", dedupe_key=dictionary_install_key(language),
                        trigger_source="api")


def scrape_missing(names: list, skipped: int = 0, user_id=None) -> int:
    """Il giro su questi autori (gia' scelti da chi chiama)."""
    return jobs.enqueue(SCRAPE_MISSING, {"names": list(names), "skipped": int(skipped)},
                        user_id=user_id, resource_lock=_LOCK, dedupe_key="authors:scrape_missing",
                        trigger_source="api")


def scrape_new_authors(names: list) -> int:
    """Gli autori nuovi arrivati con un libro."""
    return jobs.enqueue(SCRAPE_SINGLE, {"names": list(names)}, resource_lock=_LOCK)
