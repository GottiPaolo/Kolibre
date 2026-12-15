import logging
import re
from datetime import datetime

from . import config


def log_message(level: str, section: str, message: str) -> None:
    timestamp = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    log_line = f"{timestamp} [{level.upper()}] {section}: {message}\n"
    with open(config.LOGS_FILE, "a") as lf:
        lf.write(log_line)


# ── Il registro d'accesso senza query string ─────────────────────────────
#
# Uvicorn scrive una riga per ogni richiesta (il registro d'accesso, che
# finisce in `docker logs`) con l'indirizzo intero. Dove il browser non puo'
# allegare un'intestazione — immagini, scaricamenti — il token d'accesso
# viaggia nell'indirizzo (`?token=...`), e cosi' finiva nel registro: chi
# legge i log del container poteva entrare con quell'account finche' il
# token non scadeva. Il filtro toglie la query string da ogni riga, prima
# che un handler la scriva: il metodo, il percorso e l'esito restano, cosi'
# il traffico si vede ancora. Al posto della query resta «?…», per sapere
# che c'era. Il rimedio vero e' tenere il token fuori dall'indirizzo.

_TOKEN = re.compile(r"(token=)[^&\s\"]+", re.IGNORECASE)


def _senza_query(valore):
    """A path loses its query string; any other text loses token values."""
    if not isinstance(valore, str):
        return valore
    if valore.startswith("/") and "?" in valore:
        return valore.split("?", 1)[0] + "?…"
    return _TOKEN.sub(r"\1…", valore)


class AccessLogWithoutQuery(logging.Filter):
    """Removes the query string from every line of uvicorn's access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Si puliscono gli argomenti e non la riga gia' composta: il
        # formattatore di uvicorn ricompone la riga dagli argomenti
        # (client, metodo, percorso, versione, esito), e ne vuole cinque.
        if isinstance(record.args, tuple):
            record.args = tuple(_senza_query(a) for a in record.args)
        record.msg = _senza_query(record.msg)
        return True


def filter_access_log() -> None:
    """Installs the filter on uvicorn's access logger (once)."""
    registro = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, AccessLogWithoutQuery) for f in registro.filters):
        registro.addFilter(AccessLogWithoutQuery())
