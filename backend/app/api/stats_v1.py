"""
Le statistiche di lettura nella nuova API (tappa 3 del piano API, gruppo 3,
parte 3c; sezione 4.9, righe 192-206).

    GET    /api/v1/stats/summary                       i numeri grandi
    GET    /api/v1/stats/sessions                      le sessioni, a pagine
    GET    /api/v1/stats/timeline                      quanto si e' letto ogni giorno
    GET    /api/v1/stats/library-overview              le statistiche di catalogo di una biblioteca
    GET    /api/v1/stats/highlight-intensity           i libri che hanno fatto fermare di piu'
    GET    /api/v1/stats/completed-books               i libri spuntati come letti
    POST   /api/v1/stats/recompute                     il ricalcolo, in coda (202)
    GET    /api/v1/stats/foreign-readings              le letture fuori biblioteca
    POST   /api/v1/stats/foreign-readings/assign       «questo e' il libro X»
    POST   /api/v1/stats/foreign-readings/hide         nasconderne una
    POST   /api/v1/stats/foreign-readings/unhide       rimetterla
    GET    /api/v1/stats/charts                        i grafici salvati
    POST   /api/v1/stats/charts                        salvarne uno (201)
    PUT    /api/v1/stats/charts/{chart_id}             sostituirlo
    PATCH  /api/v1/stats/charts/{chart_id}             cambiarne qualche campo
    DELETE /api/v1/stats/charts/{chart_id}             toglierlo

**Da zero.** I lettori KOReader mandano al server le loro statistiche
(quando, quanto e che cosa si e' letto); il lettore web scrive le sue. Il
server ne fa sessioni di lettura, una persona alla volta, e la pagina
Statistiche del sito le mostra: i totali, la linea del tempo, i grafici che
ciascuno si costruisce. Le rotte vecchie (`/api/kolibre/stats/...`) sono
state tolte con lo stacco della 7a.

**La logica non sta qui.** Ogni rotta chiama la funzione di
services/operations (o il servizio che quella chiama) e traduce: le chiavi in inglese
(quelle dei servizi sono in parte italiane, `libri`, `totale`, `senza_anagrafica`),
gli istanti con la Z, i giorni nei campi `*_day`, le collezioni in
`{items}` o nella busta di paginazione.

**L'ambito.** Le statistiche si guardano su una biblioteca
(`library_slug`) o su tutte insieme (`library_slug=*`); senza, sulla prima
biblioteca che chi chiede vede. Una biblioteca che non c'e' o che chi chiede
non legge: 404 `library_not_found`, senza dire quale dei due.

**Chi vede che cosa.** Ognuno vede solo le sue letture: sessioni, totali,
linea del tempo, note, libri letti, letture fuori biblioteca e grafici sono
di chi chiede, e quelli di un altro non esistono per lui (un grafico di un
altro: 404 `chart_not_found`). Le statistiche di catalogo
(`library-overview`) sono della biblioteca, e le vede chi la legge. «Questo
e' il libro X» scrive un'impronta nel catalogo, e chiede di poter
modificare la biblioteca del libro (403 `library_permission_denied`).

**Il ricalcolo.** Mette in coda un lavoro (services/stats_jobs.py) e
risponde 202: `stats.recompute_user` (corsia `fast`) per chi chiede, o,
con `scope: "all"` e solo per un amministratore, `stats.recompute_all`
(corsia `bulk`) per tutto il server. 409
`job_already_running` se un ricalcolo uguale c'e' gia'.
"""

from contextlib import contextmanager
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import auth, database, models, schemas
from ..istanti import istante_z
from ..logging_utils import log_message
from ..schemas_v1_actions import JobAccepted
from ..schemas_v1_stats import (
    ReadingRowsStatus,
    Chart, ChartCreate, ChartDeleted, ChartPatch, Charts, CompletedBooks, ForeignReadingAssign,
    ForeignReadingAssigned, ForeignReadingRef, ForeignReadings, ForeignReadingVisibility, HighlightIntensity,
    LibraryOverview, ReadingSessionPage, RecomputeStatsRequest, StatsSummary, Timeline,
)
from ..services import jobs, permessi, stats_jobs, stats_service
from ..services.operations import stats as stats_v0
from ..services.operations.libraries import resolve_default_library_folder
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/stats", tags=["stats"], responses=V1_ERROR_RESPONSES)

#: L'ambito «tutte le biblioteche» nel parametro `library_slug`.
ALL_LIBRARIES = stats_service.AMBITO_TUTTE


def _who(utente) -> str:
    return getattr(utente, "username", None) or "?"


def _z(testo) -> Optional[str]:
    """Un istante scritto da una funzione vecchia (`+00:00`, o senza fuso,
    che nel nostro database vuol dire UTC) nella forma di v1, con la Z."""
    if not testo:
        return None
    try:
        return istante_z(datetime.fromisoformat(str(testo).replace("Z", "+00:00")))
    except ValueError:
        return None


@contextmanager
def _v1_errors(codes: dict):
    """
    Intorno a una funzione vecchia che solleva `HTTPException`: lo stesso
    errore col codice di v1. `codes` va dallo stato HTTP alla coppia
    (stato v1, codice); uno stato che non c'e' passa com'e' (la busta lo
    scrive col codice generico dello stato).
    """
    try:
        yield
    except HTTPException as e:
        if e.status_code in codes:
            stato, codice = codes[e.status_code]
            raise ApiError(stato, codice, str(e.detail), {}) from None
        raise


# ── L'ambito ─────────────────────────────────────────────────────────────

def _scope(db: Session, utente: models.User, library_slug: Optional[str], *, allow_all: bool = True) -> str:
    """
    La cartella su cui guardare: quella chiesta, se chi chiede la legge;
    `*` per tutte le biblioteche (dove ha senso); senza, la prima che chi
    chiede vede. 404 `library_not_found` se non c'e' o non si vede, 422
    `invalid_library_scope` per `*` dove non vale.
    """
    if not library_slug:
        cartella = resolve_default_library_folder(db, utente)
        if not cartella:
            raise ApiError(404, "library_not_found", "There is no library you can see", {})
        return cartella
    if library_slug == ALL_LIBRARIES:
        if not allow_all:
            raise ApiError(422, "invalid_library_scope", "This statistic is about one library: name it",
                           {"library_slug": library_slug})
        return ALL_LIBRARIES
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library_slug).first()
    if riga is None or not permessi.puo_leggere(db, utente, riga):
        raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                       {"library_slug": library_slug})
    return library_slug


_SCOPE_QUERY = Query(None, description="A library slug, or `*` for all the libraries. "
                                        "Default: the first library you can see.")


# ── Il riassunto, le sessioni, la linea del tempo ────────────────────────

_SUMMARY_DEFAULTS = {"note_time_seconds": 0, "chars_new": 0, "chars_reread": 0, "thresholds": None}


def _summary(riassunto: dict) -> dict:
    """Il riassunto vecchio nella forma di v1: le chiavi sono gia' inglesi,
    cambiano i giorni della striscia (`*_day`) e l'istante delle soglie (Z).
    Si prendono solo le chiavi del modello: una cache scritta da una
    versione vecchia puo' averne di meno (i difetti) o di piu'."""
    out = {}
    for campo in StatsSummary.model_fields:
        vecchio = {"longest_streak_start_day": "longest_streak_start",
                   "longest_streak_end_day": "longest_streak_end"}.get(campo, campo)
        out[campo] = riassunto.get(vecchio, _SUMMARY_DEFAULTS.get(campo, 0))
    soglie = out.get("thresholds")
    if isinstance(soglie, dict):
        out["thresholds"] = {
            "typical_speed_cps": soglie.get("typical_speed_cps"),
            "slow_speed_cps": soglie.get("slow_speed_cps"),
            "skim_threshold_cps": soglie.get("skim_threshold_cps"),
            "rows_used": soglie.get("rows_used") or 0,
            "window_days": soglie.get("window_days"),
            "computed_at": _z(soglie.get("computed_at")),
        }
    return out


@router.get("/reading-rows", responses={200: {"model": ReadingRowsStatus}})
def reading_rows(db: Session = Depends(database.get_db),
                 _admin: models.User = Depends(auth.get_current_active_admin)):
    """Le righe di lettura per stato della conversione, e quelle senza libro
    per ritento (statistiche T1). Solo l'amministratore: conta le righe di
    tutti."""
    from ..services import letture_service
    return letture_service.conteggio_delle_righe(db)


@router.get("/summary", responses={200: {"model": StatsSummary}})
def summary(library_slug: Optional[str] = _SCOPE_QUERY, db: Session = Depends(database.get_db),
            utente: models.User = Depends(auth.get_current_user)):
    """I numeri grandi delle letture di chi chiede: tempo, libri, pagine,
    caratteri, l'anno in corso, i record. Dalla cache delle statistiche
    (rifatta dopo ogni sincronizzazione), o calcolati adesso se la cache
    non c'e' ancora."""
    cartella = _scope(db, utente, library_slug)
    return _summary(stats_v0.get_stats_summary(library=cartella, db=db, current_user=utente))


def _session(r: dict) -> dict:
    return {
        "reading_day": r.get("date"), "started_at": _z(r.get("start_time")), "book_id": r.get("book_id"),
        "book_title": r.get("book_title"), "author": r.get("author"), "format": r.get("format"),
        "device_name": r.get("device_name"), "source": r.get("source"),
        "duration_seconds": r.get("duration_seconds") or 0, "pages_read": r.get("pages_read") or 0,
        "chars_read": r.get("chars_read") or 0, "char_start": r.get("char_start"), "char_end": r.get("char_end"),
        "exact": bool(r.get("exact")), "chars_new": r.get("chars_new"), "note_time_seconds": r.get("note_time"),
        "clean_duration_seconds": r.get("duration_clean"), "series": r.get("series"), "tags": r.get("tags") or [],
        "language": r.get("language"), "publisher": r.get("publisher"), "rating": r.get("rating"),
        "decade": r.get("decade"),
    }


@router.get("/sessions", responses={200: {"model": ReadingSessionPage}})
def sessions(library_slug: Optional[str] = _SCOPE_QUERY,
             since: Optional[str] = Query(None, description="Only the sessions started at or after this "
                                                            "instant or day (ISO 8601)"),
             until: Optional[str] = Query(None, description="Only the sessions started at or before this "
                                                            "instant or day (ISO 8601)"),
             order: Literal["asc", "desc"] = "asc",
             limit: int = Query(1000, ge=1, le=10000), offset: int = Query(0, ge=0),
             db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """
    Le sessioni di lettura di chi chiede, coi metadati del libro: sono le
    righe su cui il sito costruisce i grafici. Dalla piu' vecchia (`order`
    per il verso). `since` e `until` confrontano l'inizio della sessione
    come testo ISO, quindi accettano anche un giorno (`2026-01-01`).
    """
    cartella = _scope(db, utente, library_slug)
    # Le sessioni hanno l'istante col `+00:00`, e il confronto e' fra testi:
    # una Z mandata da un client va scritta allo stesso modo.
    since, until = (v[:-1] + "+00:00" if v and v.endswith("Z") else v for v in (since, until))
    righe = stats_v0.get_stats_raw(library=cartella, from_=since, to=until, db=db, current_user=utente)
    righe = sorted(righe, key=lambda r: r.get("start_time") or "", reverse=(order == "desc"))
    pagina = righe[offset:offset + limit]
    return {"items": [_session(r) for r in pagina],
            "pagination": {"total": len(righe), "limit": limit, "offset": offset,
                           "has_more": offset + len(pagina) < len(righe)}}


@router.get("/timeline", responses={200: {"model": Timeline}})
def timeline(library_slug: Optional[str] = _SCOPE_QUERY, days: int = Query(365, ge=1, le=3650),
             db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """Quanti secondi chi chiede ha letto ogni giorno, negli ultimi `days`
    giorni: un giorno senza letture non c'e'."""
    cartella = _scope(db, utente, library_slug)
    righe = stats_v0.get_stats_timeline(library=cartella, days=days, db=db, current_user=utente)
    return {"items": [{"reading_day": r["date"], "duration_seconds": r["total_seconds"]} for r in righe]}


# ── La biblioteca, le note, i libri letti ────────────────────────────────

#: Le fasce di lunghezza di `panoramica_biblioteca`, nel loro ordine.
_PAGE_BUCKETS = ("short", "medium", "long")


def _ranked(voci, etichetta="label", nomi=None) -> list:
    nomi = nomi or {}
    return [{"label": nomi.get(v[etichetta], v[etichetta]), "count": v["count"], "percent": v["percent"]}
            for v in voci or []]


@router.get("/library-overview", responses={200: {"model": LibraryOverview}})
def library_overview(library_slug: Optional[str] = _SCOPE_QUERY, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """
    Le statistiche di catalogo di una biblioteca: libri, autori, serie,
    formati e spazio, lunghezze, voti, lingue, etichette. Sono della
    biblioteca, non di chi chiede: le vede chi la legge. Tranne i voti, che
    sono di chi chiede (10.4). Solo su una
    biblioteca (`*` non vale: 422 `invalid_library_scope`). 500
    `library_unreadable` se il catalogo non si riesce a leggere.
    """
    cartella = _scope(db, utente, library_slug, allow_all=False)
    p = stats_service.panoramica_biblioteca(cartella, byte_grezzi=True, user_id=utente.id, db=db)
    if set(p) == {"total_books"}:
        raise ApiError(500, "library_unreadable", "The library catalog could not be read",
                       {"library_slug": cartella})
    lingue = dict([("Sconosciuta", "unknown")])
    voti = dict([("Unrated", "unrated")])
    return {
        "library_slug": cartella,
        "total_books": p["total_books"],
        "unique_authors": p["unique_authors"],
        "unique_series": p["unique_series"],
        "metadata_percent": p["metadata_percent"],
        "formats": p["formats"],
        "format_storage": p["format_storage"],
        "top_authors": _ranked(p["top_authors"], "name"),
        "top_series": _ranked(p["top_series"], "name"),
        "page_buckets": [{"label": _PAGE_BUCKETS[i], "count": v["count"], "percent": v["percent"]}
                         for i, v in enumerate(p["page_buckets"])],
        "author_pages": p["author_pages"],
        "author_storage": p["author_storage"],
        "ratings": _ranked(p["ratings"], nomi=voti),
        "languages": _ranked(p["languages"], nomi=lingue),
        "tags": _ranked(p["tags"]),
    }


@router.get("/highlight-intensity", responses={200: {"model": HighlightIntensity}})
def highlight_intensity(library_slug: Optional[str] = _SCOPE_QUERY, limit: int = Query(10, ge=1, le=500),
                        db: Session = Depends(database.get_db),
                        utente: models.User = Depends(auth.get_current_user)):
    """Quali libri hanno fatto fermare di piu' chi chiede: le sue note ogni
    centomila caratteri letti, i primi `limit`."""
    cartella = _scope(db, utente, library_slug)
    esito = stats_v0.get_annotation_intensity(library=cartella, limit=limit, db=db, current_user=utente)
    return {
        "books": [{"title": b["title"], "author": b["author"], "highlight_count": b["highlights"],
                   "chars_read": b["chars_read"], "highlights_per_100k_chars": b["per_100k"]}
                  for b in esito["books"]],
        "total_books": esito["books_total"],
        "books_without_chars_read": esito["books_without_denominator"],
        "total_highlights": esito["highlights_total"],
    }


@router.get("/completed-books", responses={200: {"model": CompletedBooks}})
def completed_books(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """I libri che chi chiede ha spuntato come letti, in tutte le
    biblioteche che legge (senza ambito: quanti libri ho letto non e' una
    proprieta' di una biblioteca), con l'anagrafica del primo autore."""
    esito = stats_v0.get_libri_letti(db=db, current_user=utente)
    return {
        "items": [{
            "library_slug": b["library"], "book_id": b["book_id"], "title": b["title"], "author": b["author"],
            "authors": b["autori"], "pages": b["pages"], "decade": b["decade"], "language": b["language"],
            "rating": b["rating"], "author_birth_year": b["author_birth_year"],
            "author_death_year": b["author_death_year"], "author_gender": b["author_gender"],
            "author_nationality": b["author_nationality"], "author_occupations": b["author_occupations"],
        } for b in esito["libri"]],
        "total": esito["totale"],
        "authors_without_profile": esito["senza_anagrafica"],
    }


# ── Il ricalcolo ─────────────────────────────────────────────────────────

@router.post("/recompute", status_code=202, responses={202: {"model": JobAccepted}})
def recompute(body: Optional[RecomputeStatsRequest] = Body(None), db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user)):
    """
    Rilegge i depositi dei lettori e rifa' le statistiche, senza aspettare
    il giro del giorno: per esempio dopo aver ricalcolato le impronte di una
    biblioteca. `scope`: `me` (di serie), i lettori e le statistiche di chi
    chiede, col lavoro `stats.recompute_user` (corsia `fast`); `all`, tutto
    il server, col lavoro `stats.recompute_all` (corsia `bulk`), solo per un
    amministratore (403 `admin_required`). 202 col lavoro; 409
    `job_already_running` se un ricalcolo uguale c'e' gia'.
    """
    scope = body.scope if body is not None else "me"
    if scope == "all" and not (utente.is_admin or utente.is_founder):
        raise ApiError(403, "admin_required", "Only an administrator can recompute the whole server",
                       {"scope": scope})
    chi = None if scope == "all" else utente.id
    gia = stats_jobs.active_job(chi)
    if gia is not None:
        from .jobs import job_already_running
        errore = job_already_running(db, utente, gia, "A statistics recompute is already queued or running")
        errore.details.update(kind=gia.kind, scope=scope)
        raise errore
    job_id = stats_jobs.enqueue(chi, requested_by=utente.id)
    log_message("info", "stats", f"'{_who(utente)}' queued a statistics recompute "
                f"({'whole server' if chi is None else 'own'}) (job {job_id}).")
    return {"job": jobs.serialize(db.get(models.Job, job_id))}


# ── Le letture fuori biblioteca ──────────────────────────────────────────

@router.get("/foreign-readings", responses={200: {"model": ForeignReadings}})
def foreign_readings(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """
    I libri letti sui lettori di chi chiede che Kolibre non riconosce,
    ricalcolati adesso dai depositi dei lettori. Una voce per impronta del
    file (`file_hash`), coi lettori che l'hanno letta. Quelle nascoste ci
    sono con `hidden` vero; `visible_count` conta le altre.
    """
    esito = stats_v0.list_foreign_readings(current_user=utente, db=db)
    return {
        "visible_count": esito["count"],
        "items": [{
            "file_hash": v["md5"], "title": v["title"], "authors": v["authors"],
            "last_opened_at": _z(v["last_open"]), "hidden": bool(v["hidden"]),
            "devices": [{"device_id": r["device_id"], "device_name": r["device_name"],
                         "duration_seconds": r["seconds"], "pages": r["pages"],
                         "last_opened_at": _z(r["last_open"])} for r in v["readers"]],
        } for v in esito["items"]],
    }


@router.post("/foreign-readings/assign", responses={200: {"model": ForeignReadingAssigned}})
def assign_foreign_reading(body: ForeignReadingAssign, db: Session = Depends(database.get_db),
                           utente: models.User = Depends(auth.get_current_user)):
    """
    «Questo e' il libro X»: l'impronta diventa un'impronta storica del libro
    `book_id`, per tutti, e i depositi dei lettori di chi chiede si
    rileggono subito (le sessioni ci sono quando la risposta arriva).
    Chiede di poter modificare la biblioteca del libro: un libro che chi
    chiede non vede, 404 `book_not_found`; che legge soltanto, 403
    `library_permission_denied`. 404 `foreign_reading_not_found` se
    l'impronta non e' nei depositi dei lettori di chi chiede; 409
    `fingerprint_already_in_library` se e' gia' di un libro.
    """
    codici = {403: (403, "library_permission_denied"), 409: (409, "fingerprint_already_in_library")}
    try:
        with _v1_errors(codici):
            esito = stats_v0.assign_foreign_reading(payload={"md5": body.file_hash, "book_id": body.book_id},
                                                    current_user=utente, db=db)
    except HTTPException as e:
        # Due 404 diversi dalla funzione di services/operations: il libro, e la lettura.
        if e.status_code == 404 and "reading" in str(e.detail):
            raise ApiError(404, "foreign_reading_not_found", str(e.detail), {"file_hash": body.file_hash}) from None
        if e.status_code == 404:
            raise ApiError(404, "book_not_found", f"Book {body.book_id} not found", {"book_id": body.book_id}) from None
        raise
    return {"file_hash": body.file_hash, "book_id": body.book_id, "sessions_added": esito["sessions_added"],
            "device_ids": list(esito["devices"])}


def _visibility(db: Session, utente: models.User, file_hash: str) -> bool:
    return db.query(models.HiddenForeignReading).filter(
        models.HiddenForeignReading.user_id == utente.id,
        models.HiddenForeignReading.md5 == file_hash).first() is not None


@router.post("/foreign-readings/hide", responses={200: {"model": ForeignReadingVisibility}})
def hide_foreign_reading(body: ForeignReadingRef, db: Session = Depends(database.get_db),
                         utente: models.User = Depends(auth.get_current_user)):
    """«Nascondi»: la lettura non si vede piu' fra quelle di chi chiede (resta
    nell'elenco con `hidden` vero). Solo per chi chiede."""
    prima = _visibility(db, utente, body.file_hash)
    stats_v0.hide_foreign_reading(payload={"md5": body.file_hash}, current_user=utente, db=db)
    return {"file_hash": body.file_hash, "hidden": True, "changed": not prima}


@router.post("/foreign-readings/unhide", responses={200: {"model": ForeignReadingVisibility}})
def unhide_foreign_reading(body: ForeignReadingRef, db: Session = Depends(database.get_db),
                           utente: models.User = Depends(auth.get_current_user)):
    """«Rimetti»: il contrario di `hide`."""
    prima = _visibility(db, utente, body.file_hash)
    stats_v0.unhide_foreign_reading(payload={"md5": body.file_hash}, current_user=utente, db=db)
    return {"file_hash": body.file_hash, "hidden": False, "changed": prima}


# ── I grafici salvati ────────────────────────────────────────────────────

def _chart(c: dict) -> dict:
    """Un grafico dei servizi nella forma di v1."""
    out = {k: v for k, v in c.items() if k not in ("library", "created_at")}
    return {**out, "library_slug": c["library"], "created_at": _z(c["created_at"])}


def _chart_not_found(chart_id: int) -> ApiError:
    return ApiError(404, "chart_not_found", f"Chart {chart_id} not found", {"chart_id": chart_id})


def _owned(db: Session, utente: models.User, chart_id: int) -> models.SavedChart:
    """Il grafico, se e' di chi chiede: un grafico di un altro e' un 404
    come uno che non c'e'."""
    try:
        return stats_v0._get_owned_chart(db, chart_id, utente)
    except HTTPException:
        raise _chart_not_found(chart_id) from None


def _old_body(db: Session, utente: models.User, body: ChartCreate,
              keep_library: Optional[str] = None) -> schemas.SavedChartCreate:
    """Il corpo di v1 nella forma dei servizi (`schemas.SavedChartCreate`). La
    biblioteca, se
    c'e', deve essere una che chi chiede legge (o `*`); con `keep_library`
    resta quella che il grafico ha gia' (un PATCH che non la cambia)."""
    if keep_library is not None:
        cartella = keep_library
    else:
        cartella = _scope(db, utente, body.library_slug) if body.library_slug else None
    campi = body.model_dump(exclude={"library_slug"})
    return schemas.SavedChartCreate(library=cartella, **campi)


@router.get("/charts", responses={200: {"model": Charts}})
def list_charts(library_slug: Optional[str] = _SCOPE_QUERY, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user)):
    """I grafici che chi chiede ha salvato su un ambito, dal piu' recente."""
    cartella = _scope(db, utente, library_slug)
    return {"items": [_chart(c) for c in stats_v0.list_saved_charts(library=cartella, current_user=utente, db=db)]}


@router.post("/charts", status_code=201, responses={201: {"model": Chart}})
def create_chart(body: ChartCreate, db: Session = Depends(database.get_db),
                 utente: models.User = Depends(auth.get_current_user)):
    """Salva la configurazione di un grafico (non i dati). Senza
    `library_slug`, sulla prima biblioteca che chi chiede vede."""
    return _chart(stats_v0.create_saved_chart(payload=_old_body(db, utente, body), current_user=utente, db=db))


@router.put("/charts/{chart_id:int}", responses={200: {"model": Chart}})
def replace_chart(chart_id: int, body: ChartCreate, db: Session = Depends(database.get_db),
                  utente: models.User = Depends(auth.get_current_user)):
    """Sostituisce la configurazione intera di un grafico di chi chiede
    (l'id resta lo stesso)."""
    _owned(db, utente, chart_id)
    return _chart(stats_v0.update_saved_chart(id=chart_id, payload=_old_body(db, utente, body),
                                              current_user=utente, db=db))


@router.patch("/charts/{chart_id:int}", responses={200: {"model": Chart}})
def patch_chart(chart_id: int, body: ChartPatch, db: Session = Depends(database.get_db),
                utente: models.User = Depends(auth.get_current_user)):
    """Cambia solo i campi mandati di un grafico di chi chiede; un campo
    mandato nullo torna al suo difetto."""
    attuale = _chart(stats_v0._serialize_chart(_owned(db, utente, chart_id)))
    cambi = body.model_dump(exclude_unset=True)
    intero = {k: attuale[k] for k in ChartCreate.model_fields}
    intero.update(cambi)
    if not intero.get("name"):
        raise ApiError(422, "validation_error", "A chart needs a name", {"field": "name"})
    if intero.get("group_by") is None:
        raise ApiError(422, "validation_error", "A chart needs group_by", {"field": "group_by"})
    nuovo = ChartCreate(**intero)
    tieni = None if "library_slug" in cambi else attuale["library_slug"]
    return _chart(stats_v0.update_saved_chart(id=chart_id, payload=_old_body(db, utente, nuovo, tieni),
                                              current_user=utente, db=db))


@router.delete("/charts/{chart_id:int}", responses={200: {"model": ChartDeleted}})
def delete_chart(chart_id: int, db: Session = Depends(database.get_db),
                 utente: models.User = Depends(auth.get_current_user)):
    """Toglie un grafico di chi chiede."""
    _owned(db, utente, chart_id)
    stats_v0.delete_saved_chart(id=chart_id, current_user=utente, db=db)
    return {"chart_id": chart_id, "deleted": True}
