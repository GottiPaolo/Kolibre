"""
I lavori su una biblioteca intera nella nuova API (tappa 3 del piano API,
gruppo 2, sezioni 4.3 e 4.6): qualita' degli EPUB, ricerca nel testo,
manutenzione e importazione.

    qualita'          GET  /api/v1/libraries/{library_slug}/quality/status
                      POST /api/v1/libraries/{library_slug}/quality/analyze       (202)
                      GET  /api/v1/libraries/{library_slug}/quality/books
                      GET  /api/v1/books/{book_id}/quality
    ricerca nel testo GET  /api/v1/libraries/{library_slug}/fulltext/status
                      POST /api/v1/libraries/{library_slug}/fulltext/index        (202)
                      GET  /api/v1/fulltext/search
    manutenzione      POST /api/v1/libraries/{library_slug}/rescan                (202)
                      POST /api/v1/libraries/{library_slug}/recompute-pages       (202)
                      POST /api/v1/libraries/{library_slug}/recompute-fingerprints (202)
                      POST /api/v1/libraries/{library_slug}/align-opf             (202)
                      GET  /api/v1/libraries/{library_slug}/path-issues
                      POST /api/v1/libraries/{library_slug}/repair-paths          (202)
    importazione      POST /api/v1/libraries/import                               (202)

**Da zero.** Questi comandi passano tutti i libri di una biblioteca: su una
biblioteca grande durano minuti. Le rotte vecchie
(`/api/kolibre/libraries/{name}/...`, `/api/kolibre/qualita/...`,
`/api/kolibre/fulltext/...`) in parte li facevano dentro la richiesta. Qui
ogni comando mette in coda un lavoro della coda unica (services/jobs.py),
sulla corsia `bulk`, e risponde subito 202 col lavoro, nella forma di
`/api/v1/jobs`: l'avanzamento, l'arresto e il risultato si leggono da li'.

**Un lavoro alla volta per biblioteca.** Se un lavoro uguale per la stessa
biblioteca e' gia' in coda o in corso, la rotta non ne avvia un secondo:
risponde 409 `job_already_running`, con l'id del lavoro che c'e' in
`details.job_id` per chi lo puo' vedere in `/api/v1/jobs`.

**La logica non sta qui.** Il lavoro vero sta nei servizi, ed e' lo stesso
che chiamavano le rotte vecchie (tolte con lo stacco della 7a):
services/library_maintenance.py, services/qualita_job.py,
services/fulltext_index.py, services/epub_aligner.py, e `importa_biblioteca`
in services/operations/libraries.py. Qui ci sono il permesso, i nomi inglesi e la busta
degli errori.

**I permessi.** Una biblioteca che non c'e', o che chi chiede non vede:
404 `library_not_found`, senza dire quale dei due. Guardare (stato, tabelle,
ricerca) chiede di leggere la biblioteca; i comandi e l'analisi dei percorsi
chiedono di poterla modificare (403 `library_permission_denied`).
L'allineamento degli OPF chiede in piu' di essere amministratori (403
`admin_required`): puo' riscrivere centinaia di file.
"""

import json
import os
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import auth, config, database, models
from ..calibre.functions import string_to_authors
from ..istanti import istante_z
from ..logging_utils import log_message
from ..schemas_v1_actions import JobAccepted
from ..schemas_v1_libraries_jobs import (
    AlignOpfRequest, AnalyzeQualityRequest, BookQuality, FulltextSearchPage, FulltextStatus,
    IndexFulltextRequest, LibraryImportAccepted, LibraryImportRequest, PathIssues, QualityBookPage,
    QualityStatus, RecomputePagesRequest, RepairPathsRequest,
)
from ..services import (app_settings, fulltext_index, jobs, library_jobs, library_maintenance, permessi,
                        qualita_job, system_jobs)
from ..services.operations import qualita as qualita_v0
from ..services.operations.libraries import esigi_libro_leggibile, importa_biblioteca
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1", tags=["libraries"], responses=V1_ERROR_RESPONSES)

_ACCEPTED = {202: {"model": JobAccepted}}


# ── Il permesso sulla biblioteca ─────────────────────────────────────────
#
# Da unificare con quello delle altre rotte v1 delle biblioteche quando si
# uniscono le parti del gruppo 2.

def _library(db: Session, utente: models.User, library_slug: str, *, write: bool = False,
             on_disk: bool = True) -> models.LiveLibrary:
    """
    La biblioteca viva con questa cartella, se chi chiede la vede (404
    `library_not_found` altrimenti, senza dire se non c'e' o non si vede) e,
    con `write`, se la puo' modificare (403 `library_permission_denied`).
    Con `on_disk` la cartella deve esserci anche sul disco (404 come sopra):
    i comandi lavorano sui file.
    """
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library_slug).first()
    if riga is None or not permessi.puo_leggere(db, utente, riga):
        raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                       {"library_slug": library_slug})
    if write and not permessi.puo_modificare(db, utente, riga):
        raise ApiError(403, "library_permission_denied", f"You cannot edit the '{riga.name}' library.",
                       {"library_slug": library_slug, "required_permission": "can_edit"})
    if on_disk:
        if not os.path.isdir(config.library_path(library_slug)):
            raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                           {"library_slug": library_slug})
    return riga


def _job(db: Session, job_id) -> dict:
    """Il lavoro appena messo in coda, nella forma di /api/v1/jobs."""
    return {"job": jobs.serialize(db.get(models.Job, int(job_id)))}


def _already_running(db: Session, utente: models.User, job, library_slug: str):
    """409 `job_already_running`: un lavoro uguale c'e' gia'. Il suo `job_id`
    solo a chi lo puo' vedere in `/api/v1/jobs` (api/jobs.job_already_running);
    il tipo e la biblioteca sempre, perche' chi chiede li conosce gia'."""
    from .jobs import job_already_running
    errore = job_already_running(
        db, utente, job, f"A '{job.kind}' job is already queued or running for library '{library_slug}'")
    errore.details.update(kind=job.kind, library_slug=library_slug)
    return errore


def _who(utente) -> str:
    return getattr(utente, "username", None) or "?"


def _book_ids_in_library(db: Session, library_slug: str, book_ids) -> None:
    """422 se la lista e' vuota o se un id non e' un libro di questa
    biblioteca."""
    if book_ids is None:
        return
    if not book_ids:
        raise ApiError(422, "no_books", "book_ids is empty", {"book_ids": []})
    fuori = library_maintenance.book_ids_outside(db, library_slug, book_ids)
    if fuori:
        raise ApiError(422, "book_not_in_library", "Some books are not in this library",
                       {"library_slug": library_slug, "book_ids": fuori})


# ── Qualita' ─────────────────────────────────────────────────────────────

@router.get("/libraries/{library_slug}/quality/status", responses={200: {"model": QualityStatus}})
def quality_status(library_slug: str, db: Session = Depends(database.get_db),
                   utente: models.User = Depends(auth.get_current_user_flexible)):
    """I conti della qualita' degli EPUB della biblioteca, e il lavoro della
    qualita' di questa biblioteca se e' in coda o in corso."""
    _library(db, utente, library_slug, on_disk=False)
    conti = qualita_job.riepilogo(db, library_slug)
    attivo = qualita_job.active_job(library_slug)
    progress = None
    if attivo is not None:
        dettagli = library_jobs.live_get(attivo.id) or {}
        progress = {"done": attivo.progress_current or 0, "total": attivo.progress_total or 0,
                    "errors": int(dettagli.get("errori", 0))}
    return {
        "library_slug": library_slug,
        "enabled": app_settings.is_qualita_enabled(db, library_slug),
        "measure_version": qualita_job.VERSIONE,
        "analyzed_count": conti["analizzati"],
        "total_epubs": conti["totale"],
        "not_ready_count": conti["non_pronti"],
        "error_count": conti["errori"],
        "outdated_count": conti["da_rifare"],
        "active_job_id": attivo.id if attivo is not None else None,
        "progress": progress,
    }


@router.post("/libraries/{library_slug}/quality/analyze", status_code=202, responses=_ACCEPTED)
def quality_analyze(library_slug: str, body: Optional[AnalyzeQualityRequest] = Body(None),
                    db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Misura la qualita' degli EPUB della biblioteca: il lavoro
    `library.analyze_quality` (corsia `bulk`), 202. Con `force` rifa' anche
    i libri che hanno gia' un punteggio. 409 `quality_disabled` se la misura
    e' spenta per la biblioteca, 409 `job_already_running` se un lavoro c'e'
    gia'.
    """
    _library(db, utente, library_slug, write=True)
    force = bool(body and body.force)
    if not app_settings.is_qualita_enabled(db, library_slug):
        raise ApiError(409, "quality_disabled", "Quality analysis is switched off for this library",
                       {"library_slug": library_slug})
    gia = qualita_job.active_job(library_slug)
    if gia is not None:
        raise _already_running(db, utente, gia, library_slug)
    job_id = qualita_job.accoda_lavoro(library_slug, force, user_id=utente.id)
    if job_id is None:
        # Un'altra richiesta e' arrivata un istante prima.
        gia = qualita_job.active_job(library_slug)
        if gia is not None:
            raise _already_running(db, utente, gia, library_slug)
        raise ApiError(409, "quality_disabled", "Quality analysis is switched off for this library",
                       {"library_slug": library_slug})
    log_message("info", "qualita", f"'{_who(utente)}' started a quality pass on '{library_slug}'"
                f"{', redoing the books that already have a score' if force else ''} (job {job_id}).")
    return _job(db, job_id)


#: Le colonne della tabella della qualita': il nome di v1 e quello che usa la
#: funzione di services/operations (`qualita.ordina_le_righe`). Sono
#: nomi interni, non testo per chi legge: per questo una lista di coppie e
#: non un dizionario scritto, che la prova della lingua leggerebbe come una
#: risposta. Le dimensioni si chiedono come `dimensions.<nome>`.
_QUALITY_SORT = dict([("score", "punteggio"), ("title", "titolo"), ("author", "autore"),
                      ("defects", "difetti")])
_QUALITY_FILTER = {"all": "tutti", "not_ready": "non_pronti", "errors": "errori"}


@router.get("/libraries/{library_slug}/quality/books", responses={200: {"model": QualityBookPage}})
def quality_books(library_slug: str, sort: str = "score:asc",
                  filter: Literal["all", "not_ready", "errors"] = "all",
                  limit: int = Query(200, ge=1, le=2000), offset: int = Query(0, ge=0),
                  db: Session = Depends(database.get_db),
                  utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    La tabella della qualita' della biblioteca, a pagine. `sort` e'
    `campo:direzione` con un campo solo: `score`, `title`, `author`,
    `defects` o `dimensions.<nome>`; i libri a cui quel valore manca vanno
    in fondo, in tutti e due i versi. `filter`: `all`, `not_ready` (i non
    pronti), `errors` (le analisi non riuscite).
    """
    _library(db, utente, library_slug)
    campo, _, verso = sort.partition(":")
    verso = verso or "asc"
    if campo.startswith("dimensions."):
        colonna = qualita_v0.PREFISSO_DIMENSIONE + campo[len("dimensions."):]
    else:
        colonna = _QUALITY_SORT.get(campo)
    if colonna is None or verso not in ("asc", "desc") or colonna == qualita_v0.PREFISSO_DIMENSIONE:
        raise ApiError(422, "unsupported_sort_field", f"Cannot sort by '{sort}'", {"sort": sort})
    try:
        righe = qualita_job.righe_della_tabella(db, library_slug)
    except Exception as e:
        raise ApiError(500, "library_unreadable", f"The library could not be read: {e}",
                       {"library_slug": library_slug})
    solo = _QUALITY_FILTER[filter]
    righe = [r for r in righe
             if not (solo == "non_pronti" and r["pronto"] is not False)
             and not (solo == "errori" and r["stato"] == "ok")]
    ordinate = qualita_v0.ordina_le_righe(righe, colonna, verso)
    pagina = ordinate[offset:offset + limit]
    return {
        "items": [{"book_id": r["id"], "title": r["title"], "author": r["author"],
                   "status": "ok" if r["stato"] == "ok" else "analysis_error",
                   "score": r["punteggio"], "is_ready": r["pronto"], "dimensions": r["dimensioni"],
                   "defects_count": r["difetti"], "error": r["errore"]} for r in pagina],
        "pagination": {"total": len(ordinate), "limit": limit, "offset": offset,
                       "has_more": offset + len(pagina) < len(ordinate)},
    }


@router.get("/books/{book_id:int}/quality", responses={200: {"model": BookQuality}})
def book_quality(book_id: int, db: Session = Depends(database.get_db),
                 utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    La qualita' dell'EPUB del libro. 404 `book_not_found` se il libro non
    c'e' o chi chiede non lo vede; 404 `quality_not_found` se non e' ancora
    stato misurato. Un'analisi non riuscita non e' un errore della rotta:
    `status` e' `analysis_error` ed `error` dice perche'.
    """
    try:
        esigi_libro_leggibile(db, utente, book_id)
    except HTTPException:
        raise ApiError(404, "book_not_found", f"Book {book_id} not found", {"book_id": book_id})
    riga = db.query(models.QualitaLibro).filter(models.QualitaLibro.book_id == book_id).first()
    if riga is None:
        raise ApiError(404, "quality_not_found", "This book has not been analysed yet", {"book_id": book_id})
    risultato = None
    if riga.stato == "ok" and riga.risultato:
        try:
            risultato = json.loads(riga.risultato)
        except ValueError:
            risultato = None
    return {
        "book_id": book_id,
        "status": "ok" if riga.stato == "ok" else "analysis_error",
        "score": riga.punteggio,
        "is_ready": riga.pronto,
        "measure_version": riga.versione,
        "analyzed_at": istante_z(riga.analizzato_il),
        "error": riga.errore,
        "result": risultato,
    }


# ── Ricerca nel testo ────────────────────────────────────────────────────

@router.get("/libraries/{library_slug}/fulltext/status", responses={200: {"model": FulltextStatus}})
def fulltext_status(library_slug: str, db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible)):
    """La ricerca nel testo della biblioteca: se e' accesa, quanti libri ha
    l'indice, l'ultima indicizzazione, quanto pesa l'indice e il tetto."""
    _library(db, utente, library_slug)
    stato = fulltext_index.library_status(db, library_slug)
    attivo = fulltext_index.active_job(library_slug)
    return {
        "library_slug": library_slug,
        "enabled": stato["enabled"],
        "indexed_books_count": stato["indexed"],
        "total_books": stato["total"],
        "active_job_id": attivo.id if attivo is not None else None,
        "progress": stato["progress"],
        "size_bytes": stato["size_bytes"],
        "limit_gb": stato["limit_gb"],
        "limit_reached": stato["limit_reached"],
    }


@router.post("/libraries/{library_slug}/fulltext/index", status_code=202, responses=_ACCEPTED)
def fulltext_index_library(library_slug: str, body: Optional[IndexFulltextRequest] = Body(None),
                           db: Session = Depends(database.get_db),
                           utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Indicizza la biblioteca per la ricerca nel testo: il lavoro
    `library.index_fulltext` (corsia `bulk`), 202. `mode`: `incremental`
    (di serie) salta i libri gia' indicizzati e non piu' modificati,
    `rebuild` li rifa' tutti. 409 `fulltext_disabled` se la ricerca nel
    testo e' spenta per la biblioteca, 409 `job_already_running` se un
    lavoro c'e' gia'.
    """
    _library(db, utente, library_slug, write=True)
    mode = body.mode if body is not None else "incremental"
    if not app_settings.is_fulltext_enabled(db, library_slug):
        raise ApiError(409, "fulltext_disabled", "Full-text search is switched off for this library",
                       {"library_slug": library_slug})
    gia = fulltext_index.active_job(library_slug)
    if gia is not None:
        raise _already_running(db, utente, gia, library_slug)
    tetto = int(app_settings.get_fulltext_limit_gb(db) * 1e9)
    job_id = fulltext_index.start_reindex(library_slug, force=(mode == "rebuild"), max_bytes=tetto,
                                          user_id=utente.id)
    if job_id is None:
        raise _already_running(db, utente, fulltext_index.active_job(library_slug), library_slug)
    log_message("info", "fulltext", f"'{_who(utente)}' started a full-text {mode} of '{library_slug}' "
                f"(job {job_id}).")
    return _job(db, job_id)


@router.get("/fulltext/search", responses={200: {"model": FulltextSearchPage}})
def fulltext_search(q: str, library_slug: Optional[str] = None,
                    limit: int = Query(40, ge=1, le=200), offset: int = Query(0, ge=0),
                    db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Cerca nel testo dei libri: in una biblioteca (`library_slug`) o, senza,
    in tutte quelle che chi chiede vede e che hanno la ricerca accesa. `q`
    e' la sintassi di FTS5: parole (tutte), `"frase esatta"`. I piu'
    pertinenti per primi. 409 `fulltext_disabled` se la biblioteca chiesta
    ha la ricerca spenta.
    """
    if library_slug is not None:
        _library(db, utente, library_slug, on_disk=False)
        if not app_settings.is_fulltext_enabled(db, library_slug):
            raise ApiError(409, "fulltext_disabled", "Full-text search is switched off for this library",
                           {"library_slug": library_slug})
        cartelle = [library_slug]
    else:
        cartelle = [b.folder_name for b in db.query(models.LiveLibrary).order_by(models.LiveLibrary.sort_order)
                    if permessi.puo_leggere(db, utente, b) and app_settings.is_fulltext_enabled(db, b.folder_name)]
    domanda = (q or "").strip()
    trovati = []
    if domanda:
        for cartella in cartelle:
            # Una biblioteca mai indicizzata non ha l'indice: non lo si crea
            # vuoto solo per cercarci dentro.
            if fulltext_index.index_size_bytes(config.library_path(cartella)) == 0:
                continue
            for r in fulltext_index.search_library(cartella, domanda, limit=offset + limit + 1):
                trovati.append((r["rank"], cartella, r))
    trovati.sort(key=lambda t: t[0])
    pagina = trovati[offset:offset + limit]
    return {
        "items": [{"book_id": r["id"], "library_slug": cartella, "title": r["title"],
                   "authors": string_to_authors(r["author"] or ""), "format": r["format"],
                   "cover_url": f"/api/v1/books/{r['id']}/cover", "snippet_html": r["snippet_html"]}
                  for _, cartella, r in pagina],
        "pagination": {"total": None, "limit": limit, "offset": offset,
                       "has_more": len(trovati) > offset + limit},
    }


# ── Manutenzione ─────────────────────────────────────────────────────────

def _maintenance(db: Session, utente: models.User, library_slug: str, kind: str, payload: dict) -> dict:
    """Il permesso di modifica, il 409 se un lavoro uguale c'e' gia', poi il
    lavoro in coda (services/library_maintenance.enqueue)."""
    riga = _library(db, utente, library_slug, write=True)
    gia = library_jobs.active_job(kind, riga.id)
    if gia is not None:
        raise _already_running(db, utente, gia, library_slug)
    job_id = library_maintenance.enqueue(kind, library_slug, riga.id, payload, user_id=utente.id)
    log_message("info", "libraries", f"'{_who(utente)}' queued {kind} on '{library_slug}' (job {job_id}).")
    return _job(db, job_id)


@router.post("/libraries/{library_slug}/rescan", status_code=202, responses=_ACCEPTED)
def rescan(library_slug: str, db: Session = Depends(database.get_db),
           utente: models.User = Depends(auth.get_current_user_flexible)):
    """Mette nel catalogo i libri che sono nella cartella della biblioteca ma
    non nel catalogo, con impronte e pagine: il lavoro `library.rescan`
    (corsia `bulk`), 202. Il risultato dice quanti (`imported`)."""
    return _maintenance(db, utente, library_slug, library_maintenance.RESCAN, {})


@router.post("/libraries/{library_slug}/recompute-pages", status_code=202, responses=_ACCEPTED)
def recompute_pages(library_slug: str, body: Optional[RecomputePagesRequest] = Body(None),
                    db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible)):
    """Ricalcola le pagine stimate: il lavoro `library.recompute_pages`
    (corsia `bulk`), 202. `only_missing` solo i libri senza pagine,
    `book_ids` solo quei libri (422 `book_not_in_library` se uno non e'
    della biblioteca, `no_books` se la lista e' vuota)."""
    body = body or RecomputePagesRequest()
    _library(db, utente, library_slug, write=True)
    _book_ids_in_library(db, library_slug, body.book_ids)
    return _maintenance(db, utente, library_slug, library_maintenance.RECOMPUTE_PAGES,
                        {"only_missing": body.only_missing, "book_ids": body.book_ids})


@router.post("/libraries/{library_slug}/recompute-fingerprints", status_code=202, responses=_ACCEPTED)
def recompute_fingerprints(library_slug: str, db: Session = Depends(database.get_db),
                           utente: models.User = Depends(auth.get_current_user_flexible)):
    """Ricalcola le impronte di tutti i file della biblioteca (quelle con cui
    un lettore riconosce i libri): il lavoro `library.recompute_fingerprints`
    (corsia `bulk`), 202."""
    return _maintenance(db, utente, library_slug, library_maintenance.RECOMPUTE_FINGERPRINTS, {})


@router.post("/libraries/{library_slug}/align-opf", status_code=202, responses=_ACCEPTED)
def align_opf(library_slug: str, body: Optional[AlignOpfRequest] = Body(None),
              db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Confronta i metadati dentro gli EPUB con quelli del catalogo e, senza
    `dry_run`, mette in coda la riscrittura di quelli che dicono altro: il
    lavoro `library.align_opf` (corsia `bulk`), 202. Il risultato del lavoro
    dice quanti libri sono guardati, diversi, allineati, protetti,
    illeggibili, accodati. `dry_run` e' vero se non lo si dice. Solo per
    gli amministratori (403 `admin_required`): puo'
    riscrivere centinaia di file.
    """
    body = body or AlignOpfRequest()
    _library(db, utente, library_slug, write=True)
    if not utente.is_admin:
        raise ApiError(403, "admin_required", "This action is for administrators",
                       {"library_slug": library_slug})
    return _maintenance(db, utente, library_slug, library_maintenance.ALIGN_OPF, {"dry_run": body.dry_run})


@router.get("/libraries/{library_slug}/path-issues", responses={200: {"model": PathIssues}})
def path_issues(library_slug: str, limit: int = Query(50, ge=0, le=1000),
                db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user_flexible)):
    """Quali libri non stanno nella cartella dove Calibre li metterebbe. Sola
    lettura, subito. `limit` taglia gli esempi, non i conti."""
    _library(db, utente, library_slug, write=True)
    esito = library_maintenance.analyze_paths(library_slug, limit)

    def voce(v):
        return {"book_id": v["id"], "title": v["title"], "author": v["author"], "path": v["path"],
                "new_path": v["new_path"], "rename_files": v["rename_files"], "reason": v["reason"],
                "missing": v["missing"]}

    return {"library_slug": library_slug, "total": esito["total"], "movable": esito["movable"],
            "missing": esito["missing"], "sample": [voce(v) for v in esito["sample"]],
            "missing_sample": [voce(v) for v in esito["missing_sample"]]}


@router.post("/libraries/{library_slug}/repair-paths", status_code=202, responses=_ACCEPTED)
def repair_paths(library_slug: str, body: Optional[RepairPathsRequest] = Body(None),
                 db: Session = Depends(database.get_db),
                 utente: models.User = Depends(auth.get_current_user_flexible)):
    """Porta i libri nella cartella dell'autore giusto: il lavoro
    `library.repair_paths` (corsia `bulk`), 202. `book_ids` solo quei libri,
    `limit` al massimo tanti. Il risultato: `moved`, `failed`, `remaining`."""
    body = body or RepairPathsRequest()
    _library(db, utente, library_slug, write=True)
    _book_ids_in_library(db, library_slug, body.book_ids)
    return _maintenance(db, utente, library_slug, library_maintenance.REPAIR_PATHS,
                        {"book_ids": body.book_ids, "limit": body.limit})


# ── Importazione ─────────────────────────────────────────────────────────

#: Gli stati di v1 dei codici di `importa_biblioteca` che la funzione
#: solleva con uno stato diverso (quello che aveva la rotta vecchia): un nome
#: riservato e' un errore di validazione.
_IMPORT_V1_STATUS = {"reserved_library_name": 422}


@router.post("/libraries/import", status_code=202, responses={202: {"model": LibraryImportAccepted}})
def import_library(body: LibraryImportRequest, db: Session = Depends(database.get_db),
                   utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Importa una biblioteca di Calibre che sta gia' sul server, senza copiarla
    (un collegamento alla sua cartella). La biblioteca nasce subito; poi si
    mettono in coda i ricalcoli: pagine e impronte
    (`library.recompute_after_import`, il `job` della risposta), e la
    qualita' e la ricerca nel testo se sono accese per la biblioteca
    (`follow_up_jobs`). 202.

    403 `user_permission_denied` per chi non puo' creare biblioteche; 409
    `library_slug_exists`, `library_in_trash` o `library_folder_exists` se
    il nome o la cartella sono gia' presi; 422 `reserved_library_name` se la
    cartella sarebbe il nome di una pagina del sito.
    """
    if not (utente.is_founder or getattr(utente, "can_create_libraries", False)):
        raise ApiError(403, "user_permission_denied", "Your account cannot create libraries.",
                       {"required_permission": "can_create_libraries"})
    try:
        riga = importa_biblioteca(db, body.name, body.path, utente.id)
    except ApiError as e:
        e.status_code = _IMPORT_V1_STATUS.get(e.code, e.status_code)
        raise
    slug = riga.folder_name
    principale = system_jobs.recompute_after_import(slug, library_id=riga.id, user_id=utente.id)
    seguiti = []
    if app_settings.is_qualita_enabled(db, slug):
        q = qualita_job.accoda_lavoro(slug, user_id=utente.id)
        if q is not None:
            seguiti.append(q)
    if app_settings.is_fulltext_enabled(db, slug):
        tetto = int(app_settings.get_fulltext_limit_gb(db) * 1e9)
        f = fulltext_index.start_reindex(slug, max_bytes=tetto, user_id=utente.id)
        if f is not None:
            seguiti.append(f)
    log_message("info", "libraries", f"'{_who(utente)}' imported library '{slug}' from {body.path} "
                f"(jobs {', '.join(str(j) for j in [principale] + seguiti)}).")
    return {"job": jobs.serialize(db.get(models.Job, principale)), "library_slug": slug,
            "follow_up_jobs": [jobs.serialize(db.get(models.Job, j)) for j in seguiti]}
