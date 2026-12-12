"""
L'accesso e gli inviti di accoppiamento nella nuova API (tappa 3 del piano
API, parte 3a; sezione 4.1, righe 2-6):

    l'accesso      POST /api/v1/auth/token                (pubblica)
    gli inviti     POST /api/v1/pairing/redeem            (pubblica, col freno)
                   POST e GET /api/v1/pairing/invites
                   DELETE /api/v1/pairing/invites/{invite_id}

**Da zero, l'accesso.** Una persona manda nome e password e riceve un
token di sessione (un JWT) da mettere nell'intestazione `Authorization:
Bearer ...` di ogni richiesta. La rotta vecchia, `POST /token`, accetta
soltanto il form di OAuth2 (`application/x-www-form-urlencoded`), che e'
quello che manda il bottone «Authorize» della documentazione e che mandano
i plugin. Questa accetta lo stesso form **e** un JSON `{username,
password}`, che e' quello che scrive naturalmente un programma. Le chiavi
della risposta sono quelle di OAuth2 (`access_token`, `token_type`), le
stesse di prima. Credenziali sbagliate: 401 `invalid_credentials`, senza
dire se era sbagliato il nome o la password.

**Da zero, gli inviti.** Un programma (il client nativo, la CLI, un MCP
remoto) non dovrebbe conoscere la password. La persona crea dal sito un
invito, cioe' un codice di dieci caratteri che vive un quarto d'ora; il
programma lo scambia (`redeem`) con un token d'applicazione suo, e il
codice e' bruciato. Il perche' di ogni regola sta per esteso in testa ad
api/accoppiamento.py: questo file non ne riscrive nessuna, chiama le
funzioni di la' e cambia solo la forma (chiavi inglesi, istanti con la Z,
la busta degli errori coi codici).

**Le credenziali.** Il login e il riscatto sono pubbliche per forza: chi le
chiama non ha ancora niente da presentare. Il riscatto ha lo **stesso
freno** della rotta vecchia (lo stesso contatore in memoria, per
indirizzo): chi prova codici sbagliati sulla vecchia e sulla nuova viene
contato una volta sola. Creare un invito vuole una **sessione vera** (un
JWT), non un token d'applicazione: un token non fabbrica token. Elencarli e
revocarli: chiunque sia entrato, solo i propri.
"""

from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..istanti import istante_z
from ..schemas_v1_users import (
    AccessToken, InviteCreate, InviteCreated, InvitePage, InviteRevoked, LoginRequest, PairingRedeem,
    PairingRedeemed,
)
from . import accoppiamento as pairing_v0
from . import auth as auth_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

#: Le rotte senza autenticazione: il login e il riscatto di un invito.
public_router = APIRouter(prefix="/api/v1", tags=["auth"], responses=V1_ERROR_RESPONSES)

#: Gli inviti, che main.py include con l'autenticazione.
router = APIRouter(prefix="/api/v1/pairing", tags=["pairing"], responses=V1_ERROR_RESPONSES)


# ── Gli errori delle funzioni vecchie, nella busta di v1 ─────────────────

@contextmanager
def _v1_errors(codici: dict):
    """
    Un `HTTPException` delle funzioni vecchie diventa un `ApiError`. `codici`
    va dallo stato vecchio a (stato v1, codice); uno stato che non c'e'
    passa com'e' (e prende il codice del suo stato, v1_common).
    """
    try:
        yield
    except HTTPException as e:
        if e.status_code in codici:
            stato, codice = codici[e.status_code]
            raise ApiError(stato, codice, str(e.detail), headers=getattr(e, "headers", None)) from None
        raise


# ── L'accesso ────────────────────────────────────────────────────────────

_LOGIN_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {"schema": LoginRequest.model_json_schema()},
            "application/x-www-form-urlencoded": {"schema": {
                "type": "object", "required": ["username", "password"],
                "properties": {"username": {"type": "string"}, "password": {"type": "string"}},
            }},
        },
    },
}


async def _credenziali(request: Request) -> LoginRequest:
    """
    Nome e password, dal JSON o dal form. **Una dipendenza asincrona** perche'
    leggere il corpo si fa con `await`; la rotta resta sincrona, cosi' il
    confronto della password (bcrypt, lento di proposito) gira in un thread
    e non ferma il server.
    """
    tipo = request.headers.get("content-type", "").split(";")[0].strip().lower()
    try:
        if tipo == "application/json":
            try:
                dati = await request.json()
            except ValueError:
                raise ApiError(422, "validation_error", "The request body is not valid JSON") from None
            return LoginRequest.model_validate(dati)
        modulo = await request.form()
        return LoginRequest.model_validate({k: modulo.get(k) for k in ("username", "password")
                                            if isinstance(modulo.get(k), str)})
    except ValidationError as e:
        errori = [{"loc": list(x.get("loc", ())), "msg": x.get("msg", ""), "type": x.get("type", "")}
                  for x in e.errors()]
        raise ApiError(422, "validation_error", "username and password are required",
                       {"errors": errori}) from None


@public_router.post("/auth/token", responses={200: {"model": AccessToken}}, openapi_extra=_LOGIN_BODY)
def login(credenziali: LoginRequest = Depends(_credenziali), db: Session = Depends(database.get_db)):
    """Il login: un token di sessione per nome e password. 401
    `invalid_credentials` se non corrispondono."""
    with _v1_errors({401: (401, "invalid_credentials")}):
        return auth_v0.login_for_access_token(
            form_data=SimpleNamespace(username=credenziali.username, password=credenziali.password), db=db)


# ── Il riscatto: quello che fa il programma ──────────────────────────────

@public_router.post("/pairing/redeem", responses={200: {"model": PairingRedeemed}})
def redeem(body: PairingRedeem, request: Request, db: Session = Depends(database.get_db)):
    """
    «Ecco il codice»: torna il token d'applicazione, una volta sola. Un
    codice che non apre (mai esistito, scaduto, revocato, gia' usato) e'
    sempre 404 `invite_not_found`, con la stessa frase; uno della forma
    sbagliata e' 422 `invalid_pairing_code` e non conta nel freno; troppi
    codici sbagliati dallo stesso indirizzo: 429 `rate_limited`.
    """
    with _v1_errors({400: (422, "invalid_pairing_code"), 404: (404, "invite_not_found"),
                     429: (429, "rate_limited")}):
        esito = pairing_v0.riscatta_invito(body.model_dump(), request, db=db)
    return {"token": esito["token"], "username": esito["user"], "token_name": esito["token_name"]}


# ── Gli inviti: quello che fa il sito ────────────────────────────────────

def _istante(testo: Optional[str]) -> Optional[str]:
    """Dall'istante della rotta vecchia (`+00:00`, coi microsecondi) a quello
    di v1 (la Z, al secondo)."""
    return istante_z(datetime.fromisoformat(testo)) if testo else None


@router.post("/invites", status_code=201, responses={201: {"model": InviteCreated}})
def create_invite(body: Optional[InviteCreate] = None, db: Session = Depends(database.get_db),
                  chi: models.User = Depends(auth.get_current_user)):
    """
    Un invito nuovo: il codice si vede **una volta sola**. Solo con una
    sessione vera (403 `session_auth_required` con un token d'applicazione).
    Al massimo dieci inviti in attesa per persona (429 `too_many_invites`).
    """
    with _v1_errors({403: (403, "session_auth_required"), 429: (429, "too_many_invites")}):
        nato = pairing_v0.crea_un_invito((body.model_dump() if body else None), db=db, chi=chi)
    return {**nato, "expires_at": _istante(nato["expires_at"])}


@router.get("/invites", responses={200: {"model": InvitePage}})
def list_invites(db: Session = Depends(database.get_db), chi: models.User = Depends(auth.get_current_user)):
    """Gli ultimi inviti di chi chiede (al piu' venti), dal piu' recente.
    Solo i suoi, e il codice non c'e'."""
    righe = pairing_v0.elenco_degli_inviti(db=db, chi=chi)["items"]
    totale = db.query(models.InvitoDiAccoppiamento).filter(
        models.InvitoDiAccoppiamento.user_id == chi.id).count()
    items = [{
        "id": r["id"], "name": r["name"], "origin": r["origin"], "status": r["status"],
        "created_at": _istante(r["created_at"]), "expires_at": _istante(r["expires_at"]),
        "redeemed_at": _istante(r["redeemed_at"]), "client_name": r["client_name"],
        "platform": r["platform"], "redeemed_from_ip": r["ip"],
    } for r in righe]
    return {"items": items, "pagination": {"total": totale, "limit": max(len(items), 1), "offset": 0,
                                           "has_more": totale > len(items)}}


@router.delete("/invites/{invite_id:int}", responses={200: {"model": InviteRevoked}})
def revoke_invite(invite_id: int, db: Session = Depends(database.get_db),
                  chi: models.User = Depends(auth.get_current_user)):
    """
    Spegne un proprio invito non ancora usato. Quello di un'altra persona e'
    404 `invite_not_found`, come uno che non c'e'; uno gia' usato, revocato
    o scaduto e' 409 `invite_not_pending`, con lo stato in `details.status`.
    """
    try:
        pairing_v0.revoca_un_invito(invite_id, db=db, chi=chi)
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, "invite_not_found", str(e.detail), {"invite_id": invite_id}) from None
        if e.status_code == 409:
            riga = db.get(models.InvitoDiAccoppiamento, invite_id)
            raise ApiError(409, "invite_not_pending", str(e.detail),
                           {"invite_id": invite_id, "status": pairing_v0.stato(riga, datetime.utcnow())}) from None
        raise
    return {"id": invite_id, "status": "revoked"}
