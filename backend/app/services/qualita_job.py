"""
La coda che misura la qualita' degli EPUB, e l'involucro intorno alla misura.

**La divisione dei compiti, che e' la ragione di questo file.**
`qualita_epub.py` e' una funzione pura: apre un file, torna un dizionario, e
non sa niente di Kolibre. Tutto il resto — limite di tempo, eccezioni, coda,
salvataggio, quando rifare — sta qui. Serve perche' quella funzione si studia
FUORI dal progetto, su una biblioteca di prova, e ogni volta che cambia la si
sostituisce intera: se dentro ci fosse una riga di Kolibre, sostituirla
diventerebbe un lavoro invece di una copia.

**Un libro non puo' fermare la coda.** L'analisi gira in un processo a parte
con un tempo massimo, perche' in Python un ciclo impazzito dentro un thread
non si interrompe in nessun altro modo: niente segnali, niente kill. Scaduto
il tempo, o esplosa l'analisi, il libro si registra come `errore_analisi` col
motivo e il giro continua. Il processo si crea con «spawn» e non con «fork»:
dentro un server che ha gia' dei thread, fork copia anche i lucchetti che
quei thread stanno tenendo, e il figlio nasce bloccato per sempre.
Se il processo separato non si riesce a creare — un ambiente che non lo
permette — si analizza qui, senza tempo massimo, e lo si scrive nel registro:
meglio una coda che in teoria si puo' impuntare che nessuna misura.

**Quando un libro si rianalizza.** Tre casi, e nessuno di questi e' «ogni
volta»: non c'e' ancora una riga; il file e' cambiato (dimensione o data di
modifica — vedi `QualitaLibro`); la riga e' stata scritta da una VERSIONE
piu' vecchia della misura. L'ultimo caso e' in fondo alla coda apposta: i
libri mai misurati vengono prima di quelli misurati con regole vecchie.

**La coda e' quella unica dei lavori** (tappa 1b del piano API). Fino alla
1b la coda delle biblioteche era un thread di questo modulo, con lo stato in
memoria. Ora ogni biblioteca da misurare e' un lavoro
`library.analyze_quality` sulla corsia `bulk` (services/jobs.py e
services/library_jobs.py): si vede in `/api/v1/jobs`, si ferma fra un libro
e l'altro, e dopo un riavvio riparte da solo. `accoda` e `stato` hanno la
stessa forma di prima, perche' le rotte di `services/operations/qualita.py` e il sito le
usano cosi'.
"""

import concurrent.futures
import json
import multiprocessing
import os
from datetime import datetime
from typing import Optional

from sqlalchemy import select

from .. import config, database, models
from ..calibre.library import CalibreLibrary
from ..catalog.models import LiveBook
from ..istanti import quando
from ..logging_utils import log_message
from . import app_settings, jobs, library_jobs, qualita_epub

VERSIONE = qualita_epub.VERSIONE

# Il tempo massimo per un libro. Sui 1139 della biblioteca di prova la media
# e' 0,08 secondi e il peggiore sta sotto i due: un minuto non e' una soglia
# da sfiorare, e' il segnale che quel file non finisce.
LIMITE_SECONDI = 60

# Solo gli EPUB. Un PDF non ha indice, ne' marcatura, ne' CSS: dargli un
# numero calcolato con queste regole vorrebbe dire un'altra cosa, e chi legge
# la tabella non potrebbe saperlo.
FORMATO = "EPUB"

def stato() -> dict:
    """
    A che punto e' la coda della qualita', letta dalla coda unica dei lavori
    (`library.analyze_quality`, uno per biblioteca; services/library_jobs.py).

    Le chiavi sono quelle di quando la coda era un thread con lo stato in
    memoria, perche' la rotta `/api/kolibre/qualita/status` le passa al sito
    cosi' come sono: `in_corso` (c'e' un lavoro non finito), `biblioteca` (la
    cartella di quello che gira), `fatti`/`totale`/`errori` (il suo
    avanzamento), `in_coda` (le cartelle di quelli in attesa), e gli istanti
    di inizio e di fine.
    """
    attivi = library_jobs.find_jobs(library_jobs.LIBRARY_QUALITY, jobs.ACTIVE, newest_first=False)
    corrente = next((j for j in attivi if j.status in ("running", "cancelling")), None)
    in_coda = [_cartella(j) for j in attivi if j is not corrente]
    dettagli = library_jobs.live_get(corrente.id) if corrente is not None else None
    ultimo = library_jobs.latest_job(library_jobs.LIBRARY_QUALITY)
    return {
        "in_corso": bool(attivi),
        "biblioteca": _cartella(corrente) if corrente is not None else None,
        "fatti": (corrente.progress_current or 0) if corrente is not None else 0,
        "totale": (corrente.progress_total or 0) if corrente is not None else 0,
        "errori": (dettagli or {}).get("errori", 0),
        "avviato_il": quando(attivi[0].created_at) if attivi else None,
        "finito_il": quando(ultimo.finished_at) if ultimo is not None and not attivi else None,
        "versione": VERSIONE,
        "in_coda": in_coda,
    }


def _cartella(job) -> Optional[str]:
    """La cartella della biblioteca di un lavoro della qualita'."""
    try:
        return json.loads(job.payload_json or "{}").get("library")
    except ValueError:
        return None


# ── la misura, con il tempo massimo ──────────────────────────────────────

# Quando il processo separato non si puo' proprio usare. Si scopre provando,
# una volta sola: dopo, si misura qui senza riprovare ogni libro.
_processo_rotto = False


def _misura_qui(percorso: str) -> tuple:
    try:
        return qualita_epub.qualita_epub(percorso), None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def analizza_file(percorso: str, limite: int = LIMITE_SECONDI) -> tuple:
    """
    Misura un file. Torna `(risultato, errore)`: uno dei due e' sempre None.

    Qui dentro non si solleva niente: un file rotto e' un dato, non un
    guasto del server.

    **Tre esiti diversi, e vanno tenuti distinti.** Il tempo scaduto e'
    un giudizio sul FILE (quel libro non finisce di essere misurato) e si
    registra come tale. Un'eccezione dentro la misura e' un giudizio sul
    file anche quella. Ma un processo figlio che non parte proprio non
    dice niente sul file: e' l'ambiente che non lo permette, e allora si
    misura qui invece di marcare come illeggibile ogni libro della
    biblioteca. La differenza si e' vista provandola: lanciando il codice
    da standard input, «spawn» non riesce a reimportare il modulo
    principale e muore prima di cominciare — e la prima stesura di questa
    funzione registrava quel guasto come un difetto del libro.
    """
    global _processo_rotto
    if _processo_rotto:
        return _misura_qui(percorso)
    try:
        contesto = multiprocessing.get_context("spawn")
        with concurrent.futures.ProcessPoolExecutor(max_workers=1, mp_context=contesto) as pool:
            futuro = pool.submit(qualita_epub.qualita_epub, percorso)
            try:
                return futuro.result(timeout=limite), None
            except concurrent.futures.TimeoutError:
                # Uscendo dal `with` il processo viene terminato: e' il solo
                # modo di fermare davvero un'analisi che non finisce.
                for p in pool._processes.values():
                    p.kill()
                return None, f"timed out ({limite}s)"
    except concurrent.futures.process.BrokenProcessPool as e:
        _processo_rotto = True
        log_message("warning", "qualita",
                    f"The separate process is unusable ({type(e).__name__}): "
                    "from here on measuring happens in the server process, with no time limit")
        return _misura_qui(percorso)
    except OSError as e:
        _processo_rotto = True
        log_message("warning", "qualita",
                    f"The separate process could not be created ({type(e).__name__}: {e}): "
                    "from here on measuring happens in the server process, with no time limit")
        return _misura_qui(percorso)
    except Exception as e:
        # Un'eccezione uscita DALLA MISURA: e' un giudizio sul file.
        return None, f"{type(e).__name__}: {e}"


def impronta(percorso: str) -> tuple:
    """Dimensione e data di modifica: l'impronta del file. Vedi QualitaLibro."""
    st = os.stat(percorso)
    return st.st_size, st.st_mtime


def _da_rifare(riga, byte: int, mtime: float) -> bool:
    if riga is None:
        return True
    if riga.versione != VERSIONE:
        return True
    # Il confronto della data con una tolleranza: fra un filesystem e l'altro
    # i decimali non sopravvivono sempre, e un millesimo di secondo non e' un
    # file cambiato.
    return riga.file_byte != byte or abs((riga.file_mtime or 0) - mtime) > 1.0


def libri_della_biblioteca(library: str):
    """Gli id dei libri della biblioteca (`books.id`), come sottointerrogazione
    da mettere in un `.in_()`: le righe della qualita' sono per libro, e la
    biblioteca si ricava dal libro."""
    return (select(LiveBook.id).join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
            .where(models.LiveLibrary.folder_name == library))


def _salva(db, book_id: int, percorso: str, risultato, errore) -> None:
    riga = db.query(models.QualitaLibro).filter(models.QualitaLibro.book_id == book_id).first()
    if riga is None:
        riga = models.QualitaLibro(book_id=book_id)
        db.add(riga)
    try:
        byte, mtime = impronta(percorso)
    except OSError:
        byte, mtime = None, None
    riga.formato = FORMATO
    riga.file_byte, riga.file_mtime = byte, mtime
    riga.versione = VERSIONE
    riga.analizzato_il = datetime.utcnow()
    if risultato is None:
        riga.stato = "errore_analisi"
        riga.punteggio = None
        riga.pronto = None
        riga.risultato = None
        riga.errore = errore
    else:
        riga.stato = "ok"
        riga.punteggio = risultato.get("punteggio")
        riga.pronto = bool(risultato.get("pronto"))
        riga.risultato = json.dumps(risultato, ensure_ascii=False)
        riga.errore = None


# ── il giro su una biblioteca ────────────────────────────────────────────

def _lavoro(db, library: str) -> list:
    """I libri da misurare, nell'ordine: prima i mai visti, poi i vecchi."""
    try:
        lib = CalibreLibrary(config.library_path(library))
        libri = lib.list_books()
    except Exception as e:
        log_message("error", "qualita", f"Library '{library}' could not be read: {e}")
        return []

    righe = {r.book_id: r for r in db.query(models.QualitaLibro).filter(
        models.QualitaLibro.book_id.in_(libri_della_biblioteca(library))).all()}
    nuovi, vecchi = [], []
    for libro in libri:
        # `formats` e' una lista di STRINGHE («EPUB», «PDF»), non di
        # dizionari: list_books le appiattisce (calibre/library.py:423).
        # Scritto col .get() addosso, il giro moriva sul primo libro e il
        # thread della coda spariva in silenzio.
        formati = {(f or "").upper() for f in (libro.get("formats") or [])}
        if FORMATO not in formati:
            continue
        percorso = lib.get_format_file_path(libro["id"], FORMATO)
        if not percorso:
            continue
        try:
            byte, mtime = impronta(percorso)
        except OSError:
            continue
        riga = righe.get(libro["id"])
        if not _da_rifare(riga, byte, mtime):
            continue
        # I mai misurati prima di quelli da rifare per versione: chi guarda la
        # tabella vuole vedere i buchi riempirsi, non i numeri spostarsi di uno.
        (vecchi if riga is not None and riga.versione != VERSIONE else nuovi).append((libro["id"], percorso))
    return nuovi + vecchi


def analyze_library(ctx) -> dict:
    """
    Il lavoro `library.analyze_quality` della coda unica: misura i libri di
    una biblioteca che ne hanno bisogno (vedi `_lavoro`), uno alla volta.

    Fra un libro e l'altro guarda se qualcuno ha chiesto di fermarsi: la
    misura in corso finisce (e' in un processo a parte, con il suo tempo
    massimo), le altre non partono. Quello che e' gia' misurato resta, e
    il prossimo giro riparte da dove si era fermato, perche' salta i libri
    gia' a posto. Per la stessa ragione, dopo un riavvio il lavoro si rifa'
    da capo senza danni.
    """
    library = ctx.payload["library"]
    db = database.SessionLocal()
    try:
        lavoro = _lavoro(db, library)
        passo = library_jobs.Pacer(ctx, len(lavoro))
        library_jobs.live_set(ctx.job_id, {"errori": 0})
        if lavoro:
            log_message("info", "qualita", f"Quality: {len(lavoro)} books to measure in '{library}'")
        errori = 0
        for fatti, (book_id, percorso) in enumerate(lavoro):
            passo.checkpoint(fatti, heavy=True)
            risultato, errore = analizza_file(percorso)
            try:
                _salva(db, book_id, percorso, risultato, errore)
                db.commit()
            except Exception as e:
                db.rollback()
                log_message("error", "qualita", f"Quality not saved for book {book_id}: {e}")
            if errore:
                errori += 1
                library_jobs.live_update(ctx.job_id, lambda s: s.update(errori=errori))
        passo.done(len(lavoro))
        if lavoro:
            log_message("info", "qualita", f"Quality: finished '{library}'")
        return {"library": library, "measured": len(lavoro), "errors": errori}
    finally:
        db.close()


def active_job(library: str):
    """Il lavoro `library.analyze_quality` di questa biblioteca ancora in
    coda o in corso (il piu' vecchio), o None."""
    library_id = library_jobs.library_id_of(library)
    gia = [j for j in library_jobs.find_jobs(library_jobs.LIBRARY_QUALITY, jobs.ACTIVE, library_id,
                                             newest_first=False)
           if _cartella(j) == library]
    return gia[0] if gia else None


def accoda_lavoro(library: str, forza: bool = False, *, trigger_source: str = "api",
                  user_id=None) -> Optional[int]:
    """
    Mette una biblioteca in coda: un lavoro `library.analyze_quality` nella
    coda unica, e ne torna l'id. Torna None se e' spenta per quella
    biblioteca, o se un lavoro per lei e' gia' in coda o in corso.

    `forza` serve al pulsante «Analizza tutto»: riscrive anche le righe
    buone, perche' chi preme quel pulsante lo fa proprio quando non si fida
    di quello che c'e'.
    """
    db = database.SessionLocal()
    try:
        if not app_settings.is_qualita_enabled(db, library):
            return None
        if forza:
            db.query(models.QualitaLibro).filter(
                models.QualitaLibro.book_id.in_(libri_della_biblioteca(library))
            ).delete(synchronize_session=False)
            db.commit()
        library_id = library_jobs.library_id_of(library, db)
    finally:
        db.close()
    if active_job(library) is not None:
        return None
    automatico = trigger_source in jobs.AUTOMATIC_SOURCES
    return jobs.enqueue(
        library_jobs.LIBRARY_QUALITY, {"library": library}, library_id=library_id,
        resource_lock=f"library:{library_id or library}:quality",
        dedupe_key=f"library:{library_id or library}:quality",
        priority=library_jobs.PRIORITY_MAINTENANCE if automatico else library_jobs.PRIORITY_USER,
        trigger_source=trigger_source, user_id=user_id,
    )


def accoda(library: str, forza: bool = False, *, trigger_source: str = "api", user_id=None) -> bool:
    """Come `accoda_lavoro`, per chi vuole solo sapere se e' partito."""
    return accoda_lavoro(library, forza, trigger_source=trigger_source, user_id=user_id) is not None


def riepilogo(db, library: str) -> dict:
    """
    I conti della qualita' di una biblioteca, comuni a
    `/api/kolibre/qualita/status` e a `/api/v1/libraries/{slug}/quality/status`:
    `analizzati` (misurati senza errori), `totale` (gli EPUB della
    biblioteca; se la biblioteca non si legge, le righe misurate),
    `non_pronti`, `errori`, `da_rifare` (misurati con una versione vecchia).
    """
    righe = db.query(models.QualitaLibro).filter(
        models.QualitaLibro.book_id.in_(libri_della_biblioteca(library))).all()
    try:
        lib = CalibreLibrary(config.library_path(library))
        # `formats` e' una lista di stringhe, vedi `_lavoro`.
        totale = sum(1 for b in lib.list_books()
                     if any((f or "").upper() == FORMATO for f in (b.get("formats") or [])))
    except Exception:
        totale = len(righe)
    return {
        "analizzati": sum(1 for r in righe if r.stato == "ok"),
        "totale": totale,
        "non_pronti": sum(1 for r in righe if r.pronto is False),
        "errori": sum(1 for r in righe if r.stato != "ok"),
        "da_rifare": sum(1 for r in righe if r.versione != VERSIONE),
    }


def righe_della_tabella(db, library: str) -> list:
    """
    Le righe della tabella della qualita' di una biblioteca (la tabella di
    «Interventi»), non ordinate ne' tagliate: comuni a
    `/api/kolibre/qualita/libri` e a `/api/v1/libraries/{slug}/quality/books`.
    I titoli e gli autori vengono dal catalogo, i punteggi da qui: un libro
    cancellato sparisce dalla tabella anche se la sua riga esiste ancora.
    Solleva se la biblioteca non si legge.
    """
    righe = db.query(models.QualitaLibro).filter(
        models.QualitaLibro.book_id.in_(libri_della_biblioteca(library))).all()
    libri = {b["id"]: b for b in CalibreLibrary(config.library_path(library)).list_books()}
    fuori = []
    for r in righe:
        libro = libri.get(r.book_id)
        if not libro:
            continue
        dati = {}
        if r.risultato:
            try:
                dati = json.loads(r.risultato)
            except ValueError:
                dati = {}
        fuori.append({
            "id": r.book_id,
            "title": libro.get("title") or "",
            "author": libro.get("author"),
            "stato": r.stato,
            "punteggio": r.punteggio,
            "pronto": r.pronto,
            "dimensioni": dati.get("dimensioni") or {},
            "difetti": len(dati.get("difetti") or []),
            "errore": r.errore,
        })
    return fuori


def accoda_tutte() -> int:
    """All'avvio del server: ogni biblioteca accesa va in coda da sola, come
    lavoro della coda unica. Una biblioteca il cui lavoro e' rimasto a meta'
    dall'ultimo arresto e' gia' tornata in coda (services/jobs.py, `recover`)
    e non si raddoppia."""
    db = database.SessionLocal()
    try:
        cartelle = [b.folder_name for b in db.query(models.LiveLibrary).all()]
    finally:
        db.close()
    return sum(1 for c in cartelle if accoda(c, trigger_source="schedule"))


def misura_libro(book_id: int, percorso: str) -> None:
    """
    La misura di UN libro appena importato, subito: la esegue il lavoro
    `book.analyze_quality` della coda unica (services/ingest_jobs.py; fino
    alla tappa 1a era un thread suo).

    Serve quando il travaso dall'ingest fallisce, cioe' quando il file nella
    biblioteca non e' piu' quello misurato in ingest. Senza, il libro
    resterebbe senza punteggio fino al prossimo giro della coda.
    """
    db = database.SessionLocal()
    try:
        risultato, errore = analizza_file(percorso)
        _salva(db, book_id, percorso, risultato, errore)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# ── i file in ingest ─────────────────────────────────────────────────────

def misura_ingest(item_id: int) -> None:
    """
    La qualita' di un file appena messo in lista per l'importazione, subito.

    Il punto di questo numero e' scegliere fra due versioni dello stesso
    libro *prima* di importarlo: deve essere gia' li' quando guardi. Lo
    chiama il lavoro `ingest.analyze_item` (services/ingest_jobs.py), che
    misura anche le pagine; fino alla tappa 1a era un thread per file.
    """
    db = database.SessionLocal()
    try:
        item = db.query(models.IngestedBook).filter(models.IngestedBook.id == item_id).first()
        if not item or (item.file_format or "").upper() != FORMATO:
            return
        if not os.path.isfile(item.file_path):
            return
        risultato, errore = analizza_file(item.file_path)
        if risultato is None:
            risultato = {"versione": VERSIONE, "leggibile": False, "pronto": False,
                         "si_sistema_da_solo": False, "punteggio": 0, "dimensioni": {},
                         "misure": {}, "difetti": [], "errore_analisi": errore}
        item.qualita_punteggio = risultato.get("punteggio")
        item.qualita_json = json.dumps(risultato, ensure_ascii=False)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def travasa_da_ingest(db, item, book_id: int, percorso: str) -> bool:
    """
    All'importazione: il risultato gia' calcolato sul file in ingest diventa
    la riga della biblioteca, se il file e' lo stesso.

    Il confronto e' sulla dimensione: il percorso cambia (il file si sposta
    dentro la biblioteca) e la data di modifica pure, quindi l'impronta non
    serve a niente qui. Se Kolibre riscrive l'EPUB per metterci il conteggio
    delle pagine la dimensione cambia, e allora non si travasa: il libro
    finisce in coda come tutti gli altri, che e' la risposta giusta.
    """
    if not item or not item.qualita_json:
        return False
    try:
        risultato = json.loads(item.qualita_json)
    except ValueError:
        return False
    if risultato.get("versione") != VERSIONE:
        return False
    try:
        byte, mtime = impronta(percorso)
    except OSError:
        return False
    if item.file_size_bytes is not None and byte != item.file_size_bytes:
        return False
    _salva(db, book_id, percorso, risultato, None)
    return True
