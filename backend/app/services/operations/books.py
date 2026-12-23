import base64
import hashlib
import io
import os
import shutil
from datetime import datetime, timedelta

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ... import config, models, database, auth
from ...logging_utils import log_message
from ...services.immagini_remote import scarica_immagine
from ...services import bulk_convert_job, cover_builder, converter, metadata_scraper, page_counter, toc_editor, stats_service, author_ingest_hook, app_settings, author_stats_service, book_records, book_hash_service, file_rewrites
from ...services import book_trash, device_moves, duplicates, epub_aligner, user_books
from ...calibre.library import CalibreLibrary
from ...catalog.direct_access import app_db_path, sqlite_fingerprint
from ...catalog.models import Book, LiveBook
from ...istanti import quando
from ...calibre.functions import string_to_authors
from ...calibre.connection import READ_FLAG_COLUMN_LABEL, page_count_fields
from ...calibre.write_queue import CatalogWriter
from ...deps import get_write_queue
from .libraries import (
    cartelle_dei_libri, default_library_param, libro_scrivibile,
)
from ...api.v1_common import ApiError

# Reused by both directions of the reading-position endpoints below —
# distinguishes a web-reader-origin CFI (exact, directly usable by epub.js
# again) from a KOReader-origin xpointer or page number (opaque outside
# KOReader) stored in the very same ReadingPosition.progress column, without
# a schema migration or a separate "which kind of device" column.
_CFI_PROGRESS_PREFIX = "cfi:"


# La descrizione viaggia INTERA nell'elenco (23/11/2026, per scelta:
# prima c'era un estratto da 400 caratteri e NESSUNA schermata mostrava mai
# il testo intero, nemmeno il dettaglio). Il taglio e' tornato a essere
# solo di presentazione: l'anteprima rapida si accorcia da sola con un
# tasto «Mostra tutto». Misurato sulla biblioteca vera prima di decidere:
# il caso peggiore (5840 libri) porta 2,2 MB di descrizioni contro ~1,4 MB
# che l'estratto gia' portava — col gzip la differenza reale e' qualche
# centinaio di KB, e non vale una seconda richiesta.
# ── «Che cosa è cambiato?», per un client con una copia locale ──
#
# **Il problema** (letto il 16/11/2026, mentre si preparava il client
# nativo). Un client con una copia locale del registro dei libri non aveva
# nessun modo di sapere se la sua copia era vecchia: poteva solo
# riscaricare tutto per scoprire che non era cambiato niente. Su 100.000
# libri l'elenco completo costa 9,4 secondi e 66 MB — misurati, vedi la
# docstring di `list_books`. Il gettone di cambiamento esisteva, ma solo per
# i dispositivi KOReader (`devices/sync.py::_library_token`), e sulle liste di
# libri non c'era nessun ETag: l'unico ETag del server stava sui file
# immagine.
#
# **La forma scelta è un ETag, non un endpoint nuovo.** Un «dammi il numero
# di versione della biblioteca» sarebbe stata una rotta in più da conoscere,
# da documentare e da ricordarsi di chiamare prima di ogni elenco. Un ETag è
# HTTP normale: il client rimanda quello che ha ricevuto in
# `If-None-Match`, e si prende un 304 senza corpo. Lo capiscono il browser,
# `curl`, e qualunque libreria HTTP di qualunque linguaggio — compreso il Qt
# del client nuovo — senza che nessuno scriva niente.
#
# **E il risparmio è prima del lavoro, non dopo.** Il 304 si decide leggendo
# quattro byte di un'intestazione di file: l'elenco non si costruisce
# nemmeno. È il punto di tutta la cosa — un ETag calcolato sulla risposta
# già costruita avrebbe risparmiato la rete e non il lavoro.



# L'impronta di un file sqlite sta ora in catalog/direct_access.py: il nome
# vecchio resta per chi legge qui.
_impronta_di_sqlite = sqlite_fingerprint


# La forma della risposta di `GET /api/v1/books` (la busta `items`/
# `pagination`). Si alza quando cambia la FORMA della risposta, non il suo
# contenuto: un client che ha in cache una risposta di un server piu' vecchio
# deve ricevere un 200, non un 304 che gli conferma una forma che non esiste
# piu'. (La rotta vecchia aveva la sua, `_FORMA_ELENCO`, arrivata a "3";
# se n'e' andata con lei allo stacco della 7a.)
_FORMA_ELENCO_V1 = "v1-1"


def gettone_elenco_v1(db: Session, biblioteca: "models.LiveLibrary", *, q: str, sort,
                      limit: int, offset: int, include_total: bool, user_id: int):
    """Il gettone di una risposta di `GET /api/v1/books` (Q69, 14/12/2026).

    Le regole sono quelle del gettone della rotta vecchia (`_gettone_elenco`,
    tolto con lei allo stacco della 7a), che v1 aveva perso:

    - **l'impronta di app.db**, dove sta il catalogo: cambia anche per
      scritture che coi libri non c'entrano (sessioni, note), ma un 200 in
      piu' e' innocuo, un 304 sbagliato no;
    - **la versione del server**: un deploy puo' cambiare come si calcola un
      campo senza toccare la biblioteca, e un 304 confermerebbe una risposta
      costruita da un codice diverso;
    - **la biblioteca col suo nome mostrato**: rinominarla cambia la risposta
      senza toccare i libri;
    - **TUTTA la domanda** (`q`, `sort`, `limit`, `offset`, `include_total`):
      la stessa biblioteca con un altro ordinamento da' un'altra risposta, e
      un gettone che dicesse solo «lo stato della biblioteca» confermerebbe
      l'ordine di prima a chi l'ha appena cambiato;
    - **chi la fa**: le spunte «Letto» sono sue (6.9).

    `None` se l'impronta non si legge: allora niente ETag, e il client
    riscarica, che e' la risposta prudente.

    Si chiama DOPO il controllo del permesso: un 304 a chi non puo' leggere
    direbbe che la biblioteca esiste.
    """
    impronta = _impronta_di_sqlite(app_db_path())
    if impronta is None:
        return None
    pezzi = [
        _FORMA_ELENCO_V1,
        os.environ.get("KOLIBRE_VERSION", "dev"),
        str(biblioteca.id), str(biblioteca.folder_name), str(biblioteca.name or ""),
        impronta,
        f"q={q}", f"sort={sort}", f"limit={limit}", f"offset={offset}",
        f"include_total={bool(include_total)}",
        f"user={user_id}",
    ]
    return hashlib.md5("|".join(pezzi).encode("utf-8")).hexdigest()


def get_pagination_mode(
    library: str = Depends(default_library_param),
    db: Session = Depends(database.get_db),
):
    """
    Se per QUESTA biblioteca si impagina, e con che pagina. La decisione sta
    qui e non nel client: dipende da un'impostazione del server e dal numero
    di libri, due cose che il client non conosce senza chiederle — e
    chiederle significherebbe comunque scaricare tutto per contare.

    Dichiarato apposta come endpoint a se': conta i libri con un COUNT(*),
    non leggendoli.
    """
    lib = CalibreLibrary(config.library_path(library))
    totale = lib.count_books()
    conf = app_settings.get_library_pagination(db)
    return {
        "total": totale,
        "paginated": app_settings.pagination_applies(db, totale),
        "page_size": conf["page_size"],
        "mode": conf["mode"],
        "threshold": conf["threshold"],
    }


# ── I pezzi della conversione ────────────────────────────────────────────
#
# Le funzioni qui sotto sollevano `ApiError` (api/v1_common.py) invece di
# `HTTPException`: sotto /api/v1 diventa la busta col suo codice, fuori
# risponde `{"detail": message}` con lo stesso stato, cioe' esattamente cio'
# che rispondeva l'`HTTPException` di prima. Fino alla 7a, cosi', le rotte vecchie
# e quelle nuove facevano gli stessi controlli, scritti una volta sola.

def esigi_il_convertitore() -> None:
    """501 se `ebook-convert` non c'e' sul server."""
    if not converter.converter_info()["available"]:
        raise ApiError(
            501, "feature_unavailable",
            "Conversion is not available: ebook-convert was not found on the server. "
            "Install Calibre, or set KOLIBRE_EBOOK_CONVERT.",
        )


def formato_di_arrivo(richiesto) -> str:
    """Il formato d'arrivo, in minuscolo, se il convertitore lo sa fare;
    altrimenti 400 (`unsupported_target_format`)."""
    target_format = str(richiesto or "").lower()
    if target_format not in converter.TARGET_EXTENSIONS:
        raise ApiError(
            400, "unsupported_target_format",
            f"unsupported target_format: {richiesto!r} "
            f"(supported: {', '.join(sorted(converter.TARGET_EXTENSIONS))})",
            {"target_format": richiesto, "supported": sorted(converter.TARGET_EXTENSIONS)},
        )
    return target_format


def avvia_conversione_in_blocco(payload: dict, db: Session, utente, write_queue) -> dict:
    """
    Il cuore di «Converti formato» per piu' libri: controlla il convertitore,
    il formato, gli id e il permesso di modificare ogni libro, poi mette in
    coda il giro (`bulk_convert_job.start`). Torna `{"job_id", "total"}`.
    409 se un giro e' gia' in corso.
    """
    esigi_il_convertitore()
    target_format = formato_di_arrivo(payload.get("target_format"))
    try:
        book_ids = [int(i) for i in (payload.get("book_ids") or [])]
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_book_ids", "book_ids must be a list of integers")
    if not book_ids:
        raise ApiError(400, "no_books", "No books to convert")
    cartelle = cartelle_dei_libri(db, utente, book_ids, scrivere=True)
    avvio = bulk_convert_job.start(book_ids, target_format, utente, write_queue)
    if avvio is None:
        raise ApiError(409, "job_already_running", "A bulk conversion is already running")
    log_message("info", "books", f"Bulk conversion to {target_format.upper()} started: {avvio['total']} books in {', '.join(sorted(cartelle))}")
    return avvio


# Covers change rarely (a manual metadata edit, a re-scrape) and never
# silently go stale for a repeat visitor even at this max-age: every
# response below also carries an ETag off the cover FILE's own mtime+size,
# so a client whose cached copy is still valid gets a cheap 304 (no Pillow
# resize, no response body) instead of blindly trusting the age window —
# the age window just means "don't even ask" for a good while, the ETag is
# what keeps that safe.
# `private` e non `public` (S5, 15/12/2026): le immagini chiedono una
# credenziale, e una cache condivisa (un proxy) non deve tenere la copertina
# vista da una persona per darla a un'altra. La cache del browser la tiene
# lo stesso: misurato in WebKit e in Chromium, con un profilo persistente.
_IMAGE_CACHE_MAX_AGE_SECONDS = 86400


def _file_etag(path: str) -> str:
    st = os.stat(path)
    return f'"{int(st.st_mtime)}-{st.st_size}"'


def _etag_matches(request: Request, etag: str) -> bool:
    if_none_match = request.headers.get("if-none-match")
    if not if_none_match:
        return False
    candidates = [v.strip().removeprefix("W/").strip('"') for v in if_none_match.split(",")]
    return etag.strip('"') in candidates


def _copertina_costruita(lib: CalibreLibrary, id: int) -> Response:
    """
    Il ripiego per un libro senza copertina: una generata al volo da titolo e
    autore (vedi `services/cover_builder.py`). Non viene mai scritta nella
    biblioteca — e' un ripiego visivo, non un dato, e una copertina finta
    salvata dentro `cover.jpg` diventerebbe indistinguibile da una vera.
    Deterministica, quindi la cache del browser lavora come su una vera.
    """
    libro = lib.get_book(id)
    if not libro:
        raise ApiError(404, "book_not_found", "Book not found", {"book_id": id})
    # get_book legge la sola tabella `books`, che l'autore non ce l'ha: sta
    # nella tabella collegata, e get_book_author e' la query che la
    # attraversa. author_sort ("Rossi, Mario") c'e' anche qui, ma e' la forma
    # d'ordinamento e su una copertina si legge male.
    contenuto = cover_builder.costruisci(libro.get("title") or "", lib.get_book_author(id) or "")
    return Response(
        content=contenuto, media_type="image/jpeg",
        headers={"Cache-Control": f"private, max-age={_IMAGE_CACHE_MAX_AGE_SECONDS}",
                 "X-Kolibre-Cover": "costruita"},
    )


def risposta_copertina(library: str, id: int) -> Response:
    """La copertina originale del libro, o quella costruita se non ce l'ha.
    Il permesso lo controlla chi chiama."""
    lib = CalibreLibrary(config.library_path(library))
    cover_path = lib.get_cover_path(id)
    if not cover_path:
        return _copertina_costruita(lib, id)
    return FileResponse(
        cover_path,
        headers={"Cache-Control": f"private, max-age={_IMAGE_CACHE_MAX_AGE_SECONDS}"},
    )


# Deliberately small: this is what the KOReader plugin's cover-grid catalog
# (kolibre_catalog.lua) fetches for every visible tile instead of the full
# route above — a real Calibre cover is routinely 1000-2500px on the long
# edge, and decoding several of those at once for a 3x3 grid is what crashed
# a real Kindle (confirmed after the fact: the plugin had no size-limited
# cover route to use). Same resize pattern already proven in this codebase
# for author folder icons (authors.py's get_author_photo_thumbnail), just
# with a portrait cap sized for book covers instead of a square one — 400x600
# mirrors what BookOrbit (a more mature KOReader library plugin) already
# ships for the identical use case.
_COVER_THUMBNAIL_MAX_SIZE = (400, 600)
_COVER_THUMBNAIL_JPEG_QUALITY = 85


def risposta_miniatura(library: str, id: int, request: Request) -> Response:
    """La miniatura (al massimo 400x600), con l'ETag del file della copertina
    e il 304 se chi chiede ce l'ha gia'. Il permesso lo controlla chi chiama."""
    lib = CalibreLibrary(config.library_path(library))
    cover_path = lib.get_cover_path(id)
    if not cover_path:
        # Gia' a 400x600, la stessa misura della miniatura: non c'e' niente
        # da ridurre.
        return _copertina_costruita(lib, id)

    etag = _file_etag(cover_path)
    headers = {"Cache-Control": f"private, max-age={_IMAGE_CACHE_MAX_AGE_SECONDS}", "ETag": etag}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=headers)

    try:
        img = Image.open(cover_path)
        img.thumbnail(_COVER_THUMBNAIL_MAX_SIZE)
        if img.mode != "RGB":
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=_COVER_THUMBNAIL_JPEG_QUALITY)
    except Exception:
        raise ApiError(500, "thumbnail_failed", "Could not generate the thumbnail")
    return Response(content=buf.getvalue(), media_type="image/jpeg", headers=headers)


def posizione_di_lettura(db: Session, user_id: int, id: int) -> dict:
    """
    Dove e' arrivata una persona in un libro: `percentage`, `cfi`,
    `device_name` e `updated_at` (un `datetime`, o None: chi chiama lo
    scrive nella forma della sua rotta). Tutto None se non c'e' posizione.
    """
    # Filtrata per utente: la posizione e' dove e' arrivata UNA persona.
    # Prima la chiave era (biblioteca, libro) e basta, quindi su una
    # biblioteca condivisa due lettori si restituivano a vicenda il
    # segnalibro dell'altro.
    pos = db.query(models.ReadingPosition).filter(
        models.ReadingPosition.user_id == user_id,
        models.ReadingPosition.book_id == id,
    ).first()
    if not pos:
        return {"percentage": None, "cfi": None, "device_name": None, "updated_at": None}
    cfi = pos.progress[len(_CFI_PROGRESS_PREFIX):] if pos.progress and pos.progress.startswith(_CFI_PROGRESS_PREFIX) else None
    return {
        "percentage": pos.percentage,
        "cfi": cfi,
        "device_name": pos.device_name,
        "updated_at": pos.updated_at,
    }


def scrivi_posizione_di_lettura(db: Session, user_id: int, id: int, percentage, cfi) -> dict:
    """
    Scrive la posizione del lettore web e ne tiene il conto nelle
    statistiche. Torna `{"status": "ok"}`, oppure `{"status": "ignored",
    "reason": ...}` se le Impostazioni escludono il lettore web.
    """
    # Il reader web puo' essere escluso da posizioni e statistiche
    # (Impostazioni ▸ Lettura). Non e' un rifiuto: la richiesta e' valida e
    # riceve 200, semplicemente non lascia traccia. Il perche' sta in
    # app_settings.WEB_READER_TRACKING_KEY — in breve, aprire un libro sul
    # computer per controllare una frase non deve spostare il segnalibro del
    # Kindle di duecento pagine.
    #
    # Il controllo sta QUI e non nel frontend perche' e' il punto in cui il
    # dato verrebbe scritto: un reader piu' vecchio, o una scheda rimasta
    # aperta, continuerebbero a spingere comunque.
    if not app_settings.is_web_reader_tracking_enabled(db):
        return {"status": "ignored", "reason": "web_reader_tracking_disabled"}

    progress = f"{_CFI_PROGRESS_PREFIX}{cfi}" if cfi else str(percentage)

    existing = db.query(models.ReadingPosition).filter(
        models.ReadingPosition.user_id == user_id,
        models.ReadingPosition.book_id == id,
    ).first()
    # Prima di sovrascriverla: serve a sapere QUANTO si e' avanzato, che e'
    # la differenza fra una lettura e un salto (vedi segna_lettura_web).
    percentuale_prima = existing.percentage if existing else None
    if existing:
        existing.device_id = None
        existing.device_name = "Web Reader"
        existing.percentage = percentage
        existing.progress = progress
        existing.updated_at = datetime.utcnow()
    else:
        db.add(models.ReadingPosition(
            user_id=user_id, book_id=id,
            device_id=None, device_name="Web Reader",
            percentage=percentage, progress=progress,
        ))
    db.commit()

    # Live counterpart to stats_service's batch KOReader path — this is the
    # ONLY signal the web reader ever gives us, so it's also the only hook
    # available to close the "web reader has no reading-session/duration
    # data at all" gap. No per-tick pages_read estimate on purpose: it would
    # need a book-metadata lookup (page count) on every single push, and
    # this endpoint already fires every ~2s while reading — not worth the
    # extra cost on a hot path. "Pages read" for a web session can still be
    # derived on demand from ReadingPosition.percentage × #pages elsewhere.
    stats_service.record_live_tick(db, user_id, id, None, "web", datetime.utcnow())

    # La copertura si riempiva solo dai backup di KOReader: leggere dentro
    # Kolibre non la muoveva, e un libro letto per intero sul computer
    # risultava non visto. Sta dopo il gate dell'impostazione apposta —
    # spento il reader web per le statistiche, non lascia traccia da nessuna
    # parte, che e' la coerenza chiesta il 28/09.
    stats_service.segna_lettura_web(db, user_id, id, percentuale_prima, percentage)
    db.commit()

    return {"status": "ok"}


def posizioni_della_biblioteca(db: Session, user_id: int, library: str):
    """La domanda (una `Query`, non ancora eseguita) delle posizioni di una
    persona sui libri vivi di una biblioteca. /api/v1 le
    prende a pagine."""
    return db.query(models.ReadingPosition).filter(
        models.ReadingPosition.user_id == user_id,
        models.ReadingPosition.book_id.in_(
            select(LiveBook.id).join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
            .where(models.LiveLibrary.folder_name == library)),
    )


def statistiche_del_libro(db: Session, user_id: int, id: int) -> dict:
    """
    Le letture di una persona su un libro, nella forma che aveva la rotta vecchia,
    tranne `first_read` e `last_read` che restano `datetime` (o None): chi
    chiama li scrive nella forma della sua rotta.
    """
    # Per utente come tutto il resto delle statistiche di lettura: su un
    # libro condiviso, il tempo di un'altra persona non e' il tuo.
    sessions = db.query(models.ReadingSession).filter(
        models.ReadingSession.user_id == user_id,
        models.ReadingSession.book_id == id,
    ).order_by(models.ReadingSession.start_time.asc()).all()

    highlights_count = db.query(models.Highlight).filter(
        models.Highlight.user_id == user_id,
        models.Highlight.book_id == id,
        models.Highlight.deleted_at.is_(None),
    ).count()

    if not sessions:
        return {
            "total_time_seconds": 0, "total_sessions": 0, "total_pages_read": 0,
            "fraction_read": None, "chars_read": None, "coverage": None,
            "first_read": None, "last_read": None, "daily_sessions": [],
            "highlights_count": highlights_count,
        }

    # Quanto LIBRO e' stato letto, invece di quante pagine — una pagina di
    # KOReader dipende dal corpo del carattere, e su libri riletti con
    # impostazioni diverse le pagine non si possono nemmeno sommare fra loro
    # (vedi ReadingSession.fraction_read). `None` quando nessuna sessione
    # porta la frazione: sessioni vecchie, o lettura dal web reader.
    frazioni = [s.fraction_read for s in sessions if s.fraction_read]
    frazione = sum(frazioni) if frazioni else None
    testo = db.query(models.BookTextStats).filter(models.BookTextStats.book_id == id).first()
    # La regola unica di ogni pannello (23/11/2026): pulito dove c'e',
    # misura exact altrimenti, stima in ultima istanza — era il difetto 8c,
    # questo pannello diceva numeri diversi dalla pagina Statistiche.
    per_sessione = [
        stats_service.caratteri_di_sessione(s, testo.chars if testo else None)
        for s in sessions
    ]
    caratteri = sum(per_sessione) if any(per_sessione) else (
        round(frazione * testo.chars) if (frazione is not None and testo) else None)
    # Quanta PARTE del libro e' stata vista, che e' un'altra domanda rispetto
    # a quanto si e' letto: rileggendo, la seconda supera il 100% e la prima
    # no. Vedi models.BookReadingCoverage.
    cop = db.query(models.BookReadingCoverage).filter(
        models.BookReadingCoverage.user_id == user_id,
        models.BookReadingCoverage.book_id == id,
    ).first()

    by_day = {}
    for s in sessions:
        day = s.start_time.date().isoformat()
        by_day[day] = by_day.get(day, 0) + s.duration

    return {
        "total_time_seconds": sum(s.duration for s in sessions),
        "total_sessions": len(sessions),
        "total_pages_read": sum(s.pages_read or 0 for s in sessions),
        "fraction_read": frazione,
        "chars_read": caratteri,
        "coverage": cop.coverage if cop else None,
        "first_read": sessions[0].start_time,
        "last_read": sessions[-1].start_time,
        "daily_sessions": [{"date": d, "total_seconds": secs} for d, secs in sorted(by_day.items())],
        "highlights_count": highlights_count,
    }


async def ricalcola_le_pagine_del_libro(db: Session, library: str, id: int, write_queue) -> int:
    """
    Ricalcola le pagine stimate di un libro, le scrive nel catalogo e
    registra le impronte dei suoi file; torna il numero di pagine. Il permesso lo
    controlla chi chiama.
    """
    library_path = config.library_path(library)
    lib = CalibreLibrary(library_path)
    formats = lib.get_formats(id)
    if not formats:
        raise ApiError(404, "book_has_no_formats", "Book not found, or it has no formats", {"book_id": id})

    settings = app_settings.get_page_count_settings(db)
    fmt = page_counter.pick_preferred_format([f["format"] for f in formats])
    file_path = lib.get_format_file_path(id, fmt)
    if not file_path:
        raise ApiError(404, "format_file_missing", "The format's file was not found on disk",
                       {"book_id": id, "format": fmt})

    pages = page_counter.count_pages(file_path, fmt, settings["mode"], settings["words_per_page"], settings["chars_per_page"])
    # Il testo e' gia' stato estratto per contare le pagine: se ne ricava
    # anche il conteggio caratteri, che serve alle statistiche di lettura.
    stats_service.registra_conteggio_testo(db, id, file_path, fmt)
    db.commit()
    if pages is None:
        raise ApiError(422, "page_count_unavailable", "Page count is not available for this format",
                       {"book_id": id, "format": fmt})

    await write_queue.submit("update_book", {"book_id": id, "fields": page_count_fields(pages)}, library_path)
    # Il ricalcolo scrive solo la colonna `pages` di Calibre: dal 24/11/2026
    # il file del libro non si tocca («basta modifiche ai file dei
    # libri»). Fino al 17/11 qui si riscriveva l'EPUB senza ricalcolare
    # l'impronta — 107 righe di consegna su 296 descrivevano un file che non
    # esisteva piu'. Si passa comunque da `chiudi_i_formati`, che registra
    # le impronte dei file come sono: la regola sta in un posto solo.
    try:
        percorsi = {}
        for f in formats:
            percorso = lib.get_format_file_path(id, f["format"])
            if percorso:
                percorsi[f["format"]] = percorso
        await run_in_threadpool(
            book_hash_service.chiudi_i_formati,
            db, id, percorsi,
        )
        db.commit()
    except Exception as e:
        log_message("warning", "books",
                    f"Closing the formats failed for book {id} in library "
                    f"'{library}': {e}")

    log_message("info", "books", f"Recompute pages: book {id} in library '{library}' -> {pages}")
    return pages


def file_da_scaricare(library: str, id: int, format: str = None) -> str:
    """Il percorso del file di un formato del libro (il primo, se il formato
    non e' detto)."""
    lib = CalibreLibrary(config.library_path(library))
    fmt = format
    if not fmt:
        formats = lib.get_formats(id)
        if not formats:
            raise ApiError(404, "book_has_no_formats", "This book has no available formats", {"book_id": id})
        fmt = formats[0]["format"]
    file_path = lib.get_format_file_path(id, fmt)
    if not file_path:
        raise ApiError(404, "format_not_found", f"Format {fmt} is not available for this book",
                       {"book_id": id, "format": fmt})
    return file_path


async def togli_il_formato(library: str, id: int, format: str, write_queue, db: Session) -> dict:
    """
    Toglie un formato dal libro: 400 `format_not_removable` (422 sotto
    /api/v1) se il catalogo
    lo rifiuta. Torna l'esito di book_records.release_format
    (`device_copies`: le copie sui lettori da togliere).
    """
    library_path = config.library_path(library)
    libro = CalibreLibrary(library_path).get_book(id) or {}
    try:
        await write_queue.submit("remove_format", {"book_id": id, "fmt": format}, library_path)
    except ValueError as exc:
        raise ApiError(400, "format_not_removable", str(exc), {"book_id": id, "format": format})
    # Il formato tolto non esiste piu' sul server (F1, 30/11/2026): la sua
    # impronta si ignora e le sue copie sui lettori si tolgono, forzate. Vedi
    # book_records.release_format.
    esito = book_records.release_format(db, id, format, title=libro.get("title"))
    db.commit()
    log_message("info", "books", f"Removed format {format} from book ID {id} in library '{library}' "
                f"({esito['device_copies']} device copies to remove)")
    return esito


# Spuntare un libro come letto cambia una STATISTICA, non solo un metadato:
# da quando "completato" vuol dire spuntato (vedi
# stats_service.compute_summary), il contatore sul cruscotto dipende da
# questa colonna. Ma il cruscotto legge StatsCache, che si rinfresca
# all'avvio e ogni 24 ore — quindi confermando duecento libri dalla pagina
# Interventi il numero sarebbe rimasto quello di ieri fino al giorno dopo,
# senza che niente lo spiegasse.
#
# Si rinfresca solo quando quel campo e' davvero fra quelli scritti: e'
# un'operazione che tocca tutte le biblioteche, e farla ad ogni modifica di
# metadati sarebbe sproporzionato.
def _forse_rinfresca_statistiche(fields: dict, db: Session) -> None:
    if f"#{READ_FLAG_COLUMN_LABEL}" not in fields:
        return
    try:
        stats_service.refresh_stats_cache(db)
    except Exception:
        # Un cruscotto momentaneamente vecchio non deve far fallire la
        # scrittura del metadato, che e' gia' andata a buon fine.
        pass


async def bulk_update_books(
    payload: dict,
    write_queue: CatalogWriter = Depends(get_write_queue),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """
    Gli stessi metadati su molti libri in un colpo solo.

    Nasce dal caso che l'ha chiesto: un autore memorizzato male ("Rossi
    Mario"), tutti i suoi libri da correggere insieme. Farlo dal browser
    voleva dire una richiesta PUT per libro — centinaia di richieste, un
    giro di coda di scrittura ciascuna, e l'operazione che muore a meta' se
    si cambia scheda. Qui e' una richiesta sola, e sotto una transazione
    sola (vedi CalibreLibrary.bulk_update_books).

    `fields` contiene SOLO i campi che l'utente ha davvero toccato: quelli
    assenti non vengono scritti, cosi' una modifica di massa non appiattisce
    su un valore comune i campi che nessuno ha chiesto di cambiare.

    `ids` sono `books.id`, anche di piu' biblioteche: ognuno deve essere
    modificabile da chi chiede (404 se uno non c'e' o non si vede, 403 se
    si legge soltanto), e ogni biblioteca ha la sua scrittura.
    """
    ids = [int(i) for i in (payload.get("ids") or [])]
    fields = dict(payload.get("fields") or {})
    tags_add = list(payload.get("tags_add") or [])
    tags_remove = list(payload.get("tags_remove") or [])
    if not ids:
        raise HTTPException(status_code=400, detail="No books selected")
    if not fields and not tags_add and not tags_remove:
        raise HTTPException(status_code=400, detail="No fields to change")

    # «Letto» (6.9) e la valutazione (10.4) sono di chi chiede, non della
    # biblioteca: vanno in `user_books`, e per dare i PROPRI a un libro basta
    # poterlo leggere. Gli altri campi chiedono, come sempre, di poter
    # scrivere.
    campi_scritti = dict(fields)
    c_e_letto, letto = user_books.take_read_flag(fields)
    c_e_voto, voto = user_books.take_rating(fields)
    altro = bool(fields or tags_add or tags_remove)
    cartelle = cartelle_dei_libri(db, utente, ids, scrivere=altro)
    toccati = 0
    if (c_e_letto or c_e_voto) and utente is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if c_e_voto:
        try:
            user_books.set_rating_by_hand(db, utente.id, ids, voto)
        except (TypeError, ValueError):
            db.rollback()
            raise HTTPException(status_code=422, detail="Rating must be between 0 and 5 stars")
    if c_e_letto:
        user_books.set_read_by_hand(db, utente.id, ids, letto)
    if c_e_letto or c_e_voto:
        db.commit()
        if not altro:
            toccati = len(ids)
    if altro:
        for library, ids_qui in cartelle.items():
            toccati += await write_queue.submit(
                "bulk_update_books",
                {"book_ids": ids_qui, "fields": fields, "tags_add": tags_add, "tags_remove": tags_remove},
                config.library_path(library),
            )
        _segna_modifica_a_mano(ids, fields)

    if fields.get("author"):
        author_ingest_hook.maybe_trigger_wiki_scrape(string_to_authors(fields["author"]))
    if "author" in fields:
        # Stesso motivo del PUT sul singolo libro: senza questo la cache
        # "Pagine" della pagina Autori resta col vecchio autore gonfiato e
        # il nuovo a zero.
        author_stats_service.safe_mark_author_pages_dirty(db)

    _forse_rinfresca_statistiche(campi_scritti, db)

    log_message(
        "info", "books",
        f"Bulk metadata edit on {toccati} books (out of {len(ids)} requested) in {', '.join(sorted(cartelle))}",
    )
    return {"status": "ok", "updated": toccati, "requested": len(ids)}


def _porta_isbn(identifiers) -> bool:
    return isinstance(identifiers, dict) and any(
        isinstance(k, str) and k.strip().lower() == "isbn" and v for k, v in identifiers.items())


def _segna_modifica_a_mano(book_ids, fields) -> None:
    """
    A1-h (01/12/2026): una modifica fatta da una persona va sempre
    nel file, anche dove il primo allineamento sarebbe prudente (una data
    di quest'anno su un file che ne ha gia' una, un ISBN valido diverso da
    quello del file). La coda dei file lo deve sapere: l'osservatore della
    coda di scrittura vede le operazioni, non chi le ha chieste. Si chiama
    dopo le scritture e prima di usare la sessione di app.db della rotta.
    Un errore qui non fa fallire il salvataggio: il libro si allinea
    comunque, solo con le cautele.
    """
    try:
        epub_aligner.enqueue_by_person(book_ids, fields)
    except Exception as e:
        log_message("warning", "metadata", f"Manual edit of books {list(book_ids)[:20]} not marked: {e}")


# Le righe che vogliono dire «il file e' sul lettore»: consegnato, oppure
# una rimozione chiesta e non ancora fatta (in attesa o rifiutata). Non
# contano gli invii in coda o falliti: il libro li' non c'e' ancora.
_SUL_DISPOSITIVO = ("synced", "pending_delete", "delete_declined", "pending_move")


def dispositivi_dei_libri(db: Session, ids) -> dict:
    """{str(book_id): [{device_id, device_name}, ...]} dei libri che stanno
    su almeno un lettore, i lettori in ordine di nome. Il permesso lo
    controlla chi chiama."""
    fuori: dict[str, list[dict]] = {}
    righe = (
        db.query(models.DeviceBook.book_id, models.Device.id, models.Device.name)
        .join(models.Device, models.Device.id == models.DeviceBook.device_id)
        .filter(
            models.DeviceBook.book_id.in_(ids),
            models.DeviceBook.status.in_(_SUL_DISPOSITIVO),
        )
        .order_by(models.Device.name)
        .all()
    )
    for libro, device_id, nome in righe:
        lista = fuori.setdefault(str(libro), [])
        # Un libro in due formati sullo stesso lettore e' un lettore solo.
        if all(d["device_id"] != device_id for d in lista):
            lista.append({"device_id": device_id, "device_name": nome})
    return fuori


def traslochi_previsti(db: Session, operazioni, cartelle: dict) -> list:
    """Per ogni (libro, biblioteca d'arrivo, libro d'arrivo o None), che cosa
    succede alle sue copie sui lettori (services/device_moves.preview).
    `cartelle` e' {book_id: cartella}. I permessi li controlla chi chiama."""
    out = []
    for book_id, target_library, target_book_id in operazioni:
        esito = device_moves.preview(db, book_id, target_library, target_book_id)
        out.append({"library": cartelle.get(book_id), "book_id": book_id, **esito})
    return out


def titolo_e_autore_per_la_ricerca(library: str, id: int) -> tuple:
    """Il titolo e l'autore con cui si cercano i metadati di un libro nelle
    fonti esterne, come li ha adesso. /api/v1 tiene i risultati in cache
    (services/metadata_cache.py)."""
    titolo, autore, _isbn = dati_per_la_ricerca(library, id)[:3]
    return titolo, autore


def dati_per_la_ricerca(library: str, id: int) -> tuple:
    """Titolo, autore, ISBN (valido e ripulito, o "") e prima lingua (o "")
    con cui si cercano i metadati del libro. L'ISBN c'e' dalla scelta S6 del piano dei
    metadati (22/12/2026): l'edizione che si ha si riconosce dal suo ISBN
    meglio che dal titolo."""
    lib = CalibreLibrary(config.library_path(library))
    book = next((b for b in lib.list_books() if b["id"] == id), None)
    if not book:
        raise ApiError(404, "book_not_found", "Book not found", {"book_id": id})
    isbn = metadata_scraper.valid_isbn((book.get("identifiers") or {}).get("isbn")) or ""
    # La prima lingua del libro decide quali fonti si interrogano prima
    # (D10, tappa M2).
    return book["title"], book["author"] or "", isbn, (book.get("language") or "")


def copertina_per_isbn(library: str, id: int, isbn: str) -> tuple:
    """(ISBN normalizzato, {cover_url, source} o None): la copertina che le
    fonti hanno per un ISBN. 400 `invalid_isbn` se la cifra di controllo non
    torna."""
    normalizzato = metadata_scraper.valid_isbn(isbn)
    if not normalizzato:
        raise ApiError(400, "invalid_isbn", "Invalid ISBN: the check digit does not match", {"isbn": isbn})
    lib = CalibreLibrary(config.library_path(library))
    libro = lib.get_book(id)
    if not libro:
        raise ApiError(404, "book_not_found", "Book not found", {"book_id": id})
    trovata = metadata_scraper.trova_copertina_per_isbn(
        normalizzato, libro.get("title") or "", lib.get_book_author(id) or "")
    return normalizzato, trovata


async def applica_metadati(id: int, library: str, payload: dict, write_queue) -> None:
    """
    Applica a un libro i campi di un candidato della ricerca dei metadati
    (nella forma che aveva la rotta vecchia: `title`, `author`, `pubdate`,
    `identifiers` o `isbn`, `description`, `publisher`, `language`, `tags`,
    `cover_url`). /api/v1 traduce i suoi nomi in questi; il permesso lo
    controlla chi chiama.
    """
    library_path = config.library_path(library)

    book_fields ={k: payload[k] for k in ("title", "author", "pubdate") if payload.get(k)}
    if book_fields:
        await write_queue.submit("update_book", {"book_id": id, "fields": book_fields}, library_path)

    # `identifiers` (new, multi-type dict — a candidate can expose isbn AND
    # google AND amazon at once) takes precedence; `isbn` (old, single
    # scalar) stays supported for any caller still on the old shape. Both go
    # through set_identifier per-type (merge into whatever's already saved),
    # never set_identifiers (which would wipe out any OTHER identifier the
    # user already had that this candidate doesn't happen to also report).
    identifiers = payload.get("identifiers")
    if isinstance(identifiers, dict) and identifiers:
        for id_type, value in identifiers.items():
            if id_type and value:
                await write_queue.submit(
                    "set_identifier", {"book_id": id, "id_type": id_type, "value": value}, library_path
                )
    elif payload.get("isbn"):
        await write_queue.submit(
            "set_identifier", {"book_id": id, "id_type": "isbn", "value": payload["isbn"]}, library_path
        )

    _segna_modifica_a_mano([id], list(book_fields)
                           + (["isbn"] if (_porta_isbn(identifiers) or payload.get("isbn")) else []))

    if payload.get("description"):
        await write_queue.submit("set_comments", {"book_id": id, "text": payload["description"]}, library_path)

    if payload.get("publisher"):
        await write_queue.submit("set_publisher", {"book_id": id, "name": payload["publisher"]}, library_path)

    if payload.get("language"):
        await write_queue.submit("set_language", {"book_id": id, "lang_code": payload["language"]}, library_path)

    if payload.get("tags"):
        # Merge into whatever tags the book already has, same reasoning as
        # `identifiers` above — set_book_tags REPLACES the whole tag set, and
        # a metadata-search candidate only ever reports a handful of tags
        # from one source, never the book's full existing tag set.
        lib = CalibreLibrary(library_path)
        current_book = next((b for b in lib.list_books() if b["id"] == id), None)
        merged_tags = list((current_book or {}).get("tags") or [])
        for tag in payload["tags"]:
            if tag not in merged_tags:
                merged_tags.append(tag)
        await write_queue.submit("set_book_tags", {"book_id": id, "tags": merged_tags}, library_path)

    if payload.get("cover_url"):
        try:
            # Passa da services/immagini_remote: prima questa riga faceva una
            # httpx.get nuda, con follow_redirects=True e nessun controllo
            # sull'indirizzo. Era una finestra sulla rete di casa — e aperta
            # in lettura, perche' la risposta veniva salvata come copertina e
            # si poteva rileggere con GET /books/{id}/cover. La stessa
            # protezione esisteva gia' per le foto degli autori, con
            # ventiquattro righe di commento sul perche': questo endpoint non
            # l'aveva mai ricevuta.
            #
            # run_in_threadpool: una richiesta bloccante qui (la rotta e'
            # async) fermerebbe l'unico event loop di Uvicorn — e con lui ogni
            # altra richiesta in corso — per tutta la durata del timeout.
            contenuto, _ext = await run_in_threadpool(scarica_immagine, payload["cover_url"])
            image_b64 = base64.b64encode(contenuto).decode("ascii")
            await write_queue.submit("set_cover", {"book_id": id, "image_b64": image_b64}, library_path)
        except HTTPException as e:
            # Una copertina che non si scarica non deve far fallire tutto il
            # resto dei metadati: si annota e si va avanti.
            log_message("warning", "books", f"Cover download refused for book {id}: {e.detail}")
        except httpx.HTTPError:
            pass  # cover fetch failing shouldn't block the rest of the metadata apply

    log_message("info", "books", f"Applied online metadata to book ID {id} in library '{library}'")
    return {"status": "ok"}


async def converti_il_libro(library: str, id: int, target_format_richiesto, source_format_richiesto):
    """
    Converte un formato del libro con `ebook-convert`, in una cartella
    temporanea. Torna `(lib, source_format, source_path, target_ext,
    output_path)`; chi chiama decide che cosa fare del file (aggiungerlo
    come formato, o mandarlo) e toglie la cartella temporanea.
    """
    esigi_il_convertitore()
    target_format = formato_di_arrivo(target_format_richiesto)
    target_ext = converter.TARGET_EXTENSIONS[target_format]

    lib = CalibreLibrary(config.library_path(library))
    formats = lib.get_formats(id)
    if not formats:
        raise ApiError(404, "book_has_no_formats", "This book has no available formats", {"book_id": id})
    source_format = (source_format_richiesto or "").upper() or page_counter.pick_preferred_format(
        [f["format"] for f in formats]
    )
    if source_format == target_ext.upper():
        raise ApiError(400, "same_format", "Source and target formats are the same",
                       {"source_format": source_format, "target_format": target_ext.upper()})
    source_path = lib.get_format_file_path(id, source_format)
    if not source_path:
        raise ApiError(404, "format_not_found", f"Format {source_format} is not available for this book",
                       {"book_id": id, "format": source_format})

    try:
        # Blocking subprocess (up to 5 min) → threadpool, not the event loop.
        output_path = await run_in_threadpool(converter.convert_file, source_path, target_format)
    except converter.ConversionError as exc:
        raise ApiError(500, "conversion_failed", str(exc))
    return lib, source_format, source_path, target_ext, output_path


async def aggiungi_il_formato_convertito(library: str, id: int, source_format: str, source_path: str,
                                         target_ext: str, output_path: str, write_queue) -> int:
    """
    Copia il file convertito nella cartella del libro, col nome dei suoi
    file, e lo registra come formato nuovo; toglie la cartella temporanea.
    Torna la dimensione in byte.
    """
    tmp_dir = os.path.dirname(output_path)
    try:
        # Same naming convention as the book's existing format files
        # (data.name + lowercase extension in the book's own folder) —
        # the pattern ingest.py / library_transfer.py follow too.
        base_name = os.path.splitext(os.path.basename(source_path))[0]
        dest_path = os.path.join(os.path.dirname(source_path), f"{base_name}.{target_ext}")
        shutil.copyfile(output_path, dest_path)
        size_bytes = os.path.getsize(dest_path)
        await write_queue.submit(
            "add_format",
            {"book_id": id, "fmt": target_ext.upper(), "size_bytes": size_bytes, "name": base_name},
            config.library_path(library),
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    log_message(
        "info", "books",
        f"Converted book ID {id} ({source_format} -> {target_ext.upper()}) and added it as a format in library '{library}'",
    )
    return size_bytes


def _impronta_del_file(percorso: str):
    """(dimensione, istante di modifica) di un file, o None: per sapere se
    una funzione dell'editor dell'indice l'ha davvero riscritto."""
    try:
        st = os.stat(percorso)
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


def _dopo_la_riscrittura(db: Session, lib: CalibreLibrary, id: int, fmt: str, file_path: str,
                         library: str) -> None:
    """
    Quello che va fatto ogni volta che l'editor dell'indice riscrive il file
    di un libro (tappa 0 del piano API, punto 4).

    **Da zero.** Salvare l'indice, creare un'ancora dove si e' cliccato e
    generare l'indice dalle intestazioni riscrivono il file EPUB (lo zip si
    ricostruisce). Il catalogo tiene la dimensione di ogni file
    (`book_files.size`): la usano l'elenco, il manifesto per i lettori e la
    ricerca dei doppioni. Prima solo il salvataggio dell'indice registrava le
    impronte nuove, e nessuna delle tre rotte aggiornava la dimensione:
    restava quella di prima della riscrittura. Ora tutte e tre fanno gli
    stessi passi, nell'ordine dell'allineamento dei metadati
    (services/epub_aligner.py): la dimensione (che segna anche il libro come
    modificato), le impronte, chi ascolta le riscritture.
    """
    try:
        lib.update_format_size(id, fmt, os.path.getsize(file_path))
    except Exception as e:
        log_message("warning", "books",
                    f"The {fmt} of book {id} in library '{library}' was rewritten but its "
                    f"declared size was not refreshed: {e}")
    # **Anche salvare un indice riscrive il file**, e quindi ne cambia
    # l'impronta — vale per l'EPUB (zip ricostruito) come per il PDF: si
    # registrano le impronte dei file come stanno dopo la scrittura.
    try:
        book_hash_service.chiudi_i_formati(db, id, {fmt: file_path})
        db.commit()
    except Exception as e:
        log_message("warning", "books",
                    f"Closing the formats after the TOC write failed for book "
                    f"{id} in library '{library}': {e}")
    # Chi ascolta le riscritture dei file (services/file_rewrites.py: il
    # registro dei conflitti dei dispositivi) lo sa anche da qui, come
    # dall'allineamento dei metadati: dopo le impronte nuove.
    file_rewrites.on_file_rewritten(id, fmt)


def _resolve_toc_target(lib: CalibreLibrary, book_id: int, requested_format: str = None):
    """Picks which format's TOC to read/write: the one asked for, or — same
    reflowable-first rule as page counting — whichever's preferred among the
    book's available formats. Only EPUB (NCX) and PDF (outline) are supported."""
    formats = lib.get_formats(book_id)
    if not formats:
        raise ApiError(404, "book_has_no_formats", "This book has no available formats", {"book_id": book_id})
    fmt = requested_format or page_counter.pick_preferred_format([f["format"] for f in formats])
    if fmt not in ("EPUB", "PDF"):
        raise ApiError(400, "toc_format_unsupported",
                       f"Editing the table of contents is not supported for {fmt} files", {"format": fmt})
    file_path = lib.get_format_file_path(book_id, fmt)
    if not file_path:
        raise ApiError(404, "format_file_missing", f"Format {fmt} was not found on disk",
                       {"book_id": book_id, "format": fmt})
    return fmt, file_path


# ── L'editor dell'indice ────────────────────────────────────────────────
#
# Ogni funzione qui sotto fa il lavoro di una rotta dell'editor; le rotte
# di api/books_v1_actions.py le chiamano dopo aver controllato il permesso.
# Sollevano `ApiError` (vedi la conversione, sopra).

def leggi_indice(library: str, id: int, format: str = None) -> dict:
    """`{"format", "entries"}`: l'indice del libro com'e' nel file."""
    lib = CalibreLibrary(config.library_path(library))
    fmt, file_path = _resolve_toc_target(lib, id, format)
    entries = toc_editor.get_epub_toc(file_path) if fmt == "EPUB" else toc_editor.get_pdf_toc(file_path)
    return {"format": fmt, "entries": entries}


def destinazioni_indice(library: str, id: int, format: str = None) -> dict:
    """Dove l'indice puo' puntare: i file e le ancore di un EPUB
    (`files`), o il numero di pagine di un PDF (`page_count`)."""
    lib = CalibreLibrary(config.library_path(library))
    fmt, file_path = _resolve_toc_target(lib, id, format)
    if fmt == "EPUB":
        return {"format": fmt, "files": toc_editor.list_epub_destinations(file_path)}
    return {"format": fmt, "page_count": toc_editor.get_pdf_page_count(file_path)}


def contenuto_destinazione(library: str, id: int, href: str, format: str = None) -> str:
    """L'HTML grezzo di un file dello spine di un EPUB, come testo."""
    lib = CalibreLibrary(config.library_path(library))
    fmt, file_path = _resolve_toc_target(lib, id, format)
    if fmt != "EPUB":
        raise ApiError(400, "epub_required", "Preview is only available for EPUB", {"format": fmt})
    content = toc_editor.get_epub_file_content(file_path, href)
    if not content:
        raise ApiError(404, "toc_destination_not_found", "File not found", {"href": href})
    return content.decode("utf-8", errors="ignore")


def crea_ancora(db: Session, library: str, id: int, href: str, path: list, format: str = None) -> str:
    """L'id dell'ancora nel punto cliccato: quello che l'elemento ha gia', o
    uno nuovo scritto nel file (e allora si fa quello che segue ogni
    riscrittura, `_dopo_la_riscrittura`)."""
    lib = CalibreLibrary(config.library_path(library))
    fmt, file_path = _resolve_toc_target(lib, id, format)
    if fmt != "EPUB":
        raise ApiError(400, "epub_required", "Only available for EPUB", {"format": fmt})
    prima = _impronta_del_file(file_path)
    anchor_id = toc_editor.resolve_or_create_anchor(file_path, href, path)
    if _impronta_del_file(file_path) != prima:
        # Un'ancora nuova e' stata scritta nel file.
        _dopo_la_riscrittura(db, lib, id, fmt, file_path, library)
    if not anchor_id:
        raise ApiError(422, "anchor_unresolved", "Could not resolve a destination for the selected point",
                       {"href": href})
    return anchor_id


def genera_indice(db: Session, library: str, id: int, mode, format: str = None) -> dict:
    """`{"format", "entries"}`: un indice costruito dalla struttura del
    libro, da rivedere (non si salva). Le intestazioni senza `id` ne
    ricevono uno nel file."""
    lib = CalibreLibrary(config.library_path(library))
    fmt, file_path = _resolve_toc_target(lib, id, format)
    if fmt != "EPUB":
        raise ApiError(400, "epub_required", "Automatic generation is only available for EPUB", {"format": fmt})
    prima = _impronta_del_file(file_path)
    if mode == "major_headings":
        entries = toc_editor.generate_toc_from_headings(file_path, max_level=1)
    elif mode == "all_headings":
        entries = toc_editor.generate_toc_from_headings(file_path, max_level=6)
    elif mode == "files":
        entries = toc_editor.generate_toc_from_files(file_path)
    else:
        raise ApiError(400, "invalid_toc_mode", "invalid mode", {"mode": mode})
    if _impronta_del_file(file_path) != prima:
        # Le intestazioni senza `id` ne hanno ricevuto uno, nel file.
        _dopo_la_riscrittura(db, lib, id, fmt, file_path, library)
    return {"format": fmt, "entries": entries}


def salva_indice(db: Session, library: str, id: int, entries: list, format: str = None) -> str:
    """Scrive l'indice nel file (NCX dell'EPUB o struttura del PDF) e fa
    quello che segue ogni riscrittura. Torna il formato scritto."""
    library_path = config.library_path(library)
    lib = CalibreLibrary(library_path)
    fmt, file_path = _resolve_toc_target(lib, id, format)

    if fmt == "EPUB":
        ok = toc_editor.set_epub_toc(file_path, entries)
    else:
        pdf_entries = [{"title": e.get("title", ""), "page": int(e.get("dest") or 1)} for e in entries]
        ok = toc_editor.edit_pdf_toc(file_path, pdf_entries)

    if not ok:
        raise ApiError(500, "toc_write_failed", "Could not write the table of contents", {"book_id": id})
    lib.touch_last_modified(id)
    _dopo_la_riscrittura(db, lib, id, fmt, file_path, library)
    log_message("info", "books", f"Updated {fmt} TOC for book ID {id} in library '{library}'")
    return fmt


async def update_book(
    id: int,
    payload: dict,
    library: str = Depends(libro_scrivibile),
    write_queue: CatalogWriter = Depends(get_write_queue),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """
    `identifiers`/`tags`/`series`(name)/`publisher`/`language`/`description`/
    `rating` each live in their own relation table (identifiers/tags/series/
    publishers/languages/comments/ratings), not a plain `books` column —
    CalibreLibrary.update_book only ever touches `books` itself (+ custom
    columns), so passing these through unchanged used to make them vanish
    silently on save. Popped out here and routed to their own write-queue
    ops instead; whatever's left (title/author/series_index/#custom) still
    goes through update_book exactly as before.
    """
    library_path = config.library_path(library)
    payload = dict(payload)

    # Sentinel, not `.pop(key, None)` + `is not None`: the editor UI always
    # sends these keys, using JSON null for "user cleared this field" (e.g.
    # series/publisher/language/rating go back to unset). `.pop(key, None)`
    # can't tell "key absent" from "key present with value null" apart —
    # both looked like None, so the `is not None` guard below silently
    # skipped the clearing write-queue op and a cleared field just stayed
    # at its old value forever (the actual "l'edit non persiste mai" bug:
    # setting a NEW value worked fine, only clearing one didn't).
    _unset = object()
    identifiers = payload.pop("identifiers", _unset)
    tags = payload.pop("tags", _unset)
    series_name = payload.pop("series", _unset)
    publisher = payload.pop("publisher", _unset)
    language = payload.pop("language", _unset)
    description = payload.pop("description", _unset)
    rating = payload.pop("rating", _unset)
    # «Letto» (6.9) e la valutazione (10.4) sono di chi chiede: vanno in
    # `user_books`, non nel libro.
    campi_scritti = dict(payload)
    c_e_letto, letto = user_books.take_read_flag(payload)
    if (c_e_letto or rating is not _unset) and utente is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if rating is not _unset:
        try:
            user_books.set_rating_by_hand(db, utente.id, [id], rating)
        except (TypeError, ValueError):
            db.rollback()
            raise HTTPException(status_code=422, detail="Rating must be between 0 and 5 stars")
    if c_e_letto:
        user_books.set_read_by_hand(db, utente.id, [id], letto)
    if c_e_letto or rating is not _unset:
        db.commit()

    if payload:
        await write_queue.submit("update_book", {"book_id": id, "fields": payload}, library_path)
    if identifiers is not _unset:
        await write_queue.submit("set_identifiers", {"book_id": id, "identifiers": identifiers}, library_path)
    if tags is not _unset:
        await write_queue.submit("set_book_tags", {"book_id": id, "tags": tags}, library_path)
    if series_name is not _unset:
        # Il numero nella serie anche qui, non solo nell'update_book sopra:
        # dalla 2.0 sta nel legame libro-serie, e per un libro che entra
        # ORA in una serie quel legame non c'era ancora quando l'update_book
        # ha provato a scriverlo — il libro restava al numero 1.
        indice = payload.get("series_index")
        await write_queue.submit(
            "set_book_series",
            {"book_id": id, "series_name": series_name,
             "series_index": None if indice in (None, "") else indice},
            library_path)
    if publisher is not _unset:
        await write_queue.submit("set_publisher", {"book_id": id, "name": publisher}, library_path)
    if language is not _unset:
        await write_queue.submit("set_language", {"book_id": id, "lang_code": language}, library_path)
    if description is not _unset:
        await write_queue.submit("set_comments", {"book_id": id, "text": description}, library_path)
    _segna_modifica_a_mano([id], list(payload)
                           + (["isbn"] if _porta_isbn(identifiers if identifiers is not _unset else None) else []))

    if payload.get("author"):
        author_ingest_hook.maybe_trigger_wiki_scrape(string_to_authors(payload["author"]))

    if "author" in payload:
        # Difetto riscontrato in uso: cambiare l'autore di un libro qui
        # (a differenza di import/delete/rescan/copy — vedi
        # author_stats_service.py per l'elenco completo) non invalidava mai
        # la cache "Pagine" della tabella Autori — il vecchio autore restava
        # con un totale gonfiato e il nuovo non veniva mai accreditato,
        # finché non capitava per caso un'altra mutazione che la invalidasse.
        author_stats_service.safe_mark_author_pages_dirty(db)

    _forse_rinfresca_statistiche(campi_scritti, db)

    log_message("info", "books", f"Updated metadata for book ID: {id} in library '{library}'")
    return {"status": "ok"}


def delete_book(
    id: int,
    library: str = Depends(libro_scrivibile),
    db: Session = Depends(database.get_db),
):
    """
    Eliminare un libro lo mette nel CESTINO (D10, piano 8.9 e 8.11): sparisce
    da elenchi, ricerca, statistiche, OPDS e pagine degli autori, e dai
    lettori subito; letture, note, posizioni, impronte e file restano, e
    tornano col ripristino. La cancellazione vera arriva dopo 30 giorni, o
    con «Elimina definitivamente» / «Svuota il cestino»
    (services/operations/book_trash.py, services/book_trash.py).
    """
    esito = book_trash.move_to_trash(db, id)
    db.commit()

    # La ricerca dei doppioni conservata non deve piu' proporre un libro che
    # non si vede, e le statistiche si rifanno subito (F1): un ricalcolo solo
    # per un'eliminazione in blocco, vedi stats_service.schedule_refresh.
    duplicates.togli_libri(db, library, [id])
    stats_service.schedule_refresh([library])
    author_stats_service.safe_mark_author_pages_dirty(db)
    log_message("info", "books", f"Book {id} of library '{library}' moved to the trash "
                f"({esito['device_copies']} device copies being removed)")
    libro = db.query(Book.deleted_at).filter(Book.id == id).scalar()  # anche-nel-cestino: e' appena andato nel cestino
    return {"status": "ok", "book_id": id, "library": library, "device_copies": esito["device_copies"],
            "expires_at": quando(libro + timedelta(days=book_trash.TRASH_DAYS)) if libro else None}


async def apply_online_metadata(
    id: int,
    payload: dict,
    library: str = Depends(libro_scrivibile),
    write_queue: CatalogWriter = Depends(get_write_queue),
):
    """Applies a subset of fields from a metadata-search candidate to a book."""
    await applica_metadati(id, library, payload, write_queue)
    return {"status": "ok"}
