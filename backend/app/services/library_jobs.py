"""
I lavori sulle biblioteche intere nella coda unica (tappa 1b del piano API,
voce 3).

**Da zero.** Alcune cose che il server fa in sottofondo non riguardano un
libro solo ma una biblioteca intera, o un lotto scelto da una persona:

  * misurare la qualita' di tutti gli EPUB di una biblioteca
    (`library.analyze_quality`, services/qualita_job.py);
  * costruire l'indice di ricerca a testo pieno di una biblioteca
    (`library.index_fulltext`, services/fulltext_index.py), e quello di un
    libro solo (`book.index_fulltext`);
  * convertire di formato piu' libri insieme (`book.bulk_convert`,
    services/bulk_convert_job.py);
  * importare in blocco le voci dell'ingest (`ingest.bulk_import`,
    services/ingest_import_job.py).

Fino alla tappa 1b ognuna aveva il suo meccanismo: un thread con lo stato in
memoria, o un task asyncio con un registro suo. Non si vedevano insieme, non
si potevano fermare tutti (l'indice di ricerca no), e un riavvio li perdeva.
Ora sono lavori della coda unica (services/jobs.py), sulla corsia `bulk`: un
lavoratore solo, a bassa priorita', che lavora un libro alla volta e fra un
libro e l'altro guarda se qualcuno ha chiesto di fermarsi. L'indice di un
libro solo va invece sulla corsia `fast`, come gli altri lavori su un libro.

**Le rotte di stato di prima restano** (`/api/kolibre/qualita/status`,
`/api/kolibre/fulltext/status`, `/api/kolibre/books/convert-job`,
`/api/kolibre/ingest/import-job`), con la stessa forma di risposta: il sito
non cambia. Leggono pero' dalla coda, cioe' dalla riga del lavoro.

Qui stanno la registrazione dei tipi e gli attrezzi che i quattro lavori
hanno in comune; il lavoro vero di ognuno resta nel suo modulo.

**I dettagli che la riga del lavoro non tiene.** La riga ha l'avanzamento
(`progress_current`/`progress_total`) e il risultato finale; ma mentre il
lavoro gira la conversione deve dire quale libro sta lavorando e quali sono
falliti o saltati, e l'importazione quali voci non sono entrate. Quei
dettagli vivono in memoria, per id del lavoro (`live_*`), finche' il lavoro
gira; alla fine il gestore li restituisce e il motore li scrive in
`result_json`. Un lavoro fermato a meta' li perde dalla riga (il motore ci
scrive solo `{done, total}`), ma restano in memoria fino al riavvio: e' lo
stesso comportamento di prima, quando lo stato stava tutto in memoria.
"""

import asyncio
import threading
import time
from typing import Callable, Optional

from .. import database, models
from . import jobs

LIBRARY_QUALITY = "library.analyze_quality"
LIBRARY_FULLTEXT = "library.index_fulltext"
BOOK_FULLTEXT = "book.index_fulltext"
BULK_CONVERT = "book.bulk_convert"
BULK_IMPORT = "ingest.bulk_import"

#: Le priorita' dentro la corsia (piano API, 5.3): un'azione chiesta da una
#: persona prima di un hook, un hook prima della manutenzione.
PRIORITY_USER = 200
PRIORITY_HOOK = 100
PRIORITY_MAINTENANCE = 50


# ── I gestori: il lavoro vero sta nel modulo di ognuno ────────────────────
#
# Gli import dentro le funzioni: quei moduli importano questo per mettere in
# coda, e importarli qui in cima farebbe un giro chiuso.


def _library_quality(ctx):
    from . import qualita_job
    return qualita_job.analyze_library(ctx)


def _library_fulltext(ctx):
    from . import fulltext_index
    return fulltext_index.index_library(ctx)


def _book_fulltext(ctx):
    from . import fulltext_index
    return fulltext_index.index_one_book(ctx)


def _bulk_convert(ctx):
    from . import bulk_convert_job
    return bulk_convert_job.run(ctx)


def _bulk_import(ctx):
    from . import ingest_import_job
    return ingest_import_job.run(ctx)


# Tutti e quattro i lavori sulle biblioteche si possono rifare da capo dopo
# un riavvio, tranne due:
#   * l'importazione: una voce importata a meta' (il file gia' copiato in
#     biblioteca, la scheda non ancora scritta) non si riprende alla cieca;
#     dopo un riavvio il lavoro fallisce con `server_restarted`, e chi
#     l'aveva chiesto lo rilancia sulle voci rimaste;
#   * la conversione: rifarla sarebbe innocuo (un libro che ha gia' il
#     formato si salta), ma scrive su metadata.db attraverso la coda di
#     scrittura, che vive sul loop dell'applicazione; il ponte verso quel
#     loop lo installa la rotta che avvia il lavoro (`install_write_queue`),
#     e dopo un riavvio nessuno l'ha ancora installato. Come prima del
#     cambio, un riavvio la interrompe.
jobs.register(LIBRARY_QUALITY, "bulk", _library_quality)
jobs.register(LIBRARY_FULLTEXT, "bulk", _library_fulltext)
jobs.register(BOOK_FULLTEXT, "fast", _book_fulltext)
jobs.register(BULK_CONVERT, "bulk", _bulk_convert, idempotent=False)
jobs.register(BULK_IMPORT, "bulk", _bulk_import, idempotent=False)


# ── Domande sulla coda ────────────────────────────────────────────────────

_ANY = object()


def library_id_of(folder: str, db=None) -> Optional[int]:
    """L'id (`libraries.id`) della biblioteca con questa cartella, o None."""
    propria = db is None
    sessione = database.SessionLocal() if propria else db
    try:
        riga = sessione.query(models.LiveLibrary.id).filter(models.LiveLibrary.folder_name == folder).first()
        return riga[0] if riga else None
    finally:
        if propria:
            sessione.close()


def find_jobs(kind: str, statuses=None, library_id=_ANY, newest_first: bool = True) -> list:
    """Le righe dei lavori di un tipo (con quegli stati, di quella
    biblioteca), staccate dalla sessione: si leggono, non si scrivono."""
    db = database.SessionLocal()
    try:
        q = db.query(models.Job).filter(models.Job.kind == kind)
        if statuses is not None:
            q = q.filter(models.Job.status.in_(list(statuses)))
        if library_id is not _ANY:
            q = q.filter(models.Job.library_id == library_id) if library_id is not None \
                else q.filter(models.Job.library_id.is_(None))
        q = q.order_by(models.Job.id.desc() if newest_first else models.Job.id)
        righe = q.all()
        for r in righe:
            db.expunge(r)
        return righe
    finally:
        db.close()


def active_job(kind: str, library_id=_ANY):
    """Il lavoro di questo tipo non ancora finito (il piu' vecchio), o None."""
    righe = find_jobs(kind, jobs.ACTIVE, library_id, newest_first=False)
    return righe[0] if righe else None


def latest_job(kind: str, library_id=_ANY):
    """L'ultimo lavoro di questo tipo, in corso o finito, o None."""
    righe = find_jobs(kind, None, library_id)
    return righe[0] if righe else None


def is_running(job) -> bool:
    """Vero finche' il lavoro non e' finito: in attesa conta come «gira»,
    come quando il vecchio giro diceva `running` appena avviato."""
    return job is not None and job.status in jobs.ACTIVE


# ── I dettagli in memoria, finche' il lavoro gira ─────────────────────────

_live_lock = threading.Lock()
_live: dict = {}
#: Quanti lavori tenere in memoria: bastano gli ultimi, le rotte di stato
#: guardano sempre l'ultimo lavoro di un tipo.
_LIVE_KEEP = 50


def live_set(job_id: int, state: dict) -> None:
    with _live_lock:
        _live[job_id] = state
        for vecchio in sorted(_live)[:-_LIVE_KEEP]:
            _live.pop(vecchio, None)


def live_update(job_id: int, fn: Callable[[dict], None]) -> None:
    """Cambia i dettagli di un lavoro sotto il lucchetto."""
    with _live_lock:
        stato = _live.get(job_id)
        if stato is not None:
            fn(stato)


def live_get(job_id: int) -> Optional[dict]:
    """Una copia dei dettagli di un lavoro, o None se non sono in memoria
    (il lavoro e' di prima dell'ultimo riavvio)."""
    import copy
    with _live_lock:
        stato = _live.get(job_id)
        return copy.deepcopy(stato) if stato is not None else None


# ── Il passo: avanzamento e controllo senza scrivere a ogni libro ─────────


class Pacer:
    """
    Avanzamento e «devo fermarmi?» per un lavoro che passa molti libri.

    Ogni `ctx.progress()` e ogni `ctx.check()` e' una piccola transazione
    su app.db. Per un libro che costa (una misura, un'estrazione di testo)
    non conta; per i libri che si saltano perche' gia' a posto, decine di
    migliaia in una biblioteca grande, si': qui si scrive e si controlla al
    massimo ogni `every` secondi, salvo quando chi chiama dice che il passo
    e' pesante (`heavy=True`).
    """

    def __init__(self, ctx, total: int, every: float = 0.25):
        self.ctx = ctx
        self.total = int(total)
        self.every = every
        self._last = 0.0
        ctx.progress(0, self.total)

    def checkpoint(self, done: int, heavy: bool = False, message: Optional[str] = None) -> None:
        """Scrive l'avanzamento e solleva `jobs.Cancelled` se qualcuno ha
        chiesto di fermarsi. Da chiamare fra un libro e l'altro."""
        adesso = time.monotonic()
        if not heavy and adesso - self._last < self.every:
            return
        self._last = adesso
        self.ctx.progress(done, self.total, message)
        self.ctx.check()

    def done(self, done: int) -> None:
        """L'avanzamento finale, sempre scritto."""
        self.ctx.progress(done, self.total)


# ── Il ponte verso la coda di scrittura di metadata.db ────────────────────
#
# La conversione e l'importazione scrivono su metadata.db attraverso la coda
# di scrittura (calibre/write_queue.py), che e' asincrona e vive sul loop
# dell'applicazione. Il lavoratore della coda unica e' un thread: non puo'
# aspettarla direttamente, ma puo' chiedere al loop di eseguire una
# coroutine e aspettarne il risultato (`asyncio.run_coroutine_threadsafe`).
# Il ponte (la coda e il suo loop) lo installa la rotta che avvia il lavoro,
# che gira proprio su quel loop.

_bridge = {"write_queue": None, "loop": None}


def install_write_queue(write_queue, loop) -> None:
    """La coda di scrittura e il loop su cui vive, per i lavori che scrivono
    su metadata.db."""
    _bridge["write_queue"] = write_queue
    _bridge["loop"] = loop


def on_app_loop(make_coroutine: Callable):
    """
    Esegue sul loop dell'applicazione la coroutine `make_coroutine(write_queue)`
    e ne torna il risultato (o ne rilancia l'eccezione), aspettando dal
    thread del lavoratore.

    Una funzione che crea la coroutine, e non la coroutine fatta: se il
    ponte manca, una coroutine creata e mai eseguita lascerebbe un avviso
    nel registro.
    """
    write_queue, loop = _bridge["write_queue"], _bridge["loop"]
    if write_queue is None or loop is None or loop.is_closed():
        raise RuntimeError("The metadata.db write queue is not reachable from the job worker")
    return asyncio.run_coroutine_threadsafe(make_coroutine(write_queue), loop).result()
