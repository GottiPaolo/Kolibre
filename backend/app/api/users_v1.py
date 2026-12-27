"""
Le persone e i loro token d'applicazione nella nuova API (tappa 3 del
piano API, parte 3a; sezione 4.2, righe 23-36), sotto `/api/v1/users`:

    il proprio profilo   GET e PATCH /me
                         GET e PATCH /me/preferences
                         PUT e DELETE /me/photo
                         GET /{user_id}/photo         (anche col token di un lettore)
    le persone           GET "" , POST "" (201)
                         PUT /{user_id}/permissions, DELETE /{user_id}
    i token              POST /me/tokens (201), GET /me/tokens
                         DELETE /me/tokens/{token_id}

**Da zero.** Ogni persona che usa Kolibre ha un account: un nome, una
password, una foto facoltativa, alcune preferenze (oggi la lingua
dell'interfaccia) e dei permessi d'account (creare biblioteche, creare
persone, cambiare i permessi altrui, registrare lettori, modificare gli
autori). Il **fondatore** sta fuori da ogni limitazione. Un **token
d'applicazione** (`kolibre_app_...`) e' una credenziale che la persona da'
a un programma al posto della password: vale per tutto quello che vale la
persona, si vede una volta sola alla nascita e si spegne da un elenco.

**La logica non sta qui.** Ogni rotta chiama la funzione di
services/operations/users.py o il servizio (services/preferenze_utente.py), e
cambia solo la forma: nomi inglesi (`full_name`, `name`, `created_at`,
`ui_language`), istanti con la Z, la busta degli errori coi codici. Le
rotte vecchie sono state tolte con lo stacco della 7a.

**I permessi sono quelli di oggi, rotta per rotta:**
  * creare una persona e cancellarla: `can_create_users` (o il fondatore);
    nessuno cancella se stesso, e il fondatore non si cancella;
  * cambiare i permessi altrui: `can_manage_permissions` (o il fondatore);
    quelli del fondatore non si toccano;
  * creare un token: **solo con una sessione vera** (un JWT), mai con un
    altro token, altrimenti chi ne ruba uno se ne fa dieci;
  * il resto: chiunque sia entrato, per se stesso.
Chi non ha il permesso riceve 403 `user_permission_denied`, con il permesso
che manca in `details.required_permission`.

**Nessuna risposta porta l'hash della password o l'impronta di un token**:
le forme (schemas_v1_users.py) non hanno un campo dove metterli.
"""

import re
from contextlib import contextmanager
from typing import Optional

from fastapi import APIRouter, Body, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from .. import auth, database, models, schemas
from ..istanti import istante_z
from ..schemas_v1_users import (
    AppTokenCreate, AppTokenCreated, AppTokenPage, AppTokenRevoked, Preferences, PreferencesUpdate,
    ProfileUpdate, User, UserCreate, UserDeleted, UserDeletionImpact, UserDeletionRequest, UserPage,
    UserPermissionsUpdate,
)
from ..services import permessi, preferenze_utente
from ..services.operations import users as users_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/users", tags=["users"], responses=V1_ERROR_RESPONSES)

#: La foto di una persona si apre col token di una persona o di un lettore,
#: sempre nell'intestazione (`auth.utente_o_dispositivo`): il frontend la
#: scarica con l'intestazione e la mostra da un blob. Il `?token=` qui non
#: vale piu' da S5 (P3): in query solo il token per i link, e solo sui tre
#: download di `auth.MEDIA_ROUTES`. Per questo
#: sta fuori dalla dipendenza `_AUTH` di main.py, che i token dei lettori li
#: rifiuta. Non e' pubblica: senza credenziale risponde 401.
photo_router = APIRouter(prefix="/api/v1/users", tags=["users"], responses=V1_ERROR_RESPONSES)

_BINARY = {"schema": {"type": "string", "format": "binary"}}

#: Gli scope che si possono chiedere oggi. Vedi `models.TokenApplicazione.scopes`.
SUPPORTED_SCOPES = ("full",)


# ── Gli errori delle funzioni vecchie, nella busta di v1 ─────────────────

#: I messaggi delle funzioni di services/operations che hanno un codice
#: loro: (stato v1, codice).
_CODICI = {
    "That username is already taken": (409, "username_taken"),
    "A user with this name already exists": (409, "username_taken"),
    "username and password are required": (422, "validation_error"),
    "User not found": (404, "user_not_found"),
    "The founder's permissions cannot be changed.": (403, "founder_protected"),
    "The founder of this installation cannot be deleted.": (403, "founder_protected"),
    "You cannot delete your own account.": (403, "cannot_delete_self"),
    "Unsupported image format (use jpg, png, webp or gif)": (422, "unsupported_image_format"),
    "The file is larger than the 2MB limit": (413, "photo_too_large"),
    "The image declares too many pixels": (422, "image_too_many_pixels"),
    "Photo not available": (404, "photo_not_found"),
    "Token not found": (404, "token_not_found"),
    # Cambiare la password (users_v0.esigi_la_password_attuale).
    "Changing the password needs a signed-in session, not an application token.": (403, "session_auth_required"),
    "The current password is wrong.": (403, "invalid_current_password"),
}


@contextmanager
def _v1_errors():
    """
    Intorno a una chiamata alle funzioni di services/operations: un
    `HTTPException` diventa un `ApiError` col suo codice. Il 403 del «solo
    con una sessione» diventa `session_auth_required`; un 400 senza codice
    suo diventa 422 `validation_error` (in v1 un corpo che non va e' un 422).
    """
    try:
        yield
    except HTTPException as e:
        dettaglio = str(e.detail)
        if dettaglio in _CODICI:
            stato, codice = _CODICI[dettaglio]
            raise ApiError(stato, codice, dettaglio) from None
        if e.status_code == 403 and "not with another token" in dettaglio:
            raise ApiError(403, "session_auth_required", dettaglio) from None
        if e.status_code == 400:
            raise ApiError(422, "validation_error", dettaglio) from None
        if e.status_code == 429:
            # Il limite ai tentativi sul cambio password (login_guard).
            attesa = (getattr(e, "headers", None) or {}).get("Retry-After")
            raise ApiError(429, "rate_limited", dettaglio,
                           {"retry_after_seconds": int(attesa)} if attesa else {},
                           headers=getattr(e, "headers", None)) from None
        raise


def _richiede(dipendenza_vecchia, campo: str):
    """
    Il permesso d'account di services/permessi.py, con
    il 403 nella forma di v1. Si chiama la dipendenza vecchia, non se ne
    riscrive la regola: se un giorno cambia li', cambia anche qui.
    """
    def dipendenza(current_user: models.User = Depends(auth.get_current_user),
                   db: Session = Depends(database.get_db)) -> models.User:
        try:
            return dipendenza_vecchia(current_user=current_user, db=db)
        except HTTPException as e:
            raise ApiError(403, "user_permission_denied", str(e.detail),
                           {"required_permission": campo}) from None
    return dipendenza


_crea_persone = _richiede(permessi.richiede_creare_utenti, "can_create_users")
_gestisce_permessi = _richiede(permessi.richiede_gestire_permessi, "can_manage_permissions")


# ── Le forme ─────────────────────────────────────────────────────────────

def _photo_url(u: models.User) -> Optional[str]:
    """L'indirizzo v1 della foto, o nullo. La colonna `photo_url` dice se la
    foto c'e'. Porta ancora l'indirizzo vecchio (`/api/users/{id}/photo`),
    che dalla 7a risponde 410: qui se ne guarda solo la presenza."""
    return f"/api/v1/users/{u.id}/photo" if u.photo_url else None


def _user(u: models.User) -> dict:
    return {
        "id": u.id, "username": u.username, "full_name": u.fullname, "photo_url": _photo_url(u),
        "is_admin": bool(u.is_admin), "is_founder": bool(u.is_founder),
        "can_create_libraries": bool(u.can_create_libraries), "can_create_users": bool(u.can_create_users),
        "can_manage_permissions": bool(u.can_manage_permissions),
        "can_register_devices": bool(u.can_register_devices), "can_edit_authors": bool(u.can_edit_authors),
        "created_at": istante_z(u.created_at),
    }


def _pagina(righe: list) -> dict:
    """La busta di paginazione per gli elenchi corti, tutti in una pagina."""
    n = len(righe)
    return {"items": righe, "pagination": {"total": n, "limit": max(n, 1), "offset": 0, "has_more": False}}


def _scopes(valore: Optional[str]) -> list[str]:
    """La colonna `scopes` e' un testo (oggi «full»); in v1 e' un elenco."""
    return [s for s in re.split(r"[\s,]+", valore or "") if s]


# I nomi delle impostazioni delle statistiche: in v1 inglesi, nel servizio
# quelli di sempre (services/preferenze_utente.py).
_STATISTICHE = {"min_speed": "velocita_minima", "max_speed": "velocita_massima",
                "excluded_sources": "lettori_esclusi", "web_reader_counts": "lettore_web_conta",
                "book_page": "pagina_del_libro"}
_PAGINA_DEL_LIBRO = {"finished": "finiti", "all": "tutti"}


def _statistics(statistiche: dict) -> dict:
    fuori = {v1: statistiche.get(nome) for v1, nome in _STATISTICHE.items()}
    fuori["book_page"] = {v: k for k, v in _PAGINA_DEL_LIBRO.items()}.get(fuori["book_page"], "finished")
    return fuori


def _preferences(quadro: dict) -> dict:
    return {"ui_language": quadro.get("lingua"),
            "web_reading_rows": bool(quadro.get("righe_dal_lettore_web")),
            "statistics": _statistics(quadro.get("statistiche") or {})}


# ── Il proprio profilo ───────────────────────────────────────────────────

@router.get("/me", responses={200: {"model": User}})
def get_me(chi: models.User = Depends(auth.get_current_user)):
    return _user(users_v0.get_me(current_user=chi))


@router.patch("/me", responses={200: {"model": User}})
def update_me(body: ProfileUpdate, db: Session = Depends(database.get_db),
              chi: models.User = Depends(auth.get_current_user)):
    """
    Il proprio profilo: nome, nome per esteso, password. Un campo omesso non
    si tocca; `full_name` a `null` o vuoto lo toglie. 409 `username_taken`
    se il nome e' di un'altra persona.

    **La password** si cambia solo da una sessione (403
    `session_auth_required` con un token d'applicazione) e mandando quella
    di adesso in `current_password` (403 `invalid_current_password` se manca
    o e' sbagliata): chi ruba un token non si prende l'account.
    """
    mandati = body.model_fields_set
    for campo in ("username", "password"):
        if campo in mandati and not (getattr(body, campo) or "").strip():
            raise ApiError(422, "validation_error", f"{campo} cannot be empty", {"field": campo})
    vecchio = schemas.UserUpdate(
        username=body.username if "username" in mandati else None,
        password=body.password if "password" in mandati else None,
        fullname=body.full_name if "full_name" in mandati else None,
        current_password=body.current_password,
    )
    with _v1_errors():
        users_v0.update_profile(vecchio, db=db, current_user=chi)
    # `update_profile` (services/operations/users.py, la funzione della rotta
    # vecchia) ignora un nome per esteso vuoto (non lo sa togliere):
    # in un PATCH `null` vuol dire «svuota» (sezione 3.3 del piano).
    if "full_name" in mandati and not (body.full_name or "").strip() and chi.fullname is not None:
        chi.fullname = None
        db.commit()
        db.refresh(chi)
    return _user(chi)


@router.get("/me/preferences", responses={200: {"model": Preferences}})
def get_preferences(db: Session = Depends(database.get_db), chi: models.User = Depends(auth.get_current_user)):
    """Le preferenze di chi chiede. `ui_language` nullo: non ha scelto."""
    return _preferences(users_v0.leggi_le_mie_preferenze(db=db, current_user=chi))


@router.patch("/me/preferences", responses={200: {"model": Preferences}})
def update_preferences(body: PreferencesUpdate, db: Session = Depends(database.get_db),
                       chi: models.User = Depends(auth.get_current_user)):
    """
    Cambia le preferenze mandate e lascia stare le altre; risponde col quadro
    completo. `ui_language`: `it`, `en` o `null` (non ha scelto); un altro
    valore e' 422 `unsupported_language`. `web_reading_rows`: il lettore web
    scrive righe di lettura (statistiche T4), solo se e' acceso anche
    l'interruttore del server per il lettore web. `statistics`: le
    impostazioni delle statistiche, anche una alla volta (tappa A1).
    """
    cambi = {}
    if "ui_language" in body.model_fields_set:
        lingua = body.ui_language
        if lingua is not None and lingua not in preferenze_utente.LINGUE_AMMESSE:
            raise ApiError(422, "unsupported_language", f"Language not supported: {lingua!r}",
                           {"supported": sorted(preferenze_utente.LINGUE_AMMESSE)})
        cambi["lingua"] = lingua
    if "web_reading_rows" in body.model_fields_set:
        if body.web_reading_rows is None:
            raise ApiError(422, "validation_error", "web_reading_rows must be true or false",
                           {"field": "web_reading_rows"})
        cambi["righe_dal_lettore_web"] = bool(body.web_reading_rows)
    if "statistics" in body.model_fields_set:
        if body.statistics is None:
            raise ApiError(422, "validation_error", "statistics must be an object", {"field": "statistics"})
        statistiche = {}
        for campo in body.statistics.model_fields_set:
            valore = getattr(body.statistics, campo)
            if valore is None:
                # In queste impostazioni non c'e' un «non ha scelto»: null
                # non vuol dire niente, e si dice.
                raise ApiError(422, "validation_error", f"statistics.{campo} cannot be null",
                               {"field": f"statistics.{campo}"})
            if campo == "book_page":
                valore = _PAGINA_DEL_LIBRO[valore]
            statistiche[_STATISTICHE[campo]] = valore
        cambi["statistiche"] = statistiche
    with _v1_errors():
        return _preferences(users_v0.cambia_le_mie_preferenze(cambi, db=db, current_user=chi))


@router.put("/me/photo", responses={200: {"model": User}})
async def put_photo(file: UploadFile = File(...), db: Session = Depends(database.get_db),
                    chi: models.User = Depends(auth.get_current_user)):
    """La propria foto (jpg, png, webp o gif, al massimo 2 MB e 40 milioni di
    pixel; il tipo lo decide il contenuto, non il nome), al posto di quella
    che c'era. 422 `unsupported_image_format`, 422 `image_too_many_pixels`,
    413 `photo_too_large`."""
    with _v1_errors():
        await users_v0.upload_profile_photo(file=file, db=db, current_user=chi)
    return _user(chi)


@router.delete("/me/photo", responses={200: {"model": User}})
def delete_photo(db: Session = Depends(database.get_db), chi: models.User = Depends(auth.get_current_user)):
    """Toglie la propria foto. Senza foto non e' un errore: risponde lo stesso."""
    return _user(users_v0.delete_profile_photo(db=db, current_user=chi))


@photo_router.get("/{user_id:int}/photo", response_class=FileResponse,
                  responses={200: {"content": {"image/*": _BINARY}}},
                  dependencies=[Depends(auth.utente_o_dispositivo)])
def get_photo(user_id: int):
    """La foto di una persona: col token di una persona o di un lettore,
    nell'intestazione (`?token=` non vale, da S5). 404 `photo_not_found` se
    non ce l'ha."""
    with _v1_errors():
        return users_v0.get_profile_photo(user_id)


# ── Le persone ───────────────────────────────────────────────────────────

@router.get("", responses={200: {"model": UserPage}})
def list_users(db: Session = Depends(database.get_db), chi: models.User = Depends(auth.get_current_user)):
    """Chi c'e' sull'installazione, per id. Aperto a chiunque sia entrato:
    per condividere una biblioteca bisogna poter scegliere con chi."""
    return _pagina([_user(u) for u in users_v0.list_users(db=db, current_user=chi)])


@router.post("", status_code=201, responses={201: {"model": User}})
def create_user(body: UserCreate, db: Session = Depends(database.get_db),
                chi: models.User = Depends(_crea_persone)):
    """Una persona nuova, coi permessi mandati e nessun altro. Serve
    `can_create_users`. 409 `username_taken` se il nome c'e' gia'."""
    payload = body.model_dump()
    payload["fullname"] = payload.pop("full_name")
    with _v1_errors():
        return _user(users_v0.create_user(payload, db=db, _chi=chi))


@router.put("/{user_id:int}/permissions", responses={200: {"model": User}})
def update_permissions(user_id: int, body: UserPermissionsUpdate, db: Session = Depends(database.get_db),
                       chi: models.User = Depends(_gestisce_permessi)):
    """I permessi d'account di una persona; un campo omesso resta com'e'.
    Serve `can_manage_permissions`. Quelli del fondatore non si toccano
    (403 `founder_protected`)."""
    payload = body.model_dump(exclude_unset=True)
    nulli = sorted(k for k, v in payload.items() if v is None)
    if nulli:
        raise ApiError(422, "validation_error", "A permission is true or false, not null", {"fields": nulli})
    with _v1_errors():
        return _user(users_v0.update_user_permissions(user_id, payload, db=db, _chi=chi))


@router.get("/{user_id:int}/deletion-impact", responses={200: {"model": UserDeletionImpact}})
def deletion_impact(user_id: int, db: Session = Depends(database.get_db), chi: models.User = Depends(_crea_persone)):
    """
    Che cosa togliere la persona porta via, per la finestra di conferma: le
    sue biblioteche (con i libri e le persone con cui sono condivise, senza
    il fondatore e senza lei), i suoi file in sala d'attesa, lettori, note e
    letture. Gli stessi rifiuti di DELETE: 404 `user_not_found`, 403
    `cannot_delete_self` e `founder_protected`.
    """
    from ..services import togliere_una_persona
    persona = _da_togliere(db, user_id, chi)
    return togliere_una_persona.impatto(db, persona)


def _da_togliere(db: Session, user_id: int, chi: models.User) -> models.User:
    persona = db.get(models.User, user_id)
    if persona is None:
        raise ApiError(404, "user_not_found", "User not found", {"user_id": user_id})
    if persona.id == chi.id:
        raise ApiError(403, "cannot_delete_self", "You cannot delete your own account.")
    if persona.is_founder:
        raise ApiError(403, "founder_protected", "The founder of this installation cannot be deleted.")
    return persona


@router.delete("/{user_id:int}", responses={200: {"model": UserDeleted}})
def delete_user(user_id: int, body: Optional[UserDeletionRequest] = Body(None),
                db: Session = Depends(database.get_db), chi: models.User = Depends(_crea_persone)):
    """
    Cancella una persona (services/togliere_una_persona.py, Q91): con lei
    vanno i suoi lettori, le sue note, le sue letture e i suoi file in sala
    d'attesa. Le sue biblioteche vanno nel cestino e diventano di chi la
    toglie, oppure a un'altra persona se il corpo lo dice: nessuna resta
    senza proprietario. Serve `can_create_users`. 422
    `invalid_library_choice` per una scelta che non si puo' fare.
    """
    from ..services import togliere_una_persona
    persona = _da_togliere(db, user_id, chi)
    nome = persona.username
    scelte = {slug: c.model_dump() for slug, c in (body.libraries if body else {}).items()}
    try:
        esito = togliere_una_persona.togli(db, chi, persona, scelte)
    except togliere_una_persona.SceltaNonValida as e:
        raise ApiError(422, "invalid_library_choice", str(e), e.dettagli) from None
    return {"id": user_id, "username": nome, **esito}


# ── I token d'applicazione ───────────────────────────────────────────────

def _app_token(r: models.TokenApplicazione, chi: Optional[models.User] = None) -> dict:
    attuale = chi is not None and r.id in {getattr(chi, "_token_web_id", None), getattr(chi, "_token_applicazione_id", None)}
    return {"id": r.id, "name": r.nome, "scopes": _scopes(r.scopes),
            "created_at": istante_z(r.creato_il), "last_used_at": istante_z(r.ultimo_uso_il),
            "type": r.tipo or "app", "current": attuale}


@router.post("/me/tokens", status_code=201, responses={201: {"model": AppTokenCreated}})
def create_token(body: AppTokenCreate, db: Session = Depends(database.get_db),
                 chi: models.User = Depends(auth.get_current_user)):
    """
    Un token per un programma, **mostrato una volta sola**: il server ne
    tiene solo l'impronta. Si crea soltanto con una sessione vera (403
    `session_auth_required` se chi chiede usa a sua volta un token).
    `scopes` e' facoltativo: oggi vale solo `["full"]` (422
    `unsupported_scope` per gli altri).
    """
    if body.scopes is not None:
        non_ammessi = [s for s in body.scopes if s not in SUPPORTED_SCOPES]
        if non_ammessi or not body.scopes:
            raise ApiError(422, "unsupported_scope", "Only the 'full' scope is supported for now",
                           {"unsupported": non_ammessi, "supported": list(SUPPORTED_SCOPES)})
    with _v1_errors():
        nato = users_v0.crea_token_applicazione({"nome": body.name}, db=db, chi=chi)
    riga = db.get(models.TokenApplicazione, nato["id"])
    return {"id": riga.id, "name": riga.nome, "token": nato["token"], "scopes": _scopes(riga.scopes),
            "created_at": istante_z(riga.creato_il)}


@router.get("/me/tokens", responses={200: {"model": AppTokenPage}})
def list_tokens(db: Session = Depends(database.get_db), chi: models.User = Depends(auth.get_current_user)):
    """I token vivi di chi chiede; i revocati non compaiono. Il token non
    c'e': il server ne ha solo l'impronta."""
    vivi = users_v0.elenca_token_applicazione(db=db, chi=chi)["items"]
    righe = {r.id: r for r in db.query(models.TokenApplicazione).filter(
        models.TokenApplicazione.id.in_([v["id"] for v in vivi])).all()}
    return _pagina([_app_token(righe[v["id"]], chi) for v in vivi])


@router.delete("/me/tokens/{token_id:int}", responses={200: {"model": AppTokenRevoked}})
def revoke_token(token_id: int, db: Session = Depends(database.get_db),
                 chi: models.User = Depends(auth.get_current_user)):
    """Spegne un proprio token. Quello di un'altra persona risponde 404
    `token_not_found`, come uno che non c'e'."""
    with _v1_errors():
        users_v0.revoca_token_applicazione(token_id, db=db, chi=chi)
    riga = db.get(models.TokenApplicazione, token_id)
    return {"id": riga.id, "name": riga.nome, "revoked_at": istante_z(riga.revocato_il)}
