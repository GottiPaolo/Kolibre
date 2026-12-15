"""
I plugin nella nuova API (tappa 3 del piano API, sezione 4.1), sotto
`/api/v1/plugins`:

    scaricare (autenticate)   GET /calibre/package, /obsidian/package, /koreader/package
    le versioni dei token     GET /versions (autenticata)
    aggiornarsi (pubbliche)   GET /{calibre,obsidian,koreader}/version
                              GET /{obsidian,koreader}/manifest
                              GET /{obsidian,koreader}/files/{file_path}
    le userpatch (pubbliche)  GET /koreader/patches, /koreader/patches/files/{filename}

**Da zero.** Kolibre ha tre plugin: per Calibre, per Obsidian e per
KOReader. Il sito li fa scaricare come zip, eventualmente gia' configurati
per chi scarica; poi i plugin di Obsidian e KOReader si aggiornano da soli
chiedendo al server la versione, l'elenco dei file con le loro impronte, e i
file uno per uno. Le userpatch sono file Lua che KOReader esegue all'avvio, e
il plugin le installa dal server.

**La logica non sta qui.** Ogni rotta chiama la funzione
in `services/operations/tools.py` che usava la rotta vecchia fino alla 7a: gli
zip sono costruiti dallo stesso codice, i
file serviti passano dagli stessi controlli (solo i file elencati nel
manifest, mai fuori dalla cartella del plugin: un `../` riceve 404), e lo
zip preconfigurato di KOReader **ruota il token del dispositivo** esattamente
come prima, perche' e' la stessa funzione a farlo. Qui cambiano solo i nomi
(`lingua` → `language`), le chiavi delle risposte JSON (in inglese) e la
busta degli errori. I file restano file.

**Le rotte vecchie sono state tolte con lo stacco della 7a**: i loro
indirizzi rispondono 410, e i plugin di oggi parlano solo con v1.

**Le credenziali.** Gli scaricamenti accettano anche `?token=` in query:
il sito puo' aprirli con una navigazione semplice,
che non porta l'intestazione `Authorization`. `GET /versions` vuole
l'intestazione. Le rotte dell'aggiornamento sono pubbliche
perche' i plugin le chiamano per aggiornarsi e servono il nostro stesso
codice, mai le impostazioni di nessuno.
"""

from contextlib import contextmanager
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..istanti import istante_z
from ..schemas_v1_system import (
    KOReaderPatchPage, KOReaderPluginVersion, PluginManifest, PluginVersion, PluginVersions,
)
from ..services.operations import tools as tools_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

#: Le rotte senza credenziali: main.py lo monta senza `_AUTH`. Solo lettura,
#: e solo il codice dei plugin.
public_router = APIRouter(prefix="/api/v1/plugins", tags=["plugins"], responses=V1_ERROR_RESPONSES)

#: Le rotte autenticate: main.py lo monta con `_AUTH`.
router = APIRouter(prefix="/api/v1/plugins", tags=["plugins"], responses=V1_ERROR_RESPONSES)

_ZIP = {200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}}
_TEXT = {200: {"content": {"text/plain": {"schema": {"type": "string"}}}}}


# ── Gli errori delle funzioni vecchie, nella busta di v1 ─────────────────

_CODICI = {
    "Calibre plugin not found on the server": (404, "plugin_not_found"),
    "Obsidian plugin not found on the server": (404, "plugin_not_found"),
    "KOReader plugin not found on the server": (404, "plugin_not_found"),
    "Device not found": (404, "device_not_found"),
    "server_url is required for a pre-configured download": (422, "server_url_required"),
    "File not found": (404, "plugin_file_not_found"),
    "Patch not found": (404, "patch_not_found"),
    "A preconfigured plugin download requires a user session": (403, "session_auth_required"),
}


@contextmanager
def _v1_errors(**dettagli):
    """Intorno a una chiamata alle funzioni di services/operations/tools.py: un
    `HTTPException` che conosciamo diventa un `ApiError` col suo codice; gli
    altri passano, e il gestore di v1 li mette comunque nella busta."""
    try:
        yield
    except HTTPException as e:
        noto = _CODICI.get(str(e.detail))
        if noto is None:
            raise
        stato, codice = noto
        raise ApiError(stato, codice, str(e.detail), dettagli) from None


# ── Scaricare un plugin (autenticate) ────────────────────────────────────

@router.get("/calibre/package", response_class=FileResponse, responses=_ZIP)
def calibre_package(server_url: Optional[str] = None, frontend_url: Optional[str] = None,
                    username: Optional[str] = None,
                    db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Lo zip del plugin di Calibre, nella lingua dell'account. Con
    `server_url`, `frontend_url` o `username` lo zip porta un
    `kolibre_preconfig.json` che il plugin legge al primo avvio; con
    `server_url`, anche un token d'applicazione NUOVO fatto per lui
    («Calibre (scaricato il ...)»), mai la sessione del browser (S5, P4).
    Lo zip preconfigurato vuole una sessione vera: 403
    `session_auth_required` con un token d'applicazione.
    """
    with _v1_errors(plugin="calibre"):
        return tools_v0.download_calibre_plugin(server_url=server_url, frontend_url=frontend_url,
                                                username=username, db=db, current_user=utente)


@router.get("/obsidian/package", response_class=FileResponse, responses=_ZIP)
def obsidian_package(server_url: Optional[str] = None, username: Optional[str] = None,
                     db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Lo zip del plugin di Obsidian, nella lingua dell'account. Con
    `server_url` o `username` lo zip porta il `data.json` con le
    impostazioni, che Obsidian legge come sue; con `server_url`, anche un
    token d'applicazione NUOVO fatto per lui («Obsidian (scaricato il
    ...)»), mai la sessione del browser (S5, P4). Lo zip preconfigurato
    vuole una sessione vera: 403 `session_auth_required` con un token
    d'applicazione.
    """
    with _v1_errors(plugin="obsidian"):
        return tools_v0.download_obsidian_plugin(server_url=server_url, username=username,
                                                 db=db, current_user=utente)


@router.get("/koreader/package", response_class=FileResponse, responses=_ZIP)
def koreader_package(device_id: Optional[int] = Query(None), server_url: Optional[str] = None,
                     db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user_flexible)):
    """
    Lo zip del plugin KOReader. Con `device_id` (un dispositivo di chi
    chiede, altrimenti 404 `device_not_found`) e `server_url` (obbligatorio
    in quel caso: 422 `server_url_required`) lo zip e' preconfigurato per
    quel lettore, e **il token del dispositivo si rigenera**: quello di prima
    smette di valere adesso, e torna a valere tutto quando lo zip e'
    installato sul lettore. Come `/api/tools/plugins/koreader`, con la
    stessa funzione.
    """
    with _v1_errors(plugin="koreader", device_id=device_id):
        return tools_v0.download_koreader_plugin(device_id=device_id, server_url=server_url,
                                                 db=db, current_user=utente)


@router.get("/versions", responses={200: {"model": PluginVersions}})
def plugin_versions(db: Session = Depends(database.get_db),
                    utente: models.User = Depends(auth.get_current_user)):
    """
    Per i due plugin desktop (Obsidian e Calibre): la versione che il server
    distribuisce e i token d'applicazione vivi di chi chiede che hanno
    dichiarato quel plugin, con la loro versione e se e' da aggiornare. A
    parte, i token che non hanno mai dichiarato un plugin.
    """
    plugins, senza = tools_v0.plugin_desktop_e_token(db, utente.id)
    stati = {"aggiornato": "up_to_date", "da_aggiornare": "outdated", "sconosciuta": "unknown"}

    def voce(r, stato):
        return {"id": r.id, "name": r.nome, "version": r.plugin_version,
                "declared_at": istante_z(r.plugin_seen_at), "last_used_at": istante_z(r.ultimo_uso_il),
                "status": stati[stato]}

    return {
        "plugins": [{
            "plugin": p["plugin"], "distributed_version": p["distribuita"],
            "outdated": any(stato == "da_aggiornare" for _, stato in p["token"]),
            "tokens": [voce(r, stato) for r, stato in p["token"]],
        } for p in plugins],
        "undeclared_tokens": [voce(r, "sconosciuta") for r in senza],
    }


# ── Aggiornarsi (pubbliche) ──────────────────────────────────────────────

def _manifest(vecchio: dict) -> dict:
    return {
        "version": vecchio["version"],
        "files": vecchio["files"],
        "checksums": {nome: {"sha256": c["sha256"], "size_bytes": c["size"]}
                      for nome, c in vecchio["checksums"].items()},
    }


@public_router.get("/calibre/version", responses={200: {"model": PluginVersion}})
def calibre_version():
    """La versione del plugin di Calibre che questo server distribuisce."""
    return {"version": tools_v0.get_calibre_plugin_version()["version"]}


@public_router.get("/obsidian/version", responses={200: {"model": PluginVersion}})
def obsidian_version():
    """La versione del plugin di Obsidian che questo server distribuisce."""
    return {"version": tools_v0.get_obsidian_plugin_version()["version"]}


@public_router.get("/obsidian/manifest", responses={200: {"model": PluginManifest}})
def obsidian_manifest(language: str = "en"):
    """
    I file del plugin di Obsidian con impronta e dimensione, nella lingua
    `language` (`it` o `en`; altro vale inglese). Il `data.json` con le
    impostazioni del vault non c'e' mai.
    """
    return _manifest(tools_v0.get_obsidian_plugin_manifest(lingua=language))


@public_router.get("/obsidian/files/{file_path:path}", response_class=Response, responses=_TEXT)
def obsidian_file(file_path: str, language: str = "en"):
    """Un file del plugin di Obsidian, nella lingua `language`. Solo i file
    del manifest e mai fuori dalla cartella del plugin: 404
    `plugin_file_not_found`."""
    with _v1_errors(file_path=file_path):
        return tools_v0.get_obsidian_plugin_file(file_path, lingua=language)


@public_router.get("/koreader/version", responses={200: {"model": KOReaderPluginVersion}})
def koreader_version():
    """La versione del plugin KOReader che questo server distribuisce, e che
    cosa cambia in quella versione (`release_notes`, in inglese)."""
    vecchia = tools_v0.get_koreader_plugin_version()
    return {"version": vecchia["version"], "release_notes": vecchia["novita"]}


@public_router.get("/koreader/manifest", responses={200: {"model": PluginManifest}})
def koreader_manifest():
    """I file del plugin KOReader con impronta e dimensione. Il
    `gconfig.lua` col token del dispositivo non c'e' mai."""
    return _manifest(tools_v0.get_koreader_plugin_manifest())


@public_router.get("/koreader/files/{file_path:path}", response_class=Response, responses=_TEXT)
def koreader_file(file_path: str):
    """Un file del plugin KOReader, byte per byte quello del manifest. Solo i
    file del manifest e mai fuori dalla cartella del plugin: 404
    `plugin_file_not_found`."""
    with _v1_errors(file_path=file_path):
        return tools_v0.get_koreader_plugin_file(file_path)


@public_router.get("/koreader/patches", responses={200: {"model": KOReaderPatchPage}})
def koreader_patches():
    """Le userpatch di KOReader che questo server sa consegnare, tutte in una
    pagina, nell'ordine dei nomi dei file."""
    righe = [{
        "filename": p["file"], "name": p["nome"], "description": p["descrizione"],
        "version": p["versione"], "priority": p["priorita"], "size_bytes": p["dimensione"],
        "sha256": p["sha256"], "release_notes": p.get("novita"),
    } for p in tools_v0.elenco_patch_koreader()["patches"]]
    n = len(righe)
    return {"items": righe, "pagination": {"total": n, "limit": max(n, 1), "offset": 0, "has_more": False}}


@public_router.get("/koreader/patches/files/{filename}", response_class=Response, responses=_TEXT)
def koreader_patch_file(filename: str):
    """Il contenuto di una userpatch: solo quelle dell'elenco, niente
    percorsi. 404 `patch_not_found` per tutto il resto."""
    with _v1_errors(filename=filename):
        return tools_v0.file_patch_koreader(filename)
