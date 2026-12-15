"""
Auto-scrape Wikipedia bio/photo the first time an author's name appears in
the database, gated by the global "auto_wiki_scrape" AppSetting (frontend:
Impostazioni > Integrazioni). Fired from every code path that can introduce a
brand-new author — ingest import, Calibre plugin upload/update, cross-library
copy, filesystem rescan, manual metadata edit (see call sites in services/operations/ingest.py,
services/operations/library_transfer.py, services/operations/books.py, services/operations/libraries.py).

Runs off the request thread so a Wikipedia round-trip never adds latency to
a book upload. Dalla tappa 1b del piano API non e' piu' un thread suo: e' il
lavoro `author.scrape_single` della coda unica, corsia `network` (vedi
services/network_jobs.py), che ha un lavoratore solo e quindi non parte mai
insieme al giro di massa sugli autori. `AuthorMetadata.last_scraped_at` is the "already attempted"
marker: it's set unconditionally by both this hook and the manual /refresh
endpoint whenever a scrape actually runs, but NOT by a plain manual bio edit
(PUT /authors/{name}) — so a user typing in a bio by hand doesn't
accidentally suppress a future auto-scrape for that author.
"""

from datetime import datetime

from .. import database
from ..logging_utils import log_message
from . import app_settings, author_cards, author_scraper, author_wikidata, network_jobs


def maybe_trigger_wiki_scrape(author_names) -> None:
    if isinstance(author_names, str):
        author_names = [author_names]
    names = sorted({n for n in author_names if n})
    if not names:
        return

    db = database.SessionLocal()
    try:
        if not app_settings.is_auto_wiki_scrape_enabled(db):
            return
        already_attempted = {
            nome for nome, row in author_cards.cards_by_name(db, names).items()
            if row.last_scraped_at is not None
        }
    finally:
        db.close()

    pending = [n for n in names if n not in already_attempted]
    if not pending:
        return

    # Una coda che non accetta il lavoro non deve far fallire il libro che
    # lo ha fatto nascere: si dice nel registro, e l'autore resta da
    # provare (il giro di massa lo prendera').
    try:
        network_jobs.scrape_new_authors(pending)
    except Exception as e:
        log_message("warning", "authors", f"Queueing the Wikipedia auto-scrape failed: {e}")


def run_job(ctx) -> dict:
    """
    Il gestore di `author.scrape_single`, nel lavoratore della corsia
    `network`: gli autori nuovi di una chiamata, con l'anagrafica Wikidata in
    una richiesta sola per tutti. Se fallisce lo dice il registro, e il
    lavoro resta fallito nella coda.
    """
    pending = list(ctx.payload.get("names") or [])
    session = database.SessionLocal()
    url_per_autore: dict = {}
    try:
        for name in pending:
            # Re-check inside the job: two ingests for the
            # same brand-new author racing each other would otherwise
            # both pass the check above and scrape (and log) it twice.
            row = author_cards.card_of(session, name)
            if row and row.last_scraped_at is not None:
                continue
            # Un nome che non e' (piu') di nessun autore del catalogo non
            # ha una scheda (C4 di F3): si salta.
            if author_cards.find_author(session, name) is None:
                continue
            scraped = author_scraper.scrape_author(name, app_settings.get_wikipedia_languages(session))
            row = author_cards.card_for_writing(session, name)
            author_scraper.apply_outcome(row, scraped, datetime.utcnow(), db=session)
            session.commit()
            url = row.wikipedia_url_it or row.wikipedia_url_en
            if url:
                url_per_autore[name] = url

        # Anagrafica da Wikidata per gli autori a cui e' stata trovata una
        # voce Wikipedia. UNA richiesta per tutti, non una per autore:
        # fetch_for_urls interroga a blocchi di venti, e importare venti
        # libri di venti autori nuovi non deve diventare venti query
        # SPARQL.
        #
        # Mancava, e si vedeva: un autore arrivato con un libro importato
        # aveva biografia e ritratto ma il pannello Wikidata vuoto, e
        # restava vuoto finche' qualcuno non lanciava il giro di massa.
        # Riscontrato in uso.
        if url_per_autore:
            dati, _non_interrogati = author_wikidata.fetch_for_urls(url_per_autore)
            adesso = datetime.utcnow()
            for nome_autore in url_per_autore:
                riga = author_cards.card_of(session, nome_autore)
                if riga:
                    author_wikidata.apply(riga, dati.get(nome_autore), adesso)
            session.commit()

        log_message(
            "info", "authors",
            f"Wikipedia auto-scrape completed for {len(pending)} new author(s) ({len(url_per_autore)} with Wikidata facts)",
        )
    except Exception as e:
        log_message("error", "authors", f"Wikipedia auto-scrape failed: {e}")
        raise
    finally:
        session.close()
    return {"authors": len(pending), "with_wikidata": len(url_per_autore)}
