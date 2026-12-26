"""
L'elaborazione delle letture, fuori dalla richiesta del lettore (24/11/2026).

**Il difetto.** `POST /stats/incremental` e `POST /caratteri/incremental`
cucivano le righe nuove e poi, PRIMA di rispondere, le elaboravano: le
sessioni di lettura, le soglie, la derivazione in caratteri, la cache delle
statistiche. Misurato sul server in sola
lettura (log di accesso del 24/11): 2,5–3,1 s la prima e 2,3–2,4 s la
seconda quando c'erano righe nuove, contro 0,6 e 0,1 s senza. Su un Kindle
la Sync alla sospensione gira prima che il salvaschermo si disegni, quindi
quei ~4,5 s erano lo schermo che resta sulla pagina.

**Adesso** la richiesta cuce le righe (cosi' non se ne perde nessuna: sono
nel deposito prima della risposta) e mette in coda il resto.

**Dalla tappa 1b del piano API la coda e' quella unica** (services/jobs.py),
non piu' un thread di questo modulo con una lista in memoria. Il lavoro e'
`readings.process_readings`, dopo `POST /caratteri/incremental`, registrato
in services/system_jobs.py. Fino ad A7j (26/12/2026) c'era anche
`readings.process_statistics`, dopo `POST /stats/incremental`, che faceva
le sessioni dal deposito: e' andato via con le sessioni.

Le regole restano, e le garantisce il motore:

- **mai due elaborazioni in parallelo**: il lavoro tiene il lucchetto
  `readings:processing`;
- **le richieste ravvicinate si fondono**: la chiave di accorpamento e' per
  lettore (`readings:characters:{id}`), e il motore fonde solo con un lavoro
  ancora in attesa. E' sicuro perche' la conversione smaltisce tutto
  l'arretrato: quello in coda vedra' anche le righe del secondo. Se invece
  il lavoro e' gia' partito, il nuovo si mette in coda e ripassa dopo,
  perche' le righe appena cucite il primo potrebbe non averle viste.

**La corsia e' `fast`, con priorita' alta** (`system_jobs.HIGH_PRIORITY`).
Un'elaborazione dura pochi secondi e riguarda un lettore solo: non e' un
lavoro sulle biblioteche intere, e nella corsia `bulk` aspetterebbe dietro
alla qualita' o all'indice di tutta una biblioteca (minuti, o ore), mentre
chi ha appena letto si aspetta di vedere i numeri subito. La priorita' alta
la mette davanti a una raffica di file nell'ingest, che usa la stessa
corsia. Il lucchetto fa si' che al massimo uno dei due lavoratori `fast`
sia occupato con le letture.

**Un riavvio non perde niente**, come prima: le righe sono nel deposito, e
ora anche il lavoro sopravvive (si puo' rifare da capo). La manutenzione
del giorno (`system.daily_maintenance`) rielabora comunque tutti i depositi.
"""

from .. import database
from ..logging_utils import log_message
from . import jobs, letture_service, reading_thresholds, system_jobs

KINDS = (system_jobs.READINGS_CHARACTERS,)


def process_readings(device_id: int, device_name: str, righe_aggiunte: int, doppioni: int) -> int:
    """Mette in coda l'elaborazione delle letture in caratteri."""
    return system_jobs.process_readings(device_id, {
        "device_id": device_id, "device_name": device_name,
        "righe_aggiunte": righe_aggiunte, "doppioni": doppioni,
    })


def wait_idle(timeout: float = 60.0) -> bool:
    """Aspetta che non ci siano elaborazioni in coda ne' in corso. Per le prove."""
    return jobs.wait_idle(timeout, kinds=KINDS)


def busy() -> bool:
    """C'e' un'elaborazione in coda o in corso?"""
    return any(jobs.active(k) for k in KINDS)


def _con_una_sessione(funzione, *argomenti):
    db = database.SessionLocal()
    try:
        return funzione(*argomenti, db)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def run_readings(ctx) -> dict:
    """Il gestore di `readings.process_readings`."""
    p = ctx.payload
    _con_una_sessione(_elabora_le_letture, p["device_name"], p["righe_aggiunte"], p["doppioni"])
    return {"device_id": p["device_id"]}


def _elabora_le_letture(device_name, righe_aggiunte, doppioni, db):
    """Quello che la richiesta faceva prima di rispondere, identico, in coda.

    Ogni passo ha il suo contratto best-effort, come prima: uno che fallisce
    lo scrive nel log, gli altri vanno avanti, il giro periodico riprende.
    """
    try:
        # Tutto l'arretrato, non un lotto solo: il caso vero delle 89
        # righe ferme (23/11/2026) nasceva proprio qui, da un lotto da
        # 400 su 489 righe e nessun giro che riprendesse il resto.
        conversione = letture_service.smaltisci_conversioni(db)
        # Il messaggio citava `conversione['libri']`, che
        # `smaltisci_conversioni` non ha mai restituito: la conversione
        # riusciva e a fallire era solo questa riga, che finiva nel log come
        # «Resolving reading rows into characters failed: 'libri'».
        log_message(
            "info", "backup",
            f"Reading rows from '{device_name}': "
            f"{righe_aggiunte} new, {doppioni} already had, "
            f"{conversione['convertite']} resolved into characters "
            f"in {conversione['giri']} batch(es)",
        )
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log_message("warning", "backup", f"Resolving reading rows into characters failed: {e}")
    try:
        # Le soglie della lettura si rivedono coi dati nuovi
        # (services/reading_thresholds.py). Fino ad A7j (26/12/2026) qui
        # seguiva la derivazione, che arricchiva le sessioni coi caratteri
        # veri e rifaceva la cache delle statistiche.
        reading_thresholds.refresh(db)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log_message("warning", "backup", f"Refreshing the reading thresholds failed: {e}")
