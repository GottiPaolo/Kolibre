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

_NON_STAMPABILE = re.compile(r"[^\x20-\x7e]")


def is_old_route(path: str) -> bool:
    if path in OLD_EXACT:
        return True
    return any(path == p or path.startswith(p + "/") for p in OLD_PREFIXES)


def _clean(text: str, limit: int) -> str:
    """Una riga sola, solo caratteri stampabili, senza virgolette."""
    return _NON_STAMPABILE.sub("?", text or "").replace('"', "'")[:limit] or "-"


def _prefisso(path: str) -> str:
    """L'inizio vecchio dell'indirizzo, piu' «/…»: il ripiego."""
    if path in OLD_EXACT:
        return path
    inizio = next((p for p in OLD_PREFIXES if path == p or path.startswith(p + "/")), path)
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
    return v1_common.envelope(
        410, "route_gone",
        "This endpoint was removed in Kolibre 2.0; use /api/v1 (see /docs).",
    )
