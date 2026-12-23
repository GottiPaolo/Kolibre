"""
Le impostazioni del server nella nuova API (tappa 3 del piano API, gruppo
3, parte 3a):

    GET   /api/v1/settings   tutte, in sei sezioni (schemas_v1_settings.py)
    PATCH /api/v1/settings   cambia solo i campi mandati; torna tutte

**Da zero.** Sono le impostazioni globali del server: come si stimano le
pagine, le tre paginazioni, Wikipedia, il tetto dell'indice della ricerca
nel testo, il lettore web, la soglia delle sessioni brevi (il feed OPDS
c'era fino allo stacco della 7a, Q75).
Prima erano venti rotte (tolte con lo stacco della 7a); qui sono due.

**La logica non sta qui.** Leggere e scrivere passa dai getter e dai setter
di services/app_settings.py, che riportano i valori nei limiti; il registro
di chi ha cambiato che cosa e' quello di services/operations/settings.py (`_annota`), con
gli stessi nomi, cosi' un `grep` sul registro trova le righe di prima e
quelle di adesso.

**Una modifica parziale tiene il resto.** I setter delle impostazioni a piu'
campi (pagine, paginazioni) completano quello che ricevono coi valori di
PREIMPOSTAZIONE: mandargli solo `words_per_page` riporterebbe `mode` a
«words». Qui si completa invece col valore ATTUALE.

**Tutto o niente, per quel che si puo' controllare prima.** I tipi li
controlla lo schema (422); le lingue di Wikipedia si controllano qui, prima
di scrivere qualunque cosa: una lingua sbagliata non lascia a meta' le
altre modifiche della stessa richiesta.

**Chi.** Leggere: chiunque sia entrato (il sito legge le paginazioni per
tutti). Cambiare: l'amministratore (403 `admin_required`). La rotta vecchia
non lo chiedeva (fino alla 7a): vedi il resoconto della parte 3a.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..schemas_v1_settings import Settings, SettingsPatch
from ..services import app_settings, metadata_sources, stats_service
from ..services.operations import settings as settings_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/settings", tags=["settings"], responses=V1_ERROR_RESPONSES)


def read_settings(db: Session) -> dict:
    """Tutte le impostazioni, nella forma di `Settings`."""
    pagine = app_settings.get_page_count_settings(db)
    return {
        "reading": {
            "page_count": {k: pagine[k] for k in ("mode", "words_per_page", "chars_per_page")},
            "web_reader_tracking": app_settings.is_web_reader_tracking_enabled(db),
            "stats_session_threshold_seconds": app_settings.get_soglia_sessione(db),
        },
        "pagination": {
            "library": _paginazione(app_settings.get_library_pagination(db)),
            "ingest": _paginazione(app_settings.get_ingest_pagination(db)),
            "authors": _paginazione(app_settings.get_authors_pagination(db)),
        },
        "wikipedia": {
            "auto_scrape": app_settings.is_auto_wiki_scrape_enabled(db),
            "languages": app_settings.get_wikipedia_languages(db),
        },
        "fulltext": {"limit_gb": app_settings.get_fulltext_limit_gb(db)},
        "metadata": {"sources": metadata_sources.leggi_impostazioni(db)},
    }


def _paginazione(valore: dict) -> dict:
    return {k: valore[k] for k in ("mode", "threshold", "page_size")}


def _cambiati(parte) -> dict:
    """I campi che la richiesta ha mandato davvero (un `null` non cambia niente)."""
    return {k: v for k, v in parte.model_dump(exclude_unset=True).items() if v is not None}


def _lingue_valide(lingue) -> None:
    """Lo stesso controllo di app_settings.set_wikipedia_languages, fatto
    prima di scrivere qualunque cosa."""
    for grezzo in lingue:
        codice = str(grezzo).strip().lower()
        if codice and not app_settings._WIKIPEDIA_LANG_RE.match(codice):
            raise ApiError(422, "invalid_wikipedia_language",
                           f"'{grezzo}' is not a Wikipedia language code", {"language": grezzo})


@router.get("", response_model=Settings)
def get_settings(db: Session = Depends(database.get_db)):
    return read_settings(db)


@router.patch("", response_model=Settings)
def patch_settings(
    body: SettingsPatch,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    if not utente.is_admin:
        raise ApiError(403, "admin_required", "Only an administrator can change the server settings")
    if body.wikipedia is not None and body.wikipedia.languages is not None:
        _lingue_valide(body.wikipedia.languages)
    if body.metadata is not None and body.metadata.sources is not None:
        sconosciute = [v.key for v in body.metadata.sources if metadata_sources.per_chiave(v.key) is None]
        if sconosciute:
            raise ApiError(422, "unknown_metadata_source", f"Unknown metadata sources: {', '.join(sconosciute)}",
                           {"sources": sconosciute, "known": [f.key for f in metadata_sources.FONTI]})
    chi = settings_v0._chi(utente)
    annota = settings_v0._annota

    def a_piu_campi(nome, getter, setter, chiesto: dict):
        if not chiesto:
            return
        prima = getter(db)
        dopo = setter(db, {**prima, **chiesto})
        annota(chi, nome, prima, dopo, chiesto)

    def a_un_campo(nome, getter, setter, chiesto):
        if chiesto is None:
            return
        prima = getter(db)
        dopo = setter(db, chiesto)
        annota(chi, nome, prima, dopo, chiesto)

    if body.reading is not None:
        r = body.reading
        if r.page_count is not None:
            a_piu_campi("page-count", app_settings.get_page_count_settings,
                        app_settings.set_page_count_settings, _cambiati(r.page_count))
        a_un_campo("web-reader-tracking", app_settings.is_web_reader_tracking_enabled,
                   app_settings.set_web_reader_tracking_enabled, r.web_reader_tracking)
        if r.stats_session_threshold_seconds is not None:
            a_un_campo("stats-session-threshold-seconds", app_settings.get_soglia_sessione,
                       app_settings.set_soglia_sessione, r.stats_session_threshold_seconds)
            # Il cruscotto legge una cache: si rinfresca subito.
            stats_service.refresh_stats_cache(db)
    if body.pagination is not None:
        for nome, getter, setter, parte in (
            ("library-pagination", app_settings.get_library_pagination,
             app_settings.set_library_pagination, body.pagination.library),
            ("ingest-pagination", app_settings.get_ingest_pagination,
             app_settings.set_ingest_pagination, body.pagination.ingest),
            ("authors-pagination", app_settings.get_authors_pagination,
             app_settings.set_authors_pagination, body.pagination.authors),
        ):
            if parte is not None:
                a_piu_campi(nome, getter, setter, _cambiati(parte))
    if body.wikipedia is not None:
        a_un_campo("auto-wiki-scrape", app_settings.is_auto_wiki_scrape_enabled,
                   app_settings.set_auto_wiki_scrape_enabled, body.wikipedia.auto_scrape)
        a_un_campo("wikipedia-languages", app_settings.get_wikipedia_languages,
                   app_settings.set_wikipedia_languages, body.wikipedia.languages)
    if body.fulltext is not None:
        a_un_campo("fulltext-limit-gb", app_settings.get_fulltext_limit_gb,
                   app_settings.set_fulltext_limit_gb, body.fulltext.limit_gb)
    if body.metadata is not None and body.metadata.sources is not None:
        voci = [{"key": v.key, **({"enabled": v.enabled} if v.enabled is not None else {})}
                for v in body.metadata.sources]
        a_un_campo("metadata-sources", metadata_sources.leggi_impostazioni,
                   metadata_sources.scrivi_impostazioni, voci)
    return read_settings(db)
