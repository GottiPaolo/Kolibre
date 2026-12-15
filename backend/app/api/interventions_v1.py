"""
La pagina Interventi nella nuova API (tappa 3 del piano API, parte 3c,
sezione 4.10): `/api/v1/interventions/...`.

    proposte di lettura   GET    read-suggestions
                          POST   read-suggestions/reject
                          POST   read-suggestions/unreject
    doppioni              GET    duplicates
                          POST   duplicates/scan                         (202)
                          GET    duplicates/distinct
                          POST   duplicates/distinct
                          DELETE duplicates/distinct/{pair_id}
                          POST   duplicates/merge
                          POST   duplicates/merge-identical
    copie sui lettori     GET    orphaned-device-copies
                          POST   orphaned-device-copies/forget
                          POST   orphaned-device-copies/schedule-removal
    nomi riservati        GET    reserved-library-slugs
    legame coi lettori    GET    device-health
                          POST   device-health/check                     (202)
                          POST   device-health/recompute-fingerprints    (202)
                          POST   device-health/forget-missing
    conflitti coi lettori GET    device-conflicts
                          POST   device-conflicts/resolve-by-book
                          POST   device-conflicts/scan                   (202, amministratore)
                          POST   device-conflicts/{conflict_id}/resolve

**Da zero.** La pagina Interventi raccoglie le cose che aspettano una
decisione di una persona (vedi la testa di services/operations/
interventions.py, dove sta la logica delle rotte vecchie, tolte con lo
stacco della 7a). Qui le
stesse cose hanno nomi inglesi, gli istanti con la «Z», gli elenchi nella
busta `{items, pagination}` e gli errori nella busta `{error: {code,
message, details}}`.

**La logica non si riscrive.** Ogni rotta chiama la funzione di
services/operations, o il servizio che quella chiama, e ne traduce la risposta. Le due
cose che il lettore legge alla sincronizzazione — la rimozione di una copia
(`schedule-removal`) e le decisioni sui conflitti (`resolve`) — passano dalle
funzioni dei servizi (`libri_scomparsi.fai_cancellare_dal_lettore`,
`device_conflicts.decide`), le stesse che usava la rotta vecchia fino alla
7a: il lettore riceve esattamente quello che riceveva.
Il protocollo del lettore (token `kolibre_tok_`) non passa di qui.

**I giri lunghi sono lavori della coda.** La ricerca dei doppioni, il
controllo del legame coi lettori, il ricalcolo delle impronte e il controllo
dei conflitti rispondono 202 col lavoro (services/intervention_jobs.py e
services/system_jobs.py), nella forma di `/api/v1/jobs`. Se un lavoro
uguale e' gia' in coda o in corso: 409 `job_already_running`, col suo
`job_id` solo per chi lo vede in `/api/v1/jobs`.

**Una differenza voluta dalla rotta vecchia** (fino alla 7a). `duplicates/merge` e
`duplicates/merge-identical` mettono i libri accorpati nel cestino dei libri
(30 giorni, come «elimina» di `DELETE /api/v1/books/{book_id}`), come dice il
piano (D5); le rotte vecchie li cancellavano dal catalogo.

**I permessi** sono quelli che avevano le rotte vecchie, tenuti dopo la 7a:
  * le proposte di lettura, i doppioni e le coppie si leggono se si legge la
    biblioteca (404 `library_not_found` altrimenti); cercare, dichiarare
    «sono diversi», ritirare e accorpare chiedono di poterla modificare (403
    `library_permission_denied`), e i libri del corpo devono essere visibili
    (404 `book_not_found`) e modificabili;
  * le copie sui lettori e i conflitti sono quelli dei lettori di chi chiede:
    quelli di un'altra persona non si vedono e non si decidono (404);
  * il controllo dei conflitti e' dell'amministratore (403 `admin_required`),
    perche' guarda i lettori di tutti;
  * il ricalcolo delle impronte chiede di poter modificare le biblioteche
    dei libri indicati, come dice il piano (la rotta vecchia non lo chiedeva).
"""

from contextlib import contextmanager
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..istanti import istante_z
from ..logging_utils import log_message
from ..schemas_v1_actions import JobAccepted
from ..schemas_v1_interventions import (
    BookIdRequest, ConflictsResolved, DeviceBookIdsRequest, DeviceConflictPage, DeviceHealth,
    DistinctPairPage, DistinctPairRemoved, DistinctPairsRecorded, DistinctPairsRequest, DuplicateScan,
    FingerprintItemsRequest, LibraryRequest, MergeIdenticalResult, BookMergeRequest, BookMergeResult,
    MissingFilesForgotten, OrphanedCopiesForgotten, OrphanedDeviceCopyPage, ReadSuggestionPage,
    ReadSuggestionRejected, ReadSuggestionRestored, RemovalScheduled, ReservedLibrarySlugPage,
    ResolveByBookRequest, ResolveConflictRequest,
)
from ..services import (book_records, duplicates, intervention_jobs, jobs, libri_scomparsi, permessi,
                        salute_dei_lettori, system_jobs)
from ..services.operations import interventions as interventions_v0
from ..services.operations.libraries import cartelle_dei_libri
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/interventions", tags=["interventions"], responses=V1_ERROR_RESPONSES)

_ACCEPTED = {202: {"model": JobAccepted}}


# ── Errori, biblioteche, istanti, pagine ─────────────────────────────────

#: Il `detail` di un `HTTPException` delle funzioni vecchie → il codice v1.
_CODICI = {
    "Book not found": "book_not_found",
    "Pair not found": "pair_not_found",
}


@contextmanager
def _v1_errors():
    """Intorno a una chiamata alle funzioni di services/operations: un
    `HTTPException` diventa un `ApiError`. 403 e' sempre
    `library_permission_denied`; un 400 (un corpo che non va) e' 422
    `validation_error`."""
    try:
        yield
    except HTTPException as e:
        dettaglio = str(e.detail)
        if e.status_code == 403:
            raise ApiError(403, "library_permission_denied", dettaglio) from None
        codice = _CODICI.get(dettaglio)
        if codice is not None:
            raise ApiError(e.status_code, codice, dettaglio) from None
        if e.status_code == 400:
            raise ApiError(422, "validation_error", dettaglio) from None
        raise


def _library(db: Session, utente: models.User, library_slug: str, *, write: bool = False) -> models.LiveLibrary:
    """La biblioteca viva con questa cartella, se chi chiede la legge (404
    `library_not_found` altrimenti, senza dire se non c'e' o non si vede) e,
    con `write`, se la puo' modificare (403 `library_permission_denied`)."""
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library_slug).first()
    if riga is None or not permessi.puo_leggere(db, utente, riga):
        raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                       {"library_slug": library_slug})
    if write and not permessi.puo_modificare(db, utente, riga):
        raise ApiError(403, "library_permission_denied", f"You cannot edit the '{riga.name}' library.",
                       {"library_slug": library_slug, "required_permission": "can_edit"})
    return riga


def _z(testo: Optional[str]) -> Optional[str]:
    """Un istante scritto dalle funzioni vecchie (`quando`, o una data del
    catalogo) nella forma di v1, `...Z`. Un testo che non e' un istante: None."""
    if not testo:
        return None
    try:
        return istante_z(datetime.fromisoformat(str(testo)))
    except ValueError:
        return None


def _pagina(righe: list, limit: int, offset: int) -> dict:
    """Una pagina di un elenco gia' tutto in memoria."""
    return {"items": righe[offset:offset + limit],
            "pagination": {"total": len(righe), "limit": limit, "offset": offset,
                           "has_more": offset + limit < len(righe)}}


def _job(db: Session, job_id) -> dict:
    """Il lavoro appena messo in coda, nella forma di /api/v1/jobs."""
    return {"job": jobs.serialize(db.get(models.Job, int(job_id)))}


def _already_running(db: Session, utente: models.User, job, message: str, **dettagli) -> ApiError:
    from .jobs import job_already_running
    errore = job_already_running(db, utente, job, message)
    errore.details.update(kind=job.kind, **dettagli)
    return errore


_LIMIT = Query(200, ge=1, le=2000)
_OFFSET = Query(0, ge=0)


# ── Proposte di lettura ──────────────────────────────────────────────────

def _motivo(m: dict) -> dict:
    if m.get("tipo") == "copertura":
        return {"kind": "coverage", "coverage": m["valore"]}
    return {"kind": "column", "column": m["colonna"], "value": m["valore"]}


@router.get("/read-suggestions", responses={200: {"model": ReadSuggestionPage}})
def read_suggestions(
    library_slug: str,
    threshold: float = Query(interventions_v0.SOGLIA_COPERTURA, ge=0, le=1),
    column: Optional[str] = None,
    values: Optional[str] = None,
    limit: int = _LIMIT,
    offset: int = _OFFSET,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    """
    I libri della biblioteca che risultano letti da chi chiede e che non ha
    ancora segnato come letti. Due motivi: `coverage` (quanto del libro ha
    attraversato, dalle sessioni di lettura, sopra `threshold`) e `column`
    (una colonna personalizzata `column` valorizzata, o con uno dei valori
    `values` separati da virgola). Non scrive niente.
    """
    _library(db, utente, library_slug)
    esito = interventions_v0.books_to_mark_read(
        library=library_slug, threshold=threshold, column=column, values=values,
        current_user=utente, db=db)
    righe = [{"book_id": c["id"], "title": c["title"], "author": c["author"],
              "reasons": [_motivo(m) for m in c["reasons"]]} for c in esito["candidates"]]
    return {"library_slug": library_slug, **_pagina(righe, limit, offset),
            "already_marked_count": esito["already_marked"]}


@router.post("/read-suggestions/reject", responses={200: {"model": ReadSuggestionRejected}})
def reject_read_suggestion(body: BookIdRequest, db: Session = Depends(database.get_db),
                           utente: models.User = Depends(auth.get_current_user)):
    """«Non propormi piu' questo libro.» Non lo segna come letto. Il libro
    deve essere visibile a chi chiede (404 `book_not_found`). Idempotente."""
    with _v1_errors():
        interventions_v0.rifiuta_suggerimento_da_segnare_letto(
            payload={"book_id": body.book_id}, current_user=utente, db=db)
    return {"book_id": body.book_id}


@router.post("/read-suggestions/unreject", responses={200: {"model": ReadSuggestionRestored}})
def unreject_read_suggestion(body: BookIdRequest, db: Session = Depends(database.get_db),
                             utente: models.User = Depends(auth.get_current_user)):
    """Disfa il rifiuto: il libro torna fra le proposte, se lo merita ancora."""
    with _v1_errors():
        esito = interventions_v0.riprendi_suggerimento_da_segnare_letto(
            payload={"book_id": body.book_id}, current_user=utente, db=db)
    return {"book_id": body.book_id, "restored": esito["ripresi"]}


# ── Doppioni ─────────────────────────────────────────────────────────────

_MATCH = {duplicates.TIPO_STESSO_FILE: "exact_file", duplicates.TIPO_SIMILI: "similar_metadata"}
_SUGGESTION = {"identici": "identical_files", "qualita": "better_quality"}


def _membro(m: dict) -> dict:
    dettaglio = m.get("qualita_dettaglio")
    return {
        "library_slug": m["library"], "book_id": m["id"], "title": m.get("title"),
        "author": m.get("author"), "formats": list(m.get("formats") or []), "size_bytes": int(m.get("size") or 0),
        "added_at": _z(m.get("date_added")), "main_format": m.get("formato_principale"),
        "sha256": m.get("hash"), "quality_score": m.get("qualita"),
        "quality_dimensions": ({nome: v.get("punteggio") for nome, v in dettaglio.items()}
                               if isinstance(dettaglio, dict) else None),
        "readable": m.get("leggibile"), "is_ready": m.get("pronto"),
    }


def _gruppo(g: dict) -> dict:
    azioni = g.get("azioni") or {}
    return {
        "group_key": g["chiave"], "title": g.get("titolo"), "author": g.get("autore"),
        "match": _MATCH.get(g.get("tipo")), "exact_file_formats": list(g.get("formati_stesso_file") or []),
        "members": [_membro(m) for m in g.get("membri") or []],
        "identical_book_ids": [list(x) for x in g.get("identici") or []],
        "best_book_id": g.get("migliore"),
        "actions": {
            "automatic": bool(azioni.get("automatico")),
            "suggestion": _SUGGESTION.get(azioni.get("suggerimento")),
            "keep_book_id": azioni.get("tenere"),
            "discard_book_ids": list(azioni.get("scartare") or []),
            "held_back_book_ids": list(azioni.get("trattenuti") or []),
        },
    }


@router.get("/duplicates", responses={200: {"model": DuplicateScan}})
def get_duplicates(library_slug: str, db: Session = Depends(database.get_db),
                   utente: models.User = Depends(auth.get_current_user)):
    """L'ultima ricerca dei doppioni della biblioteca, senza rifarla (per
    rifarla: `POST duplicates/scan`), e la ricerca in corso se c'e'."""
    riga = _library(db, utente, library_slug)
    dati = duplicates.leggi_scansione(db, library_slug)
    attivo = intervention_jobs.active(intervention_jobs.SCAN_DUPLICATES, riga.id)
    base = {"library_slug": library_slug, "active_job_id": attivo.id if attivo is not None else None}
    if dati is None:
        return {**base, "never_scanned": True, "scanned_at": None, "total_groups": 0, "not_shown": 0,
                "groups": []}
    return {**base, "never_scanned": False, "scanned_at": _z(dati.get("calcolato_il")),
            "total_groups": int(dati.get("gruppi_totali") or 0), "not_shown": int(dati.get("non_mostrati") or 0),
            "groups": [_gruppo(g) for g in dati.get("gruppi") or []]}


@router.post("/duplicates/scan", status_code=202, responses=_ACCEPTED)
def scan_duplicates(body: LibraryRequest, db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user)):
    """Rifa' la ricerca dei doppioni della biblioteca e la conserva: il
    lavoro `interventions.scan_duplicates` (corsia `bulk`), 202. Chiede di
    poter modificare la biblioteca."""
    riga = _library(db, utente, body.library_slug, write=True)
    gia = intervention_jobs.active(intervention_jobs.SCAN_DUPLICATES, riga.id)
    if gia is not None:
        raise _already_running(db, utente, gia, f"A duplicate scan is already queued or running for "
                               f"library '{body.library_slug}'", library_slug=body.library_slug)
    job_id = intervention_jobs.enqueue_scan_duplicates(body.library_slug, riga.id, user_id=utente.id)
    log_message("info", "duplicates", f"'{utente.username}' queued a duplicate scan of "
                f"'{body.library_slug}' (job {job_id}).")
    return _job(db, job_id)


def _lato(x: dict) -> dict:
    return {"library_slug": x.get("library"), "library_name": x.get("library_name"), "book_id": x["book_id"],
            "title": x.get("title"), "author": x.get("author")}


@router.get("/duplicates/distinct", responses={200: {"model": DistinctPairPage}})
def list_distinct_pairs(limit: int = _LIMIT, offset: int = _OFFSET, db: Session = Depends(database.get_db),
                        utente: models.User = Depends(auth.get_current_user)):
    """Le coppie dichiarate «non sono lo stesso libro» con tutti e due i
    libri in biblioteche che chi chiede legge, la piu' recente prima."""
    esito = interventions_v0.coppie_distinte(current_user=utente, db=db)
    righe = [{"pair_id": c["id"], "book_a": _lato(c["a"]), "book_b": _lato(c["b"]),
              "decided_at": _z(c.get("deciso_il"))} for c in esito["coppie"]]
    return _pagina(righe, limit, offset)


@router.post("/duplicates/distinct", responses={200: {"model": DistinctPairsRecorded}})
def record_distinct_pairs(body: DistinctPairsRequest, db: Session = Depends(database.get_db),
                          utente: models.User = Depends(auth.get_current_user)):
    """«Questi non sono lo stesso libro»: le coppie non tornano fra i
    doppioni. Chiede di poter modificare la biblioteca e i libri."""
    _library(db, utente, body.library_slug, write=True)
    payload = {"coppie": [{"book_a": p.book_a, "book_b": p.book_b} for p in body.pairs]}
    if body.group_key:
        payload["chiave"] = body.group_key
    with _v1_errors():
        esito = interventions_v0.segna_distinti(payload=payload, library=body.library_slug,
                                                current_user=utente, db=db)
    return {"recorded": esito["registrate"]}


@router.delete("/duplicates/distinct/{pair_id:int}", responses={200: {"model": DistinctPairRemoved}})
def remove_distinct_pair(pair_id: int, db: Session = Depends(database.get_db),
                         utente: models.User = Depends(auth.get_current_user)):
    """Ritira «sono diversi»: la coppia potra' tornare alla prossima
    ricerca. 404 `pair_not_found` se non c'e' o non si vede, 403 se una delle
    due biblioteche non si puo' modificare."""
    with _v1_errors():
        interventions_v0.ritira_coppia_distinta(pair_id=pair_id, current_user=utente, db=db)
    return {"pair_id": pair_id}


@router.post("/duplicates/merge", responses={200: {"model": BookMergeResult}})
async def merge_duplicates(body: BookMergeRequest, db: Session = Depends(database.get_db),
                           utente: models.User = Depends(auth.get_current_user)):
    """
    Accorpa i libri di `merge_book_ids` in `keep_book_id`: note, letture,
    posizioni e copie sui lettori passano al libro tenuto, e gli accorpati
    vanno nel cestino dei libri (30 giorni). Ogni libro deve essere
    visibile (404 `book_not_found`) e modificabile (403).
    """
    from ..services.operations import books as books_v0
    _library(db, utente, body.library_slug, write=True)
    with _v1_errors():
        cartelle_dei_libri(db, utente, [body.keep_book_id, *body.merge_book_ids], scrivere=True)
    cartelle = book_records.libraries_of(db, [body.keep_book_id, *body.merge_book_ids])

    async def nel_cestino(book_id: int) -> None:
        books_v0.delete_book(book_id, library=cartelle[book_id], db=db)

    esito = await interventions_v0.accorpa_e_togli(db, body.library_slug, body.keep_book_id,
                                                   list(body.merge_book_ids), nel_cestino)
    return {"merged": len(esito["tolti"]), "migrated_notes": esito["note_migrate"],
            "trashed_book_ids": esito["tolti"]}


@router.post("/duplicates/merge-identical", responses={200: {"model": MergeIdenticalResult}})
async def merge_identical_duplicates(body: LibraryRequest, db: Session = Depends(database.get_db),
                                     utente: models.User = Depends(auth.get_current_user)):
    """Accorpa in un colpo tutti e soli i gruppi di file identici della
    ricerca conservata (la funzione che usava la rotta vecchia), e mette gli
    accorpati nel cestino dei libri (30 giorni), come `duplicates/merge`: e'
    lo spirito di D5. La rotta vecchia, fino alla 7a, li cancellava. Chiede di poter
    modificare la biblioteca."""
    from ..services.operations import books as books_v0
    _library(db, utente, body.library_slug, write=True)

    async def nel_cestino(book_id: int, cartella: str) -> None:
        books_v0.delete_book(book_id, library=cartella, db=db)

    esito = await interventions_v0.accorpa_identici_e_togli(db, body.library_slug, nel_cestino)
    return {"merged": esito["accorpati"], "migrated_notes": esito["note_migrate"], "left": esito["lasciati"]}


# ── Copie rimaste sui lettori ────────────────────────────────────────────

@router.get("/orphaned-device-copies", responses={200: {"model": OrphanedDeviceCopyPage}})
def list_orphaned_device_copies(limit: int = _LIMIT, offset: int = _OFFSET,
                                db: Session = Depends(database.get_db),
                                utente: models.User = Depends(auth.get_current_user)):
    """Le copie sui lettori di chi chiede il cui libro in biblioteca non c'e'
    piu'."""
    righe = [{
        "device_book_id": r["id"], "device_id": r["device_id"], "device_name": r["device_name"],
        "delete_policy": r["delete_policy"], "device_key_library": r["library"],
        "device_key_number": r["calibre_book_id"], "format": r["format"], "status": r["status"],
        "device_path": r["device_path"], "path_belongs_to_live_book": r["percorso_di_un_libro_vivo"],
        "created_at": _z(r["created_at"]), "updated_at": _z(r["updated_at"]),
    } for r in libri_scomparsi.righe_senza_libro(db, utente)]
    return _pagina(righe, limit, offset)


@router.post("/orphaned-device-copies/forget", responses={200: {"model": OrphanedCopiesForgotten}})
def forget_orphaned_device_copies(body: DeviceBookIdsRequest, db: Session = Depends(database.get_db),
                                  utente: models.User = Depends(auth.get_current_user)):
    """Toglie dal conto del server le righe indicate (solo quelle dei lettori
    di chi chiede, e solo se sono ancora senza libro). Il file sul lettore
    non si tocca."""
    esito = interventions_v0.dimentica_righe_di_libri_scomparsi(
        payload={"ids": list(body.device_book_ids)}, current_user=utente, db=db)
    return {"forgotten": esito["dimenticate"]}


@router.post("/orphaned-device-copies/schedule-removal", responses={200: {"model": RemovalScheduled}})
def schedule_orphaned_copy_removal(body: DeviceBookIdsRequest, db: Session = Depends(database.get_db),
                                   utente: models.User = Depends(auth.get_current_user)):
    """Fa togliere dal lettore il file: la riga va in attesa di rimozione e
    il lettore la esegue alla prossima sincronizzazione."""
    esito = interventions_v0.cancella_dal_lettore_i_libri_scomparsi(
        payload={"ids": list(body.device_book_ids)}, current_user=utente, db=db)
    return {"scheduled": esito["in_coda"], "refused_live_book": esito["rifiutate"],
            "refused_device_policy": esito["rifiutate_politica"],
            "forgettable_ids": list(esito["dimenticabili"])}


# ── Biblioteche con un nome riservato ────────────────────────────────────

@router.get("/reserved-library-slugs", responses={200: {"model": ReservedLibrarySlugPage}})
def list_reserved_library_slugs(db: Session = Depends(database.get_db),
                                utente: models.User = Depends(auth.get_current_user)):
    """Le biblioteche, fra quelle che chi chiede vede, la cui cartella e' un
    nome riservato del sito: vanno rinominate."""
    righe = [{"library_slug": r["folder_name"], "library_name": r.get("name")}
             for r in interventions_v0.biblioteche_con_nome_riservato(current_user=utente, db=db)]
    return _pagina(righe, max(len(righe), 1), 0)


# ── La salute del legame coi lettori ─────────────────────────────────────

@router.get("/device-health", responses={200: {"model": DeviceHealth}})
def get_device_health(db: Session = Depends(database.get_db),
                      utente: models.User = Depends(auth.get_current_user)):
    """Com'e' andato l'ultimo controllo del legame coi lettori, o a che punto
    e' quello in corso. Chi non e'
    amministratore ne vede solo le voci delle biblioteche che legge e dei
    suoi lettori, coi conteggi rifatti (salute_dei_lettori.per_chi)."""
    s = salute_dei_lettori.per_chi(db, utente, salute_dei_lettori.stato())
    job = system_jobs.latest(system_jobs.DEVICE_HEALTH)
    return {
        "job_id": job.id if job is not None else None,
        "running": bool(s["in_corso"]), "total": int(s["totale"]), "done": int(s["fatti"]),
        "current_library_slug": s["biblioteca"],
        "fingerprints_to_recompute": [{
            "book_id": v["book_id"], "library_slug": v["library"], "format": v["format"], "title": v.get("title"),
            "recorded_hash": v["registrata"], "actual_hash": v["vera"], "verified": bool(v.get("verified")),
        } for v in s["da_ricalcolare"]],
        "unrecognized_device_copies": [{
            "device_book_id": v["id"], "device_id": v["device_id"], "device_name": v.get("device_name"),
            "book_id": v.get("book_id"), "library_slug": v.get("library"), "format": v.get("format"),
            "device_path": v.get("device_path"), "delivery_hash": v.get("delivery_hash"),
            "has_identity": bool(v.get("ha_identita")),
        } for v in s["non_riconoscibili"]],
        "missing_files": [{
            "book_id": v["book_id"], "library_slug": v["library"], "format": v["format"], "title": v.get("title"),
            "book_in_library": bool(v.get("in_biblioteca")),
        } for v in s["senza_file"]],
        "unreadable_library_slugs": list(s["biblioteche_illeggibili"]),
        "started_at": istante_z(job.created_at) if job is not None else None,
        "finished_at": istante_z(job.finished_at) if job is not None and not s["in_corso"] else None,
    }


@router.post("/device-health/check", status_code=202, responses=_ACCEPTED)
def check_device_health(db: Session = Depends(database.get_db),
                        utente: models.User = Depends(auth.get_current_user)):
    """Avvia il controllo su tutte le biblioteche: il lavoro
    `interventions.check_device_health` (corsia `bulk`), 202. 409
    `job_already_running` se ce n'e' gia' uno."""
    nomi = [b.folder_name for b in db.query(models.LiveLibrary).all()]
    job_id = salute_dei_lettori.avvia_lavoro(nomi, user_id=utente.id)
    if job_id is None:
        gia = intervention_jobs.active(system_jobs.DEVICE_HEALTH)
        if gia is not None:
            raise _already_running(db, utente, gia, "A reader-link check is already queued or running")
        # Finito fra la guardia e questa riga: si riprova una volta.
        job_id = salute_dei_lettori.avvia_lavoro(nomi, user_id=utente.id)
        if job_id is None:
            raise ApiError(409, "job_already_running", "A reader-link check is already queued or running")
    log_message("info", "devices", f"Reader-link check started on {len(nomi)} libraries (job {job_id})")
    # Il lavoro porta i nomi di tutte le biblioteche: filtrati per chi chiede.
    return {"job": salute_dei_lettori.lavoro_per_chi(db, utente, _job(db, job_id)["job"])}


@router.post("/device-health/recompute-fingerprints", status_code=202, responses=_ACCEPTED)
def recompute_device_fingerprints(body: FingerprintItemsRequest, db: Session = Depends(database.get_db),
                                  utente: models.User = Depends(auth.get_current_user)):
    """
    Rifa' le impronte indicate (dal `fingerprints_to_recompute` del
    controllo), archiviando la vecchia: il lavoro
    `interventions.recompute_fingerprints` (corsia `bulk`), 202. Non tocca
    niente sui lettori. I libri ancora nel catalogo devono essere visibili
    (404 `book_not_found`) e modificabili (403); quelli che non ci sono piu'
    finiscono fra i falliti del lavoro.
    """
    ids = sorted({v.book_id for v in body.items})
    esistenti = list(book_records.libraries_of(db, ids))
    if esistenti:
        with _v1_errors():
            cartelle_dei_libri(db, utente, esistenti, scrivere=True)
    gia = intervention_jobs.active(intervention_jobs.RECOMPUTE_FINGERPRINTS)
    if gia is not None:
        raise _already_running(db, utente, gia, "A fingerprint recompute is already queued or running")
    job_id = intervention_jobs.enqueue_recompute_fingerprints(
        [{"book_id": v.book_id, "format": v.format} for v in body.items], user_id=utente.id)
    log_message("info", "devices", f"'{utente.username}' queued a recompute of {len(body.items)} "
                f"fingerprints (job {job_id}).")
    return _job(db, job_id)


@router.post("/device-health/forget-missing", responses={200: {"model": MissingFilesForgotten}})
def forget_missing_files(body: FingerprintItemsRequest, db: Session = Depends(database.get_db),
                         utente: models.User = Depends(auth.get_current_user)):
    """Toglie le impronte che parlano di un file che non c'e' piu' (dal
    `missing_files` del controllo). Una il cui file e' ricomparso resta."""
    esito = interventions_v0.dimentica_le_righe_senza_file(
        payload={"voci": [{"book_id": v.book_id, "format": v.format} for v in body.items]},
        current_user=utente, db=db)
    return {"removed": esito["tolte"], "file_returned": esito["tornate"]}


# ── Conflitti coi lettori ────────────────────────────────────────────────

@router.get("/device-conflicts", responses={200: {"model": DeviceConflictPage}})
def list_device_conflicts(limit: int = _LIMIT, offset: int = _OFFSET, db: Session = Depends(database.get_db),
                          utente: models.User = Depends(auth.get_current_user)):
    """I conflitti aperti dei lettori di chi chiede, coi numeri che servono a
    decidere (letture e note di quel lettore su quel libro)."""
    esito = interventions_v0.device_conflicts_list(current_user=utente, db=db)
    righe = []
    for c in esito["conflicts"]:
        riga = {k: v for k, v in c.items() if k != "library"}
        riga["library_slug"] = c["library"]
        for chiave in ("decided_at", "last_read_at", "opened_at"):
            riga[chiave] = _z(c[chiave])
        righe.append(riga)
    return _pagina(righe, limit, offset)


@router.post("/device-conflicts/resolve-by-book", responses={200: {"model": ConflictsResolved}})
def resolve_device_conflicts_by_book(body: ResolveByBookRequest, db: Session = Depends(database.get_db),
                                     utente: models.User = Depends(auth.get_current_user)):
    """La stessa decisione su un libro, su tutti i lettori di chi chiede. Le
    copie su cui non si puo' tornano in `refused`, col motivo. 404
    `conflict_not_found` se nessun lettore di chi chiede ha un conflitto
    aperto su quel libro."""
    try:
        esito = interventions_v0.device_conflicts_decide_book(
            payload={"book_id": body.book_id, "format": body.format, "action": body.action},
            current_user=utente, db=db)
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, "conflict_not_found", "No open conflict for this book",
                           {"book_id": body.book_id, "format": body.format.upper()}) from None
        raise
    return {"applied": esito["applied"], "refused": esito["refused"]}


@router.post("/device-conflicts/scan", status_code=202, responses=_ACCEPTED)
def scan_device_conflicts(db: Session = Depends(database.get_db),
                          utente: models.User = Depends(auth.get_current_user)):
    """Il controllo di tutti i conflitti, adesso (di solito gira ogni giorno
    con la manutenzione): il lavoro `interventions.scan_device_conflicts`
    (corsia `bulk`), 202. Solo l'amministratore (403 `admin_required`):
    guarda i lettori di tutti."""
    if not utente.is_admin:
        raise ApiError(403, "admin_required", "Only an administrator can check every reader's conflicts")
    gia = intervention_jobs.active(intervention_jobs.SCAN_DEVICE_CONFLICTS)
    if gia is not None:
        raise _already_running(db, utente, gia, "A device-conflict check is already queued or running")
    job_id = intervention_jobs.enqueue_scan_device_conflicts(user_id=utente.id)
    log_message("info", "devices", f"'{utente.username}' queued a device-conflict check (job {job_id}).")
    return _job(db, job_id)


@router.post("/device-conflicts/{conflict_id:int}/resolve", responses={200: {"model": ConflictsResolved}})
def resolve_device_conflict(conflict_id: int, body: ResolveConflictRequest,
                            db: Session = Depends(database.get_db),
                            utente: models.User = Depends(auth.get_current_user)):
    """Decide un conflitto di un lettore di chi chiede: `retry_rename` (solo
    per un conflitto «di nome»), `remove` o `remove_and_resend`. 404
    `conflict_not_found` se non c'e' o e' di un lettore di un altro; 409
    `decision_refused` se la decisione non si puo' prendere (col motivo)."""
    try:
        esito = interventions_v0.device_conflict_decide(
            conflict_id=conflict_id, payload={"action": body.action}, current_user=utente, db=db)
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, "conflict_not_found", "Conflict not found", {"conflict_id": conflict_id}) from None
        if e.status_code == 409:
            raise ApiError(409, "decision_refused", str(e.detail),
                           {"conflict_id": conflict_id, "action": body.action}) from None
        raise
    return {"applied": esito["applied"], "refused": esito["refused"]}
