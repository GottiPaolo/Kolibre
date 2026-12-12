import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models, database, auth, schemas
from ..istanti import quando
from ..logging_utils import log_message
from ..services import book_records, foreign_readings, permessi, stats_service
from ..schemas_risposte import (
    Esito, GiornoDiLettura, GraficoSalvato, IntensitaAnnotazioni, LetturaAttribuita,
    LettureFuoriBiblioteca, LibriLetti, PanoramicaBiblioteca, RiassuntoLetture,
    SessioneDiLettura, StatisticheRicalcolate,
)
from .libraries import default_library_param, resolve_default_library_folder

router = APIRouter(prefix="/api/kolibre/stats", tags=["stats"])


def _chi(utente) -> str:
    """Il nome dell'account che ha fatto la richiesta, o un segnaposto."""
    return getattr(utente, "username", None) or "?"


def _impronta(md5) -> str:
    """
    Un'impronta accorciata, perche' in un registro serve a riconoscere e non
    a ricalcolare.

    Dodici caratteri su trentadue bastano a ritrovare la riga giusta in
    mezzo a mille e non bastano a nessun altro uso: e' la stessa prudenza con
    cui qui non si scrive il titolo di un libro quando basta il suo id.
    """
    testo = str(md5 or "")
    return (testo[:12] + "…") if len(testo) > 12 else (testo or "?")


def _get_cache(db: Session, library: str, user_id: int):
    """La cache e' per (utente, biblioteca): le sessioni di lettura hanno
    sempre avuto un utente, questa cache no, e su una biblioteca condivisa
    avrebbe mostrato a ciascuno le ore di tutti."""
    return db.query(models.StatsCache).filter(
        models.StatsCache.user_id == user_id,
        models.StatsCache.library == library,
    ).first()


@router.get("/summary", responses={200: {"model": RiassuntoLetture}})
def get_stats_summary(
    library: str = Depends(default_library_param),
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    Reads the background-refreshed cache (see stats_service.refresh_stats_cache,
    run periodically by main.py::_refresh_stats_loop) instead of recomputing
    on every page load — the whole point of the cache. Falls back to a live
    compute only for a library the background loop hasn't reached yet (e.g.
    the very first refresh cycle hasn't run, or the library was just
    created) so a brand-new library isn't stuck showing nothing until the
    next cycle.
    """
    cache = _get_cache(db, library, current_user.id)
    if cache:
        riassunto = json.loads(cache.summary_json)
        # I libri finiti si contano sempre adesso, da `user_books` (6.9):
        # costa una query, e cosi' una spunta, a mano o dal lettore, si vede
        # subito anche con la cache di ieri.
        riassunto["total_books_completed"] = stats_service._quanti_letti(db, library, current_user.id)
        return riassunto
    return stats_service.compute_summary(db, library, current_user.id)


@router.get("/raw", responses={200: {"model": list[SessioneDiLettura]}})
def get_stats_raw(
    library: str = Depends(default_library_param),
    from_: str = None,
    to: str = None,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Cached full session list (see get_stats_summary's own docstring for
    the caching rationale); from_/to filter the already-loaded list in
    Python rather than re-querying, cheap enough not to need its own cache
    entry per date range."""
    cache = _get_cache(db, library, current_user.id)
    rows = json.loads(cache.raw_json) if cache else stats_service.compute_raw(db, library, current_user.id)
    if from_:
        rows = [r for r in rows if r["start_time"] >= from_]
    if to:
        rows = [r for r in rows if r["start_time"] <= to]
    return rows


@router.get("/timeline", responses={200: {"model": list[GiornoDiLettura]}})
def get_stats_timeline(
    library: str = Depends(default_library_param),
    days: int = 365,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Cached timeline (see get_stats_summary's own docstring); the cache
    always holds stats_service._TIMELINE_CACHE_DAYS days, `days` just slices
    that already-loaded window down."""
    cache = _get_cache(db, library, current_user.id)
    rows = json.loads(cache.timeline_json) if cache else stats_service.compute_timeline(db, library, current_user.id, days=days)
    if cache and days < stats_service._TIMELINE_CACHE_DAYS:
        cutoff = (datetime.utcnow() - timedelta(days=days)).date().isoformat()
        rows = [r for r in rows if r["date"] >= cutoff]
    return rows


@router.get("/library-overview", responses={200: {"model": PanoramicaBiblioteca}})
def get_library_overview(
    library: str = Depends(default_library_param),
):
    """
    Le quattordici statistiche di catalogo, contate sul server.

    Prima le calcolava il browser, che per farlo scaricava il catalogo
    INTERO: su una biblioteca da 5.843 libri quasi sei megabyte di titoli,
    descrizioni e identificatori per ricavarne un paio di chilobyte di
    conteggi — ed era proprio la biblioteca su cui le statistiche di
    catalogo servono di piu'.

    Niente cache: legge il catalogo, che cambia per conto suo, e la
    scansione parte da list_books() che una sua cache ce l'ha gia'.
    """
    return stats_service.panoramica_biblioteca(library)


@router.get("/annotation-intensity", responses={200: {"model": IntensitaAnnotazioni}})
def get_annotation_intensity(
    library: str = Depends(default_library_param),
    limit: int = 10,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Quali libri hanno fatto fermare di piu', in annotazioni ogni
    centomila caratteri letti — vedi stats_service.intensita_annotazioni."""
    return stats_service.intensita_annotazioni(db, library, current_user, limite=limit)


@router.get("/libri-letti", responses={200: {"model": LibriLetti}})
def get_libri_letti(
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    I libri spuntati come letti, con l'anagrafica di chi li ha scritti.

    **Senza parametro `library`**, e non per dimenticanza: "quanti libri ho
    letto" non e' una proprieta' di una cartella. Vedi
    stats_service.libri_letti per il resto, incluso perche' questo non puo'
    venire dalle sessioni di lettura.
    """
    return stats_service.libri_letti(db, current_user)


@router.post("/recompute", responses={200: {"model": StatisticheRicalcolate}})
def recompute_stats(db: Session = Depends(database.get_db),
                    chi: models.User = Depends(auth.get_current_active_admin)):
    """
    **Solo l'amministratore** (dal 12/12/2026, tappa 3 del piano API): rifa'
    le statistiche di tutto il server. Chi non lo e' ricalcola le sue con
    `POST /api/v1/stats/recompute`.

    Manual trigger for reprocess_all_device_backups + refresh_stats_cache —
    normally these only run once at server startup and then once every 24h
    (main.py::_refresh_stats_loop's "safety net"), or immediately after a
    fresh device backup upload. That leaves a real gap: rescanning a
    library / recomputing hashes populates BookHash for previously-orphaned
    sessions, but nothing re-walks the ALREADY-STORED statistics.sqlite3
    files against that newly-populated BookHash until the next cycle — a
    server that isn't restarted can leave a user staring at stale/missing
    stats for up to a day with no way to force it. This exposes exactly
    what the background loop does, on demand.
    """
    reprocess_summary = stats_service.reprocess_all_device_backups(db)
    libraries_refreshed = stats_service.refresh_stats_cache(db)
    # **Si scrive quello che il giro ha SPOSTATO**, non che e' stato chiesto.
    # Questo e' il comando che si preme quando le statistiche sembrano
    # sbagliate, e la domanda dopo averlo premuto e' sempre la stessa: «ha
    # trovato qualcosa?». Senza questa riga la risposta vive solo nella
    # finestra del browser di chi l'ha premuto, cioe' per trenta secondi.
    log_message("info", "stats",
                f"'{_chi(chi)}' recomputed the statistics by hand: "
                f"{reprocess_summary} and {libraries_refreshed} "
                f"librar{'y' if libraries_refreshed == 1 else 'ies'} refreshed.")
    return {**reprocess_summary, "libraries_refreshed": libraries_refreshed}


# ── Le letture fuori biblioteca (N8; F3, blocchi C3 e C6) ────────────────
#
# Al posto delle sessioni orfane (`/orphan-sessions`, con «Accoppia» e
# «Scarta»): i libri letti sui lettori che Kolibre non riconosce, ricalcolati
# a ogni richiesta dai depositi dei lettori (services/foreign_readings.py).


def _md5_dal_corpo(payload: dict) -> str:
    md5 = payload.get("md5")
    if not md5 or not isinstance(md5, str):
        raise HTTPException(status_code=400, detail="md5 is required")
    return md5


@router.get("/foreign-readings", responses={200: {"model": LettureFuoriBiblioteca}})
def list_foreign_readings(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    The books read on this person's devices that Kolibre does not
    recognise (no live or historical fingerprint), recomputed from the
    devices' statistics deposits. Hidden ones are included with
    `hidden: true`, so the page can offer to bring them back; `count` is
    the visible ones.
    """
    items = foreign_readings.list_for_user(db, current_user)
    return {"count": sum(1 for i in items if not i["hidden"]), "items": items}


@router.post("/foreign-readings/assign", responses={200: {"model": LetturaAttribuita}})
def assign_foreign_reading(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    «Questo e' il libro X». Body: {md5, book_id}. The
    fingerprint becomes a historical fingerprint of that book, and this
    person's deposits are re-read right away, so the sessions are there
    when the call returns. The person must be able to EDIT the library
    (decision C6b, 02/12/2026): the fingerprint is a fact about the book,
    valid for every person and every reader, so writing it is a change to
    the catalog. Without read access the book does not exist (404); with
    read access only, 403.
    """
    md5 = _md5_dal_corpo(payload)
    try:
        book_id = int(payload.get("book_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="book_id is required")
    # La biblioteca la dice il libro (cambio dell'id, D2): il permesso si
    # controlla sulla biblioteca del libro, non su una mandata dal sito.
    library = book_records.library_of(db, book_id)
    biblioteca = (db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library).first()
                  if library else None)
    if biblioteca is None or not permessi.puo_leggere(db, current_user, biblioteca):
        raise HTTPException(status_code=404, detail="Book not found")
    if not permessi.puo_modificare(db, current_user, biblioteca):
        raise HTTPException(status_code=403, detail=f"You cannot edit the '{biblioteca.name}' library.")
    try:
        result = foreign_readings.assign(db, current_user, md5, book_id)
    except foreign_readings.AlreadyInTheLibrary:
        raise HTTPException(status_code=409, detail="This fingerprint already belongs to a book of the library")
    except foreign_readings.NotAForeignReading:
        raise HTTPException(status_code=404, detail="No reading with this fingerprint on your devices")
    except foreign_readings.BookNotFound:
        raise HTTPException(status_code=404, detail="Book not found")
    stats_service.refresh_stats_cache(db, result["libraries"])
    # **Una decisione a mano che nessun automatismo rifara'**: da qui in poi
    # quel file e' quel libro, per tutti i lettori. Chi fra sei mesi trovera'
    # delle ore attaccate al libro sbagliato deve poter risalire a quando e
    # da chi.
    log_message("info", "stats",
                f"'{_chi(current_user)}' said that the foreign reading with md5 "
                f"{_impronta(md5)} is book {book_id} of library '{library}': "
                f"{result['sessions_added']} sessions added from {len(result['devices'])} devices.")
    return {"status": "ok", "sessions_added": result["sessions_added"], "devices": result["devices"]}


@router.post("/foreign-readings/hide", responses={200: {"model": Esito}})
def hide_foreign_reading(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """«Nascondi»: the book no longer shows on this person's page. Body: {md5}."""
    md5 = _md5_dal_corpo(payload)
    if foreign_readings.hide(db, current_user, md5):
        db.commit()
        log_message("info", "stats",
                    f"'{_chi(current_user)}' hid the foreign reading with md5 {_impronta(md5)}.")
    return {"status": "ok"}


@router.post("/foreign-readings/unhide", responses={200: {"model": Esito}})
def unhide_foreign_reading(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """«Rimetti»: the opposite of hide. Body: {md5}."""
    md5 = _md5_dal_corpo(payload)
    if foreign_readings.unhide(db, current_user, md5):
        db.commit()
        log_message("info", "stats",
                    f"'{_chi(current_user)}' brought back the foreign reading with md5 {_impronta(md5)}.")
    return {"status": "ok"}


def _serialize_chart(c: models.SavedChart) -> dict:
    return {
        "id": c.id,
        "library": c.library,
        "name": c.name,
        "chart_type": c.chart_type,
        "data_source": c.data_source,
        "group_by": c.group_by,
        "metric": c.metric,
        # NULL on a pre-v2 row (see SavedChart's own docstring) reads out as
        # None/"grouped"/{} here — the frontend's own defaults already treat
        # those exactly the same as "not configured", so no extra branching
        # is needed on the client for old vs new saved charts.
        "group_by_secondary": c.group_by_secondary,
        "chart_mode": c.chart_mode or "grouped",
        "filters": json.loads(c.filters_json) if c.filters_json else {},
        "sort_by": c.sort_by,
        "sort_order": c.sort_order,
        "created_at": quando(c.created_at),
    }


def _get_owned_chart(db: Session, id: int, current_user: models.User) -> models.SavedChart:
    chart = db.query(models.SavedChart).filter(
        models.SavedChart.id == id, models.SavedChart.user_id == current_user.id
    ).first()
    if not chart:
        raise HTTPException(status_code=404, detail="Chart not found")
    return chart


@router.get("/charts", responses={200: {"model": list[GraficoSalvato]}})
def list_saved_charts(
    library: str = Depends(default_library_param),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Saved chart-builder configurations for the current user, scoped to
    one library — same per-library scoping as every other stats endpoint
    here, since a saved chart's group-by/metric only means anything against
    that library's own /raw or /timeline rows."""
    rows = (
        db.query(models.SavedChart)
        .filter(models.SavedChart.user_id == current_user.id, models.SavedChart.library == library)
        .order_by(models.SavedChart.created_at.desc())
        .all()
    )
    return [_serialize_chart(c) for c in rows]


@router.post("/charts", responses={200: {"model": GraficoSalvato}})
def create_saved_chart(
    payload: schemas.SavedChartCreate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Persists the chart-builder's configuration only (chart type + data
    source + group-by + metric) — never the computed data itself, see
    SavedChart's own docstring. The frontend re-aggregates from /raw or
    /timeline every time the chart is opened."""
    chart = models.SavedChart(
        user_id=current_user.id,
        # Come per le annotazioni: la biblioteca di ripiego e' la prima che
        # questa persona vede, non una cartella chiamata "default" — quel
        # nome non corrisponde a niente sul disco.
        library=payload.library or resolve_default_library_folder(db, current_user) or "",
        name=payload.name,
        chart_type=payload.chart_type,
        data_source=payload.data_source,
        group_by=payload.group_by,
        metric=payload.metric or "duration_sum",
        group_by_secondary=payload.group_by_secondary or None,
        chart_mode=payload.chart_mode or "grouped",
        filters_json=json.dumps(payload.filters) if payload.filters else None,
        sort_by=payload.sort_by or None,
        sort_order=payload.sort_order or None,
    )
    db.add(chart)
    db.commit()
    # **Il nome del grafico NON si scrive**, l'id si'. Il nome l'ha scritto
    # una persona e non serve a ritrovare la riga; l'id si'. E' la regola che
    # vale per tutto questo giro di registro: si identifica, non si cita.
    log_message("info", "stats",
                f"'{_chi(current_user)}' saved a new chart (id {chart.id}, "
                f"{chart.chart_type} on {chart.data_source}) in library "
                f"'{chart.library}'.")
    return _serialize_chart(chart)


@router.put("/charts/{id}", responses={200: {"model": GraficoSalvato}})
def update_saved_chart(
    id: int,
    payload: schemas.SavedChartCreate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Full replace of a saved chart's config — the builder's "Salva" action
    on an already-saved chart reuses this instead of delete+recreate, so the
    id (and its position in the saved-charts list) stays stable."""
    chart = _get_owned_chart(db, id, current_user)
    chart.library = payload.library or resolve_default_library_folder(db, current_user) or ""
    chart.name = payload.name
    chart.chart_type = payload.chart_type
    chart.data_source = payload.data_source
    chart.group_by = payload.group_by
    chart.metric = payload.metric or "duration_sum"
    chart.group_by_secondary = payload.group_by_secondary or None
    chart.chart_mode = payload.chart_mode or "grouped"
    chart.filters_json = json.dumps(payload.filters) if payload.filters else None
    chart.sort_by = payload.sort_by or None
    chart.sort_order = payload.sort_order or None
    db.commit()
    log_message("info", "stats",
                f"'{_chi(current_user)}' changed chart {chart.id} "
                f"({chart.chart_type} on {chart.data_source}).")
    return _serialize_chart(chart)


@router.delete("/charts/{id}", responses={200: {"model": Esito}})
def delete_saved_chart(
    id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    chart = _get_owned_chart(db, id, current_user)
    tipo, sorgente = chart.chart_type, chart.data_source
    db.delete(chart)
    db.commit()
    log_message("info", "stats",
                f"'{_chi(current_user)}' deleted chart {id} "
                f"({tipo} on {sorgente}).")
    return {"status": "ok"}
