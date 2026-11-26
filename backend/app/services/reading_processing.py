"""
L'elaborazione delle letture, fuori dalla richiesta del lettore (24/11/2026).

**Il difetto.** `POST /stats/incremental` e `POST /caratteri/incremental`
cucivano le righe nuove e poi, PRIMA di rispondere, le elaboravano: le
sessioni di lettura (`process_statistics_db`), le soglie, la derivazione
in caratteri, la cache delle statistiche. Misurato sul server in sola
lettura (log di accesso del 24/11): 2,5–3,1 s la prima e 2,3–2,4 s la
seconda quando c'erano righe nuove, contro 0,6 e 0,1 s senza. Su un Kindle
la Sync alla sospensione gira prima che il salvaschermo si disegni, quindi
quei ~4,5 s erano lo schermo che resta sulla pagina.

**Adesso** la richiesta cuce le righe (cosi' non se ne perde nessuna: sono
nel deposito prima della risposta) e mette in coda il resto. Qui un thread
solo esegue la coda, un lavoro alla volta:

- **mai due elaborazioni in parallelo**: c'e' un thread solo;
- **le richieste ravvicinate si fondono**: se un lavoro dello stesso tipo e
  per lo stesso dispositivo e' gia' in coda e NON e' ancora partito, il
  secondo non si aggiunge. E' sicuro perche' ogni passo rilegge tutto il
  deposito (`process_statistics_db` non ha filigrana, la derivazione e'
  idempotente): quello in coda vedra' anche le righe del secondo. Se invece
  il lavoro e' gia' partito, il nuovo si mette in coda e ripassa dopo,
  perche' le righe appena cucite il primo potrebbe non averle viste.

**In memoria, di proposito**, come `ingest_isbn`: se il server si spegne a
meta', non si perde niente. Le righe sono nel deposito, e il giro periodico
dell'avvio (`_refresh_stats_loop` in main.py) rielabora tutti i depositi e
rifà la cache.
"""

import threading
from typing import Callable, Optional

from .. import database
from ..logging_utils import log_message

_condizione = threading.Condition()
_coda: list = []            # [(chiave, lavoro)], in ordine di arrivo
_chiavi_in_coda: set = set()
_in_corso: Optional[tuple] = None
_thread: Optional[threading.Thread] = None


def schedule(key: tuple, job: Callable) -> bool:
    """Mette in coda `job(db)`. Torna False se si e' fuso con uno in attesa."""
    global _thread
    with _condizione:
        if key in _chiavi_in_coda:
            return False
        _coda.append((key, job))
        _chiavi_in_coda.add(key)
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_gira, name="reading-processing", daemon=True)
            _thread.start()
        _condizione.notify_all()
        return True


def wait_idle(timeout: float = 60.0) -> bool:
    """Aspetta che la coda sia vuota e niente sia in corso. Per le prove."""
    with _condizione:
        return _condizione.wait_for(lambda: not _coda and _in_corso is None, timeout)


def busy() -> bool:
    with _condizione:
        return bool(_coda) or _in_corso is not None


def _gira() -> None:
    global _in_corso
    while True:
        with _condizione:
            _condizione.wait_for(lambda: bool(_coda))
            chiave, lavoro = _coda.pop(0)
            _chiavi_in_coda.discard(chiave)
            _in_corso = chiave
        db = database.SessionLocal()
        try:
            lavoro(db)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            log_message("warning", "backup", f"Background reading processing failed ({chiave[0]}): {e}")
        finally:
            db.close()
            with _condizione:
                _in_corso = None
                _condizione.notify_all()
