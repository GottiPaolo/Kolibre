"""
I dizionari nella nuova API (tappa 3 del piano API, gruppo 3, parte 3c;
sezione 4.9, righe 207-210).

    GET    /api/v1/dictionaries/lookup?word=...         la definizione di una parola
    GET    /api/v1/dictionaries                         i dizionari che il server sa installare
    POST   /api/v1/dictionaries/{language}/install      installarne uno (202, in coda)
    DELETE /api/v1/dictionaries/{language}              toglierlo

**Da zero.** Quando si legge nel lettore web si puo' selezionare una parola
e chiederne il significato. Il server guarda prima un dizionario StarDict
installato sul server, poi Wiktionary (services/dictionary_service.py).
I dizionari installabili sono un elenco fisso (una lingua ciascuno,
`stardict_service.KNOWN_DICTIONARIES`) e si scaricano da internet: per
questo l'installazione qui non si fa dentro la richiesta, ma con un lavoro
della coda unica, `dictionary.install` sulla corsia `network`
(services/network_jobs.py), e la rotta risponde 202 col lavoro.

Le rotte vecchie (`/api/kolibre/dictionaries/...`, api/dictionaries.py)
restano montate e rispondono come prima: le usa il sito. Qui ci sono le
stesse operazioni coi nomi di v1: `language` al posto di `lang`,
`book_name` e `word_count`.

**Chi puo' che cosa.** Come oggi: chiunque sia entrato. Anche installare e
togliere, che valgono per tutto il server: la rotta vecchia non chiede di
essere amministratori (la tabella del piano dice «Admin»: e' una domanda
aperta, non una scelta fatta qui).

**Gli errori.** Una lingua che il server non conosce: 404
`dictionary_not_found`. Una parola senza definizione: 404
`definition_not_found`; il dizionario in rete che non risponde (o chiede di
rallentare): 503 `dictionary_unreachable`, da rifare. Un'installazione della
stessa lingua gia' in coda o in corso: 409 `job_already_running`, anche
per toglierla.
"""

from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..logging_utils import log_message
from ..schemas_v1_actions import JobAccepted
from ..schemas_v1_stats import Dictionaries, DictionaryDefinition, DictionaryRemoved
from ..services import jobs, network_jobs, stardict_service
from . import dictionaries as dictionaries_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/dictionaries", tags=["dictionaries"], responses=V1_ERROR_RESPONSES)


def _who(utente) -> str:
    return getattr(utente, "username", None) or "?"


def _known(language: str) -> None:
    if language not in stardict_service.KNOWN_DICTIONARIES:
        raise ApiError(404, "dictionary_not_found", f"Unknown dictionary: '{language}'", {"language": language})


def _active_install(language: str):
    """L'installazione di questa lingua non ancora finita, o None."""
    db = database.SessionLocal()
    try:
        riga = (db.query(models.Job)
                .filter(models.Job.dedupe_key == network_jobs.dictionary_install_key(language),
                        models.Job.status.in_(jobs.ACTIVE))
                .order_by(models.Job.id).first())
        if riga is not None:
            db.expunge(riga)
        return riga
    finally:
        db.close()


def _already_running(db: Session, utente: models.User, job, language: str) -> ApiError:
    from .jobs import job_already_running
    errore = job_already_running(db, utente, job,
                                 f"The '{language}' dictionary is already being installed")
    errore.details.update(kind=job.kind, language=language)
    return errore


@contextmanager
def _lookup_errors(word: str):
    """I due esiti della rotta vecchia che non sono una definizione: «non
    c'e'» (404) e «non si e' potuto sapere» (503)."""
    try:
        yield
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, "definition_not_found", str(e.detail), {"word": word}) from None
        if e.status_code == 503:
            raise ApiError(503, "dictionary_unreachable", str(e.detail), {"word": word}) from None
        raise


@router.get("/lookup", responses={200: {"model": DictionaryDefinition}})
def lookup(word: str = Query(..., min_length=1), db: Session = Depends(database.get_db),
           utente: models.User = Depends(auth.get_current_user)):
    """
    La definizione di una parola, senza salvare niente: il dizionario
    installato sul server, se c'e', o Wiktionary. La lingua dell'account di
    chi chiede decide l'ordine in cui si guardano le lingue. 422 se la
    parola e' vuota.
    """
    parola = word.strip()
    if not parola:
        raise ApiError(422, "validation_error", "The word is empty", {"field": "word"})
    with _lookup_errors(parola):
        esito = dictionaries_v0.lookup_word(word=parola, db=db, current_user=utente)
    return {"word": parola, "definition": esito["definition"], "source": esito["source"]}


@router.get("", responses={200: {"model": Dictionaries}})
def list_dictionaries():
    """I dizionari che il server sa installare, ciascuno col suo stato su
    questo server."""
    return {"items": [{
        "language": d["lang"], "display_name": d["display_name"], "attribution": d["attribution"],
        "installed": d["installed"], "book_name": d["bookname"], "word_count": d["wordcount"],
    } for d in dictionaries_v0.list_dictionaries()["items"]]}


def _admin(utente: models.User = Depends(auth.get_current_user)) -> models.User:
    """Un dizionario e' di tutto il server: installarlo e toglierlo e'
    dell'amministratore (403 `admin_required`), come la rotta vecchia dal
    12/12/2026."""
    if not utente.is_admin:
        raise ApiError(403, "admin_required", "Only an administrator can install or remove a dictionary")
    return utente


@router.post("/{language}/install", status_code=202, responses={202: {"model": JobAccepted}})
def install(language: str, db: Session = Depends(database.get_db),
            utente: models.User = Depends(_admin)):
    """
    Scarica e installa il dizionario di questa lingua (sostituisce quello
    che c'e'): il lavoro `dictionary.install` (corsia `network`), 202. Il
    risultato del lavoro dice `book_name` e `word_count`; un download non
    riuscito fa fallire il lavoro col suo motivo. 409 `job_already_running`
    se l'installazione di questa lingua c'e' gia'.
    """
    _known(language)
    gia = _active_install(language)
    if gia is not None:
        raise _already_running(db, utente, gia, language)
    job_id = network_jobs.install_dictionary(language, user_id=utente.id)
    log_message("info", "dictionaries", f"'{_who(utente)}' queued the installation of dictionary "
                f"'{language}' (job {job_id}).")
    return {"job": jobs.serialize(db.get(models.Job, job_id))}


@router.delete("/{language}", responses={200: {"model": DictionaryRemoved}})
def uninstall(language: str, db: Session = Depends(database.get_db),
              utente: models.User = Depends(_admin)):
    """Toglie il dizionario di questa lingua dal server (`removed` falso se
    non era installato). 409 `job_already_running` se la sua installazione
    e' in coda o in corso."""
    _known(language)
    gia = _active_install(language)
    if gia is not None:
        raise _already_running(db, utente, gia, language)
    c_era = stardict_service.is_installed(language)
    dictionaries_v0.uninstall_dictionary(lang=language)
    return {"language": language, "removed": bool(c_era)}
