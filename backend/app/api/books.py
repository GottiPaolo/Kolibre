import base64
import hashlib
import io
import os
import shutil
from datetime import date, datetime, timedelta
from typing import Literal, Union

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from .. import config, models, database, auth
from ..istanti import giorno, quando
from ..logging_utils import log_message
from ..schemas_risposte import (
    AncoraCreata, AvanzamentoDiLettura, ConversioneAvviata, CopertinaDaIsbn, CosaSparisceEliminando,
    DescrizioneLibro, DestinazioniIndice, EffettiDelTrasloco, Esito,
    FormatoConvertito, LavoroDaFermare, StatoConversioneInBlocco, IndiceLibro, IndiceSalvato, InfoConversione, LibriAggiornati,
    LibriSuiDispositivi, LibroInElenco, LibroMessoNelCestino, MetadatiTrovati, ModoPaginazione, PagineRicalcolate,
    PaginaDiLibri, PosizioneDiLettura, PosizioneScritta, StatisticheLibro,
    ValoriDeiCampi,
)
from ..services.immagini_remote import scarica_immagine
from ..services.html_sanitizer import sanitize_description
from ..services import bulk_convert_job, cover_builder, converter, metadata_scraper, page_counter, toc_editor, stats_service, author_ingest_hook, app_settings, author_stats_service, book_records, book_hash_service, file_rewrites
from ..services import book_trash, device_moves, duplicates, epub_aligner, opf_writer, permessi, user_books
from ..calibre.library import CalibreLibrary
from ..catalog.direct_access import app_db_path, sqlite_fingerprint
from ..catalog.models import Book, LiveBook
from ..calibre.functions import string_to_authors
from ..calibre.connection import READ_FLAG_COLUMN_LABEL, page_count_fields
from ..calibre.write_queue import CatalogWriter
from ..deps import get_write_queue
from .libraries import (
    cartelle_dei_libri, default_library_param, libro_leggibile, libro_scrivibile,
    library_display_name,
)
from .devices._shared import device_key_current
from .v1_common import ApiError

router = APIRouter(prefix="/api/kolibre/books", tags=["books"])

# Endpoint deliberatamente SENZA autenticazione: sono URL che il
# browser (o il plugin KOReader) carica senza poter allegare un header
# Authorization — <img src>, @font-face, self-update del plugin. Tutto
# il resto di questo modulo passa da `router`, che main.py include con
# la dipendenza di autenticazione. Se aggiungi qui un endpoint, stai
# scegliendo di renderlo pubblico: fallo solo se e' in sola lettura.
public_router = APIRouter(prefix="/api/kolibre/books", tags=["books"])

# Router per i pochi endpoint che devono rispondere SIA a una persona SIA a
# un dispositivo registrato. Non e' una terza via d'accesso: e' l'unione
# delle due che esistono gia' (vedi auth.get_user_or_device). Oggi ci vive
# un endpoint solo, il download del file di un libro — che il server stesso
# indica al dispositivo come `download_url`, e che dalla chiusura delle API
# gli rispondeva 401 perche' stava dietro l'autenticazione utente.
device_or_user_router = APIRouter(
    prefix="/api/kolibre/books", tags=["books"],
    dependencies=[Depends(auth.get_user_or_device)],
)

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

# Si alza quando cambia la FORMA della risposta, non il suo contenuto: un
# client che ha in cache una risposta di un server più vecchio deve
# ricevere un 200, non un 304 che gli conferma una forma che non esiste più.
# "2": dal cambio dell'id (migrazione 30) `cover_url` non porta piu'
# `?library=`, e `id` e' `books.id`.
# "3": le date dell'elenco sono il giorno LOCALE dell'istante (vedi
# `_giorno_locale`), non piu' quello UTC: un client con in cache una
# risposta di prima vedrebbe ancora le date di un giorno indietro.
_FORMA_ELENCO = "3"


def _giorno_locale(valore):
    """
    Il giorno («AAAA-MM-GG») di un istante salvato, nel fuso locale
    (KOLIBRE_TIMEZONE), o None. Dalla decisione D4 (F2) la data di
    pubblicazione esce come la mezzanotte LOCALE in UTC («1949-12-31
    23:00:00+00:00» per il 1° gennaio 1950 a Roma): prenderne la parte
    prima dello spazio dava sempre il giorno prima. Lo stesso per un libro
    aggiunto alle 23:30 UTC, che in Italia e' gia' il giorno dopo. La
    regola e' quella di `opf_writer._norm_date`, la stessa che porta il
    giorno nel file del libro e quindi sul lettore. Una stringa che non si
    capisce esce tagliata allo spazio, come prima.
    """
    if not valore:
        return None
    locale = opf_writer._norm_date(valore)
    if locale is None:
        return None
    if isinstance(locale, date):
        return giorno(locale)
    return str(valore).split(" ")[0]


# L'impronta di un file sqlite sta ora in catalog/direct_access.py: il nome
# vecchio resta per chi legge qui.
_impronta_di_sqlite = sqlite_fingerprint


def _gettone_elenco(db: Session, library: str, limit=None, offset=0,
                    sort="date_added", order="desc", q="", user_id=None):
    """Il gettone di questa RISPOSTA: biblioteca più domanda. `None` se non si sa.

    **Perché la domanda ci sta dentro.** La stessa biblioteca interrogata con
    un ordinamento o un filtro diversi dà una risposta diversa. Un gettone
    che dicesse solo «lo stato della biblioteca» farebbe rispondere «non è
    cambiato niente» a un client che ha appena cambiato ordinamento, e quel
    client continuerebbe a mostrare l'ordine di prima convinto di essere
    aggiornato.

    **Perché c'è anche il nome mostrato della biblioteca.** Perché finisce
    nella risposta: rinominandola dalle Impostazioni, la risposta cambia
    senza che `metadata.db` sia stato toccato.

    **Perché c'è la versione del server.** Perché un deploy può cambiare
    come un campo viene calcolato senza cambiare niente nella biblioteca.
    Legarsi anche a quella rende impossibile servire un 304 che conferma
    una risposta costruita da un codice diverso.

    `None` quando la biblioteca non si trova: senza un gettone non si manda
    nessun ETag, e il client riscarica — che è la risposta prudente.
    """
    # Nella 1.x l'impronta era quella del `metadata.db` della biblioteca.
    # Con il catalogo in app.db (Kolibre 2.0) `metadata.db` non cambia piu'
    # (e dopo la migrazione 24 e' messo da parte): un'impronta sua
    # confermerebbe con un 304 un elenco vecchio dopo ogni modifica, il
    # difetto esatto che il gettone esiste per non avere. Si prende
    # l'impronta di app.db, che cambia anche per scritture che coi libri non
    # c'entrano (sessioni, note): un 200 in piu' e' innocuo, un 304 sbagliato
    # no. Una biblioteca senza cartella non ha gettone, come prima senza file.
    try:
        if not os.path.isdir(config.library_path(library)):
            return None
    except Exception:
        return None
    impronta = _impronta_di_sqlite(app_db_path())
    if impronta is None:
        return None
    pezzi = [
        _FORMA_ELENCO,
        os.environ.get("KOLIBRE_VERSION", "dev"),
        str(library),
        impronta,
        str(library_display_name(db, library) or ""),
        f"limit={limit}", f"offset={offset}",
        f"sort={sort}", f"order={order}", f"q={q}",
        # «Letto» e' di chi guarda (6.9): la stessa domanda di due persone
        # ha due risposte. `user_books` sta in app.db, quindi una spunta
        # cambia gia' l'impronta qui sopra.
        f"user={user_id}",
    ]
    return hashlib.md5("|".join(pezzi).encode("utf-8")).hexdigest()


@router.get(
    "",
    # **Due forme dallo stesso indirizzo**: senza `limit` l'elenco nudo
    # (una lista), con `limit` una pagina ({items, total, offset,
    # limit}). Lo schema le dichiara entrambe perche' un client
    # generato non ha altro modo di saperlo: e' la risposta piu'
    # grossa dell'API e quella da cui dipende ogni client.
    responses={200: {"model": Union[list[LibroInElenco], PaginaDiLibri]}},
)
def list_books(
    request: Request,
    response: Response,
    library: str = Depends(default_library_param),
    db: Session = Depends(database.get_db),
    limit: int = None,
    offset: int = 0,
    sort: str = "date_added",
    order: str = "desc",
    q: str = "",
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """
    Senza `limit` restituisce l'elenco completo, come ha sempre fatto: e'
    quello che serve alle pagine che ragionano sull'intera biblioteca
    (Statistiche, Serie, i selettori di libro) e a qualunque client gia'
    scritto.

    Con `limit` restituisce una pagina — {items, total, offset, limit} —
    ordinata e filtrata da SQLite. Serve alle biblioteche grandi: misurato
    su 100.000 libri, l'elenco completo costa 9,4 secondi e 66 MB di
    risposta, e il costo cresce lineare con i libri. Quando si passa
    all'una o all'altra modalita' lo decide l'impostazione
    "library_pagination" (vedi services/app_settings.py), non questo
    endpoint: qui si serve quello che viene chiesto.
    """
    # Il 304 si decide QUI, prima di aprire la biblioteca: è il punto di
    # tutta la cosa. Vedi `_gettone_elenco`.
    user_id = utente.id if utente else None
    gettone = _gettone_elenco(db, library, limit=limit, offset=offset,
                              sort=sort, order=order, q=q, user_id=user_id)
    if gettone:
        etichetta = f'"{gettone}"'
        if _etag_matches(request, etichetta):
            # Senza corpo, e con l'ETag ripetuto: un 304 che si portasse
            # dietro la risposta intera non risparmierebbe niente.
            return Response(status_code=304, headers={
                "ETag": etichetta,
                # Niente cache a tempo: la risposta vale finché l'ETag
                # combacia, e un tempo di scadenza farebbe mostrare al
                # client dei libri vecchi senza nemmeno chiedere.
                "Cache-Control": "no-cache",
            })
        response.headers["ETag"] = etichetta
        response.headers["Cache-Control"] = "no-cache"

    lib = CalibreLibrary(config.library_path(library))
    display_name = library_display_name(db, library)
    if limit is not None:
        # Senza persona (-1) «Letto» non e' di nessuno, come nell'elenco.
        books, totale = lib.list_books_page(limit=limit, offset=offset, sort=sort, order=order, q=q,
                                            user_id=user_id if user_id is not None else -1)
    else:
        books, totale = lib.list_books(), None
    # «Letto» di chi guarda, non quello della biblioteca (6.9).
    books = user_books.overlay_read_flag(db, user_id, books)

    result = []
    for b in books:
        timestamp = b["timestamp"]
        # Custom column values are dynamic (CalibreLibrary.list_books adds one
        # "#<label>" key per column that actually exists in this library, not
        # just the two seeded demo columns), so pass all of them through as-is.
        custom_values = {k: v for k, v in b.items() if k.startswith("#")}
        # Intera e sanificata (20/11/2026, punto G9; intera dal 23/11):
        # la webapp la mette in `dangerouslySetInnerHTML` per mostrare
        # l'HTML di Calibre formattato, quindi QUI è il confine dove tutto
        # quello che non sta nella lista bianca deve cadere. Solo questa
        # rotta: l'OPDS si spoglia i tag per conto suo, il catalogo del
        # plugin KOReader non porta descrizioni, e GET /{id}/description
        # resta grezzo perché è la sorgente dell'editor dei metadati.
        description = sanitize_description(b["description"])
        result.append({
            "id": b["id"],
            "title": b["title"],
            "author": b["author"] or "Unknown Author",
            "series": b["series"],
            "series_index": b["series_index"],
            "tags": b["tags"],
            "identifiers": b["identifiers"],
            "publisher": b["publisher"],
            "language": b["language"],
            "description": description,
            "title_sort": b["title_sort"],
            "author_sort": b["author_sort"],
            "uuid": b["uuid"],
            "pubdate": _giorno_locale(b["pubdate"]),
            "last_modified": _giorno_locale(b["last_modified"]),
            "formats": b["formats"],
            "size": b["size"],
            "rating": b["rating"],
            "date_added": _giorno_locale(timestamp),
            # /cover/thumbnail, non /cover: questo campo finisce SOLO in
            # <img> di elenco, griglia e pannelli laterali, dove l'immagine
            # viene disegnata fra i 32 e i 200 px. La copertina originale di
            # Calibre e' tipicamente 1000-2500 px sul lato lungo (137 KB di
            # media in libreria, fino a 539 KB): su 1.200 libri erano ~160 MB
            # di immagini scaricate e decodificate per mostrare francobolli.
            # L'endpoint ridimensionato esisteva gia' — lo usava solo il
            # plugin KOReader — ed e' anche il solo con ETag e 304.
            # Nessuna vista disegna la copertina piu' grande di 400x600:
            # il dettaglio libro la mette in una colonna da 160 px, il
            # pannello Quickview in una da ~250. /cover resta comunque
            # esposto per chi voglia l'originale.
            # Sempre valorizzato, anche senza copertina sul disco: da li' in
            # poi risponde quella costruita (vedi _copertina_costruita). Chi
            # deve sapere se la copertina e' VERA guarda has_cover.
            #
            # `v` cambia quando cambia il libro (26/11/2026): la miniatura
            # si tiene in cache un giorno, e con un indirizzo fisso dopo
            # «Salva» il browser mostrava la copertina vecchia fino a 24 ore.
            # `last_modified` lo aggiorna anche set_cover, quindi una
            # copertina nuova e' un indirizzo nuovo; un'altra modifica ai
            # metadati costa solo una miniatura riscaricata.
            "cover_url": f"/api/kolibre/books/{b['id']}/cover/thumbnail"
                         f"?v={_segno_di_versione(b['last_modified'])}",
            "has_cover": bool(b["cover_path"]),
            **custom_values,
            "_library": display_name,
            # **La cartella, non solo l'etichetta.** Ogni azione su un libro
            # (scaricarlo, mandarlo a un lettore, copiarlo) ha bisogno della
            # cartella, e il client la ricavava cercando fra le biblioteche
            # quella che si chiama come `_library`. Quel giro al contrario
            # fallisce quando il nome mostrato e' quello di RIPIEGO che
            # `library_display_name` deriva dalla cartella se la riga di
            # registro manca: non corrisponde a nessuna biblioteca
            # registrata, e da li' in poi le azioni del menu contestuale non
            # fanno niente in silenzio. Qui la cartella si sa: e' il
            # parametro della richiesta.
            "_library_folder": library,
        })
    if totale is None:
        return result
    return {"items": result, "total": totale, "offset": max(0, offset), "limit": limit}


@router.get("/valori", responses={200: {"model": ValoriDeiCampi}})
def valori_dei_campi(
    library: str = Depends(default_library_param),
    q: str = "",
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """
    I valori distinti di ogni campo, coi conteggi, sull'intera biblioteca.

    Il Navigatore costruiva il suo albero dai libri CARICATI: sopra la soglia
    di impaginazione erano duecento, e l'albero elencava i valori di quella
    pagina spacciandoli per quelli della biblioteca — una tendina "Autore"
    con dodici nomi su quattromila. Da qui arrivano quelli veri, contati da
    SQLite con un GROUP BY per tabella di collegamento.

    `q` e' la stessa query della barra di ricerca, cosi' i valori si
    restringono insieme ai libri: e' il comportamento che ci si aspetta da un
    navigatore a faccette, e senza, dopo il primo filtro l'albero mostrerebbe
    ancora valori che non esistono piu' nella selezione.
    """
    lib = CalibreLibrary(config.library_path(library))
    # «Letto» si conta per chi guarda (6.9). Senza persona non si conta di
    # nessuno: lo zero e' quello vero.
    return {"campi": lib.valori_dei_campi(q=q, user_id=utente.id if utente else -1)}


@router.get("/pagination", responses={200: {"model": ModoPaginazione}})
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


@router.get("/{id}/description", responses={200: {"model": DescrizioneLibro}})
def get_book_description(id: int, library: str = Depends(libro_leggibile)):
    """RAW companion to the sanitized description list_books() sends (whole,
    since 23/11/2026) — fetched on demand only by the metadata editor, which
    must edit Calibre's original HTML, not the sanitized rendering. A single targeted query (CalibreLibrary
    .get_description), not the whole list_books() machinery, for one field
    of one book.

    GREZZO apposta, NON sanificato (20/11/2026): questo testo finisce nella
    textarea dell'editor dei metadati e torna indietro con la PUT — se
    partisse sanificato, ogni salvataggio riscriverebbe in Calibre una
    versione impoverita della descrizione. La versione sanificata per la
    visualizzazione è quella dell'elenco (vedi list_books)."""
    lib = CalibreLibrary(config.library_path(library))
    return {"description": lib.get_description(id)}


@router.get("/convert-info", responses={200: {"model": InfoConversione}})
def get_convert_info():
    """Availability of the ebook-convert engine, for GUI gating of the
    conversion modal. Registered BEFORE any /{id} route on purpose — with
    an `int` path param FastAPI would 422 on /convert-info otherwise."""
    return converter.converter_info()


# ── «Converti formato» per piu' libri, in sottofondo ─────────────────────
#
# Prima delle rotte /{id} per la stessa ragione di /convert-info. Il giro
# vive sul server, come lavoro della coda unica (services/bulk_convert_job.py,
# che descrive anche la forma comune dello stato).

@router.post("/convert-job", responses={200: {"model": ConversioneAvviata}})
async def start_bulk_convert_job(
    payload: dict,
    request: Request,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """
    Starts converting several books to one format, one at a time, on the
    server. Body: {"book_ids": [int], "target_format": "mobi"|"pdf"|"txt"};
    the books are `books.id` and every one must be editable by the caller
    (404 if one is missing or not visible, 403 if read-only). Books that
    already have the target format are skipped, not overwritten. 409 if a
    bulk conversion is already running.

    The run is a `book.bulk_convert` job in the job queue (bulk lane), also
    visible and cancellable under /api/v1/jobs. `async def` because each
    book is converted on the application loop (it awaits the Calibre write
    queue): a sync endpoint runs in a thread with no event loop.
    """
    avvio = avvia_conversione_in_blocco(payload, db, utente, request.app.state.write_queue)
    return {"status": "started", "job_id": avvio["job_id"], "total": avvio["total"]}


# ── I pezzi della conversione, comuni alla rotta vecchia e a /api/v1 ─────
#
# Le funzioni qui sotto sollevano `ApiError` (api/v1_common.py) invece di
# `HTTPException`: sotto /api/v1 diventa la busta col suo codice, fuori
# risponde `{"detail": message}` con lo stesso stato, cioe' esattamente cio'
# che rispondeva l'`HTTPException` di prima. Cosi' le rotte vecchie e quelle
# nuove fanno gli stessi controlli, scritti una volta sola.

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


@router.get("/convert-job", responses={200: {"model": StatoConversioneInBlocco}})
def get_bulk_convert_job(utente: models.User = Depends(auth.utente_effettivo_opzionale)):
    """State of the bulk conversion (the common background-job shape).
    Can be polled from any page; survives the browser being closed."""
    return bulk_convert_job.status(utente)


@router.post("/convert-job/stop", responses={200: {"model": LavoroDaFermare}})
def stop_bulk_convert_job():
    """Stops after the book being converted. Books already converted keep
    their new format."""
    return {"stopping": bulk_convert_job.stop()}


# Covers change rarely (a manual metadata edit, a re-scrape) and never
# silently go stale for a repeat visitor even at this max-age: every
# response below also carries an ETag off the cover FILE's own mtime+size,
# so a client whose cached copy is still valid gets a cheap 304 (no Pillow
# resize, no response body) instead of blindly trusting the age window —
# the age window just means "don't even ask" for a good while, the ETag is
# what keeps that safe.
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
        headers={"Cache-Control": f"public, max-age={_IMAGE_CACHE_MAX_AGE_SECONDS}",
                 "X-Kolibre-Cover": "costruita"},
    )


# M3 per richiesta (D10): come la miniatura.
@public_router.get("/{id}/cover", response_class=FileResponse, responses={200: {"content": {"image/*": {}}}}, dependencies=[Depends(auth.utente_o_dispositivo), Depends(device_key_current)])
def get_book_cover(id: int, library: str = Depends(libro_leggibile)):
    return risposta_copertina(library, id)


def risposta_copertina(library: str, id: int) -> Response:
    """La copertina originale del libro, o quella costruita se non ce l'ha.
    Comune alla rotta vecchia e a quella di /api/v1: il permesso lo
    controlla chi chiama."""
    lib = CalibreLibrary(config.library_path(library))
    cover_path = lib.get_cover_path(id)
    if not cover_path:
        return _copertina_costruita(lib, id)
    return FileResponse(
        cover_path,
        headers={"Cache-Control": f"public, max-age={_IMAGE_CACHE_MAX_AGE_SECONDS}"},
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


# M3 per richiesta (D10): 409 «sync first» a un lettore che chiede il libro
# con un nome che per lui vuol dire un altro libro.
@public_router.get("/{id}/cover/thumbnail", response_class=Response, responses={200: {"content": {"image/jpeg": {}}}}, dependencies=[Depends(auth.utente_o_dispositivo), Depends(device_key_current)])
def get_book_cover_thumbnail(id: int, request: Request, library: str = Depends(libro_leggibile)):
    return risposta_miniatura(library, id, request)


def risposta_miniatura(library: str, id: int, request: Request) -> Response:
    """La miniatura (al massimo 400x600), con l'ETag del file della copertina
    e il 304 se chi chiede ce l'ha gia'. Comune alla rotta vecchia e a
    quella di /api/v1: il permesso lo controlla chi chiama."""
    lib = CalibreLibrary(config.library_path(library))
    cover_path = lib.get_cover_path(id)
    if not cover_path:
        # Gia' a 400x600, la stessa misura della miniatura: non c'e' niente
        # da ridurre.
        return _copertina_costruita(lib, id)

    etag = _file_etag(cover_path)
    headers = {"Cache-Control": f"public, max-age={_IMAGE_CACHE_MAX_AGE_SECONDS}", "ETag": etag}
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


@router.get("/{id}/reading-position", responses={200: {"model": PosizioneDiLettura}})
def get_reading_position(
    id: int,
    library: str = Depends(libro_leggibile),
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user_flexible),
):
    """
    The web reader's counterpart to devices/readings.py's kosync-style /sync/progress
    — same ReadingPosition table (a single universal "latest position" per
    book, shared with KOReader), but identified directly by the book id
    (`books.id`, which the web reader already knows) instead of by file hash
    (which only makes sense for a device syncing an actual file it has on
    disk). Returns `cfi` only when the LAST write came from a web reader
    (see _CFI_PROGRESS_PREFIX) — a KOReader-origin xpointer or page number is
    meaningless to epub.js, so the caller should fall back to `percentage`
    (via book.locations.cfiFromPercentage) whenever `cfi` is null.
    """
    posizione = posizione_di_lettura(db, current_user.id, id)
    return {**posizione, "updated_at": quando(posizione["updated_at"])}


def posizione_di_lettura(db: Session, user_id: int, id: int) -> dict:
    """
    Dove e' arrivata una persona in un libro: `percentage`, `cfi`,
    `device_name` e `updated_at` (un `datetime`, o None: chi chiama lo
    scrive nella forma della sua rotta). Tutto None se non c'e' posizione.
    Comune alla rotta vecchia e a quella di /api/v1.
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


@router.put("/{id}/reading-position", responses={200: {"model": PosizioneScritta}})
def put_reading_position(
    id: int,
    payload: dict,
    library: str = Depends(libro_leggibile),  # non libro_scrivibile: la posizione di lettura e' un dato
    # PERSONALE di chi legge, non il contenuto della biblioteca. Chi ha
    # accesso in sola lettura deve poter segnare dove e' arrivato.
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user_flexible),
):
    """Body: {"percentage": float, "cfi": str|null}. `percentage` is always
    required (a position without it would be useless to a KOReader device
    reading the same row back). `cfi` is only meaningful for the EPUB web
    reader; the PDF web reader has no CFI at all, so it sends percentage
    alone — for it, `progress` stores the bare percentage (the same
    "universal, any-reader-can-seek-to-it" value kosync clients fall back to
    when the exact position isn't same-kind)."""
    percentage = payload.get("percentage")
    cfi = payload.get("cfi")
    if percentage is None:
        raise HTTPException(status_code=400, detail="percentage is required")
    return scrivi_posizione_di_lettura(db, current_user.id, id, percentage, cfi)


def scrivi_posizione_di_lettura(db: Session, user_id: int, id: int, percentage, cfi) -> dict:
    """
    Scrive la posizione del lettore web e ne tiene il conto nelle
    statistiche. Torna `{"status": "ok"}`, oppure `{"status": "ignored",
    "reason": ...}` se le Impostazioni escludono il lettore web. Comune alla
    rotta vecchia e a quella di /api/v1.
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


@router.get("/reading-progress", responses={200: {"model": list[AvanzamentoDiLettura]}})
def list_reading_progress(
    library: str = Depends(default_library_param),
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user_flexible),
):
    """
    Bulk counterpart of GET /{id}/reading-position, for the Libreria table's
    progress-bar column — one request for the whole library instead of one
    per visible row. Same universal ReadingPosition table already shared by
    KOSync devices and the web reader (whichever pushed most recently wins),
    so a book read from more than one device already resolves to a single
    combined value here — no extra merging needed on top.

    `library` here picks a LIBRARY (the one shown in the table), not a book:
    only the positions of that library's books come back, keyed by `book_id`.
    """
    rows = posizioni_della_biblioteca(db, current_user.id, library).all()
    return [
        {
            "book_id": r.book_id,
            "percentage": r.percentage,
            "device_name": r.device_name,
            "updated_at": quando(r.updated_at),
        }
        for r in rows
    ]


def posizioni_della_biblioteca(db: Session, user_id: int, library: str):
    """La domanda (una `Query`, non ancora eseguita) delle posizioni di una
    persona sui libri vivi di una biblioteca. Comune alla rotta vecchia, che
    le prende tutte, e a quella di /api/v1, che le prende a pagine."""
    return db.query(models.ReadingPosition).filter(
        models.ReadingPosition.user_id == user_id,
        models.ReadingPosition.book_id.in_(
            select(LiveBook.id).join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
            .where(models.LiveLibrary.folder_name == library)),
    )


@router.get("/{id}/stats", responses={200: {"model": StatisticheLibro}})
def get_book_stats(
    id: int,
    library: str = Depends(libro_leggibile),
    db: Session = Depends(database.get_db),
    # Aggiunta il 27/09/2026: il pannello parla della TUA lettura di questo
    # libro. Mancava, e dal 24/09 — quando la copertura e' diventata per
    # utente — questo endpoint rispondeva 500 su ogni libro, perche' la
    # query sulla copertura citava un `current_user` che qui non c'era.
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    Per-book reading-stats panel payload (book-detail page) — same shape as
    the per-book stats of an earlier, unpublished project of mine: total
    time/sessions, first/last read,
    a day-by-day time breakdown for the panel's chart, and the highlight
    count already tracked elsewhere (Highlight, unified across web/KOReader/
    Calibre-import sources).
    """
    esito = statistiche_del_libro(db, current_user.id, id)
    return {**esito, "first_read": quando(esito["first_read"]), "last_read": quando(esito["last_read"])}


def statistiche_del_libro(db: Session, user_id: int, id: int) -> dict:
    """
    Le letture di una persona su un libro, nella forma della rotta vecchia,
    tranne `first_read` e `last_read` che restano `datetime` (o None): chi
    chiama li scrive nella forma della sua rotta. Comune alla rotta vecchia
    e a quella di /api/v1.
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


@router.post("/{id}/recompute-pages", responses={200: {"model": PagineRicalcolate}})
async def recompute_book_page_count(
    id: int,
    library: str = Depends(libro_scrivibile),
    db: Session = Depends(database.get_db),
    write_queue: CatalogWriter = Depends(get_write_queue),
):
    """
    Single-book counterpart of POST /libraries/{name}/recompute-pages — for
    when just one book's estimate is stale (e.g. after swapping its file, or
    changing the global word/char-per-page ratio and not wanting to touch
    the whole library) rather than re-running the count for every book.
    Same settings/format-picking/OPF-embedding logic as the bulk version.
    """
    pages = await ricalcola_le_pagine_del_libro(db, library, id, write_queue)
    return {"status": "ok", "pages": pages}


async def ricalcola_le_pagine_del_libro(db: Session, library: str, id: int, write_queue) -> int:
    """
    Ricalcola le pagine stimate di un libro, le scrive nel catalogo e
    registra le impronte dei suoi file; torna il numero di pagine. Comune
    alla rotta vecchia e a quella di /api/v1: il permesso lo controlla chi
    chiama.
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


# M3 per richiesta (D10): come la copertina.
@device_or_user_router.get("/{id}/download", response_class=FileResponse, responses={200: {"content": {"application/octet-stream": {}}}}, dependencies=[Depends(device_key_current)])
def download_book_format(id: int, format: str = None, library: str = Depends(libro_leggibile)):
    """
    Downloads one format of a book. If `format` isn't given, downloads
    whichever format is listed first for that book (its "primary" format).

    `id` is `books.id`: a `library` query parameter (the Calibre plugin and
    the 1.x clients still send one) is ignored, never used to pick a book.
    """
    file_path = file_da_scaricare(library, id, format)
    return FileResponse(file_path, filename=os.path.basename(file_path), media_type="application/octet-stream")


def file_da_scaricare(library: str, id: int, format: str = None) -> str:
    """Il percorso del file di un formato del libro (il primo, se il formato
    non e' detto). Comune alla rotta vecchia e a quella di /api/v1."""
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


@router.delete("/{id}/formats/{format}", responses={200: {"model": Esito}})
async def delete_book_format(
    id: int,
    format: str,
    library: str = Depends(libro_scrivibile),
    write_queue: CatalogWriter = Depends(get_write_queue),
    db: Session = Depends(database.get_db),
):
    await togli_il_formato(library, id, format, write_queue, db)
    return {"status": "ok"}


async def togli_il_formato(library: str, id: int, format: str, write_queue, db: Session) -> dict:
    """
    Toglie un formato dal libro. Comune alla rotta vecchia e a quella di
    /api/v1: 400 `format_not_removable` (422 sotto /api/v1) se il catalogo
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


@router.post("/bulk-update", responses={200: {"model": LibriAggiornati}})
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

    # «Letto» e' di chi chiede (6.9), non della biblioteca: va in
    # `user_books`, e per spuntare i PROPRI libri basta poterli leggere.
    # Gli altri campi chiedono, come sempre, di poter scrivere.
    campi_scritti = dict(fields)
    c_e_letto, letto = user_books.take_read_flag(fields)
    altro = bool(fields or tags_add or tags_remove)
    cartelle = cartelle_dei_libri(db, utente, ids, scrivere=altro)
    toccati = 0
    if c_e_letto:
        if utente is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        user_books.set_read_by_hand(db, utente.id, ids, letto)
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


@router.put("/{id}", responses={200: {"model": Esito}})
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
    # «Letto» e' di chi chiede (6.9): va in `user_books`, non nel libro.
    campi_scritti = dict(payload)
    c_e_letto, letto = user_books.take_read_flag(payload)
    if c_e_letto:
        if utente is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        user_books.set_read_by_hand(db, utente.id, [id], letto)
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
    if rating is not _unset:
        await write_queue.submit("set_rating", {"book_id": id, "stars": rating}, library_path)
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


def _segno_di_versione(last_modified) -> str:
    """Le sole cifre di `last_modified` ('2026-11-26 21:03:04.123+00:00' ->
    '20261126210304123000'): un segno corto, stabile e senza caratteri da
    codificare. Vuoto se Calibre non ne ha uno."""
    return "".join(c for c in str(last_modified or "") if c.isdigit())


# Le righe che vogliono dire «il file e' sul lettore»: consegnato, oppure
# una rimozione chiesta e non ancora fatta (in attesa o rifiutata). Non
# contano gli invii in coda o falliti: il libro li' non c'e' ancora.
_SUL_DISPOSITIVO = ("synced", "pending_delete", "delete_declined", "pending_move")


class LibriDaGuardare(BaseModel):
    ids: list[int]


@router.post("/on-devices", responses={200: {"model": LibriSuiDispositivi}})
def books_on_devices(
    payload: LibriDaGuardare,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """
    Su quali dispositivi stanno questi libri.

    **Perche' esiste** (26/11/2026). Eliminare un libro dalla
    biblioteca lo toglie anche dai lettori che lo hanno, alla loro prossima
    Sync: la finestra di conferma deve dire quali sono, per un libro o per
    cento. Una domanda sola per tutta la selezione, non una per libro.

    Tutti i dispositivi, non solo quelli di chi chiede: l'eliminazione li
    tocca tutti, e chi elimina deve saperlo. Gli `ids` sono `books.id`, e
    ognuno deve essere leggibile da chi chiede.
    """
    ids = sorted({int(i) for i in payload.ids})
    if not ids:
        return {"books": {}}
    cartelle_dei_libri(db, utente, ids)
    return {"books": dispositivi_dei_libri(db, ids)}


def dispositivi_dei_libri(db: Session, ids) -> dict:
    """{str(book_id): [{device_id, device_name}, ...]} dei libri che stanno
    su almeno un lettore, i lettori in ordine di nome. Comune alla rotta
    vecchia e a quella di /api/v1: il permesso lo controlla chi chiama."""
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


class LibriDaEliminare(LibriDaGuardare):
    #: "trash" (mettere nel cestino, i libri sono vivi) o "forever" (la
    #: cancellazione vera, i libri sono nel cestino).
    mode: Literal["trash", "forever"] = "trash"


@router.post("/deletion-impact", responses={200: {"model": CosaSparisceEliminando}})
def deletion_impact(
    payload: LibriDaEliminare,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """
    Che cosa succede eliminando questi libri (F1, 30/11/2026; due versioni
    col cestino dei libri, D10): la finestra di conferma lo dice PRIMA, per
    un libro o per cento. `mode` = "trash" per «metti nel cestino» (i
    libri sono vivi), "forever" per la cancellazione vera (i libri sono nel
    cestino); `explanation` e' la frase di quel momento. Una domanda sola per
    tutta la selezione. Vedi book_records.deletion_impact. Gli `ids` sono
    `books.id`, ognuno leggibile da chi chiede.
    """
    if payload.ids:
        cartelle_dei_libri(db, utente, payload.ids, anche_nel_cestino=payload.mode == "forever")
    return book_records.deletion_impact(db, payload.ids, mode=payload.mode)


class TraslocoDaGuardare(BaseModel):
    #: Il libro che si trasloca o si accorpa (`books.id`).
    book_id: int
    #: La biblioteca d'arrivo: qui si sceglie una BIBLIOTECA, non un libro.
    target_library: str
    #: Nullo per «Copia ed elimina»: il libro di arrivo lo decide il server
    #: (uno gia' presente con lo stesso file, o una copia nuova).
    target_book_id: int | None = None


class TraslochiDaGuardare(BaseModel):
    operations: list[TraslocoDaGuardare]


@router.post("/move-impact", responses={200: {"model": EffettiDelTrasloco}})
def move_impact(
    payload: TraslochiDaGuardare,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """
    Che cosa succede sui lettori se questi libri si traslocano o si
    accorpano (F2, 30/11/2026): per ogni copia, se resta senza
    riscaricarla (stesso file, o stessi capitoli) o se si toglie, e perche'.
    Serve all'avviso prima di «Copia ed elimina» e degli accorpamenti. Non
    cambia niente. Vedi services/device_moves.preview.
    """
    if len(payload.operations) > 500:
        raise HTTPException(status_code=400, detail="Too many operations at once (at most 500)")
    libri = {o.book_id for o in payload.operations} | {
        o.target_book_id for o in payload.operations if o.target_book_id is not None}
    cartelle = book_records.libraries_of(db, libri)
    if libri:
        cartelle_dei_libri(db, utente, libri)
    if utente is not None:
        for cartella in {o.target_library for o in payload.operations}:
            riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == cartella).first()
            if riga is None:
                raise HTTPException(status_code=404, detail=f"Library '{cartella}' not found")
            if not permessi.puo_leggere(db, utente, riga):
                raise HTTPException(status_code=403, detail=f"You cannot read the '{riga.name}' library.")
    return {"operations": traslochi_previsti(
        db, [(op.book_id, op.target_library, op.target_book_id) for op in payload.operations], cartelle)}


def traslochi_previsti(db: Session, operazioni, cartelle: dict) -> list:
    """Per ogni (libro, biblioteca d'arrivo, libro d'arrivo o None), che cosa
    succede alle sue copie sui lettori (services/device_moves.preview).
    `cartelle` e' {book_id: cartella}. Comune alla rotta vecchia e a quella
    di /api/v1: i permessi li controlla chi chiama."""
    out = []
    for book_id, target_library, target_book_id in operazioni:
        esito = device_moves.preview(db, book_id, target_library, target_book_id)
        out.append({"library": cartelle.get(book_id), "book_id": book_id, **esito})
    return out


@router.delete("/{id}", responses={200: {"model": LibroMessoNelCestino}})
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
    (api/book_trash.py, services/book_trash.py).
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


@router.get("/{id}/metadata-search", responses={200: {"model": MetadatiTrovati}})
def search_book_metadata_online(
    id: int,
    library: str = Depends(libro_leggibile),
):
    """Cerca su Open Library, Google Books e Wikidata, dal titolo e
    dall'autore che il libro ha adesso.

    Torna anche com'e' andata ogni fonte: una lista corta puo' voler dire
    "questo libro non e' nei cataloghi" oppure "una delle tre oggi non
    risponde", e dai risultati le due cose sono indistinguibili. La fonte
    Google passa dal vecchio feeds quando l'API ufficiale risponde 429
    (23/11/2026, il trucco di Calibre): la chiave API personale e' stata
    provata e tolta lo stesso giorno, per scelta."""
    title, author = titolo_e_autore_per_la_ricerca(library, id)
    return metadata_scraper.cerca_metadati_con_esito(title, author)


def titolo_e_autore_per_la_ricerca(library: str, id: int) -> tuple:
    """Il titolo e l'autore con cui si cercano i metadati di un libro nelle
    fonti esterne, come li ha adesso. Comune alla rotta vecchia e a quella di
    /api/v1 (che tiene i risultati in cache, services/metadata_cache.py)."""
    lib = CalibreLibrary(config.library_path(library))
    book = next((b for b in lib.list_books() if b["id"] == id), None)
    if not book:
        raise ApiError(404, "book_not_found", "Book not found", {"book_id": id})
    return book["title"], book["author"] or ""


@router.get("/{id}/cover-by-isbn", responses={200: {"model": CopertinaDaIsbn}})
def find_cover_by_isbn(
    id: int,
    isbn: str,
    library: str = Depends(libro_leggibile),
):
    """L'anteprima del comando «Scarica copertina» della finestra «Modifica
    metadati» (26/11/2026): cerca una copertina per l'ISBN che c'e' nel
    dialogo — Open Library per ISBN, poi le fonti della ricerca metadati —
    e dice dove sta. **Non salva niente**: la copertina si applica solo con
    «Salva», che la passa ad apply-metadata e finisce come `cover.jpg` di
    Calibre, mai dentro il file EPUB (per scelta).

    L'ISBN arriva dal dialogo e non dalla biblioteca perche' la persona puo'
    averlo appena scritto o corretto, senza aver ancora salvato."""
    _normalizzato, trovata = copertina_per_isbn(library, id, isbn)
    if not trovata:
        return {"found": False, "cover_url": None, "source": None}
    return {"found": True, **trovata}


def copertina_per_isbn(library: str, id: int, isbn: str) -> tuple:
    """(ISBN normalizzato, {cover_url, source} o None): la copertina che le
    fonti hanno per un ISBN. 400 `invalid_isbn` se la cifra di controllo non
    torna. Comune alla rotta vecchia e a quella di /api/v1."""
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


@router.post("/{id}/apply-metadata", responses={200: {"model": Esito}})
async def apply_online_metadata(
    id: int,
    payload: dict,
    library: str = Depends(libro_scrivibile),
    write_queue: CatalogWriter = Depends(get_write_queue),
):
    """Applies a subset of fields from a metadata-search candidate to a book."""
    await applica_metadati(id, library, payload, write_queue)
    return {"status": "ok"}


async def applica_metadati(id: int, library: str, payload: dict, write_queue) -> None:
    """
    Applica a un libro i campi di un candidato della ricerca dei metadati
    (nella forma della rotta vecchia: `title`, `author`, `pubdate`,
    `identifiers` o `isbn`, `description`, `publisher`, `language`, `tags`,
    `cover_url`). Comune alla rotta vecchia e a quella di /api/v1, che
    traduce i suoi nomi in questi: il permesso lo controlla chi chiama.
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


@router.post(
    "/{id}/convert",
    # **Questo endpoint restituisce due cose diverse**, e lo schema deve
    # dirle entrambe: con `add_as_format` vero aggiunge il formato alla
    # biblioteca e risponde in JSON; con falso rimanda il file convertito.
    # Per questo NON ha un `response_class`: metterne uno romperebbe la
    # strada del JSON, perche' FastAPI costruisce con quella classe tutto
    # quello che non e' gia' una Response — e un dizionario dato a
    # FileResponse non e' un file. Trovato controllando i ritorni di tutti e
    # ventuno gli endpoint che mandano file, prima di dichiararli.
    responses={200: {"content": {
        "application/json": {"schema": FormatoConvertito.model_json_schema()},
        # Anche il ramo binario ha uno schema, e non e' pedanteria: con un
        # tipo di contenuto senza schema il client generato unisce i due
        # rami in `unknown`, e si torna all'asserzione scritta a mano — cioe'
        # al difetto che stiamo chiudendo.
        "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
    }}},
)
async def convert_book_format(
    id: int,
    payload: dict,
    library: str = Depends(libro_scrivibile),
    write_queue: CatalogWriter = Depends(get_write_queue),
):
    """
    Real conversion via ebook-convert (services/converter.py). Body:
    {"target_format": "html"|"mobi"|"pdf"|"txt" (case-insensitive),
     "source_format"?: str, "add_as_format"?: bool}.

    Without `add_as_format` the converted file streams straight back as the
    response body (Content-Disposition: <Title>.<ext>) — the current
    frontend modal sends {source_format, target_format} and ignores the
    response entirely, so this stays compatible with it. With
    `add_as_format` the result is copied into the book's own folder and
    registered as a new Calibre format instead, returning {status, format,
    size}. `html` is registered as HTMLZ (a legitimate Calibre format —
    ebook-convert's "web page" output; not readable by our web reader).

    Synchronous by design (personal server, no job queue — see
    converter.py); the blocking subprocess runs in the threadpool so this
    async endpoint never stalls the event loop.
    """
    lib, source_format, source_path, target_ext, output_path = await converti_il_libro(
        library, id, payload.get("target_format"), payload.get("source_format"))
    tmp_dir = os.path.dirname(output_path)

    if payload.get("add_as_format"):
        size_bytes = await aggiungi_il_formato_convertito(
            library, id, source_format, source_path, target_ext, output_path, write_queue)
        return {"status": "ok", "format": target_ext.upper(), "size": size_bytes}

    book_row = lib.get_book(id)
    title = (book_row or {}).get("title") or os.path.splitext(os.path.basename(source_path))[0]
    filename = f"{title}.{target_ext}"
    log_message("info", "books", f"Converted book ID {id} ({source_format} -> {target_ext.upper()}) for download")
    # FileResponse handles non-ASCII filenames itself (RFC 5987 filename*
    # encoding), same as the /download endpoint above. The temp dir can't be
    # removed in a try/finally here — the file streams AFTER this returns —
    # so cleanup rides a BackgroundTask that runs once the response is sent.
    return FileResponse(
        output_path,
        filename=filename,
        media_type="application/octet-stream",
        background=BackgroundTask(shutil.rmtree, tmp_dir, ignore_errors=True),
    )


async def converti_il_libro(library: str, id: int, target_format_richiesto, source_format_richiesto):
    """
    Converte un formato del libro con `ebook-convert`, in una cartella
    temporanea. Torna `(lib, source_format, source_path, target_ext,
    output_path)`; chi chiama decide che cosa fare del file (aggiungerlo
    come formato, o mandarlo) e toglie la cartella temporanea. Comune alla
    rotta vecchia e a quella di /api/v1.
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
    Torna la dimensione in byte. Comune alla rotta vecchia (con
    `add_as_format`) e a quella di /api/v1 (sempre).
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


# ── L'editor dell'indice: i pezzi comuni alla rotta vecchia e a /api/v1 ──
#
# Ogni funzione qui sotto fa il lavoro di una rotta dell'editor; le rotte
# vecchie qui sotto e quelle di api/books_v1_actions.py le chiamano dopo aver
# controllato il permesso. Sollevano `ApiError` (vedi la conversione, sopra).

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


@router.get("/{id}/toc", responses={200: {"model": IndiceLibro}})
def get_book_toc(id: int, library: str = Depends(libro_leggibile), format: str = None):
    return leggi_indice(library, id, format)


@router.get("/{id}/toc/destinations", responses={200: {"model": DestinazioniIndice}})
def get_book_toc_destinations(id: int, library: str = Depends(libro_leggibile), format: str = None):
    """
    Real, existing destinations inside the book — feeds the TOC editor's
    "change destination" picker so the user can only pick a place that
    actually exists, instead of typing a raw href/page number by hand.
    """
    return destinazioni_indice(library, id, format)


# Manda **HTML**, non JSON: il contenuto grezzo di un file dello spine.
# Lo dichiarava come JSON, e nel frontend si leggeva con `parseAs: 'text'`
# piu' un'asserzione a mano — l'unico modo di convincere un client generato
# da uno schema che mente. Non l'avevo trovato al primo giro perche' la mia
# prova cercava quattro classi di risposta su sei: `PlainTextResponse` non
# era nell'elenco.
@router.get(
    "/{id}/toc/destinations/content",
    response_class=HTMLResponse,
    responses={200: {"content": {"text/html": {}}}},
)
def get_book_toc_destination_content(id: int, href: str, library: str = Depends(libro_leggibile), format: str = None):
    """
    Raw HTML of one spine file, rendered in the TOC editor's interactive
    destination picker so the user can click the exact spot they mean
    instead of only picking a whole file/anchor from a dropdown. EPUB only —
    a PDF destination is just a page number, no content preview needed.
    """
    return PlainTextResponse(contenuto_destinazione(library, id, href, format), media_type="text/html")


@router.post("/{id}/toc/anchor", responses={200: {"model": AncoraCreata}})
def create_book_toc_anchor(id: int, payload: dict, library: str = Depends(libro_scrivibile), format: str = None,
                           db: Session = Depends(database.get_db)):
    """
    Resolves a click inside the destination picker's preview to a real
    anchor id — reusing the clicked element's own id if it has one, minting
    and injecting a new one otherwise. `path` is the element-index path from
    <body>, computed identically in the browser (see ReaderView-independent
    click handler in the TOC editor modal).
    """
    # L'ordine dei controlli di prima: prima il formato, poi il corpo.
    lib = CalibreLibrary(config.library_path(library))
    fmt, _file_path = _resolve_toc_target(lib, id, format)
    if fmt != "EPUB":
        raise HTTPException(status_code=400, detail="Only available for EPUB")
    href = payload.get("href")
    path = payload.get("path")
    if not href or not isinstance(path, list):
        raise HTTPException(status_code=400, detail="href and path are required")
    return {"anchor_id": crea_ancora(db, library, id, href, path, format)}


@router.post("/{id}/toc/generate", responses={200: {"model": IndiceLibro}})
def generate_book_toc(id: int, payload: dict, library: str = Depends(libro_scrivibile), format: str = None,
                      db: Session = Depends(database.get_db)):
    """
    Auto-builds a TOC from the book's own structure — the entries are
    returned for the editor's tree to show for review, NOT written to the
    NCX until the user hits Salva there (same contract as a manual edit).
    `mode`: "major_headings" (h1 only), "all_headings" (h1-h6), or "files"
    (one entry per spine file). Unlike the read-only generation modes,
    heading-based generation DOES write to the book's content files right
    away if a heading has no existing id — a real anchor id has to exist
    somewhere for the generated destination to be valid at all.
    """
    return genera_indice(db, library, id, payload.get("mode"), format)


@router.post("/{id}/toc", responses={200: {"model": IndiceSalvato}})
def edit_book_toc(id: int, payload: dict, library: str = Depends(libro_scrivibile),
                  db: Session = Depends(database.get_db)):
    fmt = salva_indice(db, library, id, payload.get("toc", []), payload.get("format"))
    return {"status": "ok", "format": fmt}
