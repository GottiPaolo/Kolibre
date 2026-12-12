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
nel deposito prima della risposta) e mette in coda il resto.

**Dalla tappa 1b del piano API la coda e' quella unica** (services/jobs.py),
non piu' un thread di questo modulo con una lista in memoria. Due tipi di
lavoro, registrati in services/system_jobs.py:

  * `readings.process_statistics` — dopo `POST /stats/incremental`;
  * `readings.process_readings` — dopo `POST /caratteri/incremental`.

Le regole di prima restano, e ora le garantisce il motore:

- **mai due elaborazioni in parallelo**: tutti e due i tipi tengono lo
  stesso lucchetto, `readings:processing`. Toccano le stesse tabelle
  (sessioni, soglie, cache), e prima della modifica del 24/11 erano in fila
  dentro la stessa Sync;
- **le richieste ravvicinate si fondono**: la chiave di accorpamento e' per
  tipo e per lettore (`readings:statistics:{id}`), e il motore fonde solo
  con un lavoro ancora in attesa. E' sicuro perche' ogni passo rilegge tutto
  il deposito (`process_statistics_db` non ha filigrana, la derivazione e'
  idempotente): quello in coda vedra' anche le righe del secondo. Se invece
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
from . import jobs, letture_service, reading_thresholds, stats_service, system_jobs

KINDS = (system_jobs.READINGS_STATISTICS, system_jobs.READINGS_CHARACTERS)


def process_statistics(db_path: str, user_id: int, device_id: int, device_name: str,
                       righe_aggiunte: int) -> int:
    """Mette in coda l'elaborazione di `statistics.sqlite3` di un lettore.
    Si passano valori semplici, non il dispositivo: il lavoro parte quando la
    sessione della richiesta e' gia' chiusa."""
    return system_jobs.process_statistics(device_id, {
        "db_path": db_path, "user_id": user_id, "device_id": device_id,
        "device_name": device_name, "righe_aggiunte": righe_aggiunte,
    })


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


def run_statistics(ctx) -> dict:
    """Il gestore di `readings.process_statistics`."""
    p = ctx.payload
    riassunto = _con_una_sessione(_elabora_le_statistiche, p["db_path"], p["user_id"], p["device_id"],
                                  p["device_name"], p["righe_aggiunte"])
    return {"sessions_added": riassunto.get("sessions_added"),
            "positions_updated": riassunto.get("positions_updated")}


def run_readings(ctx) -> dict:
    """Il gestore di `readings.process_readings`."""
    p = ctx.payload
    _con_una_sessione(_elabora_le_letture, p["device_name"], p["righe_aggiunte"], p["doppioni"])
    return {"device_id": p["device_id"]}


def _elabora_le_statistiche(db_path, user_id, device_id, device_name, righe_aggiunte, db):
    """Quello che la richiesta faceva prima di rispondere, identico, in coda.

    Stesso contratto best-effort di prima: un passo che fallisce lo scrive
    nel log e il giro periodico lo riprende.
    """
    riassunto = stats_service.process_statistics_db(db_path, user_id, device_id, db)
    if not (riassunto["sessions_added"] or riassunto["positions_updated"]):
        return riassunto
    log_message(
        "info", "backup",
        f"Reading statistics from '{device_name}' (incremental): "
        f"{righe_aggiunte} new rows, "
        f"{riassunto['sessions_added']} new sessions, "
        f"{riassunto['positions_updated']} positions updated.",
    )
    # Passo 4: come nel gemello della salita del file intero — le sessioni
    # appena nate possono avere gia' le loro righe in caratteri, e la
    # derivazione idempotente le arricchisce prima che la cache si rifaccia.
    try:
        letture_service.derive_reading_sessions(db)
    except Exception as e:
        db.rollback()
        log_message("warning", "backup", f"Deriving sessions from reading rows failed: {e}")
    try:
        # Solo le biblioteche toccate — vedi il gemello nella salita del
        # file intero, e refresh_stats_cache.
        stats_service.refresh_stats_cache(db, riassunto.get("biblioteche"))
    except Exception as e:
        db.rollback()
        log_message("warning", "backup", f"Statistics cache refresh after the incremental sync failed: {e}")
    return riassunto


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
    # Passo 4 (20/11/2026): le righe appena risolte arricchiscono le
    # sessioni (caratteri veri, exact=1) e la copertura.
    try:
        # Le soglie si rivedono prima della derivazione, che le usa.
        reading_thresholds.refresh(db)
        derivazione = letture_service.derive_reading_sessions(db)
        if derivazione["sessioni_arricchite"] or derivazione["copertura_aggiornata"]:
            log_message(
                "info", "backup",
                f"Reading rows from '{device_name}': "
                f"{derivazione['sessioni_arricchite']} session(s) now carry the exact "
                f"character measure, coverage updated for "
                f"{derivazione['copertura_aggiornata']} book(s)",
            )
            # La cache delle statistiche mostra i caratteri per sessione:
            # senza questo refresh resterebbe alla stima fino al prossimo
            # giro della manutenzione del giorno. Solo le biblioteche toccate,
            # come fa gia' il gemello di statistics.sqlite3.
            try:
                stats_service.refresh_stats_cache(db, derivazione.get("biblioteche"))
            except Exception as e:  # noqa: BLE001
                db.rollback()
                log_message("warning", "backup",
                            f"Statistics cache refresh after session derivation failed: {e}")
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log_message("warning", "backup", f"Deriving sessions from reading rows failed: {e}")
