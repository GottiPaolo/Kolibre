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
    """Una voce, subito (la chiama il lavoro della coda)."""
    db = database.SessionLocal()
    try:
        try:
            trovati = metadata_scraper.fetch_metadata_by_isbn([isbn])
        except Exception as e:
            log_message("warning", "ingest", f"ISBN lookup failed in the background: {e}")
            trovati = {}
        try:
            _completa_una(db, item_id, isbn, trovati.get(isbn))
        except Exception:
            db.rollback()
            raise
    finally:
        db.close()


def _completa_una(db, item_id: int, isbn: str, meta) -> None:
    item = db.query(models.IngestedBook).filter(models.IngestedBook.id == item_id).first()
    # Scartata nel frattempo, o gia' importata: non si tocca.
    if item is None or item.status != "pending":
        return
    if meta:
        # Solo i campi che la persona non ha gia' cambiato: il titolo vale
        # come «non toccato» finche' e' ancora l'ISBN.
        if item.title == isbn and meta.get("title"):
            item.title = meta["title"]
            item.filename = meta["title"]
        if not item.author and meta.get("author"):
            item.author = meta["author"]
        if not item.description and meta.get("description"):
            item.description = meta["description"]
        if not item.pubdate and meta.get("pubdate"):
            item.pubdate = meta["pubdate"]
    if not item.cover_path:
        # La copertina di api/books quando c'e'; se manca o non si scarica,
        # il servizio delle copertine di Open Library per ISBN (26/11/2026):
        # molte edizioni l'immagine ce l'hanno ma la scheda non la collega.
        # Vale anche per l'ISBN che nessuna fonte conosce: la copertina e'
        # dell'ISBN, non della scheda dei metadati.
        immagine = None
        if meta and meta.get("cover_url"):
            immagine = metadata_scraper.download_cover(meta["cover_url"])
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
                log_message("warning", "ingest", f"Saving the cover failed for ISBN {isbn}: {e}")
    db.commit()
    log_message("info", "ingest",
                f"Entry from ISBN {isbn} completed: "
                + ("metadata from the sources" if meta else "no source knows it, to be filled in by hand"))
