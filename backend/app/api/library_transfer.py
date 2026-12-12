import base64
import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session
from typing import List, Optional

from .. import config, models, database, auth
from ..istanti import giorno
from ..logging_utils import log_message
from ..calibre import calibre_naming
from ..calibre.library import CalibreLibrary
from ..calibre.functions import string_to_authors
from ..calibre.connection import page_count_fields
from ..calibre.write_queue import CatalogWriter
from ..catalog.direct_access import catalog_connection, catalog_library_id
from ..deps import get_write_queue
from ..schemas_risposte import (
    BibliotecaTrasferibile, IndiceFulltextRicevuto, LibroCaricato,
    LibroGiaPresente, ManifestDiBiblioteca,
)
from ..services import app_settings, duplicates, epub_aligner, fulltext_index, author_ingest_hook, book_hash_service, book_records, page_counter, author_stats_service, permessi, rewrite_hooks, stats_service
from ..services import book_trash
from ..services.library_scanner import EBOOK_EXTENSIONS, formato_ammesso
from .libraries import (
    _library_stats,
    esigi_biblioteca_leggibile, esigi_biblioteca_scrivibile,
    esigi_libro_leggibile, esigi_libro_scrivibile,
)
from .v1_common import ApiError

router = APIRouter(prefix="/api/kolibre/library-transfer", tags=["library-transfer"])

# Whole-library export/import for the Calibre Desktop plugin
# (plugins/calibre/kolibre_sync/): unlike the rest of the API — which is
# shaped around the web UI's per-field editing flows, or the KOReader
# device's own sync/catalog protocol — the plugin needs to (a) enumerate a
# server library well enough to recreate it locally with Calibre's own
# database API, and (b) push a whole local library (books + selected custom
# columns + optionally a previously-downloaded full-text index) up as a new
# server library in one guided flow. Deliberately additive: every existing
# endpoint used elsewhere (list_books, custom-columns, per-book download,
# create_library, recompute-hashes/pages, fulltext/reindex) is reused as-is
# rather than duplicated.


def _require_library(folder: str) -> str:
    """
    La cartella di una biblioteca che esiste davvero, o 404.

    «Esiste» voleva dire «ha un metadata.db». Con il catalogo in app.db
    (Kolibre 2.0) vuol dire: ha la sua riga in `libraries` (dove il catalogo
    appende i libri) e la sua cartella (dove stanno i file), e non e' stata
    nel cestino (la riga si cerca fra le vive). Il trasferimento non manda mai il file metadata.db: il
    manifest passa dalla porta (`list_books`, `list_custom_columns`), i
    libri uno per uno dalla coda di scrittura, e l'unico file che viaggia
    intero e' l'indice del testo (fulltext.db, numerato coi numeri vecchi
    dei libri, che la porta del catalogo conserva).
    """
    library_path = config.library_path(folder)
    if not os.path.isdir(library_path):
        raise HTTPException(status_code=404, detail=f"Library '{folder}' not found on the server")
    with catalog_connection() as conn:
        if catalog_library_id(conn, folder) is None:
            raise HTTPException(status_code=404, detail=f"Library '{folder}' not found on the server")
    return library_path


def _parse_calibre_annotation_timestamp(value):
    """Calibre's own annotation timestamp — confirmed directly against a
    real entry via calibre-debug (db.new_api.all_annotations_for_book):
    ISO8601 with a trailing 'Z', e.g. "2025-01-19T18:10:15.827Z". Same class
    of bug as KOReader's own a.datetime (see devices/_shared.py's
    _parse_koreader_datetime): this field existed all along but was never
    read, so every Calibre-viewer highlight's created_at was always "when
    this sync happened to run", not when the highlight was actually made.
    .replace('Z', '+00:00') first since datetime.fromisoformat() only
    accepts a bare 'Z' natively from Python 3.11 onward, and this string
    comes from Calibre Desktop's own (possibly older) bundled Python, not
    this backend's — then normalized to naive UTC to match every other
    created_at in this table (datetime.utcnow(), also naive), so nothing
    downstream trips over comparing aware vs. naive datetimes. Returns None
    for anything missing/malformed."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _apply_calibre_annotations(db: Session, user_id: int, book_id: int, annotations: list):
    """
    Upserts highlights read from Calibre Desktop's own built-in viewer (see
    the plugin's book_snapshot.py::calibre_annotations_for_book) into the
    unified Highlight table, keyed on (book_id, annot_id) —
    Calibre's own annotation uuid — so re-running a sync updates an existing
    row instead of duplicating it every time. Never deletes: an annotation
    that disappears from Calibre (edited/removed there) is left alone here,
    same "never destructive" rule already used for device-sourced highlights
    in devices/annotations.py's push_device_annotations.
    """
    for annot in annotations or []:
        annot_id = annot.get("annot_id")
        if not annot_id:
            continue
        # Same "device/source is the source of truth for the real creation
        # date" fix as devices/annotations.py's push_device_annotations — applied on
        # both insert and update so a highlight synced late (or before this
        # fix existed) self-heals to its real date on its very next sync.
        hl_datetime = _parse_calibre_annotation_timestamp(annot.get("timestamp"))
        existing = (
            db.query(models.Highlight)
            .filter(
                models.Highlight.book_id == book_id,
                models.Highlight.annot_id == annot_id,
            )
            .first()
        )
        if existing:
            existing.text = annot.get("text") or existing.text
            existing.comment = annot.get("comment")
            existing.cfi_start = annot.get("cfi_start")
            existing.cfi_end = annot.get("cfi_end")
            if hl_datetime:
                existing.created_at = hl_datetime
        else:
            db.add(models.Highlight(
                user_id=user_id,
                book_id=book_id,
                text=annot.get("text") or "",
                comment=annot.get("comment"),
                cfi_start=annot.get("cfi_start"),
                cfi_end=annot.get("cfi_end"),
                annot_id=annot_id,
                source="calibre",
                **({"created_at": hl_datetime} if hl_datetime else {}),
            ))
    db.commit()


@router.get(
    "",
    responses={200: {"model": list[BibliotecaTrasferibile]}},
)
def list_transferable_libraries(
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user_flexible),
):
    """
    folder_name-aware library listing for the plugin: GET /api/kolibre/libraries
    (used by the web UI) is display-name-oriented and doesn't expose the
    on-disk folder_name that every other per-library endpoint (books,
    custom-columns, fulltext, this router) expects as its `library`/`folder`
    parameter — mirrors the same reasoning as devices/sync.py's
    /api/kolibre/devices/libraries (the KOReader-plugin equivalent).

    **Solo le sue** (8/11/2026). Questa elencava ogni biblioteca del
    server — nome, cartella e conto dei libri — a chiunque fosse
    autenticato, ed e' l'elenco da cui il plugin di Calibre Desktop sceglie
    quale scaricare. Ora passa dal registro dei permessi, come l'elenco del
    web. `biblioteche_visibili` le torna anche nell'ordine scelto in
    Impostazioni, che qui era quello degli `id`.
    """
    rows = permessi.biblioteche_visibili(db, current_user)
    result = []
    for row in rows:
        stats = _library_stats(row.folder_name)
        result.append({
            "name": row.name,
            "folder_name": row.folder_name,
            "fulltext_enabled": app_settings.is_fulltext_enabled(db, row.folder_name),
            **stats,
        })
    return result


@router.get(
    "/{folder}/manifest",
    responses={200: {"model": ManifestDiBiblioteca}},
)
def get_library_manifest(
    folder: str,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user_flexible),
):
    """
    Everything the plugin's download flow needs in one call: custom column
    definitions, every book's metadata/tags/custom values/format list (same
    shape /api/kolibre/books already returns per book), and whether a
    Kolibre full-text index exists for this library. Per-format file bytes
    and covers are still fetched individually via the existing
    /api/kolibre/books/{id}/download and /cover endpoints — this endpoint is
    just the plan, not the payload.

    **E solo di una biblioteca che si puo' leggere** (8/11/2026): prima
    bastava essere autenticati per farsi elencare titoli, autori, tag e
    colonne personalizzate di qualunque cartella del server. Vedi
    `esigi_biblioteca_leggibile` in api/libraries.py.
    """
    esigi_biblioteca_leggibile(db, current_user, folder)
    library_path = _require_library(folder)
    lib = CalibreLibrary(library_path)
    row = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == folder).first()
    display_name = row.name if row else folder

    fulltext_path = os.path.join(library_path, fulltext_index.FULLTEXT_DB_FILENAME)
    fulltext_available = os.path.exists(fulltext_path)

    books = []
    for b in lib.list_books():
        custom_values = {k: v for k, v in b.items() if k.startswith("#")}
        books.append({
            "id": b["id"],
            "title": b["title"],
            "author": b["author"],
            "series": b["series"],
            "series_index": b["series_index"],
            "tags": b["tags"],
            "formats": b["formats"],
            "size": b["size"],
            # Qui, e SOLO qui, resta "solo se c'e' davvero": questo manifest
            # serve al plugin Calibre per scaricare una biblioteca, e una
            # copertina costruita da noi finirebbe scritta dentro la
            # biblioteca Calibre locale come se fosse vera. Il ripiego visivo
            # vale per chi guarda, non per chi copia.
            "cover_url": f"/api/kolibre/books/{b['id']}/cover" if b["cover_path"] else None,
            # Needed by the Calibre plugin's "librerie accoppiate" diff
            # (pairing_diff.py): without this, the plugin has no way to
            # tell a book that changed server-side after the last sync from
            # one that didn't — lib.list_books() already carries it, this
            # explicit field list had just never been extended to include it.
            "last_modified": b["last_modified"],
            # Native rating/pubdate — like last_modified above, list_books()
            # already carries these, they just were never forwarded into the
            # manifest, so a download/update_local never had them to write
            # back into the local Calibre book.
            "rating": b["rating"],
            "pubdate": b["pubdate"],
            **custom_values,
        })

    return {
        "folder_name": folder,
        "display_name": display_name,
        "custom_columns": lib.list_custom_columns(),
        "fulltext": {
            "available": fulltext_available,
            "size_bytes": os.path.getsize(fulltext_path) if fulltext_available else 0,
        },
        "books": books,
        "total_books": len(books),
    }


@router.get("/{folder}/fulltext-db", response_class=FileResponse, responses={200: {"content": {"application/octet-stream": {}}}})
def download_library_fulltext_db(
    folder: str,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user_flexible),
):
    """L'indice del testo intero di una biblioteca, per il plugin di
    Calibre Desktop.

    Il controllo di lettura qui pesa piu' che altrove: questo file **e'** il
    testo dei libri, in forma cercabile. Fino all'8/11/2026 bastava essere
    autenticati per scaricarlo da qualunque biblioteca del server."""
    esigi_biblioteca_leggibile(db, current_user, folder)
    library_path = _require_library(folder)
    fulltext_path = os.path.join(library_path, fulltext_index.FULLTEXT_DB_FILENAME)
    if not os.path.exists(fulltext_path):
        raise HTTPException(status_code=404, detail="No full-text index for this library")
    # `media_type` esplicito: senza, Starlette lo indovina
    # dall'estensione, per un `.db` non trova niente e ripiega su
    # `text/plain` — cioe' un database SQLite annunciato come testo.
    return FileResponse(fulltext_path, filename=fulltext_index.FULLTEXT_DB_FILENAME,
                        media_type="application/octet-stream")


@router.post(
    "/{folder}/fulltext-db",
    responses={200: {"model": IndiceFulltextRicevuto}},
)
async def upload_library_fulltext_db(
    folder: str,
    request: Request,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user_flexible),
):
    """
    Raw-bytes upload (no multipart, same pattern as devices/backups_stats.py's
    /api/kolibre/devices/backup) of a fulltext.db previously downloaded from
    THIS server (or another Kolibre server) — accepted only after validating
    it's actually a SQLite db with the expected fts_meta table, so a
    malformed/foreign file can't silently replace a library's working index.
    """
    # Sostituire l'indice di ricerca e' una scrittura, e delle piu' pesanti:
    # rimpiazza in un colpo quello che la biblioteca sa cercare.
    esigi_biblioteca_scrivibile(db, current_user, folder)

    library_path = _require_library(folder)
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Empty request body")

    tmp_path = os.path.join(library_path, f".{fulltext_index.FULLTEXT_DB_FILENAME}.upload.tmp")
    with open(tmp_path, "wb") as f:
        f.write(body)

    try:
        conn = sqlite3.connect(tmp_path)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            forma = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.DatabaseError:
        os.remove(tmp_path)
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid SQLite database")

    if "fts_meta" not in tables:
        os.remove(tmp_path)
        raise HTTPException(status_code=400, detail="The uploaded database does not have the full-text schema Kolibre expects")
    # Un indice con i numeri dei libri di prima del cambio dell'id (quello
    # che costruisce il plugin di Calibre, coi numeri di Calibre) indica
    # altri libri: accettarlo e poi svuotarlo in silenzio alla prima
    # apertura (fulltext_index._connect) farebbe credere al plugin di aver
    # caricato qualcosa. Si rifiuta, e si dice che cosa fare.
    if forma < fulltext_index.ID_SCHEME:
        os.remove(tmp_path)
        raise HTTPException(
            status_code=409,
            detail=("This full-text index was built with the old book numbers (e.g. by the Calibre "
                    "plugin) and cannot be used since Kolibre 2.0 identifies books by their own id. "
                    "Nothing was replaced: rebuild the index on the server with «Reindex»."))

    final_path = os.path.join(library_path, fulltext_index.FULLTEXT_DB_FILENAME)
    os.replace(tmp_path, final_path)
    app_settings.set_fulltext_enabled(db, folder, True)

    log_message("info", "library-transfer", f"Full-text index uploaded for library '{folder}' ({len(body)} bytes)")
    return {"status": "ok", "bytes": len(body)}


@router.post(
    "/{folder}/books",
    responses={200: {"model": LibroCaricato}},
)
async def upload_library_book(
    folder: str,
    metadata: str = Form(...),
    # default=[] e non File(...): dal 23/11/2026 un libro puo' arrivare
    # SENZA formati — e' la scheda solo-record del plugin Calibre, vedi il
    # commento dentro la funzione.
    files: List[UploadFile] = File(default=[]),
    cover: Optional[UploadFile] = File(None),
    write_queue: CatalogWriter = Depends(get_write_queue),
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user_flexible),
):
    """
    Accepts one book (metadata + format files + optional cover) as a direct
    multipart upload — the missing piece for a remote client (the Calibre
    plugin) to push books into a server library. Unlike
    /api/kolibre/ingest/import-book, which only promotes a file the server's
    OWN filesystem watcher already staged from a local folder, this takes
    the file bytes directly in the request body, since the plugin's source
    library lives on a different machine entirely.

    identifiers/publisher/tags/series(name)/comments are all optional in
    `meta` and, when present, applied via their own write-queue ops
    (set_identifier/set_publisher/set_book_tags/set_book_series/set_comments)
    — these are relations, not plain `books` columns, so they can't just be
    folded into the `fields` dict below the way custom columns are (il
    numero nella serie viaggia con set_book_series: dalla 2.0 sta nel
    legame con la serie). This closes the same gap ingest.py's import flow still has (a
    plain local-folder import never had a remote-client identifiers problem
    to begin with, so it wasn't the reported bug, but it's the identical fix
    if/when that flow needs it too).
    """
    # I permessi PRIMA di qualunque cosa: prima di leggere i byte caricati e
    # prima di creare la riga del libro. Senza questo bastava una sessione
    # qualunque per scrivere in una biblioteca che non si puo' nemmeno vedere
    # (04/11/2026) — ed e' la strada da cui carica il plugin Calibre.
    esigi_biblioteca_scrivibile(db, current_user, folder)

    library_path = _require_library(folder)

    try:
        meta = json.loads(metadata)
    except ValueError:
        raise HTTPException(status_code=400, detail="The 'metadata' field is not valid JSON")

    title = (meta.get("title") or "").strip()
    author = (meta.get("author") or "Unknown Author").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    # ZERO file e' uno stato legittimo dal 23/11/2026 (per scelta: «il
    # plugin di Calibre deve poter inviare anche libri che sono solo
    # record»): un libro senza formati in Calibre e' una scheda
    # d'inventario, e qui diventa la stessa scheda — riga in `books`,
    # niente righe in `data`, metadati e copertina al loro posto.
    # Checked BEFORE insert_book, not after: this used to run only once
    # every upload_file had already been saved, so a request whose files all
    # lacked a recognizable extension still left an orphan `books` row
    # behind (insert_book already committed, nothing here ever rolled it
    # back or cleaned it up).
    if files and not any(os.path.splitext(f.filename or "")[1].lstrip(".") for f in files):
        raise HTTPException(status_code=400, detail="None of the uploaded files has a recognisable extension")
    # Il cancello dei formati (scelta del 23/11/2026): qui — upload
    # diretto in biblioteca, plugin Calibre compreso — un formato fuori
    # lista si RIFIUTA col motivo in chiaro, tutto il lotto insieme:
    # accettarne meta' lascerebbe un libro diverso da quello inviato.
    fuori_lista = sorted({
        (os.path.splitext(f.filename or "")[1].lstrip(".").upper() or "(none)")
        for f in files
        if os.path.splitext(f.filename or "")[1].lstrip(".")
        and not formato_ammesso(os.path.splitext(f.filename or "")[1].lstrip("."))
    })
    if fuori_lista:
        allowed = ", ".join(sorted(e.lstrip(".") for e in EBOOK_EXTENSIONS))
        raise HTTPException(
            status_code=400,
            detail=f"Formats not accepted: {', '.join(fuori_lista)}. Accepted formats: {allowed}",
        )

    insert_payload = {"title": title, "author": author}
    if meta.get("timestamp"):
        insert_payload["timestamp"] = meta["timestamp"]
    book_id = await write_queue.submit("insert_book", insert_payload, library_path)
    try:
        # Fermo per l'allineamento dei metadati nel file finche' il
        # caricamento non ha registrato le impronte (services/epub_aligner.py).
        with epub_aligner.holding(book_id):
            return await _completa_caricamento(
                folder, library_path, book_id, title, author, meta, files, cover,
                write_queue, db, current_user,
            )
    except Exception:
        # Da qui in poi il libro ESISTE gia' nel catalogo: qualunque cosa
        # vada storta lascerebbe una riga a meta' — senza percorso, quindi
        # senza file raggiungibili — che compare nell'elenco e non si apre.
        # E' successo davvero: un NameError in questa funzione (folder_name
        # invece di folder, introdotto il 22/09 e sopravvissuto perche'
        # nessuna prova copriva questo endpoint) faceva fallire ogni
        # caricamento dal plugin Calibre DOPO l'inserimento, lasciando in
        # catalogo un libro fantasma per ogni tentativo.
        #
        # Meglio niente che mezzo: il libro si toglie e l'errore sale, cosi'
        # il plugin lo riporta e si riprova su un catalogo pulito.
        log_message("error", "library_transfer",
                    f"Upload of '{title}' failed after the insert: removing book {book_id} left half-done")
        try:
            await write_queue.submit("delete_book", {"book_id": book_id}, library_path)
        except Exception as pulizia:
            log_message("error", "library_transfer",
                        f"Could not remove book {book_id} left half-done: {pulizia}")
        raise


async def _completa_caricamento(
    folder, library_path, book_id, title, author, meta, files, cover,
    write_queue, db, current_user,
):
    """Tutto quello che viene dopo l'inserimento della riga del libro.

    Sta in una funzione a parte solo per avere un punto in cui avvolgere
    l'intero seguito in un try: se qualcosa fallisce qui, il libro appena
    creato va tolto, o resta nel catalogo senza percorso e senza file."""
    # Cartella e nomi file nella forma di Calibre (vedi calibre_naming).
    target_dir_rel = calibre_naming.percorso_per_libro(book_id, title, author)
    target_dir_abs = os.path.join(library_path, target_dir_rel)
    os.makedirs(target_dir_abs, exist_ok=True)

    estensioni = [os.path.splitext(u.filename or "")[1].lstrip(".").upper() for u in files]
    nome_file = calibre_naming.construct_file_name(
        title, calibre_naming.autore_di_cartella(author),
        calibre_naming.lunghezza_estensione([e for e in estensioni if e]),
    )

    saved_formats = []
    format_paths: dict[str, str] = {}
    for uploaded in files:
        ext = os.path.splitext(uploaded.filename or "")[1].lstrip(".").upper()
        if not ext:
            continue
        # Un solo nome per tutti i formati dello stesso libro, come Calibre:
        # e' l'estensione a distinguerli.
        base_name = nome_file
        dest_path = os.path.join(target_dir_abs, f"{base_name}.{ext.lower()}")
        content = await uploaded.read()
        with open(dest_path, "wb") as out:
            out.write(content)
        await write_queue.submit(
            "add_format", {"book_id": book_id, "fmt": ext, "size_bytes": len(content), "name": base_name}, library_path
        )
        saved_formats.append(ext)
        format_paths[ext] = dest_path

    # Hash (device-pairing) + page count computed HERE, server-side, right
    # as each format lands on disk — same as ingest.py's local-folder import
    # already does. Before this, a book pushed by the Calibre plugin got
    # neither until the plugin's own post-batch full-LIBRARY passes
    # (recompute-hashes/recompute-pages) ran, which re-scan every book in
    # the library rather than just the one(s) just uploaded — real wasted
    # wall-clock time on every sync, which from the outside just looks like
    # a plugin stuck "waiting for the checksum".
    # Le impronte si calcolano DOPO che si e' finito di scrivere nei file,
    # e per questo tutto il blocco passa da `chiudi_i_formati`: fino al
    # 04/11/2026 qui l'ordine era invertito, e due libri su questo impianto
    # ne portavano ancora il segno. Dal 24/11/2026 il conteggio pagine non
    # si scrive piu' dentro il file: va solo nella colonna di Calibre.
    if format_paths:
        page_settings = app_settings.get_page_count_settings(db)
        preferred_fmt = page_counter.pick_preferred_format(list(format_paths.keys()))
        preferred_path = format_paths[preferred_fmt]
        pagine = page_counter.count_pages(
            preferred_path, preferred_fmt, page_settings["mode"], page_settings["words_per_page"], page_settings["chars_per_page"]
        )
        stats_service.registra_conteggio_testo(db, book_id, preferred_path, preferred_fmt)
        if pagine is not None:
            await write_queue.submit(
                "update_book", {"book_id": book_id, "fields": page_count_fields(pagine)}, library_path
            )
    try:
        book_hash_service.chiudi_i_formati(
            db, book_id, format_paths,
        )
    except Exception as e:
        log_message("warning", "library_transfer",
                    f"Closing the formats failed for book {book_id}: {e}")
    db.commit()

    # Il numero nella serie NON va qui ma con la serie (set_book_series,
    # sotto): dalla 2.0 sta nel legame libro-serie, e un update_book che
    # arriva prima del legame non ha dove scriverlo — il libro restava al
    # numero 1. In 1.7 stava in `books` e l'ordine non contava.
    fields = {"path": target_dir_rel}
    if meta.get("pubdate"):
        fields["pubdate"] = meta["pubdate"]
    for label, value in (meta.get("custom_values") or {}).items():
        key = label if label.startswith("#") else f"#{label}"
        fields[key] = value
    await write_queue.submit("update_book", {"book_id": book_id, "fields": fields}, library_path)

    identifiers = meta.get("identifiers")
    if isinstance(identifiers, dict) and identifiers:
        for id_type, value in identifiers.items():
            if id_type and value:
                await write_queue.submit(
                    "set_identifier", {"book_id": book_id, "id_type": id_type, "value": value}, library_path
                )
    if meta.get("publisher"):
        await write_queue.submit("set_publisher", {"book_id": book_id, "name": meta["publisher"]}, library_path)
    if meta.get("tags"):
        await write_queue.submit("set_book_tags", {"book_id": book_id, "tags": meta["tags"]}, library_path)
    if meta.get("series"):
        await write_queue.submit(
            "set_book_series",
            {"book_id": book_id, "series_name": meta["series"], "series_index": meta.get("series_index")},
            library_path,
        )
    if meta.get("comments"):
        await write_queue.submit("set_comments", {"book_id": book_id, "text": meta["comments"]}, library_path)
    if meta.get("rating"):
        await write_queue.submit("set_rating", {"book_id": book_id, "stars": meta["rating"]}, library_path)
    if meta.get("language"):
        await write_queue.submit("set_language", {"book_id": book_id, "lang_code": meta["language"]}, library_path)

    if cover is not None:
        cover_bytes = await cover.read()
        if cover_bytes:
            image_b64 = base64.b64encode(cover_bytes).decode("ascii")
            await write_queue.submit("set_cover", {"book_id": book_id, "image_b64": image_b64}, library_path)

    if meta.get("calibre_annotations"):
        _apply_calibre_annotations(db, current_user.id, book_id, meta["calibre_annotations"])

    author_stats_service.safe_mark_author_pages_dirty(db)
    author_ingest_hook.maybe_trigger_wiki_scrape(string_to_authors(author))
    # La qualita' e l'indice della ricerca nel testo, in coda, come per un
    # libro importato dall'ingest. Prima si conferma: la coda scrive su
    # app.db con una sua connessione.
    db.commit()
    rewrite_hooks.on_book_added(book_id, saved_formats)
    return {"status": "ok", "book_id": book_id, "formats": saved_formats}


@router.post(
    "/{folder}/books/{book_id}/copy-to",
    responses={200: {"model": LibroCaricato}, 409: {"model": LibroGiaPresente}},
)
async def copy_book_to_library(
    folder: str,
    book_id: int,
    payload: dict,
    write_queue: CatalogWriter = Depends(get_write_queue),
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user_flexible),
):
    """
    "Copia nella biblioteca" (context menu) — copies one book (`book_id` =
    `books.id`) into `payload['target_folder']`, optionally deleting the
    original afterward (`payload['delete_source']`, Calibre's "elimina
    dall'origine" variant). Both libraries live on THIS server, unlike
    upload_library_book above (built for a remote Calibre Desktop plugin) —
    so this reads/writes files directly on disk instead of going through
    HTTP multipart, and reuses CalibreLibrary.list_books()'s already-joined
    identifiers/publisher/tags/series/description rather than re-querying
    each relation by hand.

    Custom column values whose label doesn't exist as a column in the target
    library are silently dropped (same behavior CalibreLibrary.update_book
    already has for any unknown "#label" key) — copying across libraries
    with different custom-column setups is expected, not an error case. This
    is also why the page-count estimate needs no separate recomputation here:
    every Kolibre-managed library always has the "pages" custom column (see
    connection.py's bootstrap_library), so it rides along with the rest of
    the "#..." fields copied below. The book's fingerprint does NOT
    ride along that way (it's Kolibre's own app.db table, not a Calibre
    column) — computed explicitly below, same as every other book-add path.

    Dal cambio dell'id (migrazione 30) **l'origine e' la biblioteca del
    libro**: `folder` nell'indirizzo non sceglie il libro, e se non e' la sua
    si ignora (l'id decide, come in tutte le rotte dei libri).
    """
    # DUE biblioteche da controllare, e sono due permessi diversi: scrivere
    # nella destinazione e — se si chiede di eliminare l'originale — anche
    # nell'origine (altrimenti basta leggerla). La destinazione si legge dal
    # corpo, quindi il suo controllo sta piu' sotto, dopo la validazione.
    target_folder = (payload.get("target_folder") or "").strip()
    if not target_folder:
        raise HTTPException(status_code=400, detail="target_folder is required")
    try:
        return await copia_il_libro(db, write_queue, current_user, book_id, target_folder,
                                    bool(payload.get("delete_source")))
    except GiaNellaDestinazione as gia:
        gia_li = gia.gia_li
        stesso = ("file" if gia_li.get("same") != "chapters"
                  else "chapters (only the metadata in the file differ)")
        return JSONResponse(status_code=409, content={
            "detail": f"This book is already in the target library: '{gia_li['title']}' has the same {gia_li['format']} {stesso}",
            "code": "already_in_target",
            "existing_book_id": gia_li["book_id"],
            "existing_title": gia_li["title"],
            "format": gia_li["format"],
        })


class GiaNellaDestinazione(Exception):
    """La biblioteca d'arrivo ha gia' lo stesso file di uno dei formati, e
    si e' chiesta una copia (non uno spostamento, che invece accorpa): non
    si copia niente. `gia_li` e' quello che dice duplicates.gia_nella_biblioteca.
    Ogni rotta la risponde nella sua forma (409 in tutte e due)."""

    def __init__(self, gia_li: dict):
        super().__init__(gia_li.get("title"))
        self.gia_li = gia_li


async def copia_il_libro(db: Session, write_queue, current_user, book_id: int, target_folder: str,
                         delete_source: bool) -> dict:
    """
    Copia (o sposta, con `delete_source`) un libro in un'altra biblioteca
    dello stesso server: il lavoro di `copy_book_to_library`, comune alla
    rotta vecchia e a `POST /api/v1/books/{book_id}/copy` e `/move`
    (api/books_v1_actions.py). Controlla i permessi: scrivere nella
    destinazione, e leggere il libro (scriverlo, per uno spostamento).
    Solleva `GiaNellaDestinazione` se la copia troverebbe lo stesso file
    gia' nella destinazione. Torna `{"status", "book_id", "formats"}`, e per
    un accorpamento anche `merged`, `existing_title`, `notes_migrated`.
    """
    target_path = _require_library(target_folder)
    # Il permesso che conta di piu': scrivere nella DESTINAZIONE. Il nome
    # della biblioteca di destinazione arriva nel corpo della richiesta, non
    # nell'indirizzo — quindi va prima validato. Prima di guardare il libro:
    # chi non puo' scrivere nella destinazione riceve il 403 col motivo, che
    # il libro ci sia o no.
    esigi_biblioteca_scrivibile(db, current_user, target_folder)
    if delete_source:
        folder = esigi_libro_scrivibile(db, current_user, book_id)
    else:
        folder = esigi_libro_leggibile(db, current_user, book_id)
    source_path = _require_library(folder)
    if target_folder == folder:
        raise ApiError(400, "same_library", "The target library must differ from the source",
                       {"library_slug": folder})

    source_lib = CalibreLibrary(source_path)
    book = next((b for b in source_lib.list_books() if b["id"] == book_id), None)
    if not book:
        raise ApiError(404, "book_not_found", "Book not found in the source library", {"book_id": book_id})

    title = book["title"]
    author = book["author"] or "Unknown Author"

    # I doppioni (26/11/2026): se la destinazione ha gia' lo stesso file per
    # uno dei formati, non si copia niente — e con «elimina dall'origine»
    # fino al 30/11 non si eliminava niente (ora si accorpa, vedi sotto). 409
    # e non 200 di proposito: un
    # client che non conosce questo caso lo vede come un rifiuto (col detail
    # leggibile), non come una copia riuscita che non c'e'. Il criterio sta
    # in duplicates.gia_nella_biblioteca.
    #
    # «Stesso file» vuol dire byte per byte (01/12/2026): il ramo
    # «stessi capitoli» di gia_nella_biblioteca e' spento
    # (duplicates.SAME_BOOK_BY_CHAPTERS, domanda D2).
    #
    # **«Copia ed elimina» verso una destinazione che il libro lo ha gia'**
    # (regola del 30/11/2026, F5): non si copia, si toglie solo
    # l'originale — ma toglierlo vuol dire ACCORPARLO sul libro che resta,
    # come l'accorpamento dei doppioni (duplicates.accorpa): note, letture,
    # posizioni e impronte passano al libro della destinazione, mai una
    # cancellazione secca. I formati che solo l'origine ha (un PDF in piu')
    # prima si aggiungono al libro che resta (01/12/2026, D1: prima
    # si rispondeva 409 e non si eliminava niente).
    file_origine = {fmt: source_lib.get_format_file_path(book_id, fmt) for fmt in book["formats"]}
    gia_li = duplicates.gia_nella_biblioteca(db, target_folder, file_origine)
    if gia_li and delete_source:
        target_lib = CalibreLibrary(target_path)
        mancanti = sorted(
            fmt for fmt, percorso in file_origine.items()
            if percorso and not target_lib.get_format_file_path(gia_li["book_id"], fmt)
        )
        aggiunti = []
        if mancanti:
            aggiunti = await _aggiungi_i_formati_mancanti(
                db, write_queue, target_lib, target_path, target_folder, gia_li["book_id"],
                {fmt: file_origine[fmt] for fmt in mancanti})
        return await _accorpa_sul_libro_gia_presente(
            db, write_queue, folder, source_path, book_id, title, target_folder, gia_li, aggiunti)
    if gia_li:
        log_message(
            "info", "library-transfer",
            f"Copy of book '{title}' from '{folder}' to '{target_folder}' skipped: "
            f"the same {gia_li['format']} file is already there (book {gia_li['book_id']})",
        )
        raise GiaNellaDestinazione(gia_li)

    new_book_id = await write_queue.submit("insert_book", {"title": title, "author": author}, target_path)
    # Fermo per l'allineamento dei metadati nel file finche' la copia non e'
    # finita (services/epub_aligner.py). Se qualcosa qui sotto solleva, la
    # presa scade da sola.
    epub_aligner.hold(new_book_id)
    # Come sopra: cartella e nomi nella forma di Calibre. L'id e' quello
    # NUOVO, della biblioteca di destinazione.
    target_dir_rel = calibre_naming.percorso_per_libro(new_book_id, title, author)
    target_dir_abs = os.path.join(target_path, target_dir_rel)
    os.makedirs(target_dir_abs, exist_ok=True)
    nome_file = calibre_naming.construct_file_name(
        title, calibre_naming.autore_di_cartella(author),
        calibre_naming.lunghezza_estensione(book["formats"]),
    )

    saved_formats = []
    percorsi_copiati = {}
    for fmt in book["formats"]:
        src_file = source_lib.get_format_file_path(book_id, fmt)
        if not src_file:
            continue
        base_name = nome_file
        dest_file = os.path.join(target_dir_abs, f"{base_name}.{fmt.lower()}")
        shutil.copyfile(src_file, dest_file)
        await write_queue.submit(
            "add_format",
            {"book_id": new_book_id, "fmt": fmt, "size_bytes": os.path.getsize(dest_file), "name": base_name},
            target_path,
        )
        percorsi_copiati[fmt] = dest_file
        saved_formats.append(fmt)
    # Le impronte dei file copiati, come stanno: ci si passa perche' la
    # regola sull'ordine stia in un posto solo.
    book_hash_service.chiudi_i_formati(db, new_book_id, percorsi_copiati)
    db.commit()

    # Il numero nella serie va con la serie, come nel caricamento sopra.
    fields = {"path": target_dir_rel}
    for key, value in book.items():
        if key.startswith("#"):
            fields[key] = value
    await write_queue.submit("update_book", {"book_id": new_book_id, "fields": fields}, target_path)

    if book.get("identifiers"):
        for id_type, value in book["identifiers"].items():
            await write_queue.submit(
                "set_identifier", {"book_id": new_book_id, "id_type": id_type, "value": value}, target_path
            )
    if book.get("publisher"):
        await write_queue.submit("set_publisher", {"book_id": new_book_id, "name": book["publisher"]}, target_path)
    if book.get("tags"):
        await write_queue.submit("set_book_tags", {"book_id": new_book_id, "tags": book["tags"]}, target_path)
    if book.get("series"):
        await write_queue.submit(
            "set_book_series",
            {"book_id": new_book_id, "series_name": book["series"], "series_index": book.get("series_index")},
            target_path,
        )
    if book.get("description"):
        await write_queue.submit("set_comments", {"book_id": new_book_id, "text": book["description"]}, target_path)

    cover_src = book.get("cover_path")
    if cover_src and os.path.exists(cover_src):
        with open(cover_src, "rb") as f:
            image_b64 = base64.b64encode(f.read()).decode("ascii")
        await write_queue.submit("set_cover", {"book_id": new_book_id, "image_b64": image_b64}, target_path)

    await _copia_il_resto(db, write_queue, source_lib, target_path, book_id, new_book_id, percorsi_copiati)

    if delete_source:
        # "Copia ed elimina l'originale" is a MOVE, so the reading history
        # moves with the book instead of being orphaned on an id that no
        # longer resolves — which is what used to happen: progress, sessions
        # and highlights stayed pinned to the source library forever, and no
        # device was ever told to drop its copy. See book_records.
        #
        # Prima si sposta, poi si elimina (F3, C1): le impronte del libro di
        # partenza se ne vanno in cascata col libro, e release_book le deve
        # ancora passare al libro di arrivo. Si conferma prima della coda,
        # che scrive in app.db da un'altra connessione.
        book_records.release_book(db, book_id, migrate_to=new_book_id)
        db.commit()
        # Nel cestino, non cancellato (D5, tappa 0 del piano API): per 30
        # giorni l'originale si recupera dal cestino della biblioteca di
        # partenza, coi suoi file.
        _nel_cestino(db, folder, book_id)

    author_stats_service.safe_mark_author_pages_dirty(db)
    author_ingest_hook.maybe_trigger_wiki_scrape(string_to_authors(author))
    log_message(
        "info", "library-transfer",
        f"Copied book '{title}' from '{folder}' to '{target_folder}'" + (" (source moved to the trash)" if delete_source else ""),
    )
    epub_aligner.release(new_book_id)
    return {"status": "ok", "book_id": new_book_id, "formats": saved_formats}


def _nel_cestino(db: Session, folder: str, book_id: int) -> None:
    """
    L'originale di uno spostamento va nel cestino dei libri (D5, tappa 0 del
    piano API), come un libro eliminato dalla sua scheda
    (api/books.delete_book): niente cancellazione dura, e per 30 giorni si
    recupera. Note, letture, posizioni e copie sui lettori sono gia' passate
    al libro che resta (`release_book(migrate_to)` o `duplicates.accorpa`).
    """
    book_trash.move_to_trash(db, book_id)
    db.commit()
    # La ricerca dei doppioni conservata non deve piu' proporre un libro che
    # non si vede.
    duplicates.togli_libri(db, folder, [book_id])


async def _copia_il_resto(db: Session, write_queue, source_lib, target_path: str,
                          book_id: int, new_book_id: int, percorsi_copiati: dict) -> None:
    """
    Quello che la copia fra biblioteche perdeva (tappa 0 del piano API,
    punto 3, e D5): la data di pubblicazione, tutte le lingue, la
    valutazione, e i dati ricavati dal file (`BookTextStats`, i caratteri e
    le parole; `QualitaLibro`, la qualita' dell'EPUB). I file sono copie
    byte per byte, quindi i dati ricavati valgono uguali: rifarli costerebbe
    un'analisi intera per lo stesso risultato.

    La data e la valutazione si leggono come le tiene il catalogo (la
    valutazione in 0-10, senza arrotondare alle stelle intere).
    """
    from ..catalog.models import LiveBook
    riga = db.query(LiveBook.pubdate, LiveBook.rating).filter(LiveBook.id == book_id).first()
    if riga is not None and riga.pubdate:
        await write_queue.submit("update_book", {"book_id": new_book_id,
                                                 "fields": {"pubdate": giorno(riga.pubdate)}},
                                 target_path)
    if riga is not None and riga.rating:
        await write_queue.submit("set_rating", {"book_id": new_book_id, "stars": riga.rating / 2},
                                 target_path)
    lingue = (source_lib.get_file_metadata(book_id) or {}).get("languages") or []
    if lingue:
        await write_queue.submit("set_languages", {"book_id": new_book_id, "lang_codes": lingue},
                                 target_path)

    testo = db.query(models.BookTextStats).filter(models.BookTextStats.book_id == book_id).first()
    if testo is not None and not db.query(models.BookTextStats).filter(
            models.BookTextStats.book_id == new_book_id).first():
        db.add(models.BookTextStats(book_id=new_book_id, chars=testo.chars, words=testo.words,
                                    computed_at=testo.computed_at))
    qualita = db.query(models.QualitaLibro).filter(models.QualitaLibro.book_id == book_id).first()
    if qualita is not None and not db.query(models.QualitaLibro).filter(
            models.QualitaLibro.book_id == new_book_id).first():
        copia = models.QualitaLibro(
            book_id=new_book_id, stato=qualita.stato, punteggio=qualita.punteggio,
            pronto=qualita.pronto, versione=qualita.versione, analizzato_il=qualita.analizzato_il,
            formato=qualita.formato, file_byte=qualita.file_byte, risultato=qualita.risultato,
            errore=qualita.errore)
        # L'istante del file e' quello della copia: e' con questo che la
        # misura della qualita' riconosce un file gia' misurato.
        percorso = percorsi_copiati.get((qualita.formato or "").upper())
        copia.file_mtime = os.path.getmtime(percorso) if percorso and os.path.exists(percorso) else None
        db.add(copia)
    db.commit()


async def _aggiungi_i_formati_mancanti(db, write_queue, target_lib, target_path, target_folder,
                                      existing_id, file_per_formato) -> list:
    """
    D1 (01/12/2026): prima di accorpare l'originale sul libro che la
    destinazione ha gia', i formati che solo l'originale ha si copiano nel
    libro che resta, nella sua cartella e col nome dei suoi file (la forma
    di Calibre), poi se ne registrano le impronte. Il libro si tiene fermo
    per l'allineamento finche' le impronte non sono registrate, come in ogni
    creazione (services/epub_aligner.py). Torna i formati aggiunti.
    """
    esistenti = target_lib.get_formats(existing_id)
    un_file = next((target_lib.get_format_file_path(existing_id, f["format"]) for f in esistenti
                    if target_lib.get_format_file_path(existing_id, f["format"])), None)
    if not un_file:
        raise ApiError(409, "target_book_has_no_file", "The book in the target library has no file to sit next to")
    cartella = os.path.dirname(un_file)
    nome = esistenti[0]["name"]
    copiati = {}
    with epub_aligner.holding(existing_id):
        for fmt, sorgente in file_per_formato.items():
            dest = os.path.join(cartella, f"{nome}.{fmt.lower()}")
            shutil.copyfile(sorgente, dest)
            await write_queue.submit(
                "add_format",
                {"book_id": existing_id, "fmt": fmt, "size_bytes": os.path.getsize(dest), "name": nome},
                target_path,
            )
            copiati[fmt] = dest
        book_hash_service.chiudi_i_formati(db, existing_id, copiati)
        db.commit()
    return sorted(copiati)


async def _accorpa_sul_libro_gia_presente(db, write_queue, folder, source_path, book_id, title,
                                          target_folder, gia_li, aggiunti=()):
    """
    «Copia ed elimina» quando la destinazione ha gia' il libro (vedi il
    commento in copy_book_to_library): niente copia, l'originale si accorpa
    sul libro che c'e' e poi si toglie dal catalogo. Lo stesso ordine di
    api/interventions.accorpa_doppioni: prima si sposta cio' che era
    attaccato al libro, si conferma, poi lo si cancella (la conferma va
    prima perche' il catalogo sta nello stesso file, vedi sotto).

    Risponde 200 con l'id del libro della DESTINAZIONE (quello che resta),
    `formats` = i formati aggiunti a quel libro (vuoto se li aveva tutti),
    `merged: true` e quante note sono passate.
    """
    existing_id = gia_li["book_id"]
    note = duplicates.accorpa(db, existing_id, book_id)["note_migrate"]
    # Si CONFERMA prima di chiedere la cancellazione al catalogo. Con il
    # catalogo in app.db (Kolibre 2.0) la coda scrive nello STESSO file della
    # sessione, da un'altra connessione: con le scritture di `accorpa` ancora
    # aperte, la cancellazione aspetterebbe il lucchetto tenuto da questa
    # richiesta, che aspetta lei («database is locked»). L'ordine resta
    # quello giusto: prima si sposta cio' che era attaccato al libro, poi lo
    # si toglie. Se la cancellazione poi fallisce, il libro resta col suo
    # doppione gia' accorpato: si vede, e si riprova.
    db.commit()
    # Nel cestino anche qui, non cancellato (D5, sezione 0 del piano API,
    # punto 4): come nello spostamento normale.
    _nel_cestino(db, folder, book_id)
    author_stats_service.safe_mark_author_pages_dirty(db)
    log_message(
        "info", "library-transfer",
        f"Moved book '{title}' from '{folder}' to '{target_folder}': already there as book {existing_id} "
        f"(same {gia_li['format']} {gia_li.get('same') or 'file'}), merged into it ({note} notes migrated"
        + (f"; added {', '.join(aggiunti)}" if aggiunti else "") + ")",
    )
    return {"status": "ok", "book_id": existing_id, "formats": list(aggiunti), "merged": True,
            "existing_title": gia_li["title"], "notes_migrated": note}
