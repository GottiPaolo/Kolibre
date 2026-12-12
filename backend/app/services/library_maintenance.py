"""
La manutenzione di una biblioteca intera: le funzioni comuni alle rotte
vecchie e alla coda unica dei lavori (tappa 3 del piano API, gruppo 2,
sezione 4.3, righe 66-71).

**Da zero.** Nelle impostazioni di una biblioteca ci sono cinque comandi
che passano tutti i suoi libri:

  * la scansione (`rescan`): mette nel catalogo i libri che sono sul disco
    ma non nel catalogo (una biblioteca recuperata senza indice, file
    copiati a mano);
  * il ricalcolo delle pagine stimate (`recompute_pages`);
  * il ricalcolo delle impronte dei file (`recompute_fingerprints`), con cui
    un lettore KOReader riconosce i suoi libri;
  * l'allineamento dei metadati dentro gli EPUB (`align_opf`, il lavoro
    vero e' in services/epub_aligner.py);
  * il riordino delle cartelle dei libri sotto l'autore giusto
    (`repair_paths`), con la sua analisi in sola lettura (`analyze_paths`).

Fino a questa tappa il lavoro stava dentro le rotte vecchie
(`/api/kolibre/libraries/{name}/...`), che lo facevano nella richiesta: su
una biblioteca grande la richiesta durava minuti. Ora il lavoro sta qui, una
volta sola, e lo chiamano in due:

  * le rotte vecchie, che restano sincrone e rispondono come prima (le usa
    il sito finche' non passa a v1);
  * i lavori della coda unica (services/jobs.py) sulla corsia `bulk`, che le
    rotte `/api/v1/libraries/{library_slug}/...` mettono in coda (202).

Le funzioni lunghe prendono un `ctx` facoltativo: dentro un lavoro scrivono
l'avanzamento e, fra un libro e l'altro, guardano se qualcuno ha chiesto di
fermarsi (`library_jobs.Pacer`). Dalla rotta vecchia `ctx` e' None e non
cambia niente.

**I tipi di lavoro registrati qui** (tutti `bulk`, tutti rifacibili da capo
dopo un riavvio: un libro gia' fatto si rifa' senza danni o si salta):
`library.rescan`, `library.recompute_pages`, `library.recompute_fingerprints`,
`library.align_opf`, `library.repair_paths`. Il lucchetto e' quello del
ricalcolo dopo l'importazione (`library:{cartella}`, services/system_jobs.py):
due lavori che scrivono la stessa biblioteca non girano insieme.
"""

import os
from typing import Optional

from .. import config, database, models
from ..calibre.connection import page_count_fields
from ..calibre.functions import string_to_authors
from ..calibre.library import CalibreLibrary
from ..catalog.models import LiveBook
from ..logging_utils import log_message
from . import jobs, library_jobs

RESCAN = "library.rescan"
RECOMPUTE_PAGES = "library.recompute_pages"
RECOMPUTE_FINGERPRINTS = "library.recompute_fingerprints"
ALIGN_OPF = "library.align_opf"
REPAIR_PATHS = "library.repair_paths"

KINDS = (RESCAN, RECOMPUTE_PAGES, RECOMPUTE_FINGERPRINTS, ALIGN_OPF, REPAIR_PATHS)


def _pacer(ctx, total: int):
    return library_jobs.Pacer(ctx, total) if ctx is not None else None


def _checkpoint(passo, done: int, heavy: bool = True) -> None:
    if passo is not None:
        passo.checkpoint(done, heavy=heavy)


def _done(passo, done: int) -> None:
    if passo is not None:
        passo.done(done)


# ── La scansione ──────────────────────────────────────────────────────────


def rescan(folder_name: str, db, writer, ctx=None) -> dict:
    """
    Mette nel catalogo le cartelle di libri (Autore/Titolo/file.ext) che
    sono sul disco ma non nel catalogo. I file si leggono dove sono e non si
    spostano (l'importazione dall'ingest invece li sposta).

    Per ogni libro trovato calcola anche le impronte dei file (senza, un
    lettore che lo segnala non lo riconoscerebbe e le sue note si
    perderebbero) e la stima delle pagine (senza, il libro arriverebbe sul
    lettore senza numero di pagine). Torna `{"imported": n}`.

    Era il corpo di `POST /api/kolibre/libraries/{name}/rescan`. `writer` e'
    lo scrittore del catalogo (calibre/write_queue.CatalogWriter): le
    scritture si fanno subito, nel thread di chi chiama.
    """
    from . import (app_settings, author_ingest_hook, author_stats_service, book_hash_service,
                   epub_aligner, library_scanner, page_counter)

    library_path = config.library_path(folder_name)
    lib = CalibreLibrary(library_path)
    already_indexed = lib.list_book_paths()
    candidates = library_scanner.find_unindexed_book_folders(library_path, already_indexed)
    page_settings = app_settings.get_page_count_settings(db)
    passo = _pacer(ctx, len(candidates))

    discovered_authors: set = set()
    tenuti: list = []
    try:
        for fatti, item in enumerate(candidates):
            _checkpoint(passo, fatti)
            discovered_authors.update(string_to_authors(item["author"]))
            book_id = writer.run("insert_book", {"title": item["title"], "author": item["author"]}, library_path)
            # Fermo per l'allineamento dei metadati nel file fino al commit
            # delle impronte (services/epub_aligner.py). Se qualcosa solleva
            # prima, la presa si lascia qui sotto, nel `finally`.
            epub_aligner.hold(book_id)
            tenuti.append(book_id)
            writer.run("update_book", {"book_id": book_id, "fields": {"path": item["rel_dir"]}}, library_path)
            format_paths: dict = {}
            for fmt in item["formats"]:
                writer.run("add_format", {
                    "book_id": book_id, "fmt": fmt["format"], "size_bytes": fmt["size_bytes"],
                    "name": os.path.splitext(fmt["file_name"])[0],
                }, library_path)
                format_paths[fmt["format"]] = os.path.join(library_path, item["rel_dir"], fmt["file_name"])

            if format_paths:
                preferred_fmt = page_counter.pick_preferred_format(list(format_paths.keys()))
                pages = page_counter.count_pages(
                    format_paths[preferred_fmt], preferred_fmt, page_settings["mode"],
                    page_settings["words_per_page"], page_settings["chars_per_page"])
                if pages is not None:
                    writer.run("update_book", {"book_id": book_id, "fields": page_count_fields(pages)},
                               library_path)
                # Le impronte per ultime, quando il file non cambia piu': la
                # regola sta in `chiudi_i_formati`.
                try:
                    book_hash_service.chiudi_i_formati(db, book_id, format_paths)
                except Exception as e:
                    log_message("warning", "libraries", f"Closing the formats failed for book {book_id}: {e}")
                # Un commit per libro: le impronte ancora aperte terrebbero il
                # lucchetto di scrittura di app.db, e l'insert_book del libro
                # dopo (lo scrittore usa un'altra connessione) aspetterebbe
                # questa sessione, che aspetta lui («database is locked»).
                db.commit()
        db.commit()
        _done(passo, len(candidates))
    finally:
        for book_id in tenuti:
            epub_aligner.release(book_id)

    if candidates:
        author_stats_service.safe_mark_author_pages_dirty(db)
    author_ingest_hook.maybe_trigger_wiki_scrape(discovered_authors)
    log_message("info", "libraries", f"Rescan '{folder_name}': indexed {len(candidates)} new book folder(s)")
    return {"imported": len(candidates)}


# ── Le pagine stimate ─────────────────────────────────────────────────────


def recompute_pages(folder_name: str, db, writer, *, only_missing: bool = False,
                    book_ids: Optional[list] = None, ctx=None) -> dict:
    """
    Ricalcola le «Pagine (stimate)» dei libri di una biblioteca, dal primo
    formato disponibile e con le impostazioni del conteggio di adesso. Nello
    stesso giro registra quanti caratteri ha il libro (stats_service: senza,
    una frazione di libro letta non si traduce in caratteri letti) e le
    impronte dei file come sono (il file non si tocca).

    `only_missing` passa solo i libri senza pagine; `book_ids` solo quei
    libri (che devono essere di questa biblioteca: chi chiama lo controlla).
    Senza nessuno dei due, tutti, come la rotta vecchia. Torna
    `{"updated": n}`.

    Un commit per libro (A3, 01/12/2026): con uno solo alla fine app.db
    restava bloccato in scrittura per tutto il giro.
    """
    from . import app_settings, book_hash_service, page_counter, stats_service

    library_path = config.library_path(folder_name)
    settings = app_settings.get_page_count_settings(db)
    lib = CalibreLibrary(library_path)
    libri = lib.list_books()
    if only_missing or book_ids is not None:
        scelti = _book_ids_of(db, folder_name, only_missing=only_missing, book_ids=book_ids)
        libri = [b for b in libri if b["id"] in scelti]
    passo = _pacer(ctx, len(libri))
    updated = 0
    for fatti, book in enumerate(libri):
        _checkpoint(passo, fatti)
        formats = lib.get_formats(book["id"])
        if not formats:
            continue
        fmt = page_counter.pick_preferred_format([f["format"] for f in formats])
        file_path = lib.get_format_file_path(book["id"], fmt)
        if not file_path:
            continue
        pages = page_counter.count_pages(file_path, fmt, settings["mode"], settings["words_per_page"],
                                         settings["chars_per_page"])
        stats_service.registra_conteggio_testo(db, book["id"], file_path, fmt)
        if pages is None:
            db.commit()
            continue
        writer.run("update_book", {"book_id": book["id"], "fields": page_count_fields(pages)}, library_path)
        try:
            percorsi = {}
            for f in formats:
                percorso = lib.get_format_file_path(book["id"], f["format"])
                if percorso:
                    percorsi[f["format"]] = percorso
            book_hash_service.chiudi_i_formati(db, book["id"], percorsi)
        except Exception as e:
            log_message("warning", "libraries", f"Closing the formats failed for book {book['id']}: {e}")
        db.commit()
        updated += 1
    db.commit()
    _done(passo, len(libri))
    log_message("info", "libraries", f"Recompute pages '{folder_name}': updated {updated} book(s)")
    return {"updated": updated}


def _book_ids_of(db, folder_name: str, *, only_missing: bool = False, book_ids=None) -> set:
    """Gli id dei libri vivi della biblioteca, solo quelli senza pagine
    (`only_missing`) e/o solo fra `book_ids`."""
    q = (db.query(LiveBook.id).join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
         .filter(models.LiveLibrary.folder_name == folder_name))
    if only_missing:
        q = q.filter(LiveBook.page_count.is_(None))
    if book_ids is not None:
        q = q.filter(LiveBook.id.in_([int(b) for b in book_ids]))
    return {r[0] for r in q.all()}


def book_ids_outside(db, folder_name: str, book_ids) -> list:
    """Gli id di `book_ids` che NON sono libri vivi di questa biblioteca."""
    dentro = _book_ids_of(db, folder_name, book_ids=book_ids)
    return sorted({int(b) for b in book_ids} - dentro)


# ── Le impronte ───────────────────────────────────────────────────────────


def rifai_le_impronte_del_libro(db, lib: CalibreLibrary, book_id: int):
    """
    Ricalcola le impronte dei file di un libro, cosi' come sono sul disco
    (`book_hash_service.chiudi_i_formati`). Torna {formato: impronta}, o
    None se il libro non ha nessun file. Non conferma: conferma chi chiama.
    Comune al ricalcolo di una biblioteca intera (qui sotto) e a `POST
    /api/v1/books/{book_id}/recompute-fingerprints`.
    """
    from . import book_hash_service

    percorsi = {}
    for fmt_info in lib.get_formats(book_id):
        fmt = fmt_info["format"]
        file_path = lib.get_format_file_path(book_id, fmt)
        if file_path:
            percorsi[fmt] = file_path
    if not percorsi:
        return None
    # Si passa dalla stessa funzione degli altri percorsi perche' la
    # regola non abbia eccezioni — un'eccezione e' il posto dove il
    # prossimo difetto si nasconde.
    return book_hash_service.chiudi_i_formati(db, book_id, percorsi)["impronte"]


def recompute_fingerprints(folder_name: str, db, ctx=None) -> dict:
    """
    Ricalcola l'impronta parziale di KOReader di ogni formato di ogni libro
    della biblioteca: serve perche' un lettore riconosca i libri che
    segnala. Torna `{"updated": n}`, il numero di FORMATI. Un commit per
    libro (A3), come sopra.
    """
    lib = CalibreLibrary(config.library_path(folder_name))
    libri = lib.list_books()
    passo = _pacer(ctx, len(libri))
    updated = 0
    for fatti, book in enumerate(libri):
        _checkpoint(passo, fatti, heavy=False)
        impronte = rifai_le_impronte_del_libro(db, lib, book["id"])
        if impronte is None:
            continue
        db.commit()
        updated += len(impronte)
    db.commit()
    _done(passo, len(libri))
    log_message("info", "libraries", f"Recompute hashes '{folder_name}': updated {updated} format(s)")
    return {"updated": updated}


# ── I percorsi dei libri ──────────────────────────────────────────────────


def analyze_paths(folder_name: str, limit: int = 50) -> dict:
    """
    Quali libri stanno in una cartella che non e' quella che Calibre gli
    darebbe (autore o titolo cambiati, file con un altro nome). Sola
    lettura. `limit` taglia solo gli esempi, non i conteggi.
    """
    fuori = CalibreLibrary(config.library_path(folder_name)).percorsi_fuori_posto()
    mancanti = [v for v in fuori if v["missing"]]
    spostabili = [v for v in fuori if not v["missing"]]
    return {
        "total": len(fuori),
        "movable": len(spostabili),
        "missing": len(mancanti),
        "sample": spostabili[:limit],
        "missing_sample": mancanti[:limit],
    }


def repair_paths(folder_name: str, writer, *, book_ids=None, limit: int = 0) -> dict:
    """
    Porta i libri nella cartella dell'autore giusto (operazione
    `ripara_percorsi` dello scrittore del catalogo: spostare la cartella e
    aggiornare il percorso nel catalogo sono la stessa operazione). Rifarla
    non fa danni; `limit` la fa a blocchi. Torna `{moved, failed,
    remaining}`.
    """
    esito = writer.run("ripara_percorsi", {"book_ids": book_ids, "limite": int(limit or 0)},
                       config.library_path(folder_name))
    log_message("info", "libraries",
                f"Book paths '{folder_name}': {esito['moved']} moved, "
                f"{len(esito['failed'])} failed, {esito['remaining']} still to do")
    return esito


# ── I lavori della coda ───────────────────────────────────────────────────


def _writer():
    from ..calibre.write_queue import WRITER
    return WRITER


def _con_sessione(fn):
    db = database.SessionLocal()
    try:
        return fn(db)
    finally:
        db.close()


def _job_rescan(ctx) -> dict:
    return _con_sessione(lambda db: rescan(ctx.payload["library"], db, _writer(), ctx=ctx))


def _job_recompute_pages(ctx) -> dict:
    p = ctx.payload
    return _con_sessione(lambda db: recompute_pages(
        p["library"], db, _writer(), only_missing=bool(p.get("only_missing")), book_ids=p.get("book_ids"),
        ctx=ctx))


def _job_recompute_fingerprints(ctx) -> dict:
    return _con_sessione(lambda db: recompute_fingerprints(ctx.payload["library"], db, ctx=ctx))


def _job_align_opf(ctx) -> dict:
    from . import epub_aligner
    return epub_aligner.enqueue_library(ctx.payload["library"], dry_run=bool(ctx.payload.get("dry_run")))


def _job_repair_paths(ctx) -> dict:
    p = ctx.payload
    return repair_paths(p["library"], _writer(), book_ids=p.get("book_ids"), limit=int(p.get("limit") or 0))


jobs.register(RESCAN, "bulk", _job_rescan)
jobs.register(RECOMPUTE_PAGES, "bulk", _job_recompute_pages)
jobs.register(RECOMPUTE_FINGERPRINTS, "bulk", _job_recompute_fingerprints)
jobs.register(ALIGN_OPF, "bulk", _job_align_opf)
jobs.register(REPAIR_PATHS, "bulk", _job_repair_paths)


def enqueue(kind: str, folder_name: str, library_id: int, payload: Optional[dict] = None, *,
            user_id=None, trigger_source: str = "api") -> int:
    """Mette in coda un lavoro di manutenzione sulla biblioteca. Chi chiama
    ha gia' controllato che non ce ne sia uno uguale in corso
    (`library_jobs.active_job`): la chiave di accorpamento copre la corsa
    fra due richieste quasi insieme (un lavoro ancora in attesa non si
    raddoppia)."""
    if kind not in KINDS:
        raise ValueError(f"Not a library maintenance job: {kind}")
    return jobs.enqueue(
        kind, {"library": folder_name, **(payload or {})}, library_id=library_id,
        resource_lock=f"library:{folder_name}", dedupe_key=f"library:{folder_name}:{kind}",
        priority=library_jobs.PRIORITY_USER, trigger_source=trigger_source, user_id=user_id)
