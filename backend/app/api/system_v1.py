"""
Il sistema nella nuova API (tappa 3 del piano API, sezione 4.1), sotto
`/api/v1/system`:

    GET /version            chi e' questo server (pubblica)
    GET /public-endpoints   come lo si raggiunge da fuori (pubblica)
    GET /logs               il registro del server (solo amministratori)

**Da zero.** Sono tre domande che si fanno al server e non a una
biblioteca. Le prime due rispondono a chiunque, anche senza credenziali: la
versione e' la prima cosa che chiede un client che non ha ancora un account,
e gli indirizzi pubblici servono al sito per suggerire l'indirizzo da
scrivere in un plugin prima che il plugin esista. Il registro invece contiene
nomi di persone, di biblioteche e di dispositivi di tutti: solo gli
amministratori.

**La logica non sta qui.** La versione e' quella di `main.get_version`,
le porte quelle di `services/operations/tools.py` (`/api/tools/server-port` e
`/api/tools/frontend-port`, qui fuse in una risposta sola), l'indirizzo del
sito si ricava con `link_condivisibile.indirizzo_base` come per i link
condivisibili, e il registro lo legge `tools.righe_del_registro`. Le rotte
vecchie sono state tolte con lo stacco della 7a; il controllo di salute di
Docker chiede `/api/v1/system/version`.
"""

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request

from sqlalchemy.orm import Session

from .. import auth, config, database, models
from ..schemas_v1_system import (LogPage, MetadataSourceCheck, MetadataSourceList, PublicEndpoints,
                                 SystemVersion)
from ..services import identita_istanza, link_condivisibile
from ..services.operations import tools as tools_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

#: Le rotte senza credenziali: main.py lo monta senza `_AUTH`. Se aggiungi
#: qui una rotta, stai scegliendo di renderla pubblica: solo in lettura, e
#: senza dati di nessuno.
public_router = APIRouter(prefix="/api/v1/system", tags=["system"], responses=V1_ERROR_RESPONSES)

#: Le rotte autenticate: main.py lo monta con `_AUTH`.
router = APIRouter(prefix="/api/v1/system", tags=["system"], responses=V1_ERROR_RESPONSES)


@public_router.get("/version", responses={200: {"model": SystemVersion}})
def system_version():
    """
    La versione del deploy (`version`), il contratto (`api`), il commit e la
    versione minima di client. Pubblica, come `/api/kolibre/version`, di cui
    e' la stessa risposta con `client_minimo` chiamato `min_client_version`.
    """
    # Import qui e non in testa: main.py importa questo modulo per montarlo,
    # e la funzione vecchia vive in main.py.
    from ..main import get_version  # noqa: PLC0415
    vecchia = get_version()
    return {"version": vecchia["version"], "commit": vecchia["commit"], "api": vecchia["api"],
            "min_client_version": vecchia["client_minimo"]}


def _base(request: Request, porta: str, scritto_a_mano: Optional[str]) -> Optional[str]:
    """L'indirizzo di questa installazione con quella porta, con le tre
    regole di `link_condivisibile.indirizzo_base` (a mano, proxy, richiesta)."""
    return link_condivisibile.indirizzo_base(
        host=request.headers.get("host"),
        schema=request.url.scheme,
        porta_del_frontend=porta,
        host_inoltrato=request.headers.get("x-forwarded-host"),
        schema_inoltrato=request.headers.get("x-forwarded-proto"),
        scritto_a_mano=scritto_a_mano,
    )


@public_router.get("/public-endpoints", responses={200: {"model": PublicEndpoints}})
def public_endpoints(request: Request, db: Session = Depends(database.get_db)):
    """
    Le due porte pubbliche (`api_port`: quella a cui parlano i plugin;
    `web_port`: quella del sito) e i due indirizzi interi.

    `web_base_url` e' l'indirizzo dei link condivisibili: `PUBLIC_BASE_URL`
    se chi ha installato l'ha scritto, altrimenti quello del proxy, altrimenti
    il nome della macchina della richiesta con la porta del sito.
    `api_base_url` e' `PUBLIC_API_URL` se chi ha installato l'ha scritto
    (il backend dietro un proxy col suo nome, Q70); altrimenti le stesse
    regole di `web_base_url` tranne la prima: il nome della macchina con la
    porta dell'API. E' quello che il frontend propone di scrivere in un
    plugin. Pubblica, come lo erano le due rotte vecchie che fonde (tolte con lo
    stacco della 7a).
    """
    api_port = tools_v0.get_public_backend_port()["port"]
    web_port = tools_v0.get_public_frontend_port()["port"]
    return {
        "api_port": api_port,
        "web_port": web_port,
        "api_base_url": config.PUBLIC_API_URL or _base(request, api_port, None),
        "web_base_url": _base(request, web_port, config.PUBLIC_BASE_URL),
        # Chi e' questo server, per chi cambia indirizzo (identita_istanza).
        "instance_id": identita_istanza.instance_id(db),
    }


@router.get("/logs", responses={200: {"model": LogPage}})
def system_logs(limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
                utente: models.User = Depends(auth.get_current_user)):
    """
    Le righe del registro del server, in ordine di tempo. Senza parametri,
    le ultime cento; `offset` si conta dalla fine
    (`offset=100` sono le cento prima di quelle). Solo per gli
    amministratori: 403 `admin_required` (la rotta vecchia, fino alla tappa
    0, rispondeva 400).
    """
    if not utente.is_admin:
        raise ApiError(403, "admin_required", "This action is for administrators")
    righe = tools_v0.righe_del_registro()
    totale = len(righe)
    fine = max(totale - offset, 0)
    inizio = max(fine - limit, 0)
    return {
        "items": [r.rstrip("\r\n") for r in righe[inizio:fine]],
        "pagination": {"total": totale, "limit": limit, "offset": offset, "has_more": inizio > 0},
    }


# ── Le fonti dei metadati (piano dei metadati, tappa M2) ─────────────────

def _salute_per_api(db: Session, key: str) -> dict:
    from ..istanti import istante_z
    from ..services import metadata_sources
    dati = metadata_sources.salute(db, key)
    for k in ("paused_until", "last_ok_at", "last_failure_at", "last_check_at"):
        dati[k] = istante_z(dati[k]) if dati[k] else None
    return dati


@router.get("/metadata-sources", responses={200: {"model": MetadataSourceList}})
def list_metadata_sources(db: Session = Depends(database.get_db),
                          utente: models.User = Depends(auth.get_current_user)):
    """Le fonti dei metadati nell'ordine delle impostazioni, ciascuna col
    suo contratto, se e' accesa e configurata, e come sta (D11: lo stato di
    una fonte rotta si vede). Per chiunque sia entrato."""
    from ..services import metadata_sources
    voci = metadata_sources.leggi_impostazioni(db)
    elenco = []
    for i, voce in enumerate(voci):
        f = metadata_sources.per_chiave(voce["key"])
        elenco.append({
            "key": f.key, "name": f.name, "kind": f.kind, "level": f.level, "languages": list(f.languages),
            "fields": list(f.fields), "needs_key": f.needs_key,
            "configured": metadata_sources.configurata(db, f), "enabled": voce["enabled"], "position": i,
            "health": _salute_per_api(db, f.key),
        })
    return {"items": elenco}


@router.post("/metadata-sources/{key}/check", responses={200: {"model": MetadataSourceCheck}})
def check_metadata_source(key: str, db: Session = Depends(database.get_db),
                          utente: models.User = Depends(auth.get_current_user)):
    """Prova adesso una fonte con il suo caso di prova (un libro noto), e
    ne aggiorna lo stato. Solo per gli amministratori (403 `admin_required`);
    404 `metadata_source_not_found` per una fonte che non c'e'."""
    from ..services import metadata_sources
    if not utente.is_admin:
        raise ApiError(403, "admin_required", "This action is for administrators")
    fonte = metadata_sources.per_chiave(key)
    if fonte is None:
        raise ApiError(404, "metadata_source_not_found", f"No metadata source '{key}'", {"key": key})
    esito = metadata_sources.controlla(db, fonte)
    db.commit()
    return {"key": key, "ok": esito["ok"], "fields": esito["fields"], "health": _salute_per_api(db, key)}
