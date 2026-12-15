"""
Che cosa si rifa' quando il server riscrive il file di un libro (la matrice
degli hook: tappa 1b del piano API, sezione 2.3).

**Da zero.** Il server riscrive un EPUB in tre posti: l'allineamento dei
metadati (services/epub_aligner.py) e l'editor dell'indice (salvare,
creare un'ancora, generare l'indice: api/books._dopo_la_riscrittura). Tutti
e tre, a file scritto e impronte registrate, chiamano
`file_rewrites.on_file_rewritten`. Fino alla tappa 1b lo ascoltava solo il
registro dei conflitti dei lettori: la qualita' dell'EPUB, che dipende
anche dall'indice, restava quella misurata sul file di prima, e l'indice
della ricerca nel testo pure.

Qui si registra un ascoltatore che, per quel libro, mette in coda:
  * la misura della qualita' (`book.analyze_quality`), se la biblioteca ha
    la qualita' accesa;
  * l'indice della ricerca nel testo (`book.index_fulltext`,
    fulltext_index.index_book_later), che non fa niente se la ricerca e'
    spenta per quella biblioteca.

Mette in coda e basta: l'ascoltatore gira dentro chi ha riscritto, che non
deve aspettare. Il modulo sta in `jobs.KIND_MODULES`, quindi l'ascoltatore
si registra quando parte la coda.
"""

from .. import config, database
from ..calibre.library import CalibreLibrary
from ..logging_utils import log_message
from . import app_settings, book_records, file_rewrites, fulltext_index


def on_rewrite(book_id: int, fmt: str) -> None:
    """L'ascoltatore: la qualita' e l'indice del libro riscritto, in coda."""
    _segui(book_id, fmt)
    log_message("info", "jobs", f"Book {book_id} rewritten ({fmt}): follow-up jobs queued")


def on_book_added(book_id: int, formats) -> None:
    """
    Gli stessi lavori per un libro appena entrato in una biblioteca da una
    porta che non li faceva partire: il caricamento diretto (il plugin di
    Calibre, `POST .../books/upload`; fino alla 7a anche la rotta vecchia).
    Era una delle asimmetrie degli hook (piano API, 2.3 e 4.3 n. 80): un libro importato
    dall'ingest si misurava, uno caricato dal plugin no. Un libro senza
    formati (una scheda solo record) non ha niente da misurare.
    """
    formati = [str(f).upper() for f in formats or []]
    if not formati:
        return
    _segui(book_id, "EPUB" if "EPUB" in formati else formati[0])
    log_message("info", "jobs", f"Book {book_id} added ({', '.join(formati)}): follow-up jobs queued")


def _segui(book_id: int, fmt: str) -> None:
    from . import ingest_jobs
    db = database.SessionLocal()
    try:
        cartella = book_records.library_of(db, book_id)
        if cartella is None:
            return
        qualita = (fmt or "").upper() == "EPUB" and app_settings.is_qualita_enabled(db, cartella)
    finally:
        db.close()
    if qualita:
        percorso = CalibreLibrary(config.library_path(cartella)).get_format_file_path(book_id, "EPUB")
        if percorso:
            ingest_jobs.analyze_book_quality(book_id, percorso)
    # L'indice: il lavoro decide da se' se la ricerca e' accesa per la
    # biblioteca (fulltext_index.index_one_book).
    fulltext_index.index_book_later(book_id)


file_rewrites.register_rewrite_listener(on_rewrite)
