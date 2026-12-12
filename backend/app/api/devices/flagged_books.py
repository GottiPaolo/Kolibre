"""
I libri del dispositivo da riconoscere: la scansione e l'identificazione.

Il mestiere: un file che sta sul lettore ma che il server non sa legare a
un libro della biblioteca. Il lettore chiede al server di riconoscerlo
(per impronta, per contenuto, per titolo) e, se il server lo riconosce,
l'impronta del file diventa un'impronta del libro.
(Trasloco del 20/11/2026: prima era tutto in api/devices.py.)

Le rotte del plugin (token di dispositivo, su sync_router):
* POST /api/kolibre/devices/scan-unmatched — "Inizializza libreria": la
  scansione completa dei file non ancora gestiti, che riconcilia anche le
  vecchie segnalazioni rimaste orfane di un rescan;
* POST .../identify-file — l'identificazione per CONTENUTO: il plugin non
  sa aprire uno zip/EPUB, quindi manda il file e lo apre il server;
* POST .../books/upload — un libro del lettore mandato in biblioteca.

**I «da rivedere» non ci sono piu'** (tappa 4 del piano API, 12/12/2026).
Fino a quel giorno il lettore segnalava qui i file irrisolti (POST
.../flagged-books) e il sito li mostrava nella pagina «Da rivedere» del
lettore (GET/DELETE /api/devices/{id}/flagged-books, .../action,
.../bulk-action), dove l'utente decideva: accoppia, elimina, elimina e
reinvia. Nessun plugin dalla 1.0.0 in su segnalava piu' niente (la
chiamata e' sparita con la 0.34.0) e la tabella `device_flagged_books` era
vuota sul server vero: le sei rotte sono state tolte, e la tabella col suo
modello se n'e' andata con la migrazione 38 (tappa 4b). L'handshake
vecchio manda ancora `file_actions` (sempre vuota) e `sync/file-actions/ack`
risponde ancora, finche' i plugin fino alla 1.0.14 li usano.

**Il libro e' `books.id`** (cambio dell'id, D5, 03/12/2026).
"""

import os
import tempfile

from typing import Optional, Union

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ... import config, models, database, auth, schemas
from ...calibre.write_queue import CatalogWriter
from ...deps import get_write_queue
from ...services import ingest_folders, koreader_hash, permessi
from ...services.library_scanner import EBOOK_EXTENSIONS
from ...services.watcher import stage_ingest_file

from ...logging_utils import log_message
from ...calibre.library import CalibreLibrary
from ...services import book_hash_service, book_records, book_trash, fingerprints, stats_purges, text_fingerprint
from ...schemas_risposte import (
    FileIdentificato, LibroMandatoDalDispositivo, FileNonIdentificato,
    ScansioneDeiNonAccoppiati,
)

from ._shared import sync_router


@sync_router.post(
    "/scan-unmatched",
    responses={200: {"model": ScansioneDeiNonAccoppiati}},
)
def scan_unmatched_books(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    "Inizializza libreria" (cerca libri non accoppiati) — a device-initiated,
    on-demand reconciliation pass, separate from the routine /sync handshake
    on purpose: unlike managed_books adoption (silent, always-on), here the
    plugin wants to know exactly which hashes DIDN'T resolve, so it can offer
    the user a fuzzy title/author mapping for those specifically. Body:
    {items: [{hash, format, path}]}. Returns matched (candidates identified
    per hash, ready to adopt into the manifest exactly like a routine
    managed_books report — a list rather than a single pick, since the exact
    same file can legitimately be hashed under more than one library, and
    the plugin must let the user choose rather than guessing) and unmatched
    (untouched, for client-side fuzzy matching against /catalog).

    Also reconciles "Da rivedere" against this fresh full-library scan
    (root-cause fix, 2026-09-12): report_flagged_book only ever
    adds/refreshes a row for a file still unresolved on some past scan —
    nothing ever told the server "this file is fine now, drop it", so a
    later rescan that finally resolves a book (or a file removed from the
    device entirely) left its old flagged row behind forever, confirmed
    against production data (81 of 151 rows for one device predated its
    latest rescan by weeks). `items` here IS always the device's full,
    not-yet-managed local library (see _runLibraryInit: `candidates` comes
    from walking the whole books_dir, never a partial/incremental set), so
    any existing DeviceFlaggedBook row for this device whose local_path
    isn't in THIS payload is provably stale — deleted here, before this
    scan gets the chance to re-flag whatever's genuinely still unresolved.
    Rows with a pending_action (delete/delete_and_resend queued from the web UI,
    not yet applied by the device) are left alone on purpose — that is a
    separate, still-pending decision, not something a rescan should ever
    silently discard.
    """
    items = payload.get("items", [])

    matched, unmatched, ignored = [], [], []
    # **Un libro eliminato non rinasce dal lettore** (F1, 30/11/2026).
    # Il lettore che ha ancora il file di un libro eliminato dalla
    # biblioteca (la rimozione arriva alla sua Sync, o la sua regola dice
    # «mai») lo troverebbe qui fra i non riconosciuti, e «Initialize
    # library» proporrebbe di mandarlo al server: il libro tornerebbe in
    # biblioteca come nuovo. Le impronte dei libri eliminati vanno in
    # `ignored`, che il plugin non propone; un plugin che non conosce la
    # lista semplicemente non le vede. Chi lo rivuole davvero lo reimporta
    # dalla pagina Ingest, e da li' l'impronta torna buona.
    #
    # Dal 01/12/2026 (D3) vale finche' la rimozione forzata non e' arrivata
    # a QUESTO lettore (stats_purges.protected_hashes): dopo, quel file e'
    # un libro nuovo come un altro.
    deleted = stats_purges.protected_hashes(
        db, current_device.id, {i.get("hash") for i in items if i.get("hash")}) if items else {}
    for item in items:
        file_hash = item.get("hash")
        if not file_hash:
            continue
        # **Qui l'impronta non e' un ripiego: e' l'unico strumento possibile.**
        # Questi sono i file che stanno sul dispositivo e che Kolibre non ha
        # consegnato — nessuna identita' condivisa esiste, per definizione, e
        # confrontare i contenuti e' l'unico modo di capire se quel file e' un
        # libro che in biblioteca c'e' gia'. E' il motivo per cui il confronto
        # per impronta resta, dopo che tutto il resto e' passato all'identita'
        # (vedi book_hash_service.resolve_from_item).
        hits = book_hash_service.resolve_book_matches(db, file_hash, device_id=current_device.id)
        # Dalla 2.0 ogni corrispondenza e' di un libro che c'e' (chiavi
        # esterne): una qualunque vince sull'eliminato.
        if file_hash in deleted and not hits:
            ignored.append({"hash": file_hash, "path": item.get("path"),
                            "format": item.get("format"), "reason": "deleted_from_library",
                            "title": deleted[file_hash]})
            continue
        # Il cestino dei libri (D10): un file di un libro nel cestino non si
        # propone come nuovo; si ripristina dal cestino.
        nel_cestino = book_trash.trashed_titles(db, [h.book_id for h in hits])
        if hits and all(h.book_id in nel_cestino for h in hits):
            ignored.append({"hash": file_hash, "path": item.get("path"),
                            "format": item.get("format"), "reason": "in_trash",
                            "title": nel_cestino[hits[0].book_id]})
            continue
        hits = [h for h in hits if h.book_id not in nel_cestino]
        if not hits:
            unmatched.append(item)
            continue
        candidates = []
        for hit in hits:
            cartella = book_records.library_of(db, hit.book_id)
            if cartella is None:
                continue
            lib = CalibreLibrary(config.library_path(cartella))
            book = lib.get_book(hit.book_id)
            candidates.append({
                "library": cartella,
                "calibre_book_id": hit.book_id,
                "title": book.get("title") if book else None,
                "author": lib.get_book_author(hit.book_id),
            })
        matched.append({
            "hash": file_hash,
            "path": item.get("path"),
            "format": item.get("format") or hits[0].format,
            "candidates": candidates,
        })
    return {"matched": matched, "unmatched": unmatched, "ignored": ignored}


def _nome_dal_lettore(filename: str) -> str:
    """
    Il nome di un file mandato dal lettore, o un 400.

    Il nome e' quello del libro sul lettore, spazi e accenti compresi. Il
    controllo dei backup (`_SAFE_BACKUP_FILENAME`, solo lettere, cifre e
    `_.-`) qui rifiutava quasi ogni titolo vero: fino al 24/11/2026
    `/identify-file` rispondeva «Invalid file name» a ogni file con uno
    spazio nel nome, e il riaccoppiamento delle note orfane per contenuto
    falliva in silenzio. Si guarda solo quello che e' pericoloso: un
    percorso invece di un nome, un file nascosto, un nome vuoto o troppo
    lungo.
    """
    nome = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if (not nome or nome != filename or nome.startswith(".") or "\x00" in nome
            or len(nome.encode("utf-8")) > 255):
        raise HTTPException(status_code=400, detail="Invalid file name")
    return nome


@sync_router.post(
    "/identify-file",
    responses={200: {"model": Union[FileIdentificato, FileNonIdentificato]}},
)
async def identify_device_file(
    request: Request,
    filename: str,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    Content-level identity for a device file the plugin couldn't otherwise
    place — see text_fingerprint.py's own docstring for why: the filename
    guess (_guessTitleFromPath/_guessAuthorFromPath, used by
    _findProbableCatalogMatches's fuzzy search) is fragile to naming
    conventions (Calibre title_sort, folder layout, ...), and the byte hash
    (the live fingerprint's file_hash) only matches a file byte-identical to the server's
    own copy. KOReader's Lua environment has no way to read inside a
    zip/EPUB itself (confirmed: no zip library exists in this plugin or
    anywhere reusable in it), so the device uploads the raw file here —
    same raw-body convention as upload_device_backup — and the SERVER (which
    already has zip/OPF-parsing code for the TOC editor and page counter)
    computes the fingerprint and looks it up.

    Searches the live fingerprints across every library (mirrors _findProbableCatalogMatches'
    own "search every library the device can see" behavior), not just one —
    the device doesn't know in advance which library the match is in.
    """
    filename = _nome_dal_lettore(filename)
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in text_fingerprint.SUPPORTED_FINGERPRINT_FORMATS:
        return {"matched": False, "reason": "unsupported_format"}

    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Empty request body")

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=f".{ext}", delete=False) as tmp:
            tmp.write(body)
            tmp_path = tmp.name

        fingerprint = text_fingerprint.compute_fingerprint(tmp_path, ext)
        if not fingerprint:
            return {"matched": False, "reason": "extraction_failed"}

        match = fingerprints.first_live_by_content(db, fingerprint)
        if not match:
            return {"matched": False, "reason": "no_match"}

        cartella = book_records.library_of(db, match.book_id)
        if cartella is None:
            return {"matched": False, "reason": "no_match"}
        lib = CalibreLibrary(config.library_path(cartella))
        book = lib.get_book(match.book_id)
        if not book:
            return {"matched": False, "reason": "no_match"}

        return {
            "matched": True,
            "id": match.book_id,
            "library": cartella,
            "calibre_book_id": match.book_id,
            "title": book.get("title"),
            "author": lib.get_book_author(match.book_id),
            "formats": [f["format"] for f in lib.get_formats(match.book_id)],
        }
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


@sync_router.post(
    "/books/upload",
    responses={200: {"model": LibroMandatoDalDispositivo}},
)
async def upload_unpaired_device_book(
    request: Request,
    filename: str,
    library: Optional[str] = None,
    path: Optional[str] = None,
    db: Session = Depends(database.get_db),
    write_queue: CatalogWriter = Depends(get_write_queue),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    «Manda al server questo file esatto»: la seconda meta' di «Initialize
    library» (piano 1.0.0, approvato il 24/11/2026).

    **Da zero.** Sul lettore ci sono libri che nessuna impronta riconosce:
    copiati a mano prima di Kolibre, o arrivati da un altro programma. Fino
    alla 0.33.0 il plugin li cercava nel catalogo per titolo e autore e, se
    trovava qualcosa di simile, proponeva di SOVRASCRIVERE il file del lettore
    con quello del server. La regola: «il server deve essere la parte di smanetto,
    non il device». Adesso il file del lettore e' quello buono: viene qui tale
    e quale, entra in biblioteca come un libro nuovo, e da questo momento e'
    accoppiato al lettore. I quasi doppioni che ne nascono sono un problema
    del server, da trattare dopo.

    **Lo stesso giro dell'ingest**, non uno parallelo: il file si salva nella
    cartella di ingest di chi possiede il lettore, `stage_ingest_file` ne
    legge i metadati, e `import_book_from_ingest` lo porta in biblioteca —
    copertina, pagine, qualita', impronta. Il file arriva in biblioteca
    **identico byte per byte** (`shutil.copy2`, e dal 24/11 il server non
    riscrive piu' gli EPUB), quindi l'impronta che il server registra e'
    quella che il lettore ha in mano.

    **Mai due volte lo stesso file.** Se l'impronta e' gia' in una
    biblioteca visibile (un secondo giro dello stesso comando, o il file
    accoppiato nel frattempo), non si importa niente: si accoppia quello
    che c'e' e si dice `gia_presente`.

    `library` e' la cartella della biblioteca (quella di `/libraries`), e ci
    vuole il permesso di modificarla. Se manca, va bene solo quando chi
    possiede il lettore ne puo' modificare una sola.
    """
    from ..ingest import (
        MAX_UPLOAD_SIZE_BYTES, _open_ingest_destination, import_book_from_ingest,
    )
    from .sync import report_book_delivered

    nome = _nome_dal_lettore(filename)
    ext = os.path.splitext(nome)[1].lower()
    if ext not in EBOOK_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Format '{ext or '(none)'}' is not accepted")

    proprietario = db.query(models.User).filter(models.User.id == current_device.user_id).first()
    if not proprietario:
        raise HTTPException(status_code=403, detail="This device has no owner")
    modificabili = [b for b in permessi.biblioteche_visibili(db, proprietario)
                    if permessi.puo_modificare(db, proprietario, b)]
    if library:
        scelta = next((b for b in modificabili if b.folder_name == library), None)
        if scelta is None:
            raise HTTPException(status_code=403, detail="You cannot add books to this library")
    elif len(modificabili) == 1:
        scelta = modificabili[0]
    else:
        raise HTTPException(status_code=400, detail="Choose the library to add the book to")

    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Empty request body")
    if len(body) > MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(status_code=413, detail="File is too large")

    # L'impronta, prima di tutto: se il file c'e' gia', non si importa.
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        tmp.write(body)
        tmp_path = tmp.name
    try:
        impronta = koreader_hash.partial_md5(tmp_path)
    finally:
        os.remove(tmp_path)
    visibili = {b.folder_name for b in permessi.biblioteche_visibili(db, proprietario)}
    trovate = book_hash_service.resolve_book_matches(db, impronta) if impronta else []
    cartelle = book_records.libraries_of(db, [m.book_id for m in trovate])
    gia = [m for m in trovate if cartelle.get(m.book_id) in visibili]

    # Il file di un libro eliminato dalla biblioteca non rientra da qui (F1:
    # vedi scan_unmatched_books). 409 col motivo: il plugin lo conta fra i
    # non mandati. Chi lo rivuole lo reimporta dalla pagina Ingest.
    # Dal 01/12/2026 (D3) solo finche' la rimozione forzata non e' arrivata
    # a questo lettore (stats_purges.protected_hashes).
    if impronta and not gia:
        # Il cestino dei libri (D10): il file di un libro nel cestino di una
        # biblioteca che questa persona vede risponde «e' nel cestino».
        nel_cestino = book_trash.trashed_titles(db, [m.book_id for m in trovate])
        cartelle_cestino = book_records.libraries_of(db, list(nel_cestino), anche_nel_cestino=True)
        for book_id, titolo in nel_cestino.items():
            if cartelle_cestino.get(book_id) in visibili:
                raise HTTPException(status_code=409, detail=book_trash.IN_TRASH_DETAIL.format(
                    title=f" ('{titolo}')" if titolo else ""))
        eliminato = stats_purges.protected_hashes(db, current_device.id, {impronta})
        if impronta in eliminato:
            titolo = f" ('{eliminato[impronta]}')" if eliminato[impronta] else ""
            raise HTTPException(status_code=409, detail=(
                f"This file belongs to a book that was deleted from the library{titolo}: "
                "it is not added again from a device. Import it from the Ingest page if you want it back."))

    if gia:
        m = gia[0]
        libreria, book_id, fmt = cartelle[m.book_id], m.book_id, (m.format or ext.lstrip(".")).upper()
        gia_presente = True
    else:
        os.makedirs(config.INGEST_DIR, exist_ok=True)
        cartella = ingest_folders.ensure_user_folder(proprietario.id, proprietario.username)
        out_handle, dest_path = _open_ingest_destination(cartella, os.path.basename(filename))
        with out_handle:
            out_handle.write(body)
        stage_ingest_file(db, dest_path)
        item = db.query(models.IngestedBook).filter(
            models.IngestedBook.file_path == os.path.abspath(dest_path)).first()
        if item is None:
            if os.path.exists(dest_path):
                os.remove(dest_path)
            raise HTTPException(status_code=500, detail="The file could not be staged")
        esito = await import_book_from_ingest(
            schemas.IngestImportRequest(id=item.id, library=scelta.folder_name),
            db=db, write_queue=write_queue, current_user=proprietario)
        libreria, book_id, fmt = scelta.folder_name, esito["book_id"], ext.lstrip(".").upper()
        gia_presente = False

    report_book_delivered(
        {"calibre_book_id": book_id, "library": libreria, "format": fmt,
         "path": path, "hash": impronta},
        db=db, current_device=current_device)

    lib = CalibreLibrary(config.library_path(libreria))
    libro = lib.get_book(book_id) or {}
    log_message("info", "devices",
                f"Device '{current_device.name}' sent an unpaired file: book {book_id} in "
                f"'{libreria}'" + (" (already there)" if gia_presente else " (imported)"))
    return {
        "status": "ok", "library": libreria, "calibre_book_id": book_id, "format": fmt,
        "title": libro.get("title"), "author": lib.get_book_author(book_id),
        "hash": impronta, "gia_presente": gia_presente,
    }
