"""
L'identificativo di questa installazione (14/12/2026, plugin Calibre 2.7.1).

**Da zero.** Lo stesso server si raggiunge da piu' indirizzi: in casa
`http://192.168.1.10:8089`, dietro un proxy `https://kolibre-backend.esempio`.
Un client che cambia indirizzo deve poter sapere se dall'altra parte c'e'
LO STESSO server prima di mandargli il suo token permanente: un indirizzo
sbagliato, o di qualcun altro, non deve mai ricevere il token. L'indirizzo
non lo dice; questo numero si'.

E' un numero casuale (128 bit), creato la prima volta che serve e
conservato in app.db (`app_settings`, chiave `instance`). **Non e' un
segreto:** si dice a chiunque, in `GET /api/v1/system/public-endpoints`,
come la versione. Serve a riconoscere un server, non ad aprirlo.

Una copia di app.db rimessa su un'altra installazione si porta dietro il
numero: per un client e' giusto, perche' e' la stessa biblioteca con gli
stessi token.
"""

import secrets
import threading

from sqlalchemy.orm import Session

from . import app_settings

CHIAVE = "instance"
_lock = threading.Lock()
_in_memoria = None


def instance_id(db: Session) -> str:
    """Il numero di questa installazione; la prima volta lo crea e lo salva."""
    global _in_memoria
    if _in_memoria:
        return _in_memoria
    with _lock:
        if _in_memoria:
            return _in_memoria
        valore = (app_settings.get_setting(db, CHIAVE, {}) or {}).get("id")
        if not isinstance(valore, str) or len(valore) < 16:
            valore = secrets.token_hex(16)
            app_settings.set_setting(db, CHIAVE, {"id": valore})
        _in_memoria = valore
        return valore


def dimentica() -> None:
    """Per le prove: si rilegge dal database."""
    global _in_memoria
    _in_memoria = None
