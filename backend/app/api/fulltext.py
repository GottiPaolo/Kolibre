from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..schemas_risposte import Esito, FulltextImpostazioni, FulltextRicerca, FulltextStato
from .libraries import biblioteca_scrivibile, default_library_param
from ..logging_utils import log_message
from ..services import app_settings, fulltext_index

router = APIRouter(prefix="/api/kolibre/fulltext", tags=["fulltext"])


@router.get("/settings", response_model=FulltextImpostazioni)
def get_fulltext_settings(library: str = Depends(default_library_param), db: Session = Depends(database.get_db)):
    return {"enabled": app_settings.is_fulltext_enabled(db, library)}


@router.put("/settings", response_model=FulltextImpostazioni)
def set_fulltext_settings(payload: dict, library: str = Depends(biblioteca_scrivibile), db: Session = Depends(database.get_db)):
    enabled = bool(payload.get("enabled", True))
    app_settings.set_fulltext_enabled(db, library, enabled)
    return {"enabled": enabled}


@router.get("/status", response_model=FulltextStato)
def get_fulltext_status(library: str = Depends(default_library_param), db: Session = Depends(database.get_db)):
    # Il lavoro sta in fulltext_index.library_status, comune a
    # GET /api/v1/libraries/{library_slug}/fulltext/status. L'avanzamento
    # viene dalla coda dei lavori (`library.index_fulltext`).
    return fulltext_index.library_status(db, library)


@router.post("/reindex", response_model=Esito)
def reindex_fulltext(
    library: str = Depends(biblioteca_scrivibile),
    force: bool = False,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.utente_effettivo_opzionale),
):
    """`force=true` rifà l'indice da zero; di default i libri già indicizzati
    e non più modificati vengono saltati (vedi fulltext_index.start_reindex).

    L'indicizzazione e' un lavoro della coda unica (`library.index_fulltext`,
    corsia `bulk`): si vede e si ferma da `/api/v1/jobs`.

    Dal cambio dell'id (migrazione 30) l'indice e' per `books.id`: uno
    costruito prima porta i numeri vecchi, e si svuota da solo alla prima
    apertura (services/fulltext_index.ID_SCHEME). Questa rotta, senza
    `force`, lo ricostruisce tutto."""
    tetto = int(app_settings.get_fulltext_limit_gb(db) * 1e9)
    started = fulltext_index.start_reindex(library, force=force, max_bytes=tetto,
                                           user_id=getattr(utente, "id", None))
    if started is None:
        raise HTTPException(status_code=409, detail="A reindex is already running for this library")
    log_message("info", "fulltext", f"Started full-text reindex for library '{library}' (force={force})")
    return {"status": "started"}


@router.get("/search", response_model=FulltextRicerca)
def search_fulltext(q: str, library: str = Depends(default_library_param), limit: int = 40, db: Session = Depends(database.get_db)):
    if not app_settings.is_fulltext_enabled(db, library):
        raise HTTPException(status_code=400, detail="Full-text search is not enabled for this library")
    q = (q or "").strip()
    if not q:
        return {"results": []}
    # La ricerca e i dati del libro: fulltext_index.search_library, comune a
    # GET /api/v1/fulltext/search.
    return {"results": [{
        "id": r["id"],
        "title": r["title"],
        "author": r["author"],
        "format": r["format"],
        # Sempre valorizzato: senza copertina sul disco risponde quella
        # costruita da titolo e autore (books.py::_copertina_costruita).
        "cover_url": f"/api/kolibre/books/{r['id']}/cover",
        "snippet_html": r["snippet_html"],
    } for r in fulltext_index.search_library(library, q, limit=limit)]}
