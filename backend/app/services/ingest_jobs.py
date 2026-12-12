"""
I lavori dell'ingest nella coda unica (tappa 1a del piano API).

**Da zero.** Quando un file arriva nella cartella di ingest, Kolibre ne
misura le pagine e la qualita' (servono a scegliere fra due copie dello
stesso libro prima di importarne una). Una voce aggiunta da un ISBN si
completa chiedendo alle fonti esterne. Un libro appena importato, se il file
non e' piu' quello misurato in ingest, si rimisura. Fino alla tappa 1a ognuna
di queste cose era un thread: trecento file nell'ingest erano seicento
thread e trecento processi della qualita' insieme. Ora sono lavori della
coda unica (services/jobs.py):

  * `ingest.analyze_item` (corsia fast): pagine e qualita' di una voce, in
    un passaggio solo. Al massimo due insieme, qualunque sia la raffica.
  * `ingest.from_isbn` (corsia network): una voce da ISBN, una richiesta
    alla volta verso le fonti.
  * `book.analyze_quality` (corsia fast): la qualita' di un libro appena
    importato.

Ogni lavoro tiene il lucchetto della sua voce o del suo libro, e un lavoro
uguale ancora in attesa non si raddoppia.
"""

from . import jobs

ANALYZE_ITEM = "ingest.analyze_item"
FROM_ISBN = "ingest.from_isbn"
BOOK_QUALITY = "book.analyze_quality"


def _analyze_item(ctx) -> dict:
    from . import ingest_pages, qualita_job
    item_id = ctx.ingest_id
    ingest_pages.count_now(item_id)
    ctx.progress(1, 2, "pages")
    qualita_job.misura_ingest(item_id)
    ctx.progress(2, 2, "quality")
    return {"ingest_id": item_id}


def _from_isbn(ctx) -> dict:
    from . import ingest_isbn
    ingest_isbn.completa(ctx.ingest_id, ctx.payload["isbn"])
    return {"ingest_id": ctx.ingest_id, "isbn": ctx.payload["isbn"]}


def _book_quality(ctx) -> dict:
    from . import qualita_job
    qualita_job.misura_libro(ctx.book_id, ctx.payload["path"])
    return {"book_id": ctx.book_id}


jobs.register(ANALYZE_ITEM, "fast", _analyze_item)
# Rete: tre tentativi, perche' una fonte che non risponde una volta di
# solito risponde la volta dopo.
jobs.register(FROM_ISBN, "network", _from_isbn, max_attempts=3)
jobs.register(BOOK_QUALITY, "fast", _book_quality)


def analyze_item(item_id: int, db=None) -> int:
    """Pagine e qualita' di una voce dell'ingest."""
    return jobs.enqueue(ANALYZE_ITEM, {}, ingest_id=item_id, resource_lock=f"ingest:{item_id}",
                        dedupe_key=f"ingest:{item_id}:analyze", trigger_source="watcher", db=db)


def analyze_if_never(item_id: int) -> None:
    """Il ripasso dell'elenco dell'ingest: una voce rimasta senza pagine si
    misura, ma una volta sola. Se il lavoro e' gia' passato (anche fallito,
    su un file illeggibile), non si riprova a ogni sguardo: si riprova a
    mano, dalla coda dei lavori."""
    if not jobs.ever(ANALYZE_ITEM, ingest_id=item_id):
        analyze_item(item_id)


def from_isbn(item_id: int, isbn: str) -> int:
    """Una voce aggiunta da ISBN, da completare con le fonti esterne."""
    return jobs.enqueue(FROM_ISBN, {"isbn": isbn}, ingest_id=item_id,
                        resource_lock=f"ingest:{item_id}", dedupe_key=f"ingest:{item_id}:isbn",
                        trigger_source="api")


def analyze_book_quality(book_id: int, path: str, db=None, trigger_source: str = "hook",
                         user_id=None) -> int:
    """La qualita' di un libro appena importato, o rimisurata a richiesta
    (`POST /api/v1/books/{book_id}/recompute-quality`, con
    `trigger_source="api"` e chi l'ha chiesta)."""
    return jobs.enqueue(BOOK_QUALITY, {"path": path}, book_id=book_id, resource_lock=f"book:{book_id}",
                        dedupe_key=f"book:{book_id}:quality", trigger_source=trigger_source,
                        user_id=user_id, db=db)
