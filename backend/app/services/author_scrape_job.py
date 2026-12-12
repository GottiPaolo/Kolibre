"""
Scaricamento Wikipedia per TUTTI gli autori che non hanno ancora dati, come
lavoro del server invece che come ciclo nel browser.

Prima questo giro non esisteva lato server: era un `for` dentro
AuthorsPage.tsx che faceva una POST /authors/{nome}/refresh per autore. Il
server vedeva N richieste scollegate e non sapeva nemmeno che esistesse una
"ricerca globale". Conseguenze reali, tutte osservate leggendo quel codice:

- bastava ricaricare o chiudere la scheda per interrompere la coda a meta',
  senza ripresa e senza traccia di cosa mancava;
- cambiando pagina il ciclo continuava (una closure async non e' legata al
  ciclo di vita di React) ma lo stato spariva, quindi al ritorno la pagina
  diceva che non stava succedendo niente;
- e siccome la guardia "sto gia' scaricando" viveva nello stato del
  componente, il rimontaggio la azzerava: si poteva lanciare un SECONDO giro
  sugli stessi autori, dimezzando di fatto la pausa di cortesia verso
  Wikipedia.

Qui invece il giro e' uno solo per tutto il server (il lock lo garantisce),
sopravvive a cambio pagina, ricarica e chiusura del browser, e il suo stato
si puo' leggere da qualsiasi scheda.

**Dalla tappa 1b del piano API e' un lavoro della coda unica**
(`author.scrape_missing`, corsia `network`: vedi services/network_jobs.py).
Prima era un thread con lo stato in memoria, perso a ogni riavvio. Ora lo
stato sta nella riga del lavoro (`result_json`, aggiornato a ogni autore) e
`status()` lo legge da li', con la stessa forma di prima: la pagina Autori
non cambia, e dopo un riavvio ritrova il giro (che riparte saltando gli
autori gia' provati da quando e' stato chiesto). `AuthorMetadata.last_scraped_at`
resta la memoria vera di cosa e' gia' stato tentato.

La differenza col gancio sull'import (author_ingest_hook, `author.scrape_single`)
e' che questo e' esplicito (non passa dall'impostazione "auto_wiki_scrape":
se l'utente preme il pulsante, vuole che parta) e che sa dire a che punto e'.
"""

import json
import threading
import time
from datetime import datetime

from .. import database, models
from ..istanti import quando
from ..logging_utils import log_message
from . import app_settings, author_cards, author_scraper, author_wikidata, jobs, network_jobs, system_jobs

# Stessa pausa che teneva il ciclo nel browser: Wikipedia non va martellata,
# e con qualche centinaio di autori la differenza fra 0 e 250 ms e' qualche
# minuto in piu' su un'operazione che tanto gira in sottofondo. La pausa
# resta dentro il lavoratore della corsia `network`.
_PAUSE_BETWEEN_AUTHORS_SECONDS = 0.25

#: Tiene insieme il controllo «ce n'e' gia' uno?» e la messa in coda: due
#: richieste nello stesso istante non devono far partire due giri.
_lock = threading.Lock()


def _idle_state() -> dict:
    """Lo stato di un giro mai partito."""
    return {
        "running": False,
        "total": 0,
        "processed": 0,
        "current": None,
        # Distinti apposta: "errore" (rete, eccezione) e "nessun risultato"
        # (Wikipedia non ha una pagina per quel nome) sono due cose diverse, e
        # il secondo non e' un guasto da segnalare in rosso. Il ciclo nel
        # browser li confondeva — anzi, prima ancora li segnava entrambi come
        # riusciti.
        "failed": [],
        "not_found": [],
        "no_image": [],
        "started_at": None,
        "finished_at": None,
        # Compilati quando il giro si interrompe da solo perche' Wikipedia ci ha
        # rifiutati: servono alla pagina Autori per dire "riprova dopo le 18:40"
        # invece di un generico "non riuscito".
        "stopped_early": False,
        "blocked_until": None,
        "skipped": 0,
    }


#: Le chiavi che il gestore scrive nella riga del lavoro.
_JOB_KEYS = ("processed", "current", "failed", "not_found", "no_image", "stopped_early",
             "blocked_until", "wikidata_arricchiti")


def status() -> dict:
    """
    Lo stato dell'ultimo giro, letto dalla coda: la riga piu' recente di
    `author.scrape_missing`. In corso vuol dire in attesa o in lavorazione;
    gli elenchi e il contatore sono quelli che il gestore ha scritto nella
    riga all'ultimo autore. La forma e' quella di sempre (StatoDelRecupero).
    """
    stato = _idle_state()
    job = system_jobs.latest(network_jobs.SCRAPE_MISSING)
    if job is None:
        return stato
    try:
        payload = json.loads(job.payload_json or "{}")
    except ValueError:
        payload = {}
    stato["total"] = len(payload.get("names") or [])
    stato["skipped"] = int(payload.get("skipped") or 0)
    scritto = system_jobs.read_state(job)
    for chiave in _JOB_KEYS:
        if chiave in scritto:
            stato[chiave] = scritto[chiave]
    in_corso = job.status in jobs.ACTIVE
    stato["running"] = in_corso
    stato["started_at"] = quando(job.created_at)
    stato["finished_at"] = None if in_corso else quando(job.finished_at)
    if not in_corso:
        stato["current"] = None
    return stato


def start(names: list, skipped: int = 0, user_id=None) -> bool:
    """
    Mette in coda il giro. Torna False se ce n'e' gia' uno in corso — ed e'
    questo il punto: la guardia sta qui, dove nessun rimontaggio di
    componente e nessuna seconda scheda del browser puo' azzerarla.
    """
    return start_job(names, skipped=skipped, user_id=user_id) is not None


def start_job(names: list, skipped: int = 0, user_id=None):
    """
    Come `start`, ma torna l'id del lavoro messo in coda (None se un giro
    c'e' gia'): la rotta v1 risponde 202 col lavoro, e le serve sapere quale.
    """
    with _lock:
        if jobs.active(network_jobs.SCRAPE_MISSING):
            return None
        return network_jobs.scrape_missing(names, skipped=skipped, user_id=user_id)


#: L'esito di un autore gia' provato da questo stesso giro, prima di un
#: riavvio: non si chiede di nuovo a Wikipedia.
_ALREADY_DONE = "already_done"


def _scrape_one(session, name: str, since=None) -> str:
    """Esegue e registra un autore. Restituisce l'esito (vedi author_scraper),
    None se il nome non e' piu' di nessun autore, o `_ALREADY_DONE` se e'
    gia' stato provato dopo `since` (il giro ripreso dopo un riavvio)."""
    if since is not None:
        gia = author_cards.card_of(session, name)
        if gia is not None and gia.last_scraped_at is not None and gia.last_scraped_at >= since:
            return _ALREADY_DONE
    try:
        # La scheda dell'autore del catalogo (C4 di F3). Un autore che nel
        # frattempo ha perso l'ultimo libro non c'e' piu': non ha una scheda
        # da riempire, e non si chiede niente a Wikipedia.
        row = author_cards.card_for_writing(session, name)
    except author_cards.AuthorNotFound:
        session.rollback()
        return None
    scraped = author_scraper.scrape_author(name, app_settings.get_wikipedia_languages(session))
    # Unica regola per dati ed esito, condivisa con l'endpoint del singolo
    # autore e col gancio sull'import: se ognuno scrivesse a modo suo, il
    # giro dopo ripartirebbe con idee diverse a seconda di chi ha scritto
    # per ultimo.
    author_scraper.apply_outcome(row, scraped, datetime.utcnow(), db=session)
    session.commit()
    return row.scrape_status


# Quanti rifiuti consecutivi bastano per concludere che non e' un caso ma un
# muro. Uno solo sarebbe troppo nervoso (capita un 429 isolato e si rientra
# subito); tre di fila su autori diversi, con i ritentativi interni gia'
# falliti, vogliono dire che continuare fa solo danno — a noi e a Wikipedia.
_BLOCKED_STREAK_TO_STOP = 3


def run_job(ctx) -> dict:
    """
    Il gestore di `author.scrape_missing`, nel lavoratore della corsia
    `network`. Scrive il suo stato nella riga a ogni autore; quello che
    restituisce e' lo stato finale. Fra un autore e l'altro guarda se deve
    fermarsi.
    """
    names = list(ctx.payload.get("names") or [])
    since = system_jobs.created_at(ctx.job_id)
    stato = {"processed": 0, "current": None, "failed": [], "not_found": [], "no_image": [],
             "stopped_early": False, "blocked_until": None}
    system_jobs.save_state(ctx.job_id, stato)
    session = database.SessionLocal()
    blocked_streak = 0
    stopped = False
    try:
        for i, name in enumerate(names):
            ctx.check()
            stato["current"] = name
            try:
                outcome = _scrape_one(session, name, since)
            except Exception as e:
                session.rollback()
                outcome = author_scraper.STATUS_ERROR
                log_message("warning", "authors", f"Wikipedia scraping failed for '{name}': {e}")

            if outcome == author_scraper.STATUS_NO_PAGE:
                stato["not_found"].append(name)
            elif outcome == author_scraper.STATUS_NO_IMAGE:
                stato["no_image"].append(name)
            elif outcome in (author_scraper.STATUS_ERROR, author_scraper.STATUS_BLOCKED):
                stato["failed"].append(name)
            stato["processed"] = i + 1
            system_jobs.save_state(ctx.job_id, stato)
            ctx.progress(i + 1, len(names), name)

            # Interruttore. Insistere mentre Wikipedia ci sta rifiutando non
            # recupera nessun autore e allunga il blocco: meglio fermarsi,
            # dirlo, e lasciare che il prossimo giro riprenda da dove siamo
            # rimasti — cosa che ora sa fare, perche' ogni autore porta con
            # se' il proprio next_retry_at.
            if outcome == author_scraper.STATUS_BLOCKED:
                blocked_streak += 1
                if blocked_streak >= _BLOCKED_STREAK_TO_STOP:
                    retry_at = datetime.utcnow() + author_scraper.RETRY_AFTER[author_scraper.STATUS_BLOCKED]
                    stato["stopped_early"] = True
                    stato["blocked_until"] = quando(retry_at)
                    log_message(
                        "warning", "authors",
                        f"Fetch stopped after {i + 1} authors: Wikipedia is rejecting requests (rate limit). The remaining {len(names) - i - 1} will be picked up at the next start, not before {retry_at.strftime('%H:%M')} UTC.",
                    )
                    stopped = True
                    break
            else:
                blocked_streak = 0

            # Un autore gia' fatto prima di un riavvio non ha chiesto niente a
            # Wikipedia: niente pausa.
            if i < len(names) - 1 and outcome != _ALREADY_DONE:
                time.sleep(_PAUSE_BETWEEN_AUTHORS_SECONDS)

        # Anagrafica da Wikidata, in coda al giro e in un colpo solo. Qui e'
        # il posto giusto per due ragioni: a questo punto gli URL Wikipedia
        # appena trovati ci sono gia', e una manciata di query SPARQL per
        # tutti gli autori costa incomparabilmente meno che una richiesta per
        # ciascuno — che e' esattamente il modo in cui ci si fa limitare.
        try:
            arricchiti = _fetch_wikidata(session)
            if arricchiti is not None:
                stato["wikidata_arricchiti"] = arricchiti
        except Exception as e:
            # Non deve far fallire il recupero delle biografie, che e' la
            # parte principale: l'anagrafica si riprende al giro dopo.
            log_message("warning", "authors", f"Wikidata facts could not be fetched: {e}")

        if not stopped:
            done = stato["processed"]
            failed, missing, noimg = len(stato["failed"]), len(stato["not_found"]), len(stato["no_image"])
            log_message(
                "info", "authors",
                f"Wikipedia fetch completed: {done} authors examined, "
                f"{done - failed - missing - noimg} complete, {noimg} with no photo, "
                f"{missing} with no entry, {failed} with errors",
            )
    finally:
        session.close()
    stato["current"] = None
    return stato


def _fetch_wikidata(session):
    """
    Riempie genere, nazionalita', nascita, morte e occupazione per OGNI autore
    che abbia un URL Wikipedia e non sia ancora stato interrogato.

    Deliberatamente NON limitato agli autori esaminati in questo giro. Lo era,
    ed era sbagliato: il giro salta giustamente chi ha gia' biografia e foto,
    quindi su una biblioteca gia' completa non restava nessuno da arricchire e
    l'anagrafica non arrivava mai. Riscontrato in uso il giorno stesso, su un
    impianto reale: "non posso lanciare uno scaricamento perche' risultano come
    gia' presenti".

    Le due cose hanno tempi diversi e non vanno legate: la biografia si scarica
    una volta e basta, l'anagrafica e' una colonna aggiunta dopo e va recuperata
    su tutto il pregresso.
    """
    righe = session.query(models.AuthorMetadata).filter(
        models.AuthorMetadata.wikidata_fetched_at.is_(None),
    ).all()
    url_per_autore = {
        r.author_name: (r.wikipedia_url_it or r.wikipedia_url_en)
        for r in righe
        if r.wikipedia_url_it or r.wikipedia_url_en
    }
    if not url_per_autore:
        return None

    dati, non_interrogati = author_wikidata.fetch_for_urls(url_per_autore)
    now = datetime.utcnow()
    for r in righe:
        if r.author_name not in url_per_autore:
            continue
        # Chi stava in un blocco fallito NON viene toccato: resta senza
        # wikidata_fetched_at e il prossimo giro lo riprende. Marcarlo
        # significherebbe trasformare un 429 di passaggio in un'esclusione
        # definitiva — ed e' esattamente quello che succedeva.
        if r.author_name in non_interrogati:
            continue
        author_wikidata.apply(r, dati.get(r.author_name), now)
    session.commit()
    interrogati = len(url_per_autore) - len(non_interrogati)
    log_message("info", "authors",
                f"Wikidata facts: {len(dati)}/{interrogati} authors enriched"
                + (f"; {len(non_interrogati)} not queried (the request failed), "
                   f"they will be picked up on the next round" if non_interrogati else ""))
    return len(dati)
