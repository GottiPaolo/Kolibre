"""
La sessione di sincronizzazione del lettore in v1 (tappa 4 del piano API,
parte 4.1):

    POST /api/v1/device-sync/handshake   inizio: che cosa scaricare, togliere, rinominare
    POST /api/v1/device-sync/ack         gli esiti dei file di un lotto
    POST /api/v1/device-sync/finish      la chiusura del giro

**Da zero.** E' il cuore del protocollo del plugin KOReader. Le rotte
vecchie (`/api/kolibre/devices/sync`, `/sync/ack`, `/sync/finish`) restano
montate e identiche: le usano i lettori col plugin 1.0.14 finche' non si
aggiornano. Qui le stesse funzioni (api/devices/sync.py), con:
  * il solo token del lettore (`kolibre_tok_...`): un JWT o un token
    d'applicazione rispondono 401;
  * gli errori nella busta di v1: il 426 della versione minima del plugin
    (`plugin_too_old`), il 409 di una sessione gia' aperta
    (`sync_session_open`), il 404 di una sessione che non c'e'
    (`sync_session_not_found`);
  * gli indirizzi di v1 in `sends[]`: il file (`/api/v1/books/{id}/download`,
    che dalla tappa 4 apre anche il lettore, con la regola M3) e la foto
    dell'autore per la cartella (`/api/v1/authors/{id}/photo/thumbnail`);
  * niente `file_actions[]`: le azioni sui «da rivedere» venivano da
    `device_flagged_books`, che nessun plugin da 1.0.0 in su scrive (vuota
    in produzione, misurato il 12/12/2026, tolta con la migrazione 38); con
    lei si ritirano anche la
    loro conferma (`sync/file-actions/ack`, senza versione v1) e la pagina
    del sito.

**Le chiavi dei libri sono quelle nuove** (strada A, decisa da pm il
12/12/2026; api/device_sync_v1_keys.py): una copia si chiama
`"<book_id>:<FORMATO>"`, coi campi `book_id` (l'id del libro, `books.id`)
e `format`; la riga della copia (`device_books.id`) e' `copy_id`, sia in
uscita (`sends`, `removes`, `moves`) sia negli esiti dell'`ack`. Il server
traduce nel nome vecchio (`library`, `calibre_book_id`) prima di chiamare
la funzione vecchia, e indietro nella risposta (`KeyTranslator`). Un
manifesto con voci vecchie (`library`, `calibre_book_id`) riceve il 409
`key_conversion_required`: il plugin deve convertire prima
(`/key-conversion`).

**Salvaguardia 1 della conversione** (nessun file tolto per colpa di una
chiave): una rimozione o un cambio di nome si manda in v1 solo se la
chiave nuova indica proprio quella copia (`KeyTranslator.key_of_name`), e
una rimozione solo se la copia e' di un libro che chi possiede il lettore
vede, o se il suo nome e' nell'ultimo manifesto che il lettore ha mandato.
Cosi' una voce rimasta col nome vecchio (`unresolved` della conversione)
non riceve mai una rimozione: la riga resta com'e' sul server, da
riconciliare. Le mappe `server_pages` e `delivered_at` (informative)
lasciano fuori i nomi che la v1 non nomina.

La logica non sta qui: si chiama la funzione della rotta vecchia, con la
stessa sessione e lo stesso lettore, e si cambia solo la forma.
"""

from contextlib import contextmanager
from urllib.parse import unquote

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..logging_utils import log_message
from ..schemas_v1_device_sync_session import BatchAcknowledged, SyncHandshake, SessionClosed
from .device_sync_v1_keys import BookVisibility, KeyTranslator, new_key, no_old_keys, old_name_of_key
from .devices import sync as sync_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError, code_for_status

router = APIRouter(prefix="/api/v1/device-sync", tags=["device-sync"], responses=V1_ERROR_RESPONSES,
                   dependencies=[Depends(auth.get_current_device), Depends(no_old_keys)])

Author = models.CATALOG_MODELS.Author

_FOTO_VECCHIA = "/api/kolibre/authors/"


@contextmanager
def _v1_errors():
    """Un `HTTPException` delle funzioni vecchie diventa la busta di v1. Il
    testo resta quello di prima: il plugin lo mostra a chi legge."""
    try:
        yield
    except HTTPException as e:
        testo = str(e.detail)
        if e.status_code == 426:
            codice = "plugin_too_old"
        elif e.status_code == 409 and "sync session is already open" in testo:
            codice = "sync_session_open"
        elif e.status_code == 404 and "session_id" in testo:
            codice = "sync_session_not_found"
        else:
            codice = code_for_status(e.status_code)
        raise ApiError(e.status_code, codice, testo) from None


def _foto_v1(db: Session, indirizzo):
    """`/api/kolibre/authors/<nome>/photo/thumbnail` → la stessa foto per id
    (`/api/v1/authors/<id>/photo/thumbnail`), o null se l'autore non si
    trova piu'."""
    if not indirizzo or not indirizzo.startswith(_FOTO_VECCHIA):
        return indirizzo
    nome = unquote(indirizzo[len(_FOTO_VECCHIA):].rsplit("/photo/", 1)[0])
    riga = db.query(Author.id).filter(Author.name == nome).first()
    return f"/api/v1/authors/{riga[0]}/photo/thumbnail" if riga else None


def _send_v1(db: Session, s: dict) -> dict:
    return {
        "copy_id": s["book_id"], "book_id": s["calibre_book_id"],
        "format": s["format"], "title": s.get("title"), "author": s.get("author"),
        "download_url": f"/api/v1/books/{s['calibre_book_id']}/download?format={s['format']}",
        "folder_cover_url": _foto_v1(db, s.get("folder_cover_url")),
        "delivery_hash": s.get("delivery_hash"), "server_pages": s.get("server_pages"),
    }


#: Le due liste del manifesto che il lettore manda nell'handshake.
_MANIFESTO = ("managed_books", "missing_books")


def _book_ids(voci) -> list:
    return [v["book_id"] for v in voci
            if isinstance(v, dict) and isinstance(v.get("book_id"), int) and not isinstance(v["book_id"], bool)]


def _mappa_v1(chiavi: KeyTranslator, mappa: dict, manifesto: set) -> dict:
    """Una mappa `"<biblioteca>:<numero>:<FORMATO>" -> valore` della
    funzione vecchia nelle chiavi v1; i nomi che la v1 non nomina restano
    fuori."""
    fuori = {}
    for chiave, valore in mappa.items():
        nome = old_name_of_key(chiave)
        if nome is None:
            continue
        copia = nome[1] if chiavi.has_copy_of(nome[1], nome[2]) else None
        nuova = chiavi.key_of_name(nome, copia, manifesto)
        if nuova is not None:
            fuori[nuova] = valore
    return fuori


@router.post("/handshake", response_model=SyncHandshake)
def handshake(payload: dict = Body(...), db: Session = Depends(database.get_db),
              lettore: models.Device = Depends(auth.get_current_device)):
    """
    L'inizio di una sincronizzazione (protocollo 2, come la rotta vecchia):
    il lettore manda il suo manifesto (`managed_books`: voci `{book_id,
    format, hash, path, pages}`; `missing_books`: `{book_id, format,
    reason}`), la versione del plugin e le capacita'; il server riconcilia
    e risponde con `sends`, `removes`, `moves`, le stime delle pagine, le
    date di consegna, le statistiche da togliere, il ripristino e i
    dizionari in coda. 409 `key_conversion_required` per una voce con le
    chiavi vecchie (`library`, `calibre_book_id`), prima di scrivere
    qualunque cosa; 426 `plugin_too_old` sotto la versione minima, 409
    `sync_session_open` se un altro giro e' aperto da meno di dieci minuti.
    """
    # Tutte le voci si traducono PRIMA di chiamare la funzione vecchia: una
    # voce vecchia (409) ferma il giro prima che si scriva qualunque cosa.
    chiavi = KeyTranslator(db, lettore)
    corpo = dict(payload)
    for campo in _MANIFESTO:
        if isinstance(payload.get(campo), list):
            chiavi.prefetch(_book_ids(payload[campo]))
            corpo[campo] = [chiavi.item(voce) for voce in payload[campo]]
    with _v1_errors():
        r = sync_v0.koreader_sync_handshake(corpo, db=db, current_device=lettore)

    righe = {riga.id: riga for riga in db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == lettore.id)}
    manifesto = {(k.library, k.number) for k in db.query(models.DeviceManifestKey).filter(
        models.DeviceManifestKey.device_id == lettore.id)}
    visibile = BookVisibility(db, lettore)
    # Le cartelle dei numeri che la risposta nomina, in una query sola.
    nomi = [old_name_of_key(k) for k in list(r["server_pages"]) + list(r["delivered_at"])]
    chiavi.prefetch([n[1] for n in nomi if n] + [x["calibre_book_id"] for x in r["removes"]]
                    + [m["from"]["calibre_book_id"] for m in r["moves"]])
    removes, moves, trattenute = [], [], 0
    for x in r["removes"]:
        riga = righe.get(x["book_id"])
        nome = (x["library"], x["calibre_book_id"], x["format"])
        chiave = chiavi.key_of_name(nome, riga.book_id, manifesto) if riga is not None else None
        del_lettore = riga is not None and (
            (riga.book_id is not None and visibile(riga.book_id)) or (nome[0], nome[1]) in manifesto)
        if chiave is None or not del_lettore:
            trattenute += 1
            continue
        removes.append({"copy_id": x["book_id"], "book_id": int(nome[1]), "format": nome[2],
                        "title": x.get("title"), "expected_path": x.get("expected_path"),
                        "forced": bool(x.get("forced"))})
    for m in r["moves"]:
        riga = righe.get(m["book_id"])
        da = (m["from"]["library"], m["from"]["calibre_book_id"], m["from"]["format"])
        chiave_da = chiavi.key_of_name(da, riga.book_id, manifesto) if riga is not None else None
        if chiave_da is None:
            trattenute += 1
            continue
        moves.append({"copy_id": m["book_id"], "from": chiave_da,
                      "to": new_key(m["to"]["calibre_book_id"], m["to"]["format"]),
                      "title": m.get("title"), "author": m.get("author"), "local_path": m.get("local_path")})
    if trattenute:
        log_message("info", "sync", f"'{lettore.name}': {trattenute} removal(s) or rename(s) not sent in v1 "
                                    f"(the copy has no v1 key on the device: kept, to reconcile)")
    return {
        "session_id": r["session_id"], "library_token": r["library_token"], "ids_epoch": r["ids_epoch"],
        "sends": [_send_v1(db, s) for s in r["sends"]],
        "removes": removes,
        "server_pages": _mappa_v1(chiavi, r["server_pages"], manifesto),
        "delivered_at": _mappa_v1(chiavi, r["delivered_at"], manifesto),
        "moves": moves, "stats_purges": r["stats_purges"], "restore_request": r["restore_request"],
        "dictionaries": r["dictionaries"], "settings": r["settings"],
    }


def _esito_v1(voce):
    """Un esito dell'ack v1 nei campi della funzione vecchia: la riga della
    copia e' `copy_id` (la vecchia la chiama `book_id`). Un `book_id` in un
    esito v1 non vale: e' l'id di un libro, non di una copia, e l'esito si
    salta come uno che non si capisce."""
    if not isinstance(voce, dict):
        return voce
    fuori = {k: v for k, v in voce.items() if k not in ("book_id", "copy_id")}
    if "copy_id" in voce:
        fuori["book_id"] = voce["copy_id"]
    return fuori


@router.post("/ack", response_model=BatchAcknowledged)
def ack(payload: dict = Body(...), db: Session = Depends(database.get_db),
        lettore: models.Device = Depends(auth.get_current_device)):
    """
    Gli esiti di un lotto, come la rotta vecchia: `session_id`,
    `downloads` (`{copy_id, ok, path, hash, pages, error}`), `deletions`
    (`{copy_id, result, error}`), `file_results` (`{kind: "move", copy_id,
    result, path, hash, error}` e `{kind: "stats_purge", ids, result}`).
    `copy_id` e' la riga della copia ricevuta in `sends`, `removes`,
    `moves`. 404 `sync_session_not_found` per una sessione che non e' di
    questo lettore.
    """
    corpo = dict(payload)
    for campo in ("downloads", "deletions", "file_results"):
        if isinstance(payload.get(campo), list):
            corpo[campo] = [_esito_v1(voce) for voce in payload[campo]]
    with _v1_errors():
        r = sync_v0.koreader_sync_ack(corpo, db=db, current_device=lettore)
    return {"applied": r["applied"], "skipped": r["skipped"]}


@router.post("/finish", response_model=SessionClosed)
def finish(payload: dict = Body(...), db: Session = Depends(database.get_db),
           lettore: models.Device = Depends(auth.get_current_device)):
    """La chiusura del giro (`session_id`, `outcome`, `phases`), come la
    rotta vecchia."""
    with _v1_errors():
        r = sync_v0.koreader_sync_finish(payload, db=db, current_device=lettore)
    return {"outcome": r["outcome"]}
