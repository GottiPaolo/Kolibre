"""
Le annotazioni che il dispositivo manda al server.

Il mestiere: evidenziazioni e note fatte leggendo su KOReader, spinte al
server col token di dispositivo. Il server le aggancia al libro giusto se
il file e' accoppiato, altrimenti le tiene ORFANE (legate al percorso sul
dispositivo) finche' l'accoppiamento non arriva — il macchinario della
migrazione sta in _shared.py perche' lo usano anche flagged_books e
management. (Trasloco del 20/11/2026: prima era tutto in api/devices.py.)

Le rotte (tutte del plugin, su sync_router):
* POST /api/kolibre/devices/annotations — il push: upsert per identita'
  durevole della nota, mai doppioni da un re-invio;
* POST .../annotations/reconcile — non fa piu' niente (26/11/2026): resta
  solo perche' i plugin fino al 1.0.2 lo chiamano;
* POST .../annotations/auto-pair — il tentativo di adozione automatica
  delle orfane quando spunta l'accoppiamento.

**La regola (26/11/2026): la Sync non cancella mai le note.** Puo'
aggiungerle e modificarle; si cancellano solo dal sito. E una nota
cancellata dal sito non torna con la Sync successiva, anche se sul lettore
c'e' ancora (vedi `_scegli_fra_le_righe`).

Regola trasversale: l'idempotenza. Il plugin puo' rimandare lo stesso
lotto dopo un timeout senza creare copie: ogni nota viaggia con la sua
identita' durevole (vedi services/identita_durevole) e il push e' un
upsert, non un insert.
"""

from typing import Optional

from fastapi import BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from ... import models, database, auth

from ...logging_utils import log_message
from ...services import book_hash_service, capitoli_delle_note, highlight_position, stats_purges
from ...schemas_risposte import AnnotazioniRicevute, AnnotazioniRiconciliate, OrfaneMigrate

from ._shared import (
    sync_router, _istante_della_nota, _scegli_fra_le_righe,
)


@sync_router.post(
    "/annotations",
    responses={200: {"model": AnnotazioniRicevute}},
)
def push_device_annotations(
    payload: dict,
    background: BackgroundTasks,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    Bulk upload of KOReader annotations read straight from .sdr sidecar files
    (see main.lua's syncAnnotations) — device-token authed, unlike the rest
    of /api/annotations which is JWT/human. Body: {annotations: [{hash,
    text, comment, chapter, page, pos0, pos1, color, path}]}, plus the
    book's name on the device (`library`, `calibre_book_id`, `format`: the
    plugin protocol keeps those field names, S8). Dedup/update key is
    (user, book_id, koreader_pos0): re-syncing the same highlight after an
    edit on the device updates it in place instead of duplicating it.

    **Un'annotazione di un file che Kolibre non riconosce non si raccoglie**
    (N2, blocco C6 di F3, 02/12/2026; scelta di Paolo: «se le note non le
    abbiamo non ci accorgeremo mai, poco male»). Fino alla 1.x diventava
    una nota orfana (`orphan_highlights`). Adesso resta sul lettore: si
    conta in `not_collected`, e il suo file va in `orphan_paths`, cosi' il
    plugin prova a riconoscerlo per contenuto (/annotations/auto-pair). Se
    il file entra in biblioteca, le note arrivano alla sincronizzazione
    dopo. `orphaned` resta a zero (vedi il debito in schemas_risposte,
    AnnotazioniRicevute); `unresolved` conta, come prima, le note senza
    percorso e quelle di un libro eliminato.

    **Il capitolo** (Q22, modello (P), 03/12/2026). Il server non compone
    piu' niente: `chapter` come lo manda il lettore e' il titolo del
    capitolo piu' interno secondo l'indice della SUA copia del libro, e si
    tiene cosi' com'e' come etichetta del lettore, un pezzo solo (se arriva
    con « ▸ », dalla patch di KOReader della comunita', resta l'ultimo
    pezzo). Il capitolo che si mostra e che va in Obsidian si calcola dal
    punto della nota quando serve (services/capitoli_delle_note.py); per un
    PDF, o una nota senza punto, vale l'etichetta. Fino ad allora qui si
    componeva un percorso «Parte ▸ Capitolo» per i PDF (dalla pagina) e il
    convertitore lo componeva per gli EPUB (dal CFI).
    """
    items = payload.get("annotations", [])
    created, updated, unresolved, not_collected = 0, 0, 0, 0
    # Note che il lettore ha ancora e il sito ha cancellato: restano
    # cancellate (vedi _scegli_fra_le_righe).
    kept_deleted = 0
    # Distinct local_path values that didn't resolve THIS call — returned
    # to the plugin so it can try to auto-resolve each one via content
    # fingerprint (_identifyFileByContent + /annotations/auto-pair) right
    # after a routine sync, instead of only ever finding out about them
    # during a full device-init scan or a human trip through "Da rivedere".
    orphan_paths = set()
    # **Le note di un libro eliminato non rinascono** (F1, 30/11/2026). Il
    # libro e' stato eliminato dalla biblioteca e le sue note sono nel
    # cestino; un lettore che ha ancora il file (la rimozione arriva alla
    # sua prossima Sync) le rimanda. Senza questo diventerebbero orfane — o
    # peggio, il percorso le riattaccherebbe al libro morto e ne
    # registrerebbe l'impronta. Una query sola per tutto il lotto.
    #
    # Dal 01/12/2026 (D3) la protezione vale finche' la rimozione forzata
    # non e' arrivata a QUESTO lettore (stats_purges.protected_hashes):
    # dopo, un file con quell'impronta e' un libro nuovo.
    impronte_del_lotto = {i.get("hash") for i in items if isinstance(i, dict) and i.get("hash")}
    di_libri_eliminati = set(stats_purges.protected_hashes(db, current_device.id, impronte_del_lotto))
    for item in items:
        file_hash = item.get("hash")
        text = item.get("text")
        if not text or not (file_hash or item.get("calibre_book_id")):
            continue
        if file_hash in di_libri_eliminati and not book_hash_service.resolve_by_identity(
                db, item.get("library"), item.get("calibre_book_id"), item.get("format"),
                device_id=current_device.id):
            unresolved += 1
            continue
        match = book_hash_service.resolve_from_item(db, item, device_id=current_device.id)
        local_path = item.get("path")
        if not match:
            # L'impronta non risolve: prima di lasciare la nota sul lettore
            # si guarda l'elenco dei libri DI QUESTO dispositivo, per percorso.
            #
            # Non e' una congettura come il titolo indovinato dal nome del
            # file: e' una cosa che il server SA perche' l'ha fatta lui. Se
            # esiste una riga DeviceBook per (questo dispositivo, questo
            # percorso), quel file e' quel libro — gliel'abbiamo consegnato
            # noi, a quell'indirizzo.
            #
            # Caso reale che l'ha fatto emergere (04/10/2026): «Nel Paese dei
            # Ciechi» su un Mac che legge da una cartella OneDrive. Il libro
            # risultava inviato e presente sia nel pannello del dispositivo
            # sia nel plugin, con `status: synced` e il percorso identico a
            # quello dell'annotazione — eppure ogni evidenziazione finiva fra
            # le orfane, perche' i tre livelli di risoluzione guardano tutti e
            # tre un'IMPRONTA, e l'impronta di quel file era cambiata sotto
            # (una cartella sincronizzata riscrive i file).
            #
            # L'impronta puo' cambiare; il fatto che quel file sia quel libro
            # no. Questo gradino rende la mappa piu' forte del checksum.
            match = _risolvi_per_percorso_dispositivo(db, current_device.id, local_path)
            if match:
                # Si impara l'impronta nuova, cosi' la prossima volta risolve
                # al primo livello senza ripassare da qui.
                book_hash_service.record_device_hash(db, match.book_id, match.format, file_hash)
        if not match:
            # N2: un libro che Kolibre non riconosce. La nota resta sul
            # lettore (vedi il docstring).
            if local_path:
                not_collected += 1
                orphan_paths.add(local_path)
            else:
                unresolved += 1
            continue

        pos0 = item.get("pos0")
        if pos0:
            righe = db.query(models.Highlight).filter(
                # user_id: senza, la ricerca del duplicato trova la nota di
                # UN ALTRO utente sulla stessa riga dello stesso libro (lo
                # xpointer di crengine e' deterministico per lo stesso EPUB,
                # quindi due persone che evidenziano lo stesso paragrafo
                # producono lo stesso pos0) e la riscrive con la propria. Il
                # gemello _migrate_device_highlights_to_new_book filtra per
                # utente apposta e lo spiega; qui mancava.
                models.Highlight.user_id == current_device.user_id,
                models.Highlight.book_id == match.book_id,
                models.Highlight.koreader_pos0 == pos0,
            ).all()
        else:
            # PDFs have no crengine xpointer at all (pos0 is EPUB-only), so
            # this isn't a rare edge case — without a fallback key, every
            # PDF highlight re-synced from the device duplicated on every
            # single sync (confirmed as a real gap, not hypothetical: the
            # dedup key was pos0-only, so pos0 missing meant no lookup ran
            # at all). (page, text) is the best available substitute.
            righe = db.query(models.Highlight).filter(
                # Vedi il filtro per utente del ramo qui sopra.
                models.Highlight.user_id == current_device.user_id,
                models.Highlight.book_id == match.book_id,
                models.Highlight.koreader_pos0.is_(None),
                models.Highlight.page == item.get("page"),
                models.Highlight.text == text,
            ).all()
        existing, nel_cestino = _scegli_fra_le_righe(righe)
        if nel_cestino:
            kept_deleted += 1
            continue

        chapter = capitoli_delle_note.etichetta(item.get("chapter"))

        # The device is the source of truth for the real creation date —
        # applied on update too, not
        # just insert, so a highlight synced late (e.g. its book only just
        # got matched) self-heals to its real date on THIS sync rather than
        # staying stuck at whatever day its row first happened to be
        # created — confirmed real: a highlight known to date from
        # 11/02/2025 turned up dated to a much later sync day.
        #
        # Pero' solo l'istante VERO (plugin 1.0.3) riscrive la data di una
        # nota gia' qui: l'ora locale di un plugin vecchio e' sbagliata di
        # un'ora o due, e rimetterla disfarebbe la correzione (vedi
        # _istante_della_nota).
        hl_datetime, vero_utc = _istante_della_nota(item)
        if existing:
            existing.text = text
            # `or existing.comment`, not a plain assignment: a note written
            # in Kolibre must survive a sync from a device that doesn't have
            # it. KOReader only sends a "note" when one was typed ON the
            # device, so a plain assignment wiped every web-written note at
            # the next sync. A note cleared on the device won't propagate as
            # a deletion: losing an erasure is recoverable, losing the text
            # isn't.
            existing.comment = item.get("comment") or existing.comment
            existing.color = item.get("color") or existing.color
            existing.chapter = chapter or existing.chapter
            existing.koreader_pos1 = item.get("pos1") or existing.koreader_pos1
            existing.page = item.get("page") or existing.page
            if hl_datetime and vero_utc:
                existing.created_at = hl_datetime
                existing.created_at_origin = "utc"
            updated += 1
        else:
            db.add(models.Highlight(
                user_id=current_device.user_id, device_id=current_device.id,
                book_id=match.book_id,
                text=text, comment=item.get("comment"), chapter=chapter,
                page=item.get("page"), koreader_pos0=pos0, koreader_pos1=item.get("pos1"),
                color=item.get("color") or "yellow", source="device",
                **({"created_at": hl_datetime} if hl_datetime else {}),
                created_at_origin="utc" if (hl_datetime and vero_utc) else None,
            ))
            created += 1
    db.commit()
    log_message(
        "info", "annotations",
        f"From '{current_device.name}': {created} new, {updated} updated, "
        f"{not_collected} of books outside the library left on the device, {unresolved} discarded, "
        f"{kept_deleted} deleted on the server and left deleted",
    )
    # Le note appena arrivate non hanno ancora il loro punto nel libro:
    # tradurre l'indirizzo di KOReader vuol dire aprire l'EPUB, troppo lento
    # per farlo qui. Si fa SUBITO DOPO aver risposto, invece di aspettare il
    # giro periodico: il dispositivo non aspetta un millisecondo in piu', e
    # chi apre il lettore trova le note gia' al loro posto.
    if created or updated:
        background.add_task(highlight_position.converti_subito_le_nuove)
    return {
        "status": "ok", "created": created, "updated": updated, "unresolved": unresolved, "orphaned": 0,
        "not_collected": not_collected, "kept_deleted": kept_deleted, "orphan_paths": sorted(orphan_paths),
    }


@sync_router.post(
    "/annotations/reconcile",
    responses={200: {"model": AnnotazioniRiconciliate}},
)
def reconcile_device_annotations(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    Non cancella piu' niente (26/11/2026). Resta perche' i plugin fino al
    1.0.2 la chiamano dopo ogni invio, e un errore li farebbe riprovare.

    **Cosa faceva.** Il plugin mandava, per ogni libro, le chiavi delle note
    che aveva ancora, e qui finivano nel cestino quelle del dispositivo che
    mancavano. Il caso che l'ha condannata: un libro riscaricato dopo aver
    perso il sidecar, poi una nota nuova, e tutte le note di prima di quel
    dispositivo su quel libro finivano nel cestino.

    **La regola:** «Il plugin di KOReader non deve mai eliminare
    note. Si eliminano solo dal server». La Sync aggiunge e modifica; per
    cancellare c'e' il sito. Le 7 finite nel cestino per questa via restano
    dove sono finche' non si decide altrimenti (26/11/2026).
    """
    return {"status": "ok", "deleted": 0}


@sync_router.post(
    "/annotations/auto-pair",
    responses={200: {"model": OrfaneMigrate}},
)
def auto_pair_orphan_annotations(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_device: models.Device = Depends(auth.get_current_device),
):
    """
    Device-token counterpart of queue_flagged_book_action's 'pair' branch —
    same effect (record_device_hash), same non-destructive guarantee (touches no file on the device, only server-
    side bookkeeping), just triggered automatically by the plugin right
    after a routine annotation push instead of requiring a human trip
    through "Da rivedere".

    Root-cause fix for the Kindle case (confirmed against real data): a
    Kindle re-packages EPUBs on
    transfer, so its partial-MD5 never matches BookHash.file_hash — every
    highlight from such a file stays on the device (N2: not collected) on
    EVERY sync until the file is recognized. The plugin now follows up
    push_device_annotations' `orphan_paths` with a content-identify call
    (_identifyFileByContent, existing endpoint /identify-file) for each
    still-unresolved file, and on a match calls this endpoint with the
    result — closing the gap upstream instead of relying on manual review.

    Body: {local_path, file_hash, library, calibre_book_id, format}. All
    required — this never guesses a candidate itself, it only registers one
    the plugin already got a confident fingerprint match for. `library` e
    `calibre_book_id` sono il nome del libro nel protocollo del plugin (S8):
    il numero e' l'id del libro, o il nome che la copia ha su QUESTO lettore
    (`resolve_by_identity`). Un nome che non porta a nessun libro e' un 404.

    Also drops any DeviceFlaggedBook row for the same (device, local_path):
    once auto-paired here, that file is resolved and would otherwise sit in
    "Da rivedere" forever pointing at a book that's already been handled.
    """
    local_path = payload.get("local_path")
    file_hash = payload.get("file_hash")
    library = payload.get("library")
    calibre_book_id = payload.get("calibre_book_id")
    format = payload.get("format") or "EPUB"
    if not local_path or not file_hash or not library or not calibre_book_id:
        raise HTTPException(status_code=400, detail="local_path, file_hash, library and calibre_book_id are required")

    match = book_hash_service.resolve_by_identity(
        db, library, calibre_book_id, format, device_id=current_device.id)
    if match is None:
        raise HTTPException(status_code=404, detail=f"Book {library}:{calibre_book_id}:{format} not found")
    book_hash_service.record_device_hash(db, match.book_id, match.format or format, file_hash)
    # Fino al blocco C6 qui si spostavano sul libro le note orfane di quel
    # file. Con N2 non ce ne sono: le note arrivano alla prossima Sync, ora
    # che l'impronta risolve.
    flagged = db.query(models.DeviceFlaggedBook).filter(
        models.DeviceFlaggedBook.device_id == current_device.id,
        models.DeviceFlaggedBook.local_path == local_path,
    ).first()
    if flagged:
        db.delete(flagged)
    db.commit()
    log_message(
        "info", "annotations",
        f"Auto-pair from '{current_device.name}': {local_path} -> book {match.book_id} ({library}:{calibre_book_id})",
    )
    return {"status": "ok", "migrated_highlights": 0}


def _risolvi_per_percorso_dispositivo(db: Session, device_id: int, local_path: Optional[str]):
    """
    Il libro che QUESTO dispositivo tiene a QUESTO percorso, se c'e'.

    E' l'ultimo gradino prima di dichiarare orfana un'annotazione, e il solo
    che non passa da un'impronta. Vale perche' la riga DeviceBook la scrive il
    server quando consegna il file: non e' una somiglianza, e' un registro di
    cio' che e' stato fatto.

    Si escludono le righe segnate come rimosse dal dispositivo: quel percorso
    puo' essere stato riusato per un altro libro, e in quel caso non si sa piu'
    niente — meglio un'orfana che un'attribuzione sbagliata.

    Se per lo stesso percorso ci fossero piu' righe vive non si sceglie: un
    percorso che punta a due libri e' una contraddizione, e indovinare qui
    vorrebbe dire scrivere l'evidenziazione nel libro sbagliato.
    """
    if not local_path:
        return None
    righe = (
        db.query(models.DeviceBook)
        .filter(
            models.DeviceBook.device_id == device_id,
            models.DeviceBook.device_path == local_path,
            models.DeviceBook.removed_at.is_(None),
        )
        .all()
    )
    # Una copia il cui libro non c'e' piu' (`book_id` nullo: la riga resta
    # finche' il lettore non ha tolto il file) non e' un libro a cui
    # attaccare una nota.
    if len(righe) != 1 or righe[0].book_id is None:
        return None
    r = righe[0]
    return book_hash_service.BookMatch(book_id=r.book_id, format=r.format)
