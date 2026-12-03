"""
Il protocollo di sincronizzazione col plugin KOReader.

Il mestiere: la conversazione periodica tra il lettore e il server — chi
sei, cosa hai a bordo, cosa ti mando, cosa togli — autenticata SEMPRE col
token di dispositivo (mai col JWT di una persona). Questo modulo e'
l'implementazione lato server di quel dialogo. (Trasloco del 20/11/2026:
prima era tutto in api/devices.py.)

Le rotte:
* POST /api/kolibre/devices/sync — l'handshake: v2 apre una sessione
  tracciata (DeviceSyncHistory) e risponde con sends[]/removes[]; un
  payload senza "protocol: 2" riceve un 426 (M1, qui sotto);
* POST .../sync/ack e .../sync/finish — gli esiti, lotto per lotto, e la
  chiusura della sessione v2;
* POST .../sync/file-actions/ack — l'esito delle azioni sui file;
* (plugin 1.0.6) `replaces[]` e `file_requests[]` nella risposta
  all'handshake, `file_results[]` in /sync/ack: le copie sostituite tenendo
  la `.sdr` e i file chiesti al lettore (vedi services/device_conflicts.py
  e `_build_replaces`); l'upload dei file chiesti sta in file_requests.py;
* POST .../pages — le stime di pagine contate dal dispositivo;
* POST .../books/removed e .../books/delivered — un libro tolto o arrivato;
* GET  .../libraries, .../siblings, .../capabilities — le biblioteche
  dell'utente, gli altri suoi dispositivi, cosa sa fare questo server.

**Il cambio dell'id dei libri** (Kolibre 2.0, D5, 03/12/2026). Il libro di
una copia e' `device_books.book_id` (`books.id`); il nome con cui il lettore
la conosce (`biblioteca:numero:FORMATO`, S8) sta in `device_key_*` e puo'
essere diverso dal nome giusto (cartella della biblioteca, id, formato): in
quel caso l'handshake manda un cambio di nome (`moves[]`, vedi
services/device_moves.py). Tutto quello che il lettore manda per nome si
riconosce PRIMA per quel nome sulla sua copia, e solo dopo come id
(book_hash_service.resolve_by_identity). Le rimozioni usano il nome che la
copia ha sul lettore, anche quando il libro non c'e' piu'. Tre regole
nuove:
* M1: la Sync rifiuta un plugin piu' vecchio di `MIN_PLUGIN_VERSION` (la
  1.0.11, quella che applica i `moves[]` in due passi), con un messaggio che
  chiede di aggiornarlo; la rotta dell'aggiornamento del plugin resta
  aperta. Il protocollo 1 (un handshake senza `protocol: 2`) non c'e' piu':
  e' di un plugin molto piu' vecchio; con lui se ne sono andate (D10) la
  rotta della sua conferma, `/sync/confirm`, e le sue forme di risposta;
* M3 per richiesta (D10): copertina e scaricamento rispondono 409 «sync
  first» quando il lettore chiede un libro con un nome che per lui vuol
  dire un altro libro (`_shared.stale_device_key`). Per saperlo il server
  tiene le chiavi dell'ultimo manifesto (`_remember_manifest_keys`,
  `models.DeviceManifestKey`), sostituite a ogni manifesto nuovo;
* `ids_epoch` nella risposta: il plugin 1.0.11 butta una volta la sua cache
  delle copertine quando cambia.

Chi le chiama: solo il plugin. Le regole trasversali del mestiere:
* idempotenza — il plugin puo' ripetere un report o un ack senza fare
  danni: lo stato desiderato vive in DeviceBook e ogni report viene
  riconciliato, non applicato ciecamente (vedi `_adopt_managed_books` e
  `_STICKY_STATUSES`: "ho ancora il file" non annulla una rimozione
  decisa);
* il server non si fida dell'eta' del dato — un campo assente in un
  payload vecchio non sovrascrive mai quello che il server sa gia';
* ogni sessione v2 lascia storico (potato a `_SYNC_HISTORY_KEEP` righe),
  ed e' lo stesso storico che la webapp rilegge da
  GET /api/devices/{id}/sync-history (management).
"""

import hashlib
import json
import uuid

import re

from typing import Optional
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ... import config, models, database, auth
from ...istanti import quando

from ...logging_utils import log_message
from ...calibre.library import CalibreLibrary
from ...calibre.connection import PAGE_COUNT_COLUMN_LABEL
from ...services import (
    author_cards, book_hash_service, book_records, book_trash, device_conflicts, device_moves, fingerprints,
    permessi, stats_purges,
)
from ...schemas_risposte import (
    AzioniSuFileConfermate, BibliotecaPerIlDispositivo,
    CapacitaDelServer, DispositivoFratello, Handshake,
    LibroConsegnato, LibroToltoDalDispositivo, LottoConfermato,
    PagineRicevute, SessioneChiusa,
)

from ._shared import (
    sync_router, IDS_EPOCH, _SENDABLE_STATUSES, _SYNC_HISTORY_KEEP,
    _dizionari_in_coda, _get_open_restore_request,
    _serialize_restore_request,
)


#: M1 (cambio dell'id dei libri, 03/12/2026): la versione piu' vecchia del
#: plugin KOReader con cui la Sync parla. La 1.0.11 applica i `moves[]` in
#: due passi (`move_batch`): con un plugin piu' vecchio i cambi di nome del
#: cambio dell'id, applicati uno alla volta, farebbero nascere decine di
#: conflitti da decidere a mano. La 1.0.12 manda note e posizione di un
#: libro prima di toglierlo (Q12): con la 1.0.11 una nota presa sul lettore
#: e un libro eliminato dal sito prima della Sync si perdono. Alzata a 1.0.12
#: il 03/12/2026 (Q14, decisione di pm). E' una regola, non un debito: si
#: alza quando serve.
MIN_PLUGIN_VERSION = "1.0.12"


def _version_tuple(value) -> Optional[tuple]:
    """«1.0.11» → (1, 0, 11); None se non si legge. Un suffisso dopo le
    cifre («1.0.11-dev») non conta."""
    if not isinstance(value, str):
        return None
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", value)
    if not m:
        return None
    return tuple(int(x) for x in m.group(1).split("."))


def plugin_too_old(version) -> bool:
    """Il plugin e' piu' vecchio di `MIN_PLUGIN_VERSION` (o non dice la sua
    versione)?"""
    mine = _version_tuple(version)
    if mine is None:
        return True
    minimum = _version_tuple(MIN_PLUGIN_VERSION)
    width = max(len(mine), len(minimum))
    return mine + (0,) * (width - len(mine)) < minimum + (0,) * (width - len(minimum))


def _refuse_old_plugin(payload: dict, device: models.Device) -> None:
    """M1: un 426 con un messaggio che dice che cosa fare."""
    version = payload.get("plugin_version") if payload.get("protocol") == 2 else None
    if not plugin_too_old(version):
        return
    log_message("warning", "sync",
                f"Sync refused for '{device.name}': plugin {version or 'of unknown version'} "
                f"is older than {MIN_PLUGIN_VERSION}")
    raise HTTPException(status_code=426, detail=(
        f"This Kolibre plugin ({version or 'unknown version'}) is too old for this server: "
        f"update it to {MIN_PLUGIN_VERSION} or later (Kolibre menu > Tools > Check for updates > Update all), "
        f"restart KOReader and sync again."))


# --- Sync protocol v2 helpers (session-based handshake) ---


# Statuses a managed_books report must NOT flip back to 'synced': a device
# reporting "I still hold this file" is expected while a delete is pending or
# was declined — it must not silently cancel the desired removal.
# `pending_replace` (1.0.6) per la stessa ragione: «ho il file» e' atteso
# mentre la sostituzione aspetta il suo giro, e non deve annullarla.
# `pending_move` (F2) idem: il lettore riporta la copia (col nome vecchio,
# che per impronta risolve al libro nuovo) finche' non la rinomina.
_STICKY_STATUSES = ("pending_delete", "delete_declined", "pending_replace", "pending_move")


_SYNC_SESSION_BLOCK_WINDOW = timedelta(minutes=10)   # a newer open session than this blocks a new handshake


_SYNC_SESSION_ABANDON_AFTER = timedelta(hours=1)     # open sessions older than this get lazily abandoned


def _library_token(db: Session, device_id: int) -> str:
    """
    Cheap change-detection token: digests the
    device's desired-state table and the global hash table. If the token the
    client cached still matches, nothing relevant changed server-side and the
    client may skip re-reporting its whole managed_books list.
    """
    db_count, db_max = db.query(
        func.count(models.DeviceBook.id), func.max(models.DeviceBook.updated_at)
    ).filter(models.DeviceBook.device_id == device_id).one()
    raw = f"{db_count}|{db_max}|{fingerprints.token(db)}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def _get_history_session(db: Session, device_id: int, session_id) -> models.DeviceSyncHistory:
    hist = db.query(models.DeviceSyncHistory).filter(
        models.DeviceSyncHistory.session_id == str(session_id or ""),
        models.DeviceSyncHistory.device_id == device_id,
    ).first()
    if not hist:
        raise HTTPException(status_code=404, detail="Unknown session_id for this device")
    return hist


def _adopt_managed_books(db: Session, device: models.Device, managed: list) -> tuple:
    """
    Reconciles the device's own "I hold these files" report into DeviceBook.
    Only books whose KOReader hash resolves (book_hash_service's three tiers:
    live hash, archived hash, hash delivered to THIS device) are considered —
    Kolibre manages ONLY its own books, everything else on the device is
    invisible to it (§7 decision on 3.4). Returns (adopted, pages_reported).
    """
    now = datetime.utcnow()
    adopted, pages_reported = 0, 0
    for item in managed:
        # Prima il nome, poi l'impronta (vedi book_hash_service.resolve_from_item):
        # il plugin manda l'identita' del libro quando ce l'ha, e ce l'ha per
        # tutto cio' che Kolibre gli ha consegnato.
        match = book_hash_service.resolve_from_item(db, item, device_id=device.id)
        if not match:
            continue
        file_hash = item.get("hash")
        fmt = (item.get("format") or "").upper() or match.format
        name = _reported_name(item)
        row = _row_by_name(db, device.id, name) if name else None
        if row is None:
            row = _row_of_book(db, device.id, match.book_id, fmt)
        if not row:
            row = models.DeviceBook(
                device_id=device.id, book_id=match.book_id, format=fmt,
                status="synced", requested_by="device", synced_at=now,
            )
            device_moves.set_device_name(row, name or _canonical(db, match.book_id, fmt))
            db.add(row)
        elif row.status not in _STICKY_STATUSES:
            # requested_by intentionally kept: adoption verifies presence, it
            # doesn't change who asked for the book in the first place.
            row.status = "synced"
            row.removed_at = None
        if row.status != "pending_delete" and book_trash.trashed_titles(db, [match.book_id]):
            # Il cestino dei libri (D10): un libro nel cestino non resta su
            # nessun lettore. La copia riconosciuta va subito in rimozione,
            # come quelle che c'erano quando il libro e' andato nel cestino.
            row.status = "pending_delete"
            row.removal_forced = True
        if device_moves.stored_name(row) is None:
            # Il nome che la copia ha sul lettore: quello che ha detto lui,
            # o il giusto se non l'ha detto. Se non e' il giusto, il cambio
            # di nome parte in questo stesso giro (device_moves.mark_renames).
            device_moves.set_device_name(row, name or _canonical(db, row.book_id, row.format))
        # Solo se l'impronta c'e' davvero. Da quando il libro si riconosce
        # per nome, il plugin riporta anche le voci di cui non ha saputo
        # calcolare l'impronta — e azzerare quella registrata alla consegna
        # vorrebbe dire buttare via il terzo livello di riconoscimento per un
        # libro che si e' appena riconosciuto benissimo.
        if file_hash:
            row.delivery_hash = file_hash
        if item.get("path"):
            row.device_path = item["path"]
        if item.get("pages") is not None:
            row.device_pages = item["pages"]
            row.device_pages_updated_at = now
            pages_reported += 1
        adopted += 1
    return adopted, pages_reported


def _remember_manifest_keys(db: Session, device: models.Device, managed: list) -> None:
    """
    Le chiavi (biblioteca, numero) di tutte le voci del manifesto, anche di
    quelle che il server non riconosce, al posto di quelle del manifesto
    prima (M3 per richiesta, `_shared.stale_device_key`). Un manifesto vuoto
    e' un manifesto: le toglie tutte.
    """
    db.query(models.DeviceManifestKey).filter(
        models.DeviceManifestKey.device_id == device.id).delete(synchronize_session=False)
    keys = {(name[0], name[1]) for name in (_reported_name(item) for item in managed) if name}
    for library, number in sorted(keys):
        db.add(models.DeviceManifestKey(device_id=device.id, library=library, number=number))
    db.flush()


def _reported_name(item: dict) -> Optional[tuple]:
    """Il nome di una copia come lo manda il plugin (S8: `library`,
    `calibre_book_id`, `format`), o None."""
    if not isinstance(item, dict):
        return None
    library, number = item.get("library"), item.get("calibre_book_id")
    if not library or number is None:
        return None
    try:
        number = int(number)
    except (TypeError, ValueError):
        return None
    return (str(library), number, (item.get("format") or "").upper() or None)


def _canonical(db: Session, book_id: Optional[int], fmt: str) -> Optional[tuple]:
    folder = book_records.library_of(db, book_id)
    return (folder, book_id, (fmt or "").upper()) if folder else None


def _rows_by_name(db: Session, device_id: int, name: tuple, excluding=None) -> list:
    """Le copie di questo lettore con questo nome sul lettore. Senza formato
    nel nome, tutti i formati. Una riga senza nome scritto (nata prima che
    si scrivesse) vale col suo nome giusto."""
    library, number, fmt = name
    q = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device_id,
        models.DeviceBook.device_key_library == library,
        models.DeviceBook.device_key_number == number,
    )
    if fmt:
        q = q.filter(models.DeviceBook.device_key_format == fmt)
    if excluding is not None:
        q = q.filter(models.DeviceBook.status.notin_(excluding))
    rows = q.order_by(models.DeviceBook.id).all()
    if rows:
        return rows
    if book_records.library_of(db, number) != library:
        return []
    q = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device_id,
        models.DeviceBook.device_key_library.is_(None),
        models.DeviceBook.book_id == number,
    )
    if fmt:
        q = q.filter(models.DeviceBook.format == fmt)
    if excluding is not None:
        q = q.filter(models.DeviceBook.status.notin_(excluding))
    return q.order_by(models.DeviceBook.id).all()


def _row_by_name(db: Session, device_id: int, name: tuple) -> Optional[models.DeviceBook]:
    rows = _rows_by_name(db, device_id, name)
    return rows[0] if rows else None


def _row_of_book(db: Session, device_id: int, book_id: Optional[int], fmt: str) -> Optional[models.DeviceBook]:
    if book_id is None:
        return None
    return db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device_id,
        models.DeviceBook.book_id == book_id,
        models.DeviceBook.format == (fmt or "").upper(),
    ).first()


def _download_url(book_id: int, fmt: str) -> str:
    """Il file del libro per id (dalla 2.0 senza `?library=`: l'id basta)."""
    return f"/api/kolibre/books/{book_id}/download?format={fmt}"


def _mark_missing_books(db: Session, device: models.Device, missing: list) -> int:
    """missing_books report: books the plugin used to manage but no longer
    finds on disk. The row survives as 'removed_by_device' until the web GUI
    archives it — never silently dropped, the user must see it happened.
    Il lettore dice la copia col nome che ha lui (`device_key_*`)."""
    now = datetime.utcnow()
    count = 0
    for item in missing:
        name = _reported_name(item)
        if name is None:
            continue
        # A pending_send/send_failed book was never delivered, so a
        # "missing" report about it is meaningless — don't flag those.
        for row in _rows_by_name(db, device.id, name, excluding=_SENDABLE_STATUSES):
            row.status = "removed_by_device"
            row.removed_at = now
            count += 1
    return count


def _stime_delle_pagine(db: Session, righe) -> dict:
    """{id del libro: stima del server}, per un gruppo di righe
    DeviceBook — una query per biblioteca, non una per libro.

    **Perche' il server deve mandare la sua stima, visto che il lettore sa
    contare le pagine da se'.** Sono due numeri diversi e servono a due cose
    diverse. Il conteggio di KOReader dipende da come TU leggi: carattere,
    corpo, margini, orientamento. Cambi il font e cambia. La stima del
    server viene dal testo del libro ed e' la stessa su ogni dispositivo:
    e' l'unica con cui si possono confrontare due libri fra loro, ed e'
    quella che da' la lunghezza alla barra nella UI. Se la barra usasse il
    conteggio del lettore cambierebbe lunghezza dopo la prima apertura del
    libro — cioe' mentirebbe proprio nel momento in cui la guardi.

    Niente valore: niente chiave. La UI non disegna mai una barra finta, e
    `None` nel manifesto e' indistinguibile da "non lo so".
    """
    cartelle = book_records.libraries_of(db, [r.book_id for r in righe if r.book_id is not None])
    per_biblioteca = {}
    for book_id, cartella in cartelle.items():
        per_biblioteca.setdefault(cartella, set()).add(book_id)
    stime = {}
    for nome, ids in per_biblioteca.items():
        try:
            valori = CalibreLibrary(config.library_path(nome)).get_custom_column_values(
                PAGE_COUNT_COLUMN_LABEL, list(ids))
        except Exception as e:
            # Una biblioteca che non si apre non deve far fallire la
            # sincronizzazione: si perde la barra, non il giro.
            log_message("warning", "sync", f"Page estimates unavailable for library '{nome}': {e}")
            continue
        for book_id, valore in valori.items():
            if valore:
                stime[book_id] = int(valore)
    return stime


def _build_sends(db: Session, device: models.Device) -> list:
    """sends[] for the handshake response: everything the server wants ON the
    device that isn't there yet. Stamps delivery_hash on each row now, so the
    device can later prove (by hash) it holds exactly the delivered file."""
    rows = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device.id,
        models.DeviceBook.status.in_(_SENDABLE_STATUSES),
        models.DeviceBook.book_id.isnot(None),
    ).all()
    stime = _stime_delle_pagine(db, rows)
    cartelle = book_records.libraries_of(db, [r.book_id for r in rows])
    sends, libraries_cache = [], {}
    for row in rows:
        cartella = cartelle.get(row.book_id)
        if cartella is None:
            continue
        lib = libraries_cache.setdefault(cartella, CalibreLibrary(config.library_path(cartella)))
        book_row = lib.get_book(row.book_id)
        author = lib.get_book_author(row.book_id)
        folder_cover_url = None
        if author:
            author_meta = author_cards.card_of(db, author)
            if author_meta and author_meta.image_cached:
                folder_cover_url = f"/api/kolibre/authors/{quote(author)}/photo/thumbnail"
        book_hash = fingerprints.live(db, row.book_id, row.format)
        row.delivery_hash = book_hash.file_hash if book_hash else None
        sends.append({
            "book_id": row.id,
            # S8: il nome della copia sul lettore e' il nome giusto.
            "calibre_book_id": row.book_id,
            "library": cartella,
            "format": row.format,
            "title": book_row["title"] if book_row else None,
            "author": author,
            "download_url": _download_url(row.book_id, row.format),
            "folder_cover_url": folder_cover_url,
            "delivery_hash": row.delivery_hash,
            # Nome distinto da `pages` apposta: nel manifesto del lettore
            # `pages` e' gia' il conteggio di KOReader, e i due numeri non
            # si sovrascrivono a vicenda. Vedi `_stime_delle_pagine`.
            "server_pages": stime.get(row.book_id),
        })
    return sends


def _stime_per_il_manifesto(db: Session, device: models.Device) -> dict:
    """{"<biblioteca>:<id>:<FORMATO>": stima}, per i libri che il lettore ha
    gia'. E' la chiave del manifesto del plugin, costruita uguale.

    **Perche' non basta mandarla nella consegna.** La stima viaggia con il
    libro solo quando il libro parte. Tutti i libri gia' scaricati — su
    un Kindle vero sono trecento — sono arrivati prima che questo campo
    esistesse, e senza questa mappa resterebbero per sempre senza barra:
    l'unico modo per dargliela sarebbe cancellarli e riscaricarli.

    Si manda a ogni giro, non una volta sola, e costa una query per
    biblioteca. Cosi' si aggiorna da se' anche quando il server ricalcola le
    stime: «Ricalcola le pagine» sul server e i lettori si allineano al
    giro dopo, senza nessun meccanismo in piu'.
    """
    righe = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device.id,
        models.DeviceBook.status.notin_(_SENDABLE_STATUSES),
        models.DeviceBook.book_id.isnot(None),
    ).all()
    stime = _stime_delle_pagine(db, righe)
    cartelle = book_records.libraries_of(db, [r.book_id for r in righe])
    fuori = {}
    for r in righe:
        valore = stime.get(r.book_id)
        nome = device_moves.name_after_sync(db, r, cartelle)
        if valore and nome:
            fuori[device_moves.key_of(nome)] = valore
    return fuori


def _consegne_per_il_manifesto(db: Session, device: models.Device) -> dict:
    """{"<biblioteca>:<id>:<FORMATO>": secondi}, **quando il server ha
    consegnato quel libro a QUESTO lettore**. Stessa chiave del manifesto del
    plugin, come `_stime_per_il_manifesto`.

    **Perche' il server deve dirlo, misurato il 17/11/2026.** Il plugin
    scriveva una sua data (`downloaded_at`) e il pannello «ultimi invii» la
    usava per ordinare. Solo che quella data non e' la consegna: e' **il
    momento in cui la riga del manifesto e' stata scritta**, e il manifesto si
    scrive anche quando il libro sul dispositivo c'era gia' e Kolibre lo
    riconosce (`_linkHashMatch`), o quando una vecchia migrazione adotta in
    blocco quello che trova. In quei due casi la data e' quella dell'adozione,
    e decine di libri finiscono nello stesso secondo: il pannello li mostra in
    un ordine che non significa niente. Misurato su un Mac vero: 25 libri su
    29 in due soli istanti.

    Il server invece lo sa per davvero: `DeviceBook.synced_at` e' scritto in
    `/sync/ack` quando il download riesce. Su un Kindle vero quelle date
    sono sparse su diciannove giorni fra luglio e novembre — cioe' la storia
    vera, che il manifesto del lettore non ha.

    **In secondi e non in ISO**, al contrario di tutto il resto dell'API: il
    plugin non ha un lettore di date e questo numero gli serve per fare
    conti e per `os.date`. Un intero non ha fusi da sbagliare — che e' il
    problema che la regola ISO risolve altrove (vedi `istanti.py`).

    Si manda a ogni giro come le stime, e per la stessa ragione: i libri
    arrivati prima che questo campo esistesse non hanno altro modo di
    saperlo.
    """
    righe = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device.id,
        models.DeviceBook.status.notin_(_SENDABLE_STATUSES),
        models.DeviceBook.synced_at.isnot(None),
    ).all()
    cartelle = book_records.libraries_of(db, [r.book_id for r in righe if r.book_id is not None])
    fuori = {}
    for r in righe:
        # La chiave e' il nome che la copia avra' alla fine di questo giro
        # (dopo i `moves[]`): device_moves.name_after_sync.
        nome = device_moves.name_after_sync(db, r, cartelle)
        if nome:
            fuori[device_moves.key_of(nome)] = int(r.synced_at.replace(tzinfo=timezone.utc).timestamp())
    return fuori


def _build_removes(db: Session, device: models.Device) -> tuple:
    """removes[] for the handshake response, e i nomi che vanno in rimozione
    (servono a device_moves.build_moves). Ogni rimozione dice la copia col
    nome che ha SUL LETTORE (`device_key_*`), anche quando il libro non c'e'
    piu' (`book_id` vuoto).

    Con la regola 'never' il server non nomina le rimozioni chieste a mano;
    ma quelle FORZATE (il libro e' stato eliminato dalla biblioteca,
    26/11/2026) arrivano a ogni dispositivo, ciascuna con `forced: true`: il
    plugin dalla 1.0.5 le applica senza chiedere, qualunque sia la regola.
    Un plugin piu' vecchio ignora il campo e segue la sua regola."""
    q = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device.id,
        models.DeviceBook.status == "pending_delete",
    )
    if device.delete_policy == "never":
        q = q.filter(models.DeviceBook.removal_forced.is_(True))
    rows = q.all()
    removes, names, libraries_cache = [], set(), {}
    cartelle = book_records.libraries_of(db, [r.book_id for r in rows if r.book_id is not None])
    for row in rows:
        # Una rimozione FORZATA nasce dall'eliminazione del libro o di un
        # suo formato: si consegna solo quando quel formato e' davvero uscito
        # dal catalogo (col libro, o da solo). Se l'ultimo passo
        # dell'eliminazione e' fallito il formato c'e' ancora, e il lettore
        # non deve buttarne la copia (stats_purges.still_in_catalog).
        if row.removal_forced and stats_purges.still_in_catalog(db, row.book_id, row.format):
            continue
        nome = device_moves.device_name(db, row, cartelle)
        if nome is None:
            # Ne' un nome sul lettore ne' un libro: la copia sul lettore non
            # e' mai arrivata, e non c'e' niente da togliere.
            db.delete(row)
            continue
        cartella = cartelle.get(row.book_id)
        book_row = None
        if cartella is not None:
            lib = libraries_cache.setdefault(cartella, CalibreLibrary(config.library_path(cartella)))
            book_row = lib.get_book(row.book_id)
        names.add(nome)
        removes.append({
            "book_id": row.id,
            "calibre_book_id": nome[1],
            "library": nome[0],
            "format": nome[2],
            "title": book_row["title"] if book_row else None,
            "expected_path": row.device_path,
            "forced": bool(row.removal_forced),
        })
    return removes, names


def _build_file_actions(db: Session, device: models.Device, skip_ids=()) -> list:
    """
    file_actions[] for the handshake response: web-UI-queued changes to
    local files the device-init scan found but never registered as a
    DeviceBook ("da rivedere" entries) — 'delete' (remove local_path) or
    'overwrite' (delete local_path, then download the given book in its
    place). Applied by the plugin's syncNow right after its own downloads
    (Fase 2.5) and acked via /sync/file-actions/ack, which deletes the row.
    """
    rows = db.query(models.DeviceFlaggedBook).filter(
        models.DeviceFlaggedBook.device_id == device.id,
        models.DeviceFlaggedBook.pending_action.isnot(None),
    ).all()
    actions, libraries_cache = [], {}
    for row in rows:
        # Le sovrascritture che viaggiano come `replaces` (vedi
        # `_build_replaces`) non si mandano anche qui.
        if row.id in skip_ids:
            continue
        entry = {
            "id": row.id,
            "action": row.pending_action,
            "local_path": row.local_path,
        }
        if row.pending_action == "overwrite":
            target = row.pending_action_book_id
            cartella = book_records.library_of(db, target)
            if cartella is None:
                # Il libro scelto e' stato eliminato nel frattempo: niente
                # da scaricare al suo posto.
                continue
            lib = libraries_cache.setdefault(cartella, CalibreLibrary(config.library_path(cartella)))
            book_row = lib.get_book(target)
            fmt = _flagged_format(lib, row)
            entry.update({
                "library": cartella,
                "calibre_book_id": target,
                "format": fmt,
                "title": book_row["title"] if book_row else None,
                "author": lib.get_book_author(target),
                "download_url": _download_url(target, fmt),
            })
        actions.append(entry)
    return actions


#: Il prefisso di `book_id` delle voci `replaces` che vengono da una riga
#: «da rivedere» invece che da una copia gestita: il plugin rimanda
#: `book_id` tale e quale nell'ack, e cosi' il server sa quale delle due.
FLAGGED_REPLACE_PREFIX = "flagged:"


def _flagged_format(lib, row) -> str:
    fmt = row.pending_action_format
    if not fmt:
        formats = lib.get_formats(row.pending_action_book_id)
        fmt = formats[0]["format"] if formats else "EPUB"
    return fmt


def _build_replaces(db: Session, device: models.Device) -> tuple:
    """
    `replaces[]` per l'handshake (plugin 1.0.6, `replace_keep_sidecar`): i
    file da sostituire sul lettore TENENDO la `.sdr`. Torna
    (voci, id delle righe «da rivedere» passate di qui).

    Due sorgenti:
      * le copie gestite in `pending_replace` (conflitto deciso
        «overwrite»): `book_id` e' l'id della riga `device_books`, come in
        `sends[]`;
      * le righe «da rivedere» con «sovrascrivi» (regola: sovrascrivere non
        deve MAI cancellare la `.sdr`): `book_id` e' `"flagged:<id>"`,
        `local_path` e' il file segnalato. Il plugin per queste non ha voce
        nel manifesto, e usa `local_path` (resolveLocalPath in
        kolibre_file_updates.lua).

    Per ogni voce: `download_url` come negli invii, `expected_hash` =
    impronta viva del file del server (il plugin rifiuta il file scaricato
    se non e' quella), `title`/`author` da metadata.db (il plugin decide da
    se' se il libro cambia posto). `new_path` non si manda: il server non ne
    calcola uno.

    Una riga «da rivedere» resta sulla strada vecchia (`file_actions`) se
    il server non ha l'impronta viva del libro scelto, o se quel libro e'
    gia' sul lettore come copia gestita: il plugin cercherebbe il file nel
    manifesto e sostituirebbe QUELLA copia, non il file segnalato.
    """
    if device_conflicts.CAP_REPLACE not in device_conflicts.capabilities_of(device):
        return [], set()
    entries, flagged_ids, libraries_cache = [], set(), {}

    def lib_for(name):
        return libraries_cache.setdefault(name, CalibreLibrary(config.library_path(name)))

    def entry(entry_id, name, book_id, local_path, expected_hash):
        """`name` e' il nome con cui il plugin trova la copia nel suo
        manifesto (S8); `book_id` il libro da scaricare."""
        lib = lib_for(book_records.library_of(db, book_id))
        book_row = lib.get_book(book_id)
        return {
            "book_id": entry_id,
            "library": name[0],
            "calibre_book_id": name[1],
            "format": name[2],
            "title": book_row["title"] if book_row else None,
            "author": lib.get_book_author(book_id),
            "local_path": local_path,
            "download_url": _download_url(book_id, name[2]),
            "expected_hash": expected_hash,
        }

    for row in db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device.id,
        models.DeviceBook.status == "pending_replace",
        models.DeviceBook.book_id.isnot(None),
    ).all():
        live = device_conflicts.live_hash(db, row.book_id, row.format)
        name = device_moves.device_name(db, row)
        if live is None or name is None:
            continue
        entries.append(entry(row.id, name, row.book_id, row.device_path, live.file_hash))

    for row in db.query(models.DeviceFlaggedBook).filter(
        models.DeviceFlaggedBook.device_id == device.id,
        models.DeviceFlaggedBook.pending_action == "overwrite",
    ).all():
        target = row.pending_action_book_id
        cartella = book_records.library_of(db, target)
        if cartella is None:
            continue
        fmt = _flagged_format(lib_for(cartella), row)
        live = device_conflicts.live_hash(db, target, fmt)
        if live is None:
            continue
        managed = db.query(models.DeviceBook.id).filter(
            models.DeviceBook.device_id == device.id,
            models.DeviceBook.book_id == target,
            models.DeviceBook.format == fmt,
            models.DeviceBook.status.in_(device_conflicts.HOLDING_STATUSES),
        ).first()
        if managed:
            continue
        entries.append(entry(f"{FLAGGED_REPLACE_PREFIX}{row.id}", (cartella, target, fmt), target,
                             row.local_path, live.file_hash))
        flagged_ids.add(row.id)
    return entries, flagged_ids


@sync_router.get(
    "/libraries",
    responses={200: {"model": list[BibliotecaPerIlDispositivo]}},
)
def list_libraries_for_device(
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """Device-token-friendly library picker for the plugin's catalog browser
    — returns the `folder_name` slug that /catalog and /books/{id}/download
    expect as `library`, unlike the web UI's /api/kolibre/libraries which is
    display-oriented.

    **Quelle del proprietario del dispositivo** (8/11/2026). Elencava ogni
    biblioteca del server: il Kindle di un utente secondario vedeva nel
    selettore anche i nomi delle biblioteche a cui quell'account non ha
    accesso. I libri non arrivavano — `/catalog` passa dal cancello di
    lettura — ma i nomi si', e un nome e' un dato."""
    proprietario = db.query(models.User).filter(
        models.User.id == current_device.user_id).first()
    rows = permessi.biblioteche_visibili(db, proprietario) if proprietario else []
    return [{"name": row.name, "library": row.folder_name,
             "can_edit": permessi.puo_modificare(db, proprietario, row)} for row in rows]


@sync_router.get(
    "/siblings",
    responses={200: {"model": list[DispositivoFratello]}},
)
def list_sibling_devices(
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """Device-token-friendly picker source for 'Resetta a stato di
    dispositivo': altri dispositivi dello stesso account, esclude se stesso.
    Solo id/nome/modello — niente che serva altrove al plugin."""
    rows = db.query(models.Device).filter(
        models.Device.user_id == current_device.user_id, models.Device.id != current_device.id,
    ).order_by(models.Device.name).all()
    return [{"id": d.id, "name": d.name, "model": d.model} for d in rows]


@sync_router.get(
    "/capabilities",
    responses={200: {"model": CapacitaDelServer}},
)
def device_capabilities(current_device: models.Device = Depends(auth.get_current_device)):
    """
    Capability negotiation (foundation for the richer catalog-browsing
    navigator planned for the plugin, phase 1 of that work — this endpoint
    itself ships no UI, it just lets a future plugin ask "does this server
    support the newer catalog features" before calling them). Deliberately
    trivial — auth only, no DB query — so it stays fast and can't itself
    become a reason a handshake fails. An older Kolibre server without this
    route 404s on it, and that 404 IS the "no new features" signal a caller
    should degrade on; there's nothing here to special-case for that.

    `capabilities` is a plain hardcoded list for now (grows later by adding
    strings, no config system needed yet). `serverVersion` mirrors the
    literal in main.py's `FastAPI(..., version=...)` kwarg — no separate
    version-tracking machinery exists in this codebase, so this is the one
    other place that string lives; keep the two in sync by hand if it ever
    changes.
    """
    return {"serverVersion": "2.0", "capabilities": ["catalogSections", "catalogDiscover"]}


@sync_router.post(
    "/sync",
    responses={200: {"model": Handshake}},
)
def koreader_sync_handshake(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    Sync handshake. Protocol v2 ({"protocol": 2, ...}) opens a tracked session
    (DeviceSyncHistory), reconciles the device's managed/missing report into
    DeviceBook desired state, and answers with sends[]/removes[] the plugin
    must apply and then acknowledge via /sync/ack + /sync/finish.

    M1 (cambio dell'id dei libri, 03/12/2026): un plugin piu' vecchio di
    `MIN_PLUGIN_VERSION`, o un handshake senza `protocol: 2` (il protocollo
    1, che non c'e' piu'), riceve un 426 che chiede di aggiornare il plugin.
    Versione, spazio e patch si registrano comunque: la scheda del lettore
    deve poter dire quale plugin ha.
    """
    now = datetime.utcnow()
    current_device.plugin_version = payload.get("plugin_version") or current_device.plugin_version

    # Spazio sul volume che ospita i libri, dal plugin v0.6.15 in avanti.
    # Un plugin piu' vecchio non manda niente e i valori restano quelli
    # dell'ultima volta (o NULL): meglio un dato vecchio, che si vede essere
    # vecchio dalla data di sync, che nessun dato.
    for campo in ("storage_used", "storage_total", "storage_available"):
        valore = payload.get(campo)
        if isinstance(valore, int) and valore >= 0:
            setattr(current_device, campo, valore)

    # Le userpatch installate sul dispositivo (plugin v0.9.0+). Si scrive solo
    # se il campo c'e': un plugin piu' vecchio non lo manda, e sovrascrivere
    # con "niente" direbbe «nessuna patch installata» — che e' un'affermazione
    # diversa da «non lo ha detto», e sarebbe falsa. Vedi
    # models.Device.patch_installate.
    patch_riportate = payload.get("patches")
    # **Un oggetto vuoto e' la lista vuota** (24/11/2026). Il plugin manda la
    # lista come tabella Lua, e una tabella Lua vuota non sa se e' una lista
    # o un oggetto: il codificatore JSON di KOReader (`json` e `rapidjson`,
    # verificato sul KOReader vero) la scrive `{}`. Accettando solo `[]`, un
    # lettore che toglieva la sua ultima patch restava per sempre «con la
    # patch»: e' successo su tutti e quattro i lettori di prova il 23/11.
    # Un campo ASSENTE resta «non l'ha detto», e non si tocca.
    if patch_riportate == {}:
        patch_riportate = []
    if isinstance(patch_riportate, list):
        pulite = [
            {"file": str(v.get("file")), "sha256": str(v.get("sha256") or "")}
            for v in patch_riportate
            if isinstance(v, dict) and v.get("file")
        ]
        current_device.patch_installate = json.dumps(pulite)

    # M1: dopo aver registrato versione, spazio e patch (la scheda del
    # lettore le mostra anche quando la Sync si rifiuta), prima di tutto il
    # resto.
    try:
        _refuse_old_plugin(payload, current_device)
    except HTTPException:
        db.commit()
        raise

    # Session serialization: lazily abandon sessions the plugin never closed,
    # then refuse to open a second one while a fresh one is still running.
    #
    # **Una sessione di un altro avvio di KOReader e' morta** (01/12/2026).
    # Un Kindle e' stato riavviato a meta' Sync (sembrava bloccato: stava
    # riscrivendo file), e per dieci minuti ogni Sync rispondeva «another
    # sync is already running». Il plugin 1.0.9 manda `run_id`, diverso a
    # ogni avvio di KOReader: una sessione aperta con un run_id diverso da
    # quello di adesso non puo' piu' finire, e si chiude subito. Due Sync
    # dello stesso avvio restano serializzate come prima.
    run_id = payload.get("run_id")
    run_id = str(run_id)[:64] if isinstance(run_id, str) and run_id else None
    if run_id:
        orfane = db.query(models.DeviceSyncHistory).filter(
            models.DeviceSyncHistory.device_id == current_device.id,
            models.DeviceSyncHistory.outcome == "open",
            # Una sessione senza run_id (plugin piu' vecchio) non si tocca:
            # in SQL `NULL != 'x'` non e' vero, quindi resta fuori da sola.
            models.DeviceSyncHistory.run_id != run_id,
        ).update({"outcome": "abandoned", "finished_at": now}, synchronize_session=False)
        if orfane:
            log_message("info", "sync",
                        f"'{current_device.name}' restarted during a sync: {orfane} open session(s) "
                        f"of the previous KOReader run closed as abandoned")
    db.query(models.DeviceSyncHistory).filter(
        models.DeviceSyncHistory.device_id == current_device.id,
        models.DeviceSyncHistory.outcome == "open",
        models.DeviceSyncHistory.started_at < now - _SYNC_SESSION_ABANDON_AFTER,
    ).update({"outcome": "abandoned", "finished_at": now}, synchronize_session=False)
    blocking = db.query(models.DeviceSyncHistory).filter(
        models.DeviceSyncHistory.device_id == current_device.id,
        models.DeviceSyncHistory.outcome == "open",
        models.DeviceSyncHistory.started_at >= now - _SYNC_SESSION_BLOCK_WINDOW,
    ).first()
    if blocking:
        db.commit()  # persist the lazy abandons + plugin_version anyway
        raise HTTPException(
            status_code=409,
            detail=(
                f"Another sync session is already open for this device "
                f"(session_id={blocking.session_id}, started {quando(blocking.started_at)}). "
                f"Close it with /sync/finish, or try again in a few minutes."
            ),
        )

    # Light sync: if the client proves (token match) that nothing changed
    # server-side AND omits managed_books, skip the whole reconciliation pass.
    managed = payload.get("managed_books")
    client_token = payload.get("library_token")
    server_token = _library_token(db, current_device.id)
    light = client_token is not None and client_token == server_token and managed is None

    books_reported, pages_reported, removed_count = 0, 0, 0
    if not light:
        if isinstance(managed, list):
            _remember_manifest_keys(db, current_device, managed)
        if managed:
            books_reported, pages_reported = _adopt_managed_books(db, current_device, managed)
        missing = payload.get("missing_books")
        if missing:
            removed_count = _mark_missing_books(db, current_device, missing)

    # Che cosa sa fare il plugin (1.0.6), prima dei cambi di nome.
    device_conflicts.store_capabilities(current_device, payload.get("capabilities"))
    sends = _build_sends(db, current_device)
    # I cambi di nome (services/device_moves.py): le copie che il lettore ha
    # col nome sbagliato passano in `pending_move` (anche quelle appena
    # riportate), poi le rimozioni, poi i cambi, che conoscono i nomi in
    # rimozione in questo giro. DOPO gli invii, per la stessa ragione di
    # `check_device` qui sotto: mark_renames scrive (flush).
    device_moves.mark_renames(db, device_id=current_device.id)
    removes, removing = _build_removes(db, current_device)
    moves = device_moves.build_moves(db, current_device, removing)
    # Che cosa sa fare il plugin (1.0.6), e i conflitti di questo lettore
    # rivalutati su quello che ha appena riportato: senza riaprire file, solo
    # aprire e chiudere (vedi services/device_conflicts.py). DOPO sends e
    # removes, di proposito: la sessione non ha l'autoflush, e `check_device`
    # scrive (flush) le righe toccate dalla riconciliazione qui sopra —
    # prima di `_build_sends` cambierebbe quali invii partono in questo giro
    # (misurato con forma_dichiarata_e_quella_vera.py).
    device_conflicts.check_device(db, current_device)
    replaces, flagged_via_replaces = _build_replaces(db, current_device)
    file_actions = _build_file_actions(db, current_device, skip_ids=flagged_via_replaces)
    file_requests = device_conflicts.build_file_requests(db, current_device)
    # D3 (plugin 1.0.8, `stats_purge`): le statistiche dei libri eliminati da
    # togliere dal lettore. Prima si dimenticano gli ordini scaduti (60
    # giorni), per tutti i lettori: e' qui che il server passa sempre.
    stats_purges.forget_expired(db, now)
    purges = stats_purges.build_for_device(
        db, current_device, device_conflicts.capabilities_of(current_device), now)
    open_restore_request = _get_open_restore_request(db, current_device.id)
    restore_request = (
        _serialize_restore_request(db, open_restore_request)
        if open_restore_request and open_restore_request.status == "confirmed_admin"
        else None
    )

    session_id = uuid.uuid4().hex
    db.add(models.DeviceSyncHistory(
        device_id=current_device.id, session_id=session_id,
        plugin_version=payload.get("plugin_version"), trigger=payload.get("trigger"),
        run_id=run_id,
        books_reported=books_reported,
        downloads_requested=len(sends),
        deletes_requested=len(removes),
        removed_by_device=removed_count,
        pages_reported=pages_reported,
    ))
    current_device.last_sync_at = now
    db.commit()

    log_message(
        "info", "sync",
        f"Handshake v2 from '{current_device.name}' (trigger={payload.get('trigger')}, light={light}): "
        f"{books_reported} handled, {len(sends)} to send, {len(removes)} to remove, {removed_count} removed from the device",
    )
    return {
        "session_id": session_id,
        "library_token": _library_token(db, current_device.id),
        # L'epoca degli id dei libri: il plugin 1.0.11 butta una volta la sua
        # cache delle copertine quando cambia (services/device_moves.py).
        "ids_epoch": IDS_EPOCH,
        "sends": sends,
        "removes": removes,
        # Le stime del server per i libri che il lettore ha GIA'. Non e' un
        # doppione di `sends[].server_pages`: quella riguarda i libri in
        # partenza, questa quelli gia' arrivati. Vedi
        # `_stime_per_il_manifesto` per il perche' di entrambe.
        "server_pages": _stime_per_il_manifesto(db, current_device),
        # **Quando ciascun libro e' stato consegnato a QUESTO lettore.** Il
        # plugin da solo non lo sa: la sua data e' quella in cui ha scritto
        # la riga del manifesto, che per un libro adottato invece che
        # consegnato e' tutt'altro momento. Vedi `_consegne_per_il_manifesto`.
        "delivered_at": _consegne_per_il_manifesto(db, current_device),
        "file_actions": file_actions,
        # Plugin 1.0.6: le copie da sostituire tenendo la `.sdr`, e i file
        # che il server chiede di vedere. Vuote per chi non ha dichiarato le
        # capacita'. Vedi `_build_replaces` e device_conflicts.
        "replaces": replaces,
        "file_requests": file_requests,
        # Le copie che restano sul lettore cambiando solo nome: il cambio
        # dell'id dei libri, o un libro traslocato o accorpato su un file
        # uguale (F2). In un ordine che funziona anche uno alla volta. Vedi
        # services/device_moves.py.
        "moves": moves,
        # D3: le statistiche dei libri eliminati, da togliere dal
        # `statistics.sqlite3` del lettore. Vuota per chi non ha dichiarato
        # `stats_purge`. Vedi services/stats_purges.py.
        "stats_purges": purges,
        "restore_request": restore_request,
        # I dizionari chiesti dal portale. Restano nella risposta di ogni
        # sincronizzazione finche' il dispositivo non conferma di averli
        # presi (/sync/dictionaries/ack): se il download si interrompe, al
        # prossimo giro ci riprova da se'.
        "dictionaries": _dizionari_in_coda(current_device),
        "settings": {
            # Zeppa di compatibilita' (20/11/2026, punto B8): l'opzione
            # folder_layout non esiste piu' — sui 4 lettori reali e' sempre
            # stata "author", e il layout e' quello: una cartella per autore,
            # i suoi libri dentro, senza sottocartelle per libro. Ma il
            # plugin fino alla 0.25.0 la legge da QUI
            # (kolibre_sync.lua: settings.folder_layout or "author"), quindi
            # il campo resta, hardcoded, fino alla rottura d'API di B1 —
            # quando l'API passera' a 3, questo campo muore.
            "folder_layout": "author",
            "write_folder_cover": current_device.write_folder_cover,
            "delete_policy": current_device.delete_policy,
            "report_pages": True,
        },
    }


@sync_router.post(
    "/sync/ack",
    responses={200: {"model": LottoConfermato}},
)
def koreader_sync_ack(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    Per-batch acknowledgement inside a v2 session (repeatable — the plugin can
    ack after every download instead of one giant report at the end). Body:
    {session_id, downloads: [{book_id, ok, path?, hash?, pages?, error?}],
     deletions: [{book_id, result: deleted|declined|missing|error, error?}]}.
    book_id is the DeviceBook row id handed out in sends[]/removes[].
    """
    hist = _get_history_session(db, current_device.id, payload.get("session_id"))
    now = datetime.utcnow()

    def _own_row(book_id):
        if book_id is None:
            return None
        return db.query(models.DeviceBook).filter(
            models.DeviceBook.id == book_id,
            models.DeviceBook.device_id == current_device.id,
        ).first()

    applied, skipped = 0, 0
    for item in payload.get("downloads", []):
        row = _own_row(item.get("book_id"))
        if not row:
            skipped += 1
            continue
        if item.get("ok"):
            row.status = "synced"
            row.synced_at = now
            row.last_error = None
            row.removed_at = None
            # La copia e' arrivata col nome dell'invio, cioe' il giusto.
            nome = device_moves.canonical_name(db, row)
            if nome is not None:
                device_moves.set_device_name(row, nome)
            if item.get("path"):
                row.device_path = item["path"]
            # **L'impronta MISURATA dal dispositivo su quello che ha appena
            # scaricato.** E' l'unica che valga: `delivery_hash` veniva
            # riempita in `_build_sends` copiando l'impronta ARCHIVIATA, cioe'
            # un'etichetta — e se l'etichetta era stantia il terzo livello di
            # riconoscimento nasceva sbagliato insieme al primo. Solo il
            # dispositivo sa che byte sono arrivati.
            if item.get("hash"):
                row.delivery_hash = item["hash"]
            if item.get("pages") is not None:
                row.device_pages = item["pages"]
                row.device_pages_updated_at = now
                hist.pages_reported += 1
            hist.downloads_ok += 1
            # Un nuovo invio deciso da un conflitto si chiude qui, quando il
            # lettore conferma l'impronta viva.
            device_conflicts.on_device_report(db, row)
        else:
            row.status = "send_failed"
            row.last_error = item.get("error") or "download failed (no detail from the plugin)"
            hist.downloads_failed += 1
        applied += 1

    for item in payload.get("deletions", []):
        row = _own_row(item.get("book_id"))
        if not row:
            skipped += 1
            continue
        result = item.get("result")
        if result in ("deleted", "missing"):
            # Confirmed gone (deleted now, or already absent): the desired
            # state is reached, the row disappears — the history keeps the trace.
            # Tranne quando un conflitto aveva deciso «rimuovi e rimanda»: la
            # stessa riga torna in coda di invio (device_conflicts).
            if not device_conflicts.on_removal_confirmed(db, row, now):
                db.delete(row)
            hist.deletes_done += 1
        elif result == "declined":
            row.status = "delete_declined"
            row.requested_by = row.requested_by or "server"
            device_conflicts.on_removal_declined(db, row)
            hist.deletes_declined += 1
        elif result == "error":
            # Stays pending_delete: it will be re-offered at the next handshake.
            row.last_error = item.get("error") or "deletion failed (no detail from the plugin)"
        else:
            skipped += 1
            continue
        applied += 1

    # Plugin 1.0.6: gli esiti delle sostituzioni e dei file chiesti, in una
    # lista a parte (kolibre_sync.lua, `_sendAck`).
    for item in payload.get("file_results") or []:
        if not isinstance(item, dict):
            skipped += 1
            continue
        if item.get("kind") == "replace":
            ok = _apply_replace_ack(db, current_device, item, now)
        elif item.get("kind") == "file_request":
            ok = device_conflicts.apply_file_request_ack(db, current_device, item, now)
        elif item.get("kind") == "move":
            ok = device_moves.apply_move_ack(db, current_device, item, now)
        elif item.get("kind") == "stats_purge":
            # D3: solo adesso, dopo la conferma del lettore, le stesse righe
            # escono anche dal deposito del server.
            ok = stats_purges.apply_ack(db, current_device, item)
        else:
            ok = False
        if ok:
            applied += 1
        else:
            skipped += 1

    db.commit()
    return {"status": "ok", "applied": applied, "skipped": skipped}


def _upsert_delivered_row(db: Session, device: models.Device, book_id: int, fmt: str,
                          name: Optional[tuple] = None, path=None, file_hash=None,
                          now=None) -> models.DeviceBook:
    """La riga di una copia che il lettore ha preso da se' (catalogo di
    bordo, o una riga «da rivedere» sovrascritta): `requested_by = device`.
    `name` e' il nome che la copia ha sul lettore; senza, il giusto."""
    now = now or datetime.utcnow()
    fmt = (fmt or "").upper()
    row = _row_of_book(db, device.id, book_id, fmt)
    if not row:
        row = models.DeviceBook(device_id=device.id, book_id=book_id, format=fmt)
        db.add(row)
    device_moves.set_device_name(row, name or _canonical(db, book_id, fmt))
    row.status = "synced"
    row.requested_by = "device"
    row.synced_at = now
    row.last_error = None
    row.removed_at = None
    if path:
        row.device_path = path
    if file_hash:
        row.delivery_hash = file_hash
    return row


def _apply_replace_ack(db: Session, device: models.Device, item: dict, now) -> bool:
    """
    Un esito `kind: "replace"` (kolibre_file_updates.lua, replaceOne):
    `result` = replaced | deferred | failed, con `hash` e `path` misurati sul
    lettore quando e' «replaced». Torna False se la voce non e' di questo
    lettore.
    """
    result = item.get("result")
    book_id = item.get("book_id")
    if isinstance(book_id, str) and book_id.startswith(FLAGGED_REPLACE_PREFIX):
        try:
            flagged_id = int(book_id[len(FLAGGED_REPLACE_PREFIX):])
        except ValueError:
            return False
        flagged = db.query(models.DeviceFlaggedBook).filter(
            models.DeviceFlaggedBook.id == flagged_id,
            models.DeviceFlaggedBook.device_id == device.id,
        ).first()
        if flagged is None:
            return False
        if result == "replaced":
            # Quello che faceva la strada vecchia: il libro diventa una copia
            # gestita (come /books/delivered) e la riga «da rivedere» sparisce.
            fmt = (item.get("format") or flagged.pending_action_format or "").upper()
            target = flagged.pending_action_book_id
            db.delete(flagged)
            if target is not None:
                row = _upsert_delivered_row(
                    db, device, target, fmt, path=item.get("path"),
                    file_hash=item.get("hash"), now=now)
                db.flush()
                device_conflicts.on_device_report(db, row)
        elif result == "failed":
            log_message("warning", "sync",
                        f"'{device.name}' could not overwrite the flagged file {flagged.local_path}: "
                        f"{item.get('error') or 'no detail from the plugin'}")
        elif result != "deferred":
            return False
        # «deferred» e «failed»: la riga resta, e si ripropone al giro dopo.
        return True

    if book_id is None or isinstance(book_id, str):
        return False
    row = db.query(models.DeviceBook).filter(
        models.DeviceBook.id == book_id,
        models.DeviceBook.device_id == device.id,
    ).first()
    if row is None:
        return False
    conflict = device_conflicts.open_conflict_for(db, row.id)
    if result == "replaced":
        if item.get("hash"):
            row.delivery_hash = item["hash"]
        if item.get("path"):
            row.device_path = item["path"]
        row.status = "synced"
        row.last_error = None
        device_conflicts.on_device_report(db, row)
        # Fatto quello che si era deciso: se il conflitto resta aperto (il
        # server ha cambiato il file di nuovo nel frattempo) la decisione
        # si riprende da capo.
        device_conflicts.clear_decision(conflict)
    elif result == "failed":
        if row.status == "pending_replace":
            row.status = "synced"
        row.last_error = str(item.get("error") or "replace failed (no detail from the plugin)")[:500]
        device_conflicts.clear_decision(conflict)
    elif result != "deferred":
        return False
    return True


@sync_router.post(
    "/sync/finish",
    responses={200: {"model": SessioneChiusa}},
)
def koreader_sync_finish(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """Closes a v2 session: stamps finished_at, computes the outcome from the
    session counters (any failed download → 'partial'; the plugin may force
    'error'), and prunes this device's history down to the newest 100 rows."""
    hist = _get_history_session(db, current_device.id, payload.get("session_id"))
    hist.finished_at = datetime.utcnow()
    outcome = payload.get("outcome")
    if outcome not in ("ok", "partial", "error"):
        outcome = None
    hist.outcome = outcome or ("partial" if hist.downloads_failed > 0 else "ok")

    # Tempi per fase riportati dal plugin. La colonna detail_json esisteva
    # da sempre ed era NULL in ogni riga: nessuno ci scriveva, quindi di una
    # sincronizzazione da 55 secondi non si poteva sapere DOVE fossero
    # andati. Senza questo ogni ottimizzazione del sync e' alla cieca.
    phases = payload.get("phases")
    if isinstance(phases, dict) and phases:
        # Solo numeri, e arrotondati: e' una diagnostica, non un contratto —
        # e non deve diventare un canale per far scrivere al dispositivo
        # oggetti arbitrari nel database.
        clean = {
            str(k)[:40]: round(float(v), 2)
            for k, v in phases.items()
            if isinstance(v, (int, float))
        }
        if clean:
            hist.detail_json = json.dumps({"phases": clean}, ensure_ascii=False)

    stale_ids = [
        row_id for (row_id,) in db.query(models.DeviceSyncHistory.id)
        .filter(models.DeviceSyncHistory.device_id == current_device.id)
        .order_by(models.DeviceSyncHistory.started_at.desc(), models.DeviceSyncHistory.id.desc())
        .offset(_SYNC_HISTORY_KEEP)
        .all()
    ]
    if stale_ids:
        db.query(models.DeviceSyncHistory).filter(
            models.DeviceSyncHistory.id.in_(stale_ids)
        ).delete(synchronize_session=False)
    db.commit()
    log_message("info", "sync", f"Sessione {hist.session_id} closed for '{current_device.name}': outcome={hist.outcome}")
    return {"status": "ok", "outcome": hist.outcome}


@sync_router.post(
    "/sync/file-actions/ack",
    responses={200: {"model": AzioniSuFileConfermate}},
)
def ack_file_actions(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    Confirms the plugin actually applied the given file_actions[] entries
    (see _build_file_actions) — the "da rivedere" row is deleted once
    acked, same "row disappears when resolved" pattern as DeviceBook's
    pending_delete. Body: {ids: [...]}.
    """
    ids = payload.get("ids") or []
    deleted = (
        db.query(models.DeviceFlaggedBook)
        .filter(models.DeviceFlaggedBook.device_id == current_device.id, models.DeviceFlaggedBook.id.in_(ids))
        .delete(synchronize_session=False)
    )
    db.commit()
    return {"status": "ok", "deleted": deleted}


@sync_router.post(
    "/pages",
    responses={200: {"model": PagineRicevute}},
)
def push_device_pages(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    On-device page counts (GUI display only, per §7 decisions — never written
    to Calibre metadata). Body: {books: [{hash, pages}]}. Only updates
    DeviceBook rows this device already has; a hash that doesn't resolve — or
    resolves to a book the device isn't tracking — counts as unresolved.
    """
    now = datetime.utcnow()
    updated, unresolved = 0, 0
    for item in payload.get("books", []):
        pages = item.get("pages")
        if pages is None or not (item.get("hash") or item.get("calibre_book_id")):
            unresolved += 1
            continue
        match = book_hash_service.resolve_from_item(db, item, device_id=current_device.id)
        if not match:
            unresolved += 1
            continue
        name = _reported_name(item)
        row = (_row_by_name(db, current_device.id, name) if name else None) \
            or _row_of_book(db, current_device.id, match.book_id, match.format)
        if not row:
            unresolved += 1
            continue
        row.device_pages = pages
        row.device_pages_updated_at = now
        updated += 1
    db.commit()
    return {"updated": updated, "unresolved": unresolved}


@sync_router.post(
    "/books/removed",
    responses={200: {"model": LibroToltoDalDispositivo}},
)
def report_book_removed(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    «Questo lettore non vuole piu' questo libro»: lo chiede il plugin, quando
    si tiene premuto un libro nella vista Kolibre e si sceglie «elimina dal
    dispositivo». Corpo: l'identita' del libro, come per `/progress`
    ({hash} oppure {library, calibre_book_id}, piu' {format} facoltativo).

    **Perche' il dispositivo deve passare da qui e non cancellare e basta**
    (ed e' la ragione per cui questo endpoint esiste). Lo stato desiderato —
    «quali libri stanno su questo lettore» — lo tiene il server: e' lui che
    al prossimo handshake offre al dispositivo quello che gli manca. Un
    plugin che cancellasse il file per conto suo si vedrebbe **riconsegnare
    lo stesso libro** alla sincronizzazione dopo, e chi ha premuto «elimina»
    non lo capirebbe mai. Quindi la cancellazione comincia qui, e il file
    sparisce dopo.

    **Il dispositivo poteva gia' AGGIUNGERE** da se' (`/books/delivered`, lo
    sfoglia-catalogo sul lettore): questa e' l'operazione simmetrica, e la
    riga che nasce la' con `requested_by = "device"` se ne va qui.

    **Una riga mai consegnata non si segna, si butta.** Se il libro era in
    coda di invio e non e' mai arrivato, «eliminarlo dal dispositivo» vuol
    dire annullare l'invio: e' quello che fa anche il pulsante del sito
    (`queue_device_book_action`, ramo `queued_delete`), e qui si fa lo
    stesso perche' la domanda e' la stessa.

    **La riga se ne va anche quando il libro era consegnato**, e non diventa
    `pending_delete`: quello stato vuol dire «il server vuole che il
    dispositivo lo cancelli, e aspetta conferma». Qui la conferma e' la
    richiesta stessa — il dispositivo sta per cancellarlo, e lo sa lui. E'
    la stessa scelta che `/sync/ack` fa quando il plugin dichiara
    `result = deleted`: la riga se ne va e la storia ne conserva la traccia.
    """
    if not payload.get("hash") and payload.get("calibre_book_id") is None:
        raise HTTPException(status_code=400,
                            detail="the book's identity or its fingerprint is required")

    # Prima la copia col nome che ha sul lettore (anche se il suo libro e'
    # stato eliminato: la riga resta finche' il lettore non la toglie), poi
    # il libro riconosciuto.
    name = _reported_name(payload)
    by_name = _rows_by_name(db, current_device.id, name) if name else []
    matches = book_hash_service.resolve_identities_from_item(
        db, payload, device_id=current_device.id)
    if not matches and not by_name:
        raise HTTPException(status_code=404, detail="Book not recognised")

    fmt = (payload.get("format") or "").upper() or None
    quante = 0
    for row in by_name:
        db.delete(row)
        quante += 1
    db.flush()
    for book_id in matches:
        query = db.query(models.DeviceBook).filter(
            models.DeviceBook.device_id == current_device.id,
            models.DeviceBook.book_id == book_id,
        )
        # Il formato restringe se c'e'. Senza, se ne va il libro in tutti i
        # formati che stanno su questo lettore: e' quello che vuol dire
        # «togli questo libro», e un plugin che il formato non lo manda non
        # deve lasciare meta' libro indietro.
        if fmt:
            query = query.filter(models.DeviceBook.format == fmt)
        for row in query.all():
            db.delete(row)
            quante += 1
    if quante == 0:
        raise HTTPException(
            status_code=404,
            detail="The book is not on this device: there is nothing to remove",
        )
    db.commit()
    log_message("info", "devices",
                f"Device '{current_device.name}' removed a book it no longer wants "
                f"({quante} row(s) of desired state).")
    return {"status": "ok", "removed": quante}


@sync_router.post(
    "/books/delivered",
    responses={200: {"model": LibroConsegnato}},
)
def report_book_delivered(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    Device-initiated acquisition: the plugin downloaded a book on its own from
    the on-device catalog browser and tells the server to start managing it.
    Body: {calibre_book_id, library, format, path?, hash?}: il nome che la
    copia ha sul lettore (S8). Si riconosce come ogni nome del lettore:
    prima una sua copia con quel nome, poi il numero come id di un libro di
    quella biblioteca (book_hash_service.resolve_by_identity). Dalla 2.0 la
    biblioteca e' obbligatoria: senza, il numero non dice niente.
    """
    calibre_book_id = payload.get("calibre_book_id")
    fmt = (payload.get("format") or "").upper()
    library = payload.get("library")
    if not calibre_book_id or not fmt or not library:
        raise HTTPException(status_code=400, detail="library, calibre_book_id and format are required")
    match = book_hash_service.resolve_by_identity(db, library, calibre_book_id, fmt,
                                                  device_id=current_device.id)
    if match is None:
        raise HTTPException(status_code=404, detail="Book not found")

    row = _upsert_delivered_row(db, current_device, match.book_id, fmt,
                                name=(str(library), int(calibre_book_id), fmt),
                                path=payload.get("path"), file_hash=payload.get("hash"))
    db.commit()
    log_message("info", "sync", f"'{current_device.name}' downloaded from the catalogue the book {match.book_id} ({fmt}, {library})")
    return {"status": "ok", "book_id": row.id}
