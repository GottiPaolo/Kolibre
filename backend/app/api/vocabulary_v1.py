"""
Il vocabolario nella nuova API (tappa 3 del piano API, gruppo 3, parte 3c;
sezione 4.9, righe 211-214).

    GET  /api/v1/vocabulary                                 le parole, a pagine
    GET  /api/v1/vocabulary/overlaps                        i lettori con parole in comune
    POST /api/v1/vocabulary                                 aggiungerne una dal lettore web (201)
    POST /api/v1/vocabulary/{entry_id}/fetch-definition     cercarne la definizione

**Da zero.** Il vocabolario sono le parole che una persona ha cercato
leggendo: quelle che i suoi lettori KOReader hanno raccolto (arrivano con la
sincronizzazione) e quelle che ha aggiunto dal lettore web. Le due origini
stanno in due tabelle, e l'elenco le mescola: per questo l'id di una parola
non e' un numero ma `device:<n>` o `web:<n>`.

Fino alla 7a le rotte vecchie (`/api/kolibre/vocabulary/...`) servivano il
sito e il lettore web; le loro funzioni stanno in
services/operations/vocabulary.py. Qui le
stesse operazioni coi nomi di v1: `library_slug`, `created_at` con la Z,
le sovrapposizioni in inglese (`devices`, `word_count`, `shared_with` al
posto di `dispositivi`, `parole`, `in_comune`), l'elenco nella busta di
paginazione.

**Chi vede che cosa.** Le parole sono di chi le ha cercate: ognuno vede le
sue (quelle dei suoi lettori e del suo lettore web) e una parola di un
altro non esiste per lui (404 `vocabulary_entry_not_found`). Aggiungere una
parola chiede di poter leggere il libro (404 `book_not_found` altrimenti).

**Gli errori della definizione.** Una parola senza definizione: 404
`definition_not_found`; il dizionario in rete che non risponde: 503
`dictionary_unreachable`, da rifare.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..schemas_v1_stats import VocabularyEntry, VocabularyEntryCreate, VocabularyOverlaps, VocabularyPage
from ..services.operations import vocabulary as vocabulary_v0
from .stats_v1 import _z
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/vocabulary", tags=["vocabulary"], responses=V1_ERROR_RESPONSES)


def _entry(v: dict) -> dict:
    """Una parola di services/operations/vocabulary.py nella forma di v1."""
    return {
        "id": v["id"], "source": v["source"], "source_label": v["source_label"], "word": v["word"],
        "highlight": v["highlight"], "book_title": v["book_title"], "library_slug": v["library"],
        "book_id": v["book_id"], "context_before": v["context_before"], "context_after": v["context_after"],
        "created_at": _z(v["create_time"]), "definition": v["definition"],
        "definition_source": v["definition_source"], "definition_fetched_at": _z(v["definition_fetched_at"]),
    }


@router.get("", responses={200: {"model": VocabularyPage}})
def list_vocabulary(limit: int = Query(200, ge=1, le=5000), offset: int = Query(0, ge=0),
                    db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """Le parole di chi chiede, dai suoi lettori e dal suo lettore web, dalla
    piu' recente."""
    voci = vocabulary_v0.list_vocabulary(db=db, current_user=utente)["items"]
    pagina = voci[offset:offset + limit]
    return {"items": [_entry(v) for v in pagina],
            "pagination": {"total": len(voci), "limit": limit, "offset": offset,
                           "has_more": offset + len(pagina) < len(voci)}}


@router.get("/overlaps", responses={200: {"model": VocabularyOverlaps}})
def overlaps(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """
    Quali lettori di chi chiede hanno le stesse identiche parole, e quante:
    due lettori con molte parole in comune hanno spesso lo stesso file del
    vocabolario copiato dall'uno all'altro. Si conta e basta: togliere resta
    una scelta di chi guarda.
    """
    esito = vocabulary_v0.vocabulary_overlaps(db=db, current_user=utente)
    return {"devices": [{
        "device_id": d["id"], "device_name": d["nome"], "word_count": d["parole"],
        "shared_with": [{"device_id": a["id"], "device_name": a["nome"], "shared_word_count": a["parole"]}
                        for a in d["in_comune"]],
    } for d in esito["dispositivi"]]}


@router.post("", status_code=201, responses={201: {"model": VocabularyEntry}, 200: {"model": VocabularyEntry}})
def add_entry(body: VocabularyEntryCreate, response: Response, db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user)):
    """
    «Aggiungi al vocabolario» dal lettore web: 201 con la parola nuova. La
    stessa parola di nuovo non fa una riga nuova: ne aggiorna il libro e il
    contesto, e risponde 200. `definition` se il lettore l'ha gia' cercata.
    404 `book_not_found` se il libro non c'e' o chi chiede non lo legge.
    """
    parola = body.word.strip()
    if not parola:
        raise ApiError(422, "validation_error", "The word is empty", {"field": "word"})
    gia = db.query(models.WebVocabularyEntry.id).filter(
        models.WebVocabularyEntry.user_id == utente.id, models.WebVocabularyEntry.word == parola).first()
    try:
        voce = vocabulary_v0.add_word_from_reader(payload={**body.model_dump(), "word": parola}, db=db,
                                                  current_user=utente)
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, "book_not_found", f"Book {body.book_id} not found",
                           {"book_id": body.book_id}) from None
        raise
    if gia is not None:
        response.status_code = 200
    return _entry(voce)


@router.post("/{entry_id}/fetch-definition", responses={200: {"model": VocabularyEntry}})
def fetch_entry_definition(entry_id: str, db: Session = Depends(database.get_db),
                           utente: models.User = Depends(auth.get_current_user)):
    """Cerca adesso la definizione di una parola di chi chiede (dizionario
    del server o Wiktionary) e la salva sulla parola. `entry_id` e'
    `device:<n>` o `web:<n>`."""
    try:
        vocabulary_v0._resolve_entry(db, utente, entry_id)
    except HTTPException:
        raise ApiError(404, "vocabulary_entry_not_found", f"Vocabulary entry '{entry_id}' not found",
                       {"entry_id": entry_id}) from None
    try:
        voce = vocabulary_v0.fetch_definition_unified(composite_id=entry_id, db=db, current_user=utente)
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, "definition_not_found", str(e.detail), {"entry_id": entry_id}) from None
        if e.status_code == 503:
            raise ApiError(503, "dictionary_unreachable", str(e.detail), {"entry_id": entry_id}) from None
        raise
    return _entry(voce)
