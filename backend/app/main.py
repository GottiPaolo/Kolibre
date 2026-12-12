import asyncio
import logging
import os
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from . import schemas_risposte, config, models, database, auth, migrations
from .logging_utils import log_message
from .calibre.connection import LibraryMissingError
from .calibre.write_queue import WRITER, replay_pending_writes
from .services.watcher import start_watcher, stop_watcher
from .services import (author_stats_service, device_conflicts, epub_aligner, file_rewrites, identita_durevole,
                       ingest_folders, qualita_job)
from .services import link_condivisibile
from .api import auth as auth_router
from .api import users as users_router
from .api import libraries as libraries_router
from .api import ingest as ingest_router
from .api import books as books_router
from .api import book_trash as book_trash_router
from .api import interventions as interventions_router
from .api import custom_columns as custom_columns_router
from .api import libraries_v1 as libraries_v1_router
from .api import entities as entities_router
from .api import authors as authors_router
from .api import devices as devices_router
from .api import device_sync_v1_session as device_sync_v1_session_router
from .api import device_sync_v1_keys as device_sync_v1_keys_router
from .api import annotations as annotations_router
from .api import link as link_router
from .api import appunti as appunti_router
from .api import tools as tools_router
from .api import settings as settings_router
from .api import fulltext as fulltext_router
from .api import qualita as qualita_router
from .api import library_transfer as library_transfer_router
from .api import stats as stats_router
from .api import opds as opds_router
from .api import dictionaries as dictionaries_router
from .api import vocabulary as vocabulary_router
from .api import accoppiamento as accoppiamento_router
from .api import jobs as jobs_router
from .api import books_v1 as books_v1_router
from .api import books_v1_actions as books_v1_actions_router
from .api import ingest_v1 as ingest_v1_router
from .api import libraries_v1_jobs as libraries_v1_jobs_router
from .api import settings_v1 as settings_v1_router
from .api import placements_v1 as placements_v1_router
from .api import system_v1 as system_v1_router
from .api import plugins_v1 as plugins_v1_router
from .api import users_v1 as users_v1_router
from .api import auth_v1 as auth_v1_router
from .api import authors_v1 as authors_v1_router
from .api import entities_v1 as entities_v1_router
from .api import highlights_v1 as highlights_v1_router
from .api import vault_notes_v1 as vault_notes_v1_router
from .api import links_v1 as links_v1_router
from .api import stats_v1 as stats_v1_router
from .api import dictionaries_v1 as dictionaries_v1_router
from .api import vocabulary_v1 as vocabulary_v1_router
from .api import interventions_v1 as interventions_v1_router
from .api import devices_v1 as devices_v1_router
from .api import device_sync_v1 as device_sync_v1_router
from .api import v1_common

# pypdf logga un avviso per OGNI font CFF Type1 che incontra senza fontTools
# installato ("fontTools is required to fully parse the encoding…"). È
# innocuo — il testo viene estratto lo stesso — ma si ripete per ogni pagina
# di ogni PDF: una riindicizzazione full-text di una libreria vera ne ha
# prodotte migliaia, seppellendo i log del backend e facendolo sembrare
# impazzito (riscontrato in uso). Gli errori veri di pypdf restano visibili.
logging.getLogger("pypdf").setLevel(logging.ERROR)


def _proprietari_all_avvio(db) -> None:
    """
    All'accensione: chi e' il fondatore, e di chi sono le biblioteche senza
    proprietario. Idempotente, gira a ogni avvio.

    **Che cosa NON fa piu' (01/12/2026, R3 del report sul modello dei
    dati).** Fino a oggi questo blocco dava anche, a ogni utente diverso dal
    fondatore e su ogni biblioteca dove non aveva una riga di permesso, un
    permesso con modifica. Era la migrazione del giorno in cui sono nati i
    permessi (7/11): «nessuno deve perdere l'accesso a qualcosa che ieri
    vedeva». Ma girava a OGNI avvio, e «nessuna riga» vuol dire anche «accesso
    revocato» (la revoca cancella la riga) e «biblioteca nata dopo»: un
    accesso tolto tornava, con la modifica, al riavvio dopo, e ogni
    biblioteca nuova diventava modificabile da tutti. Sul server e' successo
    quattro volte (8/11 due, 23/11, 26/11 con cinque permessi). L'unico
    impianto che aveva permessi da conservare ha gia' fatto quel passaggio;
    uno nuovo non ne ha. I permessi nuovi si danno solo a mano.
    """
    if db.query(models.User).count() == 0:
        return
    fondatore = db.query(models.User).filter(models.User.is_founder.is_(True)).first()
    if not fondatore:
        fondatore = (
            db.query(models.User).filter(models.User.is_admin.is_(True))
            .order_by(models.User.id).first()
            or db.query(models.User).order_by(models.User.id).first()
        )
        fondatore.is_founder = True
        log_message("info", "auth", f"Founder of this installation: '{fondatore.username}'.")
    # I permessi d'account del fondatore sono formali: is_founder gli fa
    # passare ogni controllo comunque. Si scrivono lo stesso perche'
    # l'interfaccia mostra le caselle, e un fondatore con tutte le caselle
    # vuote che pero' puo' fare tutto e' una schermata che mente.
    for campo in ("can_create_libraries", "can_create_users", "can_manage_permissions",
                  "can_register_devices", "can_edit_authors"):
        setattr(fondatore, campo, True)

    # anche-nel-cestino: chi ripristina una biblioteca nel cestino e' il suo proprietario (o il fondatore)
    senza_proprietario = db.query(models.Library).filter(models.Library.owner_id.is_(None)).all()
    for biblioteca in senza_proprietario:
        biblioteca.owner_id = fondatore.id
    if senza_proprietario:
        log_message(
            "info", "auth",
            f"{len(senza_proprietario)} libraries assigned to '{fondatore.username}'.",
        )
    db.commit()


# La coda di scrittura di metadata.db (CalibreWriteQueue), con le sue
# scritture «in sospeso» riprovate ogni minuto, non c'e' piu' dalla tappa 1c
# del piano API: le scritture sul catalogo si fanno subito
# (calibre/write_queue.CatalogWriter). Quelle rimaste dalla coda di prima si
# riprovano una volta all'avvio (`replay_pending_writes`, in lifespan).


# I tre cicli periodici che stavano qui (le statistiche e il cestino dei
# libri una volta al giorno, le posizioni delle note ogni cinque minuti) dalla
# tappa 1b del piano API sono lavori della coda unica, messi in coda dal
# pianificatore di services/system_jobs.py: `system.daily_maintenance` e
# `system.backfill_highlight_positions`. La cadenza e' la stessa (subito
# all'avvio, poi ogni 24 ore e ogni 5 minuti); il lavoro lo fanno i
# lavoratori della coda, quindi si vede in /api/v1/jobs e ha uno storico.


def _cartelle_riservate_all_avvio() -> None:
    """Le biblioteche la cui cartella e' un nome riservato del sito (D10,
    piano 8.6): una versione nuova puo' aggiungere una pagina col nome di
    una biblioteca che c'era gia'. Si dice nel registro; la pagina degli
    interventi le mostra (GET /interventions/reserved-library-folders)."""
    db = database.SessionLocal()
    try:
        for r in link_condivisibile.biblioteche_con_nome_riservato(db):
            log_message(
                "warning", "libraries",
                f"Library '{r['name']}' has a reserved folder name '{r['folder_name']}': a page of the "
                "site has the same address. Rename the library folder (see the Interventions page).")
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_directories()
    models.Base.metadata.create_all(bind=database.engine)
    # Le migrazioni dello schema vivono nel registro numerato di
    # app/migrations.py (revisione critica del 19/11/2026, punto A4). Due
    # cambi rispetto ai tre try che stavano qui:
    #   - a regime, con la versione gia' al corrente, l'avvio legge UN
    #     numero invece di rifare ~40 PRAGMA table_info e una ventina di
    #     CREATE INDEX IF NOT EXISTS che non hanno niente da fare;
    #   - niente try: una migrazione che fallisce ferma l'avvio, invece di
    #     lasciar partire il server su uno schema a meta' che risponde 500
    #     su rotte a caso. Il registro logga quale voce e' caduta e riparte
    #     da li' al prossimo avvio — il perche' per esteso sta nel docstring
    #     del modulo.
    migrations.apply_pending()
    # Le RIPARAZIONI qui sotto invece non sono migrazioni: sono idempotenti,
    # girano a ogni avvio, e ognuna sta nel suo try — la regola imparata due
    # volte: la prima che fallisce non deve far saltare le altre, e il
    # server puo' partire senza di loro perche' non toccano lo schema.
    # Da' un nome durevole alle note che non ce l'hanno. Gira per intero una
    # volta sola — su un database che esisteva prima della colonna — e dopo
    # non trova mai niente da fare. Un `try` suo per la stessa ragione delle
    # altre: se fallisce, il server parte e le note restano senza nome, cosa
    # che si vede subito perche' i link non si generano.
    try:
        db_nomi = database.SessionLocal()
        try:
            quante = identita_durevole.assegna_mancanti(db_nomi)
            if quante:
                log_message("info", "system", f"Durable identity assigned to {quante} notes.")
        finally:
            db_nomi.close()
    except Exception as exc:
        log_message("error", "system", f"Assigning durable ids failed (the server starts anyway): {exc}")
    log_message("info", "system", "Server startup and database validation.")

    db = database.SessionLocal()
    try:
        if db.query(models.User).count() == 0:
            # Si sovrascrivono con ADMIN_USERNAME/ADMIN_PASSWORD (vedi
            # .env.example). Questo blocco gira solo su un database senza
            # nemmeno un utente: su un impianto gia' avviato non tocca niente.
            admin_username = os.environ.get("ADMIN_USERNAME", "admin")
            admin_password = os.environ.get("ADMIN_PASSWORD", "admin")
            db.add(models.User(
                username=admin_username,
                hashed_password=auth.get_password_hash(admin_password),
                fullname=admin_username,
                is_admin=True,
            ))
            db.commit()
            log_message("info", "auth", f"Default administrator user '{admin_username}' seeded.")

        _proprietari_all_avvio(db)

        # Rete di sicurezza per il controllo `is_admin`, che da oggi chiude
        # davvero la cancellazione di una biblioteca (api/libraries.py).
        #
        # Il flag esiste sul modello da sempre e non lo leggeva nessuno: un
        # impianto avviato prima di questa riga puo' quindi avere utenti
        # tutti a is_admin=False senza che se ne sia mai accorto nessuno —
        # e in quel caso il controllo nuovo non proteggerebbe niente, chiuderebbe
        # fuori l'unica persona che c'e'. Se non esiste NESSUN amministratore,
        # il primo utente registrato lo diventa.
        #
        # Idempotente e conservativa: con un amministratore gia' presente non
        # fa niente, e non toglie mai il flag a nessuno.
        if db.query(models.User).count() > 0 and not db.query(models.User).filter(
            models.User.is_admin.is_(True)
        ).first():
            primo = db.query(models.User).order_by(models.User.id).first()
            primo.is_admin = True
            db.commit()
            log_message(
                "warning", "auth",
                f"No administrator found: promoted the first user '{primo.username}'.",
            )
    finally:
        db.close()

    # Le sottocartelle di ingest per utente (21/11/2026): una per ogni
    # utente esistente, create qui cosi' il primo avvio dopo il deploy le fa
    # nascere da solo — nessun passo a mano. Idempotente (una cartella che
    # c'e' gia', anche con uno username vecchio nel nome, si riusa); una
    # RIPARAZIONE e non una migrazione, quindi nel suo try: senza cartelle
    # il server funziona lo stesso, i file si vedono e basta metterli nella
    # radice come ieri.
    try:
        db_cartelle = database.SessionLocal()
        try:
            ingest_folders.ensure_all_user_folders(db_cartelle)
        finally:
            db_cartelle.close()
    except Exception as exc:
        log_message("error", "ingest", f"Creating the per-user ingest folders failed (the server starts anyway): {exc}")

    # Populate the per-author "Pagine" total cache once at startup (see
    # models.AuthorPagesCache's own docstring) — otherwise a fresh deploy
    # would show every author at 0 pages until the first book add/remove
    # happened to refresh it (or the next GET /authors finds it dirty).
    # Explicitly caught here, unlike the mutation call sites (which use
    # safe_mark_author_pages_dirty): a failure in this one-time startup
    # convenience call must never take down the whole backend — see the
    # 2026-08-18 incident where a stale reference to a since-renamed
    # function crashed every startup and failed the healthcheck.
    db = database.SessionLocal()
    try:
        author_stats_service.refresh_author_pages_cache(db)
    except Exception as e:
        log_message("warning", "authors", f"Initial fill of the author-pages cache failed: {e}")
    finally:
        db.close()

    # No library is ever auto-created, on a fresh install or otherwise: the
    # server works fine with zero libraries, and the first one is whatever
    # the user names it via "Aggiungi Libreria" — no privileged folder name.

    # Lo scrittore del catalogo (tappa 1c del piano API): niente coda,
    # le scritture si fanno subito. Prima di tutto il resto, le scritture
    # rimaste in sospeso dalla coda di prima: il giorno del deploy niente si
    # perde fra la coda vecchia e lo scrittore nuovo. Un `try` suo: se non
    # riesce, le righe restano e si riprovano al prossimo avvio.
    write_queue = WRITER
    app.state.write_queue = write_queue
    try:
        rimaste = replay_pending_writes()
        if rimaste["replayed"] or rimaste["failed"]:
            log_message("warning" if rimaste["failed"] else "info", "system",
                        f"Writes left by the old write queue: {rimaste['replayed']} applied, "
                        f"{rimaste['failed']} still failing (kept, retried at next start)")
    except Exception as exc:
        log_message("error", "system", f"Replaying the old pending writes failed: {exc}")
    try:
        _cartelle_riservate_all_avvio()
    except Exception as exc:
        log_message("warning", "libraries", f"Checking reserved library folder names failed: {exc}")

    # La coda unica dei lavori (services/jobs.py, tappa 1a del piano API):
    # prima la ripresa di quelli rimasti a meta' dall'ultimo arresto, poi i
    # lavoratori. Prima del watcher, che ci mette i file nuovi. Un `try` suo: senza
    # coda il server parte lo stesso, e i lavori aspettano il prossimo avvio.
    try:
        from .services import jobs as coda_dei_lavori
        coda_dei_lavori.start()
    except Exception as exc:
        log_message("error", "jobs", f"The job queue did not start (the server starts anyway): {exc}")
    # I lavori di sistema (services/system_jobs.py): il ricalcolo dopo
    # l'importazione di una biblioteca scrive metadata.db attraverso la coda
    # di scrittura, che vive in questo ciclo asyncio; e il pianificatore,
    # che mette in coda la manutenzione del giorno e il giro delle posizioni
    # delle note. Un `try` suo: senza, il server parte lo stesso.
    try:
        from .services import system_jobs
        system_jobs.install(write_queue, asyncio.get_running_loop())
        system_jobs.start_scheduler()
    except Exception as exc:
        log_message("error", "jobs", f"The job scheduler did not start (the server starts anyway): {exc}")

    start_watcher()

    # L'allineamento dei metadati negli EPUB (services/epub_aligner.py):
    # l'osservatore della coda di scrittura accoda i libri da riallineare e
    # il lavoratore li riscrive in sottofondo; al primo giro smaltisce le
    # righe rimaste da prima del riavvio. Un `try` suo: se non parte, il
    # server parte lo stesso e i file restano come sono.
    try:
        epub_aligner.install(write_queue, asyncio.get_running_loop())
    except Exception as exc:
        log_message("error", "metadata", f"The EPUB alignment worker did not start (the server starts anyway): {exc}")
    # Ogni file riscritto (metadati o indice) riapre il controllo dei
    # conflitti con i lettori per quel libro: services/device_conflicts.py.
    # La registrazione e' idempotente: un lifespan che riparte non la raddoppia.
    file_rewrites.register_rewrite_listener(device_conflicts.rewrite_listener)
    # Le copie degli originali fatte dal comando di allineamento
    # (align_libraries.py) vanno tolte a mano: finche' ce n'e' una vecchia,
    # una riga di avviso a ogni avvio. Solo una riga: niente si blocca.
    # In un thread (04/12/2026): misura le cartelle delle copie, migliaia di
    # file su un disco che al primo avvio non ha niente in cache, e
    # nell'avvio bloccava l'apertura della porta.
    def _avvisa_delle_copie_vecchie():
        try:
            from . import align_libraries
            align_libraries.warn_about_stale_backups()
        except Exception as exc:
            log_message("warning", "metadata", f"Checking for old EPUB backups failed: {exc}")
    threading.Thread(target=_avvisa_delle_copie_vecchie, daemon=True, name="copie-vecchie").start()

    # La qualita' degli EPUB: ogni biblioteca accesa va in coda da sola.
    # Non e' un lavoro che si chiede, e' uno che si trova fatto — e la coda
    # sa gia' saltare tutto quello che non e' cambiato, quindi al secondo
    # avvio non costa niente. Un `try` suo come le altre migrazioni: se
    # questo non parte, il server parte lo stesso e i punteggi restano
    # quelli di ieri.
    try:
        quante = qualita_job.accoda_tutte()
        if quante:
            log_message("info", "qualita", f"EPUB quality: {quante} libraries queued.")
    except Exception as exc:
        log_message("error", "qualita", f"The quality queue did not start (the server starts anyway): {exc}")

    yield

    stop_watcher()
    try:
        from .services import system_jobs
        system_jobs.stop_scheduler()
    except Exception as exc:
        log_message("warning", "jobs", f"Stopping the job scheduler failed: {exc}")
    try:
        from .services import jobs as coda_dei_lavori
        coda_dei_lavori.stop()
    except Exception as exc:
        log_message("warning", "jobs", f"Stopping the job queue failed: {exc}")
    await write_queue.stop()


app = FastAPI(title="Kolibre Digital Library Server API", version="2.0", lifespan=lifespan)

# allow_origins=["*"] insieme ad allow_credentials=True era la seconda meta'
# del problema di autenticazione: qualunque sito aperto nel browser poteva
# parlare con questo server e leggerne le risposte. Ora la porta e' aperta
# solo a chi sta in casa — localhost, rete privata (RFC1918), nomi .local —
# su qualsiasi porta, perche' quella cambia fra dev (5173) e produzione
# (FRONTEND_PORT). Un'origine diversa si dichiara esplicitamente con
# CORS_ORIGINS="https://x,https://y" nel .env.
_CORS_ORIGINS = [o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()]
_PRIVATE_ORIGIN_REGEX = (
    r"^https?://("
    r"localhost|127\.0\.0\.1|\[::1\]|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|"
    r"[A-Za-z0-9-]+\.local"
    r")(:\d+)?$"
)
# L'elenco libri di una libreria da 1.200 titoli e' ~1,4 MB di JSON che il
# backend produce in 7 ms e poi manda per intero sul filo. Compresso sono
# 76 KB, al costo di 6 ms di CPU: su telefono e su Wi-Fi lento e' la
# differenza che si sente. minimum_size evita di comprimere le risposte
# piccole, dove l'overhead non ripaga. Registrato PRIMA del CORS perche' in
# Starlette i middleware si eseguono nell'ordine inverso di aggiunta: cosi'
# il CORS resta il piu' esterno e gli header arrivano anche sugli errori.
app.add_middleware(GZipMiddleware, minimum_size=1000)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_origin_regex=None if _CORS_ORIGINS else _PRIVATE_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Che cosa sei, e con chi puoi parlare ──
#
# **Il numero di versione dell'API, e perche' non e' la versione del
# server.** Sono due cose diverse e vanno tenute separate: `version` dice
# QUALE DEPLOY sta girando (cambia a ogni rilascio, anche per una correzione
# che non tocca nessuna rotta), `api` dice QUALE CONTRATTO parla — cambia
# solo quando una rotta cambia in modo che un client scritto prima non
# funzioni piu'. Un client deve guardare `api`: legarsi a `version` vorrebbe
# dire rifiutare un server perfettamente compatibile perche' ha un numero
# diverso.
#
# **Si alza quando si rompe qualcosa, non quando si aggiunge.** Aggiungere
# una rotta o un campo non rompe nessuno: un client che non lo conosce lo
# ignora. Togliere un campo, rinominarlo, cambiarne il tipo o il significato
# invece si': quello e' il momento di alzare questo numero, e di alzare anche
# CLIENT_MINIMO.
#
# **Da 1 a 2 il 17/11/2026, e il motivo NON e' quello che si vede nel commit
# in cui questo numero si muove.** E' la rotta dell'accoppiamento: il 16/11 un
# programma chiedeva di entrare con `POST /api/pairing/requests` e ritirava il
# token con `GET /api/pairing/requests/{ticket}`; il 17 quelle due rotte, piu'
# l'elenco e le due di conferma, sono state **togliere** (l'invito parte dal
# server, vedi `api/accoppiamento.py`). Togliere rotte e' esattamente il caso
# che questo numero esiste per annunciare: un client scritto contro l'1 non
# funziona piu', e l'unico modo che ha di saperlo prima di provare e' leggere
# qui.
#
# **Doveva muoversi in quel commit e non si e' mosso**: l'ho dimenticato, e me
# ne sono accorto cercando dove fosse la «VERSION» da alzare per il giro dei
# log. I log non c'entrano — non cambiano nessun contratto — ma il numero e'
# questo e andava a 2 comunque.
API = 2

# **La versione minima di client che questo server accetta di servire.** Non
# e' un controllo che il server fa — e' un'informazione che da', e che il
# client usa per dire a chi lo usa «il tuo server e' troppo vecchio per
# questa versione, aggiornalo» invece di rompersi in un modo che nessuno sa
# spiegare. Resta a 0.0.0 finche' un client esiste: un numero piu' alto
# oggi rifiuterebbe un client che non c'e'.
CLIENT_MINIMO = "0.0.0"


def _commit_in_esecuzione():
    """Il commit da cui gira questo server, o `None` se non si sa.

    **Tre strade, in ordine, e `None` come ultima risposta.** Prima
    KOLIBRE_COMMIT dall'ambiente, che e' come lo scrive il build. Poi, se
    c'e' un `.git` accanto al codice (cioe' in sviluppo), si legge il
    riferimento a mano — **senza chiamare `git`**, che in un container non
    c'e' e lanciare un processo per quattro byte e' lavoro sproporzionato.

    **`None` e non `"unknown"`.** Una stringa scritta a mano un client non
    la puo' distinguere da un commit vero: proverebbe a confrontarla, a
    mostrarla, a mandarla in un rapporto. `None` e' l'unica risposta che
    dice «non lo so» in un modo che non si confonde con un dato.
    """
    dall_ambiente = (os.environ.get("KOLIBRE_COMMIT") or "").strip()
    if dall_ambiente:
        return dall_ambiente
    try:
        radice = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        testa = os.path.join(radice, ".git", "HEAD")
        with open(testa, "r", encoding="utf-8") as f:
            contenuto = f.read().strip()
        if contenuto.startswith("ref: "):
            riferimento = contenuto[5:].strip()
            with open(os.path.join(radice, ".git", riferimento), "r", encoding="utf-8") as f:
                contenuto = f.read().strip()
        return contenuto[:40] or None
    except OSError:
        return None


@app.get(
    "/api/kolibre/version",
    responses={200: {"model": schemas_risposte.VersioneDelServer}},
)
def get_version():
    """
    Chi sei, che contratto parli, e da quale commit giri.

    **Nessuna autenticazione, apposta** — e dal 16/11/2026 e' una ragione in
    piu' che prima: oltre a poter controllare con un curl se il server e'
    allineato all'ultimo tag, questa e' la prima domanda che fa un client che
    NON HA ANCORA un account. Dietro l'autenticazione sarebbe inutile
    proprio nel momento in cui serve.

    **Perche' non e' una rotta nuova chiamata `/api/version`.** Perche'
    questa c'era gia', ed e' quella che il frontend web interroga
    (`components/ConnectionStatus.tsx`). Due indirizzi che rispondono «chi
    sei» sono il modo di farli divergere: uno viene aggiornato e l'altro no,
    e chi legge quello sbagliato crede a una versione che non gira.

    `version` arriva da KOLIBRE_VERSION, che si scrive in .env prima del
    build (la propria automazione di deploy lo ricava da `git describe`); se
    non c'e', risponde "dev". Vedi `API` e `CLIENT_MINIMO` per la differenza
    fra la versione del deploy e quella del contratto.
    """
    return {
        "version": os.environ.get("KOLIBRE_VERSION", "dev"),
        "commit": _commit_in_esecuzione(),
        "api": API,
        "client_minimo": CLIENT_MINIMO,
    }


@app.exception_handler(LibraryMissingError)
async def _library_missing_handler(request: Request, exc: LibraryMissingError):
    # Una biblioteca che non esiste non si crea piu' da sola: si dice che non
    # c'e'. Prima aprirla la faceva NASCERE, vuota e senza che niente lo
    # segnalasse — e' cosi' che su un impianto reale e' ricomparsa una
    # biblioteca fantasma, due mesi dopo averla cancellata.
    #
    # Si logga perche' il nome sbagliato interessa: quasi sempre e' un nome
    # VISUALIZZATO usato al posto del nome cartella, e sapere da quale
    # richiesta arriva e' l'unico modo per trovare il chiamante che sbaglia.
    log_message("warning", "libraries", f"Requested a library that does not exist: {exc}")
    # Sotto /api/v1 la stessa risposta va nella busta degli errori
    # (api/v1_common.py); fuori resta com'era, perche' la leggono i client.
    if v1_common.is_v1(request):
        return v1_common.envelope(404, "library_not_found", "This library does not exist.")
    return JSONResponse(status_code=404, content={"detail": "This library does not exist."})


# La busta degli errori di /api/v1 (tappa 2 del piano API): i gestori di
# ApiError, HTTPException, della validazione e dell'errore non previsto.
# Ognuno guarda il percorso: dentro /api/v1 scrive la busta, fuori chiama il
# gestore che rispondeva prima (quello di FastAPI, o il testo di Starlette per
# il 500), cosi' le rotte vecchie rispondono esattamente come prima.
v1_common.register_error_handlers(app)

# Autenticazione applicata QUI, al livello di include, e non endpoint per
# endpoint: e' l'unico punto del progetto da cui si legge in un colpo solo
# chi e' protetto e chi no. Prima era il contrario — la dipendenza andava
# messa a mano su ogni funzione, e ~95 endpoint non ce l'avevano, fra cui
# DELETE /books/{id} e DELETE /libraries/{name}: con il CORS aperto a "*",
# una qualunque pagina web aperta nel browser poteva cancellare una
# libreria intera senza sapere nulla di questo server.
#
# get_current_user_flexible (non get_current_user) perche' accetta anche
# ?token= in query: i download aperti con window.open e i file caricati dal
# web reader non possono allegare un header Authorization.
_AUTH = [Depends(auth.get_current_user_flexible)]

app.include_router(auth_router.router)                                    # POST /token: e' il login stesso
app.include_router(users_router.router, dependencies=_AUTH)
app.include_router(libraries_router.router, dependencies=_AUTH)
app.include_router(ingest_router.router, dependencies=_AUTH)
# Il cestino dei libri PRIMA delle rotte dei libri: `/books/{id}` prenderebbe
# `/books/trash` e risponderebbe 422 (api/book_trash.py).
app.include_router(book_trash_router.router, dependencies=_AUTH)
app.include_router(books_router.router, dependencies=_AUTH)
app.include_router(custom_columns_router.router, dependencies=_AUTH)
app.include_router(entities_router.router, dependencies=_AUTH)
app.include_router(authors_router.router, dependencies=_AUTH)
# device_token_router PRIMA di devices_router.router: condividono il prefisso
# /api/devices, e router ha rotte con parametro (/{device_id}) che
# cattureranno /me se registrate per prime — con l'unico effetto visibile di
# un 401 al plugin, difficilissimo da ricondurre all'ordine di include.
app.include_router(devices_router.device_token_router)                    # token di dispositivo, non JWT utente
app.include_router(devices_router.router, dependencies=_AUTH)
app.include_router(devices_router.sync_router)                            # idem, sotto /api/kolibre/devices
app.include_router(device_sync_v1_session_router.router)               # la sessione del lettore in v1 (token di dispositivo)
app.include_router(device_sync_v1_keys_router.router)                  # la conversione delle chiavi del lettore (strada A)
app.include_router(annotations_router.router, dependencies=_AUTH)
app.include_router(link_router.router, dependencies=_AUTH)
app.include_router(appunti_router.router, dependencies=_AUTH)
app.include_router(tools_router.router, dependencies=_AUTH)
app.include_router(settings_router.router, dependencies=_AUTH)
app.include_router(fulltext_router.router, dependencies=_AUTH)
app.include_router(qualita_router.router, dependencies=_AUTH)
app.include_router(library_transfer_router.router, dependencies=_AUTH)
app.include_router(stats_router.router, dependencies=_AUTH)
app.include_router(interventions_router.router, dependencies=_AUTH)
app.include_router(dictionaries_router.router, dependencies=_AUTH)
app.include_router(vocabulary_router.router, dependencies=_AUTH)
app.include_router(jobs_router.router, dependencies=_AUTH)              # la coda dei lavori, /api/v1/jobs
app.include_router(books_v1_actions_router.router, dependencies=_AUTH)  # le azioni sui libri, prima di /{book_id}
app.include_router(books_v1_actions_router.device_or_user_router)    # copertina e file: persona O lettore (tappa 4)
app.include_router(books_v1_router.router, dependencies=_AUTH)          # l'elenco dei libri, /api/v1/books
app.include_router(books_v1_router.trash_router, dependencies=_AUTH)    # il cestino dei libri, /api/v1/books/trash
app.include_router(libraries_v1_router.router, dependencies=_AUTH)      # le biblioteche, /api/v1/libraries
app.include_router(ingest_v1_router.router, dependencies=_AUTH)         # la sala d'attesa, /api/v1/ingest
app.include_router(libraries_v1_jobs_router.router, dependencies=_AUTH)  # qualita', ricerca nel testo, manutenzione, importazione
app.include_router(settings_v1_router.router, dependencies=_AUTH)       # le impostazioni, /api/v1/settings
app.include_router(placements_v1_router.router, dependencies=_AUTH)     # note e letture al posto giusto, /api/v1/books/{id}/placements
app.include_router(system_v1_router.router, dependencies=_AUTH)        # il registro del server, /api/v1/system/logs
app.include_router(plugins_v1_router.router, dependencies=_AUTH)       # scaricare i plugin, /api/v1/plugins/*/package
app.include_router(accoppiamento_router.router, dependencies=_AUTH)  # chi crea gli inviti
app.include_router(users_v1_router.router, dependencies=_AUTH)         # le persone e i loro token, /api/v1/users
app.include_router(auth_v1_router.router, dependencies=_AUTH)          # gli inviti, /api/v1/pairing/invites
app.include_router(authors_v1_router.router, dependencies=_AUTH)       # gli autori per id, /api/v1/authors
app.include_router(entities_v1_router.router, dependencies=_AUTH)      # le entita' del catalogo, /api/v1/entities
app.include_router(highlights_v1_router.router, dependencies=_AUTH)    # le note, /api/v1/highlights
app.include_router(vault_notes_v1_router.router, dependencies=_AUTH)   # gli appunti di Obsidian, /api/v1/vault-notes
app.include_router(links_v1_router.router, dependencies=_AUTH)         # i link condivisibili, /api/v1/links
app.include_router(stats_v1_router.router, dependencies=_AUTH)         # le statistiche di lettura, /api/v1/stats
app.include_router(dictionaries_v1_router.router, dependencies=_AUTH)  # i dizionari, /api/v1/dictionaries
app.include_router(vocabulary_v1_router.router, dependencies=_AUTH)    # il vocabolario, /api/v1/vocabulary
app.include_router(interventions_v1_router.router, dependencies=_AUTH)  # la pagina Interventi, /api/v1/interventions
# I lettori visti dal sito, /api/v1/devices (parte 3c). Tutte le rotte hanno
# `{device_id:int}`, quindi nessuna cattura un percorso del lettore: quelle
# col token di dispositivo restano sotto /api/devices/me e /api/kolibre/devices
# (tappa 4). `_AUTH` rifiuta il token di un lettore: qui non apre niente.
app.include_router(devices_v1_router.router, dependencies=_AUTH)
# Il protocollo del lettore, /api/v1/device-sync (tappa 4, parte 4.1). SENZA
# `_AUTH`, come `devices_router.device_token_router` e `sync_router`: la
# credenziale e' il token del lettore (`auth.get_current_device`), che il
# router chiede da se' a ogni rotta, e `_AUTH` lo rifiuterebbe. Il prefisso
# non e' condiviso con nessun altro router, quindi l'ordine qui non conta.
app.include_router(device_sync_v1_router.router)

# OPDS ha gia' la sua autenticazione, HTTP Basic (require_opds_auth): i
# lettori esterni che consumano il feed non sanno nulla del JWT di Kolibre.
app.include_router(opds_router.router)

# Endpoint che il browser o il plugin caricano senza poter allegare un
# header: copertine e foto in <img src>, font in @font-face, self-update
# del plugin KOReader. In sola lettura tutti tranne il riscatto di un invito
# qui sotto, che e' la sola parte SENZA autenticazione che scriva nel
# database — e scrive soltanto se il codice che le arriva e' uno di quelli
# nati dentro il server. Vedi il commento accanto a ciascun public_router nel
# rispettivo modulo.
app.include_router(users_router.public_router)
app.include_router(ingest_router.public_router)
app.include_router(books_router.device_or_user_router)                    # persona O dispositivo
app.include_router(books_router.public_router)
app.include_router(authors_router.public_router)
app.include_router(tools_router.public_router)
app.include_router(system_v1_router.public_router)                      # versione e indirizzi pubblici, /api/v1/system
app.include_router(plugins_v1_router.public_router)                     # aggiornamento dei plugin e userpatch, /api/v1/plugins
# Senza autenticazione per forza: un programma che scambia un codice di
# accoppiamento col suo token non ha ancora nessuna credenziale da
# presentare. **E' una rotta sola** (`POST /api/pairing/redeem`), e dal
# 17/11/2026 non ce n'e' piu' nessuna con cui un programma possa far
# comparire qualcosa nel server: l'invito lo crea chi e' dentro. I limiti che
# tengono stretta questa superficie stanno in testa a `api/accoppiamento.py`.
app.include_router(accoppiamento_router.public_router)
# Le stesse due porte senza credenziale in v1 (api/auth_v1.py): il login,
# `POST /api/v1/auth/token`, e il riscatto, `POST /api/v1/pairing/redeem`,
# col freno della rotta vecchia. E la foto di una persona
# (`GET /api/v1/users/{user_id}/photo`), che fuori da `_AUTH` non e'
# pubblica: vuole una persona o un lettore, anche col token in query.
app.include_router(auth_v1_router.public_router)
app.include_router(users_v1_router.photo_router)
# La foto di un autore e la sua miniatura (`/api/v1/authors/{author_id}/photo`),
# come quella di una persona: una persona o un lettore, anche col token in query.
app.include_router(authors_v1_router.photo_router)
