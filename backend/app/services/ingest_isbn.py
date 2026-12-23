"""
Le voci da ISBN si completano in sottofondo (24/11/2026).

**Il difetto** (segnalazione: «messo in attesa un libro con ISBN da ingest: la
pagina non deve rimanere bloccata, deve procedere in background»).
`POST /ingest/isbn` faceva tutto dentro la richiesta: chiedeva i metadati a
Open Library e al feed di Google per ogni ISBN e scaricava le copertine una
alla volta, e solo dopo rispondeva. Il dialogo restava su «lavorando» per
tutto quel tempo.

**Adesso** la rotta crea subito le voci (titolo = ISBN) e risponde; qui un
thread chiede le fonti e completa le voci una per una. Finche' una voce e'
in `in_ricerca()` l'elenco dell'ingest la mostra «sto cercando» e si
rinfresca da solo.

**Nella coda unica dalla tappa 1a del piano API.** Fino ad allora un thread
in memoria, e l'insieme delle voci in ricerca viveva nel processo: un
riavvio a meta' lasciava le voci col titolo uguale all'ISBN. Ora ogni voce
e' un lavoro `ingest.from_isbn` sulla corsia `network` (una richiesta alla
volta verso le fonti), che dopo un riavvio riparte da solo.
"""

import os

from .. import config, database, models
from ..logging_utils import log_message
from . import jobs, metadata_scraper

KIND = "ingest.from_isbn"


def in_ricerca(item_id: int) -> bool:
    """La voce ha ancora un lavoro di ricerca non finito?"""
    return jobs.active(KIND, ingest_id=item_id)


def avvia(voci: dict) -> dict:
    """`voci` = {isbn: id della voce}. Un lavoro per voce, sulla corsia
    `network` (services/ingest_jobs.py); torna subito, con `{isbn: id del
    lavoro}` (lo mostra `POST /api/v1/ingest/from-isbn`)."""
    from . import ingest_jobs
    return {isbn: ingest_jobs.from_isbn(item_id, isbn) for isbn, item_id in (voci or {}).items()}


def aspetta(timeout: float = 30.0) -> None:
    """Per le prove: aspetta che le ricerche in coda finiscano."""
    jobs.wait_idle(timeout, kinds=[KIND])


def completa(item_id: int, isbn: str) -> None:
    """Una voce, subito (la chiama il lavoro della coda).

    **Dalla tappa M6 del piano dei metadati** la ricerca e' la stessa della
    scheda di un libro: la cascata di tutte le fonti per l'ISBN
    (services/ingest_metadata.completa_da_isbn). Se il candidato e' sicuro
    (una sola edizione, con questo ISBN: D15 (b)) riempie da se' i campi
    vuoti della voce, e quelli che la voce non puo' tenere (editore,
    traduttori, collana...) aspettano l'importazione; se non e' sicuro, la
    ricerca resta come proposta, che la persona conferma dalla pagina di
    ingest. Prima chiedeva solo Open Library e il feeds di Google, e
    prendeva quello che trovava.
    """
    from . import ingest_metadata
    db = database.SessionLocal()
    try:
        item = db.query(models.IngestedBook).filter(models.IngestedBook.id == item_id).first()
        # Scartata nel frattempo, o gia' importata: non si tocca.
        if item is None or item.status != "pending":
            return
        try:
            stato = ingest_metadata.completa_da_isbn(db, item)
        except Exception as e:
            db.rollback()
            log_message("warning", "ingest", f"ISBN lookup failed in the background for ingest item {item_id}: "
                        f"{type(e).__name__}")
            stato = ""
        db.refresh(item)
        try:
            _copertina(db, item, isbn, ingest_metadata.risultato(ingest_metadata.riga(db, item_id)), stato)
        except Exception:
            db.rollback()
            raise
        log_message("info", "ingest", f"Entry from ISBN completed (ingest item {item_id}): "
                    + {"applied": "metadata from the sources",
                       "to_confirm": "candidates to confirm by hand"}.get(stato, "no source knows it, to be filled in by hand"))
    finally:
        db.close()


def _copertina(db, item, isbn: str, dati: dict, stato: str) -> None:
    """La copertina della voce, se non ne ha: quella del candidato sicuro
    (e' la copertina della stessa edizione, per ISBN), o il servizio delle
    copertine di Open Library per ISBN (26/11/2026): molte edizioni
    l'immagine ce l'hanno ma la scheda non la collega. Vale anche per
    l'ISBN che nessuna fonte conosce: la copertina e' dell'ISBN. Conferma."""
    if item.cover_path:
        return
    immagine = None
    candidati = dati.get("candidates") or []
    if stato == "applied" and candidati and candidati[0].get("cover_url"):
        immagine = metadata_scraper.download_cover(candidati[0]["cover_url"])
    if not immagine:
        immagine = metadata_scraper.scarica_copertina_da_isbn(isbn)
    if immagine:
        os.makedirs(config.INGEST_COVERS_DIR, exist_ok=True)
        cover_path = os.path.join(config.INGEST_COVERS_DIR, f"{item.id}.jpg")
        try:
            with open(cover_path, "wb") as f:
                f.write(immagine)
            item.cover_path = cover_path
        except OSError as e:
            log_message("warning", "ingest", f"Saving the cover failed for ingest item {item.id}: {e}")
    db.commit()
