"""
Gli indirizzi di Kolibre 1.x rispondono «non c'e' piu'» (410).

**Da zero.** Kolibre ha un'API sola, `/api/v1/...`, che usano il frontend,
i tre plugin e i lettori. Quella vecchia (`/api/kolibre/...`,
`/api/devices`, `/api/users`, `/api/tools/...`, `/api/pairing/...`,
`/token`) e' stata spenta in due passi nella tappa 7a (Q65): dal 14/12/2026
rispondeva 410 e lasciava una riga nel registro, per una settimana di
osservazione; con lo stacco il suo codice e' stato tolto. Gli indirizzi
pero' continuano a rispondere 410 fino alla prossima release pubblica
(D4): chi ha ancora un plugin o uno script di prima riceve «tolto dalla
2.0», non un 404 muto.

**La riga nel registro** (`server.log`) dice l'inizio dell'indirizzo, il
client e lo user-agent:

    Legacy route gone: GET /api/kolibre/… client=reader ua=LuaSocket 3.0.0

- l'indirizzo e' solo il suo inizio: niente numeri, niente nomi di file, e
  mai la query string, dove puo' esserci un token (finche' le rotte vecchie
  c'erano, la riga diceva il modello intero; senza le rotte non c'e' piu'
  un modello da cui prenderlo);
- il client e' il plugin che si dichiara con `X-Kolibre-Plugin`, altrimenti
  il tipo di credenziale (`reader`, `app`, `person`, `none`): il token non
  si legge e non si scrive mai;
- lo user-agent si tronca e si ripulisce, perche' lo sceglie il client.

Non c'e' piu' un interruttore (`KOLIBRE_OLD_ROUTES`): senza il codice delle
rotte vecchie non ci sarebbe niente da riaccendere.

Rispondono 410 anche gli indirizzi del feed OPDS (`/opds`), tolto con lo
stacco (Q75). Fuori dal 410 resta la documentazione automatica (`/docs`,
`/redoc`, `/openapi.json`).

**Le rotte di v1 tolte** (`REMOVED_V1`, dal 23/12/2026, fase di analisi
delle statistiche, A7) rispondono 410 allo stesso modo, ma con un messaggio
loro: «usa /api/v1» li' non avrebbe senso. Ogni voce dice dove sta adesso
quello che la rotta dava. Togliere una rotta alza il numero del contratto
(`API` in main.py).
"""

import re

from fastapi import Request

from . import auth
from .api import v1_common
from .logging_utils import log_message

#: Gli inizi degli indirizzi vecchi. Un inizio vale per se' e per tutto
#: quello che sta sotto (`/api/devices` e `/api/devices/...`), non per un
#: nome che lo prolunga (`/api/devicesX`).
#: `/opds` dallo stacco: il feed OPDS e' stato tolto (Q75, non si usava), e
#: un lettore OPDS ancora configurato riceve «tolto dalla 2.0» come le altre
#: rotte, non un 404 muto.
OLD_PREFIXES = ("/api/kolibre", "/api/devices", "/api/users", "/api/tools", "/api/pairing", "/opds")
#: Gli indirizzi vecchi che valgono solo esatti.
OLD_EXACT = ("/token",)

#: Le rotte di v1 tolte, inizio -> il messaggio della risposta (in inglese).
#: Un inizio vale per se' e per tutto quello che sta sotto, come sopra.
REMOVED_V1 = {
    # A7d: il costruttore di grafici (decisione del 23/12/2026).
    "/api/v1/stats/charts": "The chart builder was removed; reading statistics are computed from reading rows "
                            "(GET /api/v1/readings).",
    # A7e: i «libri da segnare come letti» (decisione del 24/12/2026).
    "/api/v1/interventions/read-suggestions": "Read suggestions were removed: a book you finish on your e-reader "
                                              "is marked read by itself, and any other book you mark by hand "
                                              "(`read` in PATCH /api/v1/books/{book_id}).",
    # A7h: le rotte che leggevano le sessioni di lettura (26/12/2026).
    "/api/v1/stats/summary": "Reading sessions were removed: reading statistics are computed from reading rows "
                             "(GET /api/v1/readings and GET /api/v1/readings/finished).",
    "/api/v1/stats/sessions": "Reading sessions were removed: the reading rows are in GET /api/v1/readings.",
    "/api/v1/stats/timeline": "Reading sessions were removed: reading time per day is computed from reading rows "
                              "(GET /api/v1/readings).",
    "/api/v1/stats/highlight-intensity": "Highlight intensity was removed with the reading sessions it was computed "
                                         "from; highlights are in GET /api/v1/highlights.",
    "/api/v1/books/{book_id}/reading-stats": "Reading sessions were removed: a book's reading statistics are "
                                             "computed from its reading rows (GET /api/v1/readings?book_id=...).",
    # A7j: il ricalcolo rifaceva le sessioni e la cache delle statistiche (26/12/2026).
    "/api/v1/stats/recompute": "The statistics recompute was removed with the reading sessions and their cache: "
                               "reading statistics are computed from reading rows when asked (GET /api/v1/readings).",
}

_NON_STAMPABILE = re.compile(r"[^\x20-\x7e]")


def _sotto(path: str, inizio: str) -> bool:
    return path == inizio or path.startswith(inizio + "/")


def _forma(chiave: str):
    """Una voce di REMOVED_V1 con un pezzo variabile (`{book_id}`, A7h) come
    espressione regolare: il pezzo e' un solo segmento dell'indirizzo."""
    return re.compile("^" + re.sub(r"\\\{[a-z_]+\\\}", "[^/]+", re.escape(chiave)) + "(/.*)?$")


_FORME = {k: _forma(k) for k in REMOVED_V1 if "{" in k}


def removed_v1(path: str):
    """La voce della rotta di v1 tolta sotto cui sta `path`, o None. Una voce
    vale per se' e per quello che sta sotto; una voce con `{...}` vale per
    qualunque valore di quel segmento (`/api/v1/books/12/reading-stats`)."""
    return next((p for p in REMOVED_V1 if (_FORME[p].match(path) if p in _FORME else _sotto(path, p))), None)


def is_old_route(path: str) -> bool:
    if path in OLD_EXACT:
        return True
    return any(_sotto(path, p) for p in OLD_PREFIXES) or removed_v1(path) is not None


def _clean(text: str, limit: int) -> str:
    """Una riga sola, solo caratteri stampabili, senza virgolette."""
    return _NON_STAMPABILE.sub("?", text or "").replace('"', "'")[:limit] or "-"


def _prefisso(path: str) -> str:
    """L'inizio vecchio dell'indirizzo, piu' «/…»: il ripiego."""
    if path in OLD_EXACT:
        return path
    inizio = next((p for p in OLD_PREFIXES if _sotto(path, p)), None) or removed_v1(path) or path
    return inizio + "/…"


def _client(request: Request) -> str:
    """Chi chiama: il plugin dichiarato, o il tipo di credenziale. Mai il token."""
    plugin = request.headers.get("x-kolibre-plugin")
    if plugin:
        return _clean(plugin, 60).replace(" ", "_")
    intestazione = (request.headers.get("authorization") or "").strip()
    credenziale = intestazione[7:].strip() if intestazione.lower().startswith("bearer ") else ""
    if credenziale.startswith(auth.DEVICE_TOKEN_PREFIX):
        return "reader"
    if credenziale.startswith(auth.APP_TOKEN_PREFIX):
        return "app"
    if credenziale or "token" in request.query_params:
        return "person"
    return "none"


async def refuse_old_routes(request: Request, call_next):
    """Il middleware: un indirizzo vecchio riceve 410, e una riga nel registro."""
    path = request.scope.get("path", "")
    if not is_old_route(path):
        return await call_next(request)
    # La riga del registro non deve mai poter rompere il 410: se il calcolo
    # del client fallisce, si scrive l'inizio dell'indirizzo e basta.
    try:
        riga = (f"Legacy route gone: {request.method} {_prefisso(path)} "
                f"client={_client(request)} ua={_clean(request.headers.get('user-agent', ''), 120)}")
    except Exception as exc:  # noqa: BLE001
        riga = (f"Legacy route gone: {request.method} {_prefisso(path)} "
                f"(details unavailable: {type(exc).__name__})")
    try:
        log_message("warning", "legacy", riga)
    except Exception:  # noqa: BLE001 — il registro che non si scrive non cambia la risposta
        pass
    tolta = removed_v1(path)
    return v1_common.envelope(
        410, "route_gone",
        REMOVED_V1[tolta] if tolta else "This endpoint was removed in Kolibre 2.0; use /api/v1 (see /docs).",
    )
