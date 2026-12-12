"""
Le convenzioni comuni delle rotte `/api/v1` (tappa 2 del piano API, sezione 3.4).

**Che cosa c'e' qui.** Tutte le rotte nuove dell'API stanno sotto `/api/v1`.
Quando una di queste risponde con un errore (un 4xx o un 5xx), il corpo ha
sempre la stessa forma, la «busta degli errori»:

    {"error": {"code": "job_not_found",
               "message": "Job not found",
               "details": {"job_id": 42}}}

  * `code` e' una parola fissa, in inglese, che un programma puo' confrontare
    (`job_not_found`, `validation_error`...): non cambia se cambia il testo;
  * `message` e' una frase in inglese per chi legge;
  * `details` e' un dizionario con i dati utili a capire l'errore (vuoto se
    non c'e' niente da aggiungere).

**Perche' solo sotto `/api/v1`.** Le rotte vecchie (`/api/kolibre/...`,
`/api/...`) rispondono gli errori nella forma di FastAPI, `{"detail": ...}`,
e quella forma la leggono il sito, i plugin e i lettori KOReader. Cambiarla
li romperebbe. Per questo ogni gestore qui sotto guarda il percorso della
richiesta: dentro `/api/v1` scrive la busta, fuori risponde **esattamente**
come rispondeva prima, chiamando gli stessi gestori di FastAPI e di
Starlette che rispondevano prima.

**Come si usa in una rotta v1.** Si solleva `ApiError` col suo codice:

    raise ApiError(404, "job_not_found", "Job not found", {"job_id": job_id})

Un `HTTPException` qualsiasi (per esempio il 401 dell'autenticazione, che
nasce in `auth.py` ed e' condiviso con le rotte vecchie) dentro `/api/v1`
diventa comunque la busta: il `code` si ricava dallo stato HTTP
(`STATUS_CODES` qui sotto).

**Lo schema.** `V1_ERROR_RESPONSES` va messo nelle `responses` del router di
ogni gruppo v1 (`APIRouter(..., responses=V1_ERROR_RESPONSES)`): cosi' lo
schema OpenAPI dichiara la busta per i 4xx e i 5xx. La guardia
`prove/forma_dichiarata_e_quella_vera.py` controlla che ogni rotta v1 lo
faccia.
"""

import http
from typing import Any, Optional

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..logging_utils import log_message
from ..schemas_risposte import ErrorEnvelope

#: Il prefisso dei percorsi che parlano la busta.
V1_PREFIX = "/api/v1"

#: Il `code` che si usa quando un errore arriva senza il suo (un
#: `HTTPException` qualunque): si ricava dallo stato HTTP. Le parole sono
#: quelle della tabella della sezione 3.4 del piano.
STATUS_CODES = {
    400: "bad_request",
    401: "unauthenticated",
    403: "permission_denied",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    426: "upgrade_required",
    429: "rate_limited",
    500: "internal_error",
    501: "feature_unavailable",
    503: "service_unavailable",
}

#: Da mettere nelle `responses` di ogni router v1. «4XX» e «5XX» sono gli
#: intervalli di OpenAPI: dichiarano la busta per tutti gli errori senza
#: elencarli uno per uno. Dichiarare «4XX» toglie anche la forma di FastAPI
#: per il 422 (`HTTPValidationError`), che dentro v1 non e' piu' vera.
V1_ERROR_RESPONSES = {
    "4XX": {"model": ErrorEnvelope, "description": "Client error (error envelope)"},
    "5XX": {"model": ErrorEnvelope, "description": "Server error (error envelope)"},
}


class ApiError(Exception):
    """
    Un errore di una rotta v1, col suo codice.

    `status_code` e' lo stato HTTP, `code` la parola fissa (inglese,
    `snake_case`), `message` la frase per chi legge (inglese), `details` i
    dati che aiutano a capire (un dizionario, anche vuoto).
    """

    def __init__(self, status_code: int, code: str, message: str,
                 details: Optional[dict] = None, headers: Optional[dict] = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers


def is_v1(request: Request) -> bool:
    """Se la richiesta e' per una rotta v1 (e quindi vuole la busta)."""
    percorso = request.scope.get("path", "")
    return percorso == V1_PREFIX or percorso.startswith(V1_PREFIX + "/")


def code_for_status(status_code: int) -> str:
    """Il `code` di ripiego per uno stato HTTP che non ne porta uno suo."""
    if status_code in STATUS_CODES:
        return STATUS_CODES[status_code]
    return "client_error" if status_code < 500 else "server_error"


def _status_phrase(status_code: int) -> str:
    try:
        return http.HTTPStatus(status_code).phrase
    except ValueError:
        return "Error"


def envelope(status_code: int, code: str, message: str, details: Optional[dict] = None,
             headers: Optional[dict] = None) -> JSONResponse:
    """La risposta con la busta. Un solo posto che la scrive."""
    corpo = {"error": {"code": code, "message": message, "details": jsonable_encoder(details or {})}}
    return JSONResponse(status_code=status_code, content=corpo, headers=headers)


async def api_error_handler(request: Request, exc: ApiError):
    """
    `ApiError`: dentro v1 la busta. Fuori da v1 non dovrebbe arrivare, perche'
    le rotte vecchie non la sollevano; se un giorno ci arriva (un servizio
    condiviso che la solleva), risponde nella forma vecchia, `{"detail":
    message}`, per non cambiare la forma che quei client leggono.
    """
    if is_v1(request):
        return envelope(exc.status_code, exc.code, exc.message, exc.details, exc.headers)
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message}, headers=exc.headers)


async def v1_http_exception_handler(request: Request, exc: StarletteHTTPException):
    """
    `HTTPException` (di FastAPI e di Starlette: anche il 404 di un indirizzo
    che non esiste e il 405 di un metodo sbagliato).

    Fuori da v1 risponde il gestore di FastAPI, lo stesso che rispondeva
    prima che questo file esistesse. Dentro v1 la busta: il `detail` testuale
    diventa il `message`; un `detail` che non e' testo (un dizionario, una
    lista) va in `details`, e il messaggio e' la frase standard dello stato.
    """
    if not is_v1(request):
        return await http_exception_handler(request, exc)
    detail = exc.detail
    if isinstance(detail, str) and detail:
        message, details = detail, {}
    elif isinstance(detail, dict):
        message = str(detail.get("message") or _status_phrase(exc.status_code))
        details = detail
    else:
        message = _status_phrase(exc.status_code)
        details = {} if detail is None else {"detail": detail}
    return envelope(exc.status_code, code_for_status(exc.status_code), message, details,
                    getattr(exc, "headers", None))


async def v1_validation_exception_handler(request: Request, exc: RequestValidationError):
    """
    I dati della richiesta non vanno bene (un parametro che doveva essere un
    numero, un campo obbligatorio che manca): 422.

    Fuori da v1 risponde il gestore di FastAPI, come prima. Dentro v1 la
    busta con `validation_error`, e in `details.errors` gli errori uno per
    uno: dove (`loc`), che cosa (`msg`) e di che tipo (`type`). **Il valore
    ricevuto (`input`) non si rimanda indietro:** FastAPI lo fa, ma in un
    corpo di richiesta puo' esserci una password, e la busta e' anche cio'
    che finisce nei log dei client.
    """
    if not is_v1(request):
        return await request_validation_exception_handler(request, exc)
    errori = [
        {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
        for e in exc.errors()
    ]
    return envelope(422, "validation_error", "The request is not valid", {"errors": errori})


async def v1_unhandled_exception_handler(request: Request, exc: Exception) -> Any:
    """
    Un errore che nessuno ha previsto: 500.

    Starlette chiama questo gestore dal suo strato piu' esterno e poi rilancia
    l'eccezione, cosi' il server la scrive comunque nel suo registro con lo
    stack. Fuori da v1 la risposta e' quella che Starlette dava prima, il
    testo «Internal Server Error». Dentro v1 la busta con `internal_error`:
    il messaggio e' generico **di proposito**, perche' lo stack e il testo
    dell'eccezione possono contenere percorsi del disco e dati, e non si
    mandano al client. Il tipo dell'eccezione va nel registro di Kolibre.
    """
    if not is_v1(request):
        return PlainTextResponse("Internal Server Error", status_code=500)
    log_message("error", "api",
                f"Unexpected error on {request.method} {request.scope.get('path', '')}: {type(exc).__name__}")
    return envelope(500, "internal_error", "Unexpected server error")


def register_error_handlers(app) -> None:
    """Registra i quattro gestori sull'applicazione (in `main.py`)."""
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(StarletteHTTPException, v1_http_exception_handler)
    app.add_exception_handler(RequestValidationError, v1_validation_exception_handler)
    app.add_exception_handler(Exception, v1_unhandled_exception_handler)
