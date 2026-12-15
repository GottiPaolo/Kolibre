"""
Le entita' del catalogo nella nuova API (tappa 3 del piano API, sezione 4.7).

    GET    /api/v1/entities                              i tipi
    POST   /api/v1/entities/series/dissolve              togliere delle serie dai loro libri
    GET    /api/v1/entities/{entity_type}                i valori, con i libri e le biblioteche
    GET    /api/v1/entities/{entity_type}/similar        i gruppi di grafie che si somigliano
    GET    /api/v1/entities/{entity_type}/distinct       le coppie dichiarate diverse
    POST   /api/v1/entities/{entity_type}/distinct       dichiararle
    DELETE /api/v1/entities/{entity_type}/distinct       ritirare la dichiarazione
    POST   /api/v1/entities/{entity_type}/merge          unire (o rinominare) delle grafie
    POST   /api/v1/entities/{entity_type}/prune          togliere i valori senza libri

**Da zero.** Le «entita'» sono i quattro tipi di valori che i libri portano
e che si curano a mano: gli autori, le serie, i tag e gli editori. La pagina
Entita' del sito serve a trovare lo stesso nome scritto in modi diversi
(«Aa. Vv.» e «AA. VV.») e a unirlo, su una biblioteca o su tutte quelle che
chi chiede vede. Le funzioni stanno in services/operations/entities.py
(fino alla 7a dietro `/api/kolibre/entita/{tipo}/...`), con i tipi e le
chiavi in italiano;
qui i tipi sono in inglese (`authors`, `series`, `tags`, `publishers`) e
qualunque altro tipo risponde 404 `entity_type_not_found`.

**La logica non sta qui.** Ogni rotta traduce il tipo, chiama la funzione
della rotta vecchia (in services/operations dalla strada B; la rotta e'
stata tolta con lo stacco della 7a) e ne
traduce la risposta. L'unione riscrive i libri attraverso la coda di
scrittura del catalogo, e con lei cartelle, OPF e indice.

**Il filtro `library_slug`**: assente vuol dire «tutte le biblioteche che
posso leggere» (per le modifiche: che posso modificare). Una biblioteca che
non c'e' o che non si legge risponde 404 `library_not_found`; per unire,
potare e sciogliere serve poterla modificare (403
`library_permission_denied`). **Qui la v1 e' piu' stretta della vecchia**:
`pulisci` e `sciogli` con una biblioteca indicata non guardavano il
permesso di modifica (lo guarda solo `unisci`). Dichiarare o ritirare
«sono diversi» chiede almeno una biblioteca modificabile, come la vecchia.
"""

from contextlib import contextmanager
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..calibre.write_queue import CatalogWriter
from ..deps import get_write_queue
from ..istanti import istante_z
from ..schemas_v1_authors import (
    DissolveSeriesRequest, DistinctEntityPairPage, DistinctRecorded, DistinctRemoved, DistinctRequest,
    EntityTypePage, EntityValuePage, EntityMergeRequest, EntityMergeResult, PruneResult, SeriesDissolved,
    SimilarGroupPage,
)
from ..services import permessi
from ..services.operations import entities as entities_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/entities", tags=["entities"], responses=V1_ERROR_RESPONSES)

#: Il tipo di v1 → il tipo dei servizi (services/entita.TIPI).
ENTITY_TYPES = {"authors": "autori", "series": "serie", "tags": "tag", "publishers": "editori"}

#: Lo stato della scheda di un autore: la chiave vecchia → quella di v1.
_DATA_STATUS = {
    entities_v0.STATO_MAI_CERCATO: "never_searched",
    entities_v0.STATO_NON_TROVATO: "not_found",
    entities_v0.STATO_PARZIALE: "partial",
    entities_v0.STATO_COMPLETO: "complete",
}


# ── Errori, tipi, biblioteche ────────────────────────────────────────────

@contextmanager
def _v1_errors():
    """
    Un `HTTPException` delle funzioni vecchie diventa un `ApiError`: il 403
    e' `library_permission_denied`, un 400 (un corpo che non va) e' 422
    `validation_error`.
    """
    try:
        yield
    except HTTPException as e:
        dettaglio = str(e.detail)
        if e.status_code == 403:
            raise ApiError(403, "library_permission_denied", dettaglio) from None
        if e.status_code == 400:
            raise ApiError(422, "validation_error", dettaglio) from None
        raise


def _tipo(entity_type: str) -> str:
    tipo = ENTITY_TYPES.get(entity_type)
    if tipo is None:
        raise ApiError(404, "entity_type_not_found", f"Unknown entity type: '{entity_type}'",
                       {"entity_type": entity_type, "supported": list(ENTITY_TYPES)})
    return tipo


def _library(db: Session, utente: models.User, slug: Optional[str], *, write: bool = False) -> str:
    """Il valore di `library` per le funzioni vecchie: «*» per tutte, o la
    cartella dopo il controllo (404 se non si legge, 403 se serve
    modificarla e non si puo')."""
    if slug is None:
        return entities_v0.OVUNQUE
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == slug).first()
    if riga is None or not permessi.puo_leggere(db, utente, riga):
        raise ApiError(404, "library_not_found", f"Library '{slug}' not found", {"library_slug": slug})
    if write and not permessi.puo_modificare(db, utente, riga):
        raise ApiError(403, "library_permission_denied", f"You cannot edit the '{riga.name}' library.",
                       {"library_slug": slug, "required_permission": "can_edit"})
    return slug


def _z(testo: Optional[str]) -> Optional[str]:
    return istante_z(datetime.fromisoformat(testo)) if testo else None


def _page(items: list, limit: int, offset: int) -> tuple:
    pagina = items[offset:offset + limit]
    return pagina, {"total": len(items), "limit": limit, "offset": offset,
                    "has_more": offset + len(pagina) < len(items)}


def _all(items: list) -> dict:
    n = len(items)
    return {"total": n, "limit": max(n, 1), "offset": 0, "has_more": False}


def _value(voce: dict) -> dict:
    """Un valore di services/operations/entities.py nella forma v1."""
    dati = voce.get("dati")
    if dati is not None:
        dati = {"status": _DATA_STATUS[dati["stato"]], "has_bio": dati.get("bio"),
                "has_image": dati.get("immagine"), "has_facts": dati.get("anagrafica"),
                "scrape_status": dati.get("esito"), "last_scraped_at": _z(dati.get("cercato_il"))}
    return {"value": voce["valore"], "book_count": voce["libri"], "library_slugs": voce["dove"],
            "known": voce["conosciuto"], "data": dati}


# ── Le rotte ─────────────────────────────────────────────────────────────

@router.get("", responses={200: {"model": EntityTypePage}})
def list_entity_types(utente: models.User = Depends(auth.get_current_user_flexible)):
    """I tipi che si possono elencare."""
    items = [{"entity_type": t} for t in ENTITY_TYPES]
    return {"items": items, "pagination": _all(items)}


# Statica, PRIMA delle rotte con `{entity_type}`: «series» verrebbe letto
# come un tipo e «dissolve» come un'azione che non c'e'.
@router.post("/series/dissolve", responses={200: {"model": SeriesDissolved}})
async def dissolve_series(
    body: DissolveSeriesRequest,
    library_slug: Optional[str] = None,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
    write_queue: CatalogWriter = Depends(get_write_queue),
):
    """Toglie le serie `series_names` dai loro libri, senza toccare i libri;
    con `to_tag` il nome della serie diventa un tag. Il numero nella serie
    resta scritto. Serve poter modificare le biblioteche."""
    library = _library(db, utente, library_slug, write=True)
    with _v1_errors():
        esito = await entities_v0.sciogli_serie(
            {"serie": body.series_names, "in_tag": body.to_tag}, library=library, db=db,
            current_user=utente, write_queue=write_queue)
    return {"books_touched": esito["libri_toccati"], "to_tag": bool(esito["in_tag"])}


@router.get("/{entity_type}", responses={200: {"model": EntityValuePage}})
def list_entity_values(
    entity_type: str,
    library_slug: Optional[str] = None,
    limit: int = Query(500, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user_flexible),
):
    """I valori di questo tipo, con quanti libri e in quali biblioteche, in
    ordine di nome. Per gli autori anche lo stato della scheda e il
    riepilogo per stato (`data_summary`, sull'elenco intero)."""
    tipo = _tipo(entity_type)
    library = _library(db, utente, library_slug)
    with _v1_errors():
        esito = entities_v0.elenca_entita(tipo, library=library, db=db, current_user=utente)
    pagina, paginazione = _page(esito["valori"], limit, offset)
    riepilogo = None
    if tipo == "autori":
        riepilogo = {_DATA_STATUS[k]: v for k, v in esito["riepilogo_dati"].items()}
    return {"entity_type": entity_type, "items": [_value(v) for v in pagina],
            "pagination": paginazione, "data_summary": riepilogo}


@router.get("/{entity_type}/similar", responses={200: {"model": SimilarGroupPage}})
def similar_groups(
    entity_type: str,
    library_slug: Optional[str] = None,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user_flexible),
):
    """I gruppi di valori che sembrano la stessa cosa scritta in modi
    diversi (al piu' duecento, i piu' grandi prima). Le coppie dichiarate
    diverse non compaiono."""
    tipo = _tipo(entity_type)
    library = _library(db, utente, library_slug)
    with _v1_errors():
        esito = entities_v0.entita_affini(tipo, library=library, db=db, current_user=utente)
    items = [{"suggested_target": g["suggerito"], "values": [_value(v) for v in g["valori"]],
              "book_count": g["libri"]} for g in esito["gruppi"]]
    return {"entity_type": entity_type, "items": items, "pagination": _all(items)}


@router.get("/{entity_type}/distinct", responses={200: {"model": DistinctEntityPairPage}})
def list_distinct(entity_type: str, db: Session = Depends(database.get_db),
                  utente: models.User = Depends(auth.get_current_user_flexible)):
    """Le coppie dichiarate diverse, le piu' recenti prima."""
    tipo = _tipo(entity_type)
    esito = entities_v0.elenca_distinti(tipo, db=db, current_user=utente)
    items = [{"values": c["valori"], "decided_by": c["deciso_da"], "decided_at": _z(c["deciso_il"])}
             for c in esito["coppie"]]
    return {"entity_type": entity_type, "items": items, "pagination": _all(items)}


@router.post("/{entity_type}/distinct", responses={200: {"model": DistinctRecorded}})
def declare_distinct(entity_type: str, body: DistinctRequest, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """«Questi non sono la stessa cosa»: tutte le coppie fra i `values`
    (almeno due) non si propongono piu' come simili. Non tocca i libri.
    Chiede almeno una biblioteca modificabile."""
    tipo = _tipo(entity_type)
    with _v1_errors():
        esito = entities_v0.segna_distinti(tipo, {"valori": body.values}, db=db, current_user=utente)
    return {"recorded_count": esito["registrate"]}


@router.delete("/{entity_type}/distinct", responses={200: {"model": DistinctRemoved}})
def remove_distinct(entity_type: str, body: DistinctRequest, db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user)):
    """Ritira «sono diversi» per le coppie fra i `values`: torneranno a
    essere proposte. Chiede almeno una biblioteca modificabile."""
    tipo = _tipo(entity_type)
    with _v1_errors():
        esito = entities_v0.annulla_distinti(tipo, {"valori": body.values}, db=db, current_user=utente)
    return {"removed_count": esito["tolte"]}


@router.post("/{entity_type}/merge", responses={200: {"model": EntityMergeResult}})
async def merge(
    entity_type: str,
    body: EntityMergeRequest,
    library_slug: Optional[str] = None,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
    write_queue: CatalogWriter = Depends(get_write_queue),
):
    """
    Scrive `target` su ogni libro che porta una delle `sources` (con una
    sola sorgente e' una rinomina), nelle biblioteche che chi chiede puo'
    modificare o in `library_slug`. Per gli autori i file e le cartelle
    seguono, e la scheda di Wikipedia passa all'autore che resta. Un autore
    assorbito sparisce dal catalogo: il suo id risponde poi 404.
    """
    tipo = _tipo(entity_type)
    library = _library(db, utente, library_slug, write=True)
    with _v1_errors():
        esito = await entities_v0.unisci_entita(
            tipo, {"da": body.sources, "a": body.target}, library=library, db=db,
            current_user=utente, write_queue=write_queue)
    return {"books_touched": esito["libri_toccati"], "rows_fixed": esito.get("grafie_corrette", 0),
            "merged": esito.get("unite", []), "target": body.target.strip()}


@router.post("/{entity_type}/prune", responses={200: {"model": PruneResult}})
async def prune(
    entity_type: str,
    library_slug: Optional[str] = None,
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
    write_queue: CatalogWriter = Depends(get_write_queue),
):
    """Toglie i valori rimasti senza libri (il residuo delle unioni)."""
    tipo = _tipo(entity_type)
    library = _library(db, utente, library_slug, write=True)
    with _v1_errors():
        esito = await entities_v0.pulisci_orfane(tipo, library=library, db=db, current_user=utente,
                                                 write_queue=write_queue)
    return {"removed_count": esito["tolte"], "removed_names": esito["nomi"]}
