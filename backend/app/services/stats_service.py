import json
import os
import sqlite3
import threading
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config, models
from ..istanti import giorno, quando
from ..calibre.library import CalibreLibrary
from ..calibre.functions import string_to_authors
from ..calibre.connection import PAGE_COUNT_COLUMN_LABEL
from ..catalog.models import LiveBook
from ..logging_utils import log_message
from . import book_hash_service, book_records, stats_purges
from . import app_settings
from . import reading_thresholds
from . import user_books
from .opf_writer import _norm_date

# **Il libro e' `books.id`** (cambio dell'id, blocco D2, 03/12/2026). Fino
# alla migrazione 30 ogni sessione, copertura e conteggio di caratteri
# diceva il libro con la coppia (biblioteca, numero di Calibre), e ogni
# dizionario di questo modulo era a chiave doppia perche' il numero era unico
# solo dentro una biblioteca. Ora l'id e' unico in tutto Kolibre: le chiavi
# sono l'id da solo, e la biblioteca resta soltanto come AMBITO delle
# statistiche (una cartella, o `*` per tutte), che si traduce nei libri di
# quelle cartelle con `_libri_degli_ambiti`.

# Same threshold an earlier, unpublished project of mine used (its
# processor.py) to group KOReader's raw page_stat_data rows into logical
# reading sessions — ported wholesale, not reinvented.
_SESSION_GAP_SECONDS = 900  # 15 minutes

# How far back GET /stats/timeline's cached copy reaches — generous margin
# over the 365-day default any caller is expected to ask for, so the common
# case never needs a live recompute, only a slice of the cached window.
_TIMELINE_CACHE_DAYS = 400

# Qui viveva _COMPLETED_PERCENTAGE_THRESHOLD = 0.98, la soglia su
# ReadingPosition.percentage con cui si decideva se un libro fosse finito.
# Non c'e' piu': "completato" ora vuol dire spuntato a mano nella colonna
# `letto` (vedi compute_summary). Il difetto di quel criterio non era la
# soglia ma la domanda — percentage dice dove sei ARRIVATO, non se hai
# finito, e su una biblioteca vera dava due libri completati su 105 letti.


def record_live_tick(
    db: Session, user_id: int, book_id: int,
    device_id, source: str, now: datetime, pages_read_delta: int = 0,
) -> None:
    """
    Live counterpart to process_statistics_db's own batch session-grouping —
    called once per reading-position push (the web reader today, see
    books.py::put_reading_position) instead of once per statistics.sqlite3
    upload: extends the most recent session for this (book_id, device_id,
    source) if it ended less than
    _SESSION_GAP_SECONDS ago, otherwise starts a new one. Same threshold and
    philosophy as the batch path, just applied tick-by-tick instead of to a
    whole file at once — the KOReader batch path is untouched, it still
    grabs the device's own real page_stat_data durations wholesale.
    """
    last = db.query(models.ReadingSession).filter(
        # user_id: l'unico chiamante passa sempre device_id=None e
        # source="web", quindi senza questo filtro il solo discriminante
        # rimasto era il LIBRO. Su una biblioteca condivisa, chi spingeva una
        # posizione entro la finestra si vedeva allungare la sessione
        # dell'ALTRA persona: minuti accreditati a chi non ha letto, e
        # nessuna sessione per chi ha letto davvero.
        models.ReadingSession.user_id == user_id,
        models.ReadingSession.book_id == book_id,
        models.ReadingSession.device_id == device_id,
        models.ReadingSession.source == source,
    ).order_by(models.ReadingSession.start_time.desc()).first()

    pages_delta = max(0, pages_read_delta)
    if last:
        end_time = last.start_time + timedelta(seconds=last.duration)
        gap = (now - end_time).total_seconds()
        if gap < 0:
            return  # out-of-order/duplicate tick (clock skew, double-fire) — nothing to do
        if gap < _SESSION_GAP_SECONDS:
            last.duration += int(gap)
            last.pages_read = (last.pages_read or 0) + pages_delta
            db.commit()
            return

    db.add(models.ReadingSession(
        user_id=user_id, book_id=book_id,
        device_id=device_id, source=source, start_time=now,
        duration=0, pages_read=pages_delta,
    ))
    db.commit()


def _resolve_book_identities(db: Session, md5: str) -> list:
    """
    KOReader's statistics.sqlite3 `book.md5` column IS the same
    KOReader-compatible partial-MD5 this app already computes/stores in
    BookHash (services/koreader_hash.py) — no separate id-mapping table
    needed, unlike the schema of that earlier project (which kept its own
    Book rows keyed by md5). Returns every book id (books.id) this hash
    resolves to — usually one, but the exact same file can legitimately
    exist in more than one library (same precedent as push_reading_progress
    in devices/readings.py, which handles the identical ambiguity for KOSync pushes).
    """
    # BookHash vivo, più il ripiego su BookHashHistory quando il server ha
    # riscritto il file dopo che il dispositivo lo aveva hashato: entrambi in
    # book_hash_service.resolve_book_identities, condiviso con le posizioni
    # di lettura in devices/readings.py (che senza quel ripiego le buttavano via).
    #
    # Con N2 (F3, blocco C6) non c'e' altro: l'accoppiamento a mano delle
    # impronte (`stats_hash_pairings`) e' diventato un'impronta storica del
    # libro (migrazione 27), e «questo e' il libro X» della pagina «Letture
    # fuori biblioteca» scrive anch'esso un'impronta storica
    # (services/foreign_readings.py). Un solo risolutore, quindi.
    return book_hash_service.resolve_book_identities(db, md5)


def process_statistics_db(db_path: str, user_id: int, device_id, db: Session) -> dict:
    """
    Parses a KOReader statistics.sqlite3 file (uploaded wholesale as part of
    the device backup — see devices/backups_stats.py's upload_device_backup) into real,
    book-identified reading sessions and updates each resolved book's
    reading-coverage estimate.

    Session-grouping algorithm ported from an earlier, unpublished project
    of mine (its processor.py::process_statistics_db — 15-minute gap
    threshold on page_stat_data, ordered by start_time) — this function's own PREVIOUS
    version stored KOReader's internal page_stat_data.id_book as if it were
    already a calibre_book_id (never resolved via any hash at all) and never
    grouped anything into sessions (one row per raw page-turn event) — see
    _resolve_book_identities for the fix, which reuses this app's existing
    BookHash table instead of that project's separate md5-keyed Book model.

    Returns a small summary dict for the caller to log/report.
    """
    summary = {
        "sessions_added": 0, "positions_updated": 0, "books_seen": 0,
        # Le sessioni di un libro che Kolibre non riconosce (nessuna
        # impronta, viva o storica). **Con N2 (F3, blocco C6) non diventano
        # righe**: restano nel deposito del lettore, che e' grezzo e si
        # rilegge per intero a ogni giro. La pagina «Letture fuori
        # biblioteca» le mostra ricalcolandole da li'
        # (services/foreign_readings.py); se il libro entra in biblioteca
        # dopo (o una persona dice «questo e' il libro X»), la rilettura
        # successiva di questo stesso deposito ne ricava le sessioni. Fino
        # alla 1.x diventavano `orphan_reading_sessions`.
        "sessions_skipped_unresolved": 0,
        # Le biblioteche che questo deposito ha toccato. Serve a chi deve
        # rifare la cache delle statistiche dopo: rifarla per TUTTE costa
        # 772 ms misurati su quattro biblioteche, e tre di quelle quattro
        # una sincronizzazione non le riguarda nemmeno.
        "biblioteche": [],
    }
    if not os.path.exists(db_path):
        return summary
    # Gli id dei libri toccati: le loro biblioteche si chiedono una volta
    # sola alla fine (book_records.libraries_of), per il campo `biblioteche`.
    libri_toccati = set()

    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id, md5, pages, title FROM book WHERE md5 IS NOT NULL")
        local_id_to_md5 = {}
        local_total_pages = {}
        local_id_to_title = {}
        for local_id, md5, pages, title in cursor.fetchall():
            local_id_to_md5[local_id] = md5
            if pages:
                local_total_pages[local_id] = pages
            local_id_to_title[local_id] = title
        summary["books_seen"] = len(local_id_to_md5)

        # Resolve once per distinct md5 (not per row) — a device's whole
        # library rarely changes between syncs, no need to re-query BookHash
        # for every single page-turn event.
        identities_by_local_id = {
            local_id: _resolve_book_identities(db, md5)
            for local_id, md5 in local_id_to_md5.items()
        }
        # **Le impronte dei libri eliminati che QUESTO lettore deve ancora
        # togliere** (D3, 01/12/2026): finche' non conferma, le sue righe di
        # quel libro sono ancora nel deposito. Dopo la conferma le righe non
        # ci sono piu'; dopo 60 giorni senza conferma l'ordine si dimentica
        # (services/stats_purges.py), e da li' sono letture fuori biblioteca.
        #
        # Fino al blocco C6 (N2) qui si univano anche gli scarti a mano
        # (`stats_hash_discards`): non ci sono piu'. Uno scarto di
        # un'impronta che risolveva a un libro vero (il caso dei due file
        # `calibre_bookmarks`, 23/11/2026) e' diventato, nella migrazione
        # 27, la rimozione di quell'impronta storica dal libro: non risolve
        # piu', quindi non serve piu' scartarla.
        discarded_md5s = stats_purges.pending_md5s(db, device_id, local_id_to_md5.values())
        # Un ordine pendente vince anche su un'impronta che RISOLVE (un libro
        # reimportato annulla gli ordini, ma per prudenza): l'impronta perde
        # le sue identita' PRIMA di ogni uso — mappa, posizione, sessioni —
        # e le sessioni gia' nate da lei si tolgono piu' sotto.
        identita_scartate = {}
        for local_id, md5 in local_id_to_md5.items():
            if md5 in discarded_md5s and identities_by_local_id.get(local_id):
                identita_scartate[local_id] = identities_by_local_id[local_id]
                identities_by_local_id[local_id] = []

        # `total_pages` e' il totale di pagine di QUEL momento, e KOReader lo
        # registra riga per riga: 1/total_pages e' quindi la frazione di libro
        # di quella pagina, indipendente dal corpo del carattere. Senza questa
        # colonna si sommano pagine che valgono cose diverse — sui dati reali
        # fino a 2,7 volte l'una rispetto all'altra dentro lo stesso libro.
        cursor.execute(
            "SELECT id_book, start_time, duration, page, total_pages "
            "FROM page_stat_data ORDER BY start_time ASC"
        )
        rows = cursor.fetchall()

        sessions_to_add = []
        current_sess = None
        # Mappa della copertura per libro (locale al dispositivo): si
        # riempie mentre si scorrono le righe, e si unisce a quella gia'
        # nota solo alla fine, quando si sa a quale libro della biblioteca
        # corrisponde. Vedi models.BookReadingCoverage.
        mappe = {}
        max_page_reached = {}   # local_book_id -> highest page number seen
        distinct_pages = {}     # local_book_id -> set of distinct page numbers seen

        for local_book_id, start_ts, duration, page_num, total_pages in rows:
            if local_book_id not in local_id_to_md5:
                continue  # book has no md5 in this snapshot — nothing to resolve it to

            # Una pagina su un totale sconosciuto non dice quanto libro sia:
            # meglio non contarla che contarla male.
            frazione = (1.0 / total_pages) if total_pages and total_pages > 0 else 0.0
            _segna_pagina(mappe.setdefault(local_book_id, bytearray(_BINS // 8)), page_num, total_pages)

            if page_num > max_page_reached.get(local_book_id, 0):
                max_page_reached[local_book_id] = page_num
            distinct_pages.setdefault(local_book_id, set()).add(page_num)

            start_dt = datetime.utcfromtimestamp(start_ts)
            if (
                current_sess and current_sess["local_book_id"] == local_book_id
                and (start_dt - current_sess["end_time"]).total_seconds() < _SESSION_GAP_SECONDS
            ):
                current_sess["duration"] += duration
                current_sess["pages_read"] += 1
                current_sess["fraction_read"] += frazione
                current_sess["end_time"] = start_dt + timedelta(seconds=duration)
            else:
                if current_sess:
                    sessions_to_add.append(current_sess)
                current_sess = {
                    "local_book_id": local_book_id,
                    "start_time": start_dt,
                    "duration": duration,
                    "pages_read": 1,
                    "fraction_read": frazione,
                    "end_time": start_dt + timedelta(seconds=duration),
                }
        if current_sess:
            sessions_to_add.append(current_sess)

        # La copertura e' una proprieta' del LIBRO — ma non del libro "come lo
        # vede il dispositivo": lo stesso libro puo' arrivare da PIU' md5 (il
        # file riscritto sul server dopo che il dispositivo l'aveva gia'
        # hashato) e ogni md5 puo' risolvere a piu' righe BookHash, una per
        # formato. Le mappe si uniscono quindi PRIMA, e si scrive una volta
        # sola per libro.
        #
        # Scrivendo una riga per ogni risoluzione, il secondo inserimento
        # sullo stesso libro violava il vincolo di unicita' e mandava in
        # errore l'intero ricalcolo: e' l'"UNIQUE constraint failed" che
        # arrivava all'utente come "Ricalcolo non riuscito".
        per_libro = {}
        for local_book_id, mappa in mappe.items():
            for identita in identities_by_local_id.get(local_book_id, []):
                accumulata = per_libro.get(identita)
                if accumulata is None:
                    per_libro[identita] = bytearray(mappa)
                else:
                    for i in range(len(accumulata)):
                        accumulata[i] |= mappa[i]
        for book_id, mappa in per_libro.items():
            libri_toccati.add(book_id)
            aggiorna_copertura(db, user_id, book_id, mappa)

        # ── Le sessioni che questo utente ha gia', chieste una volta sola ──
        #
        # Prima si interrogava il database UNA VOLTA PER SESSIONE, dentro il
        # ciclo qui sotto. Misurato sul deposito reale del Kindle (688 KB,
        # 11.669 righe, 996 sessioni): **977 interrogazioni e 612 ms**,
        # contro i **15 ms** di questa sola — quaranta volte. E non e' un
        # costo che si paga una volta: si paga a ogni sincronizzazione che
        # porti righe nuove, perche' il deposito viene rielaborato per
        # intero ogni volta.
        #
        # `setdefault` e non assegnazione diretta: `.first()` senza ordine
        # tornava la prima riga che il database dava, cioe' la piu' vecchia
        # per rowid. Tenendo la prima incontrata il comportamento resta
        # quello, invece di cambiare in silenzio quale riga viene
        # aggiornata nel caso (raro) di due righe con la stessa chiave.
        gia_presenti = {}
        for r in db.query(models.ReadingSession).filter(
            models.ReadingSession.user_id == user_id
        ).all():
            gia_presenti.setdefault((r.book_id, r.start_time), r)

        unresolved_titles = set()
        for s in sessions_to_add:
            identities = identities_by_local_id.get(s["local_book_id"], [])
            if not identities:
                md5 = local_id_to_md5[s["local_book_id"]]
                if md5 in discarded_md5s:
                    # Un libro eliminato che il lettore deve ancora togliere:
                    # si salta in silenzio, senza contarlo fra le letture
                    # fuori biblioteca. E se l'impronta risolveva, la
                    # sessione che aveva gia' fatto nascere si toglie.
                    for book_id in identita_scartate.get(s["local_book_id"], []):
                        vecchia = gia_presenti.pop((book_id, s["start_time"]), None)
                        if vecchia is not None and vecchia.source == "koreader":
                            db.delete(vecchia)
                            libri_toccati.add(book_id)
                    continue
                # N2: un libro che Kolibre non riconosce. Niente righe: la
                # sessione resta nel deposito (vedi `summary` qui sopra).
                summary["sessions_skipped_unresolved"] += 1
                unresolved_titles.add(local_id_to_title.get(s["local_book_id"]) or f"id_book={s['local_book_id']}")
                continue
            for book_id in identities:
                # Una sessione di lettura e' identificata dal LIBRO (books.id;
                # fino alla 1.x la coppia biblioteca e numero) e
                # dall'ISTANTE DI INIZIO. Il dispositivo NON fa parte della
                # chiave, e includerlo era un bug vero.
                #
                # Chi sincronizza statistics.sqlite3 fra due dispositivi (con
                # Syncthing e' pratica corrente fra gli utenti KOReader) fa
                # arrivare a Kolibre la stessa identica sessione due volte, da
                # due device_id diversi: con il dispositivo nella chiave i due
                # controlli non si vedevano e nascevano due righe, sempre, per
                # costruzione.
                #
                # Misurato su dati reali: 737 delle 743 sessioni di un
                # dispositivo erano copie esatte di sessioni dell'altro —
                # stesso libro, stessa durata, stesso start_time al secondo, e
                # le due storie cominciavano nel medesimo istante. Il 46%
                # delle ore registrate non era mai stato letto.
                #
                # Due dispositivi che cominciano lo stesso libro nello stesso
                # secondo non sono una cosa che capita: meglio fondere una
                # coincidenza rarissima che raddoppiare una biblioteca intera.
                libri_toccati.add(book_id)
                # L'utente SI', il dispositivo no. Il ragionamento sopra
                # spiega perche' due dispositivi della stessa persona devono
                # fondersi; fra due PERSONE non vale: su una biblioteca
                # condivisa, chi caricava il proprio statistics.sqlite3 per
                # secondo trovava le righe dell'altro con lo stesso
                # start_time e le saltava, quindi le sue letture non venivano
                # mai registrate — senza niente nel log. L'utente e' percio'
                # il filtro della raccolta qui sopra, e la chiave e'
                # (libro, istante d'inizio).
                existing = gia_presenti.get((book_id, s["start_time"]))
                if existing:
                    # A session is keyed by its START time, and KOReader keeps
                    # extending the same session while you read: reprocessing a
                    # later backup of the same statistics.sqlite3 brings back
                    # the SAME start_time with a LARGER duration and page
                    # count. Skipping outright froze every session at whatever
                    # length it happened to have when the first backup was
                    # taken — and "carica backup" can fire on app start, book
                    # open and book close, so a session interrupted by one was
                    # truncated permanently, with no way to recover it later.
                    # Only ever grow: a partial backup must never shrink a
                    # session we already know to be longer.
                    if (s["duration"] or 0) > (existing.duration or 0):
                        existing.duration = s["duration"]
                    if (s["pages_read"] or 0) > (existing.pages_read or 0):
                        existing.pages_read = s["pages_read"]
                    # Stessa regola del resto: una sessione puo' solo
                    # crescere, mai rimpicciolirsi per colpa di un backup
                    # parziale.
                    if (s["fraction_read"] or 0) > (existing.fraction_read or 0):
                        existing.fraction_read = s["fraction_read"]
                    # Il dispositivo resta quello che ha registrato per primo
                    # la sessione: se la stessa lettura riarriva da un secondo
                    # dispositivo e' una copia, non un secondo lettore, e
                    # riscrivere device_id farebbe migrare la sessione
                    # sull'ultimo che ha sincronizzato.
                    continue
                nuova = models.ReadingSession(
                    user_id=user_id, book_id=book_id,
                    device_id=device_id, source="koreader", start_time=s["start_time"],
                    duration=s["duration"], pages_read=s["pages_read"],
                    fraction_read=s["fraction_read"],
                )
                db.add(nuova)
                # Anche le appena aggiunte entrano nella raccolta. Non e' un
                # dettaglio di pulizia: due md5 diversi dello stesso libro
                # (il file riscritto sul server dopo che il dispositivo lo
                # aveva hashato) risolvono alla stessa identita', e prima la
                # seconda non vedeva la prima — `db.add` non e' ancora una
                # riga nel database — quindi nasceva un doppione.
                gia_presenti[(book_id, s["start_time"])] = nuova
                summary["sessions_added"] += 1

        if summary["sessions_skipped_unresolved"]:
            # Una riga d'informazione, non un avviso: con N2 e' lo stato
            # normale di un libro letto fuori biblioteca, e la pagina
            # «Letture fuori biblioteca» e' il posto dove guardarlo. Resta
            # una riga perche' un libro che si credeva in biblioteca e non si
            # riconosce (impronta persa) si scopre anche da qui.
            log_message(
                "info", "stats",
                f"statistics.sqlite3 backup from device {device_id}: "
                f"{summary['sessions_skipped_unresolved']} sessions of {len(unresolved_titles)} books outside the library stay in the deposit: {', '.join(sorted(unresolved_titles))[:500]}",
            )

        for local_id, identities in identities_by_local_id.items():
            total_pages = local_total_pages.get(local_id)
            if not total_pages:
                continue
            n_distinct = len(distinct_pages.get(local_id, ()))
            if not n_distinct:
                continue
            coverage = min(100.0, round(n_distinct / total_pages * 100, 1))
            for book_id in identities:
                libri_toccati.add(book_id)
                position = db.query(models.ReadingPosition).filter(
                    models.ReadingPosition.user_id == user_id,
                    models.ReadingPosition.book_id == book_id,
                ).first()
                # Only updates an EXISTING position row (created by the real
                # KOSync push, which also owns percentage/progress) — a book
                # never opened through the reader/KOSync yet has no row to
                # attach a coverage estimate to, and creating one here with
                # no percentage/progress would violate those columns'
                # nullable=False.
                if position and coverage > (position.coverage_percent or 0):
                    position.coverage_percent = coverage
                    summary["positions_updated"] += 1

        # Prima del commit: un libro di una sessione appena tolta deve
        # ancora dire la sua biblioteca.
        biblioteche_toccate = set(book_records.libraries_of(db, libri_toccati).values())
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        conn.close()
    summary["biblioteche"] = sorted(biblioteche_toccate)
    return summary


def reprocess_all_device_backups(db: Session, user_id: Optional[int] = None) -> dict:
    """
    Re-parses every device's already-stored statistics.sqlite3 through
    process_statistics_db. Exists because that function otherwise only ever
    runs synchronously inside upload_device_backup itself, at the moment of
    upload — a backup already sitting on disk from BEFORE this stats
    feature existed (or from before the server was last redeployed with it)
    would otherwise never be processed at all, with no way to catch up
    short of the device re-uploading. devices/backups_stats.py's upload_device_backup
    always overwrites this same path in place
    ({BACKUPS_DIR}/{device_id}/statistics.sqlite3, no versioning), so only
    the latest snapshot is ever recoverable this way — acceptable since
    KOReader's own statistics.sqlite3 is itself cumulative (a later upload
    normally still contains everything an older one did).

    Called by the daily maintenance job (services/system_jobs.py);
    process_statistics_db's own dedup-by-start_time check makes repeated
    calls across every refresh cycle safe, not just a one-time backfill.

    Con `user_id` si rileggono solo i depositi dei lettori di quella
    persona: e' il ricalcolo che una persona chiede per se'
    (`POST /api/v1/stats/recompute`, services/stats_jobs.py). Senza, tutti,
    come sempre.
    """
    summary = {"devices_processed": 0, "sessions_added": 0, "sessions_skipped_unresolved": 0}
    dispositivi = db.query(models.Device)
    if user_id is not None:
        dispositivi = dispositivi.filter(models.Device.user_id == user_id)
    for device in dispositivi.all():
        db_path = os.path.join(config.BACKUPS_DIR, str(device.id), "statistics.sqlite3")
        if not os.path.exists(db_path):
            continue
        result = process_statistics_db(db_path, device.user_id, device.id, db)
        summary["devices_processed"] += 1
        summary["sessions_added"] += result["sessions_added"]
        summary["sessions_skipped_unresolved"] += result["sessions_skipped_unresolved"]
    return summary


# Quanti tag portarsi dietro per libro. I tag sono l'unico campo di
# lunghezza non limitata fra quelli che finiscono in ogni riga di sessione,
# e le righe finiscono tutte dentro StatsCache.raw_json: un libro con
# quaranta tag moltiplicato per le sue sessioni gonfierebbe la cache senza
# che nessun grafico ne tragga vantaggio (oltre i primi, i tag di un libro
# sono quasi sempre dettagli). Tre bastano per raggruppare.
_MAX_TAG_PER_LIBRO = 3


def _decennio(pubdate) -> str:
    """'1867-09-14...' -> '1860'. Serve per raggruppare per epoca di
    pubblicazione senza che ogni anno faccia gruppo a se'.

    L'anno e' quello del giorno LOCALE (opf_writer._norm_date): dalla
    decisione D4 la data esce come la mezzanotte locale in UTC, e il 1°
    gennaio 1950 arriva come «1949-12-31 23:00:00+00:00» — le prime quattro
    cifre lo mettevano negli anni Quaranta."""
    if not pubdate:
        return None
    locale = _norm_date(pubdate)
    if locale is None:
        return None
    anno = str(locale.year) if isinstance(locale, date) else str(pubdate)[:4]
    if not anno.isdigit():
        return None
    return f"{int(anno) // 10 * 10}"


# Le mappe dei libri costruite dentro UN ricalcolo.
#
# None vuol dire "fuori da un ricalcolo": in quel caso non si tiene niente
# in memoria e ogni chiamata rilegge la biblioteca, che e' il comportamento
# di sempre e quello giusto per le pagine che calcolano dal vivo — dopo una
# modifica ai metadati devono vedere il dato nuovo.
#
# Dentro un ricalcolo, invece, la stessa mappa veniva costruita piu' volte:
# misurato su un server vero, **16 costruzioni** in un ricalcolo completo
# (quattro per biblioteca), mentre costruirle tutte e quattro una volta
# costa 485 ms (`ldb` da sola 336 ms, 5.840 libri). Erano circa due secondi
# di lavoro ripetuto identico a ogni sincronizzazione che portasse righe
# nuove: la mappa dei libri non puo' cambiare a meta' di un ricalcolo.
_mappe_dei_libri_in_corso: dict = None


def _book_meta_map(library: str) -> dict:
    """
    id del libro (books.id) -> metadati, per ogni libro della biblioteca,
    con una sola CalibreLibrary.list_books() — same batched-lookup shape as
    devices/management.py's own _build_book_titles, kept as a separate copy (not a
    shared import) so this module stays decoupled from the devices package, same
    reasoning that file's own docstring already gives for its twin in
    annotations.py.

    Oltre a titolo/autore/pagine/formato porta ora anche serie, tag, lingua,
    editore, valutazione e decennio. Non servono a compute_summary: servono
    a compute_raw, cioe' alla riga di sessione, e da li' al costruttore di
    grafici — che pivota su qualunque campo la riga contenga, quindi ogni
    campo aggiunto qui diventa una dimensione di raggruppamento e un filtro
    in piu' senza una riga di interfaccia.

    Il perche' e' il buco principale del cruscotto: la scheda Libreria sa i
    tag e la lingua, la scheda Lettura sa il tempo, e le due non si
    parlavano mai. Domande come "leggo davvero quello che colleziono" non
    erano difficili, erano impossibili da porre.
    """
    if _mappe_dei_libri_in_corso is not None and library in _mappe_dei_libri_in_corso:
        return _mappe_dei_libri_in_corso[library]
    try:
        lib = CalibreLibrary(config.library_path(library))
        meta = {}
        for b in lib.list_books():
            tags = b.get("tags") or []
            meta[b["id"]] = {
                "title": b["title"],
                "author": b["author"] or "Unknown Author",
                "pages": b.get(f"#{PAGE_COUNT_COLUMN_LABEL}"),
                # Joined (not just the first) — a handful of books carry more
                # than one format (epub+pdf) and dropping the rest would
                # under-count them in the chart builder's "format" group-by.
                "format": ", ".join(sorted(b.get("formats") or [])) or "Sconosciuto",
                "series": b.get("series"),
                "tags": tags[:_MAX_TAG_PER_LIBRO],
                "language": b.get("language"),
                "publisher": b.get("publisher"),
                "decade": _decennio(b.get("pubdate")),
                # «Letto» (6.9) e la valutazione (10.4) non stanno qui: sono
                # di una persona, e questa mappa e' della biblioteca,
                # condivisa e in cache. Si leggono da `user_books`
                # (services/user_books.py).
            }
        if _mappe_dei_libri_in_corso is not None:
            _mappe_dei_libri_in_corso[library] = meta
        return meta
    except Exception:
        # Un fallimento NON si mette in cache: una biblioteca momentaneamente
        # illeggibile (un disco che non risponde) resterebbe vuota per tutto
        # il ricalcolo, e la pagina direbbe "zero libri" invece di niente.
        return {}


# L'ambito "tutte le biblioteche", scritto cosi' nel parametro `library`.
#
# Un asterisco e non una parola perche' non puo' collidere con il nome di
# una cartella: e' l'unico modo di dire "tutte" senza dover aggiungere un
# parametro a ogni endpoint e a ogni chiamata del browser.
#
# Perche' serva: le statistiche erano legate a UNA biblioteca, e in un
# impianto reale la lettura e il catalogo stanno in posti diversi — 1.703
# sessioni nella biblioteca personale, 5.843 libri nel magazzino. Il menu'
# costringeva a scegliere fra una storia ricca e un catalogo ricco, e
# non esisteva nessun numero che rispondesse a "quanto ho letto in vita
# mia". Resta un'OPZIONE e non il comportamento predefinito: le due
# biblioteche sono due usi diversi del programma, e la separazione serve.
AMBITO_TUTTE = "*"


def _senza_rumore(db: Session, sessioni: list) -> list:
    """
    Toglie le sessioni piu' brevi della soglia, se ne e' stata scelta una.

    Filtra ALLA SORGENTE, cioe' dentro le funzioni che alimentano la cache,
    perche' la soglia deve valere per tutto il cruscotto insieme: un totale
    che la rispetta accanto a un grafico che non la rispetta sarebbe peggio
    che non averla.

    Di preimpostazione la soglia e' zero e qui non succede niente — vedi
    app_settings.get_soglia_sessione per il perche' non sia accesa d'ufficio.
    """
    soglia = app_settings.get_soglia_sessione(db)
    if soglia <= 0:
        return sessioni
    return [s for s in sessioni if (s.duration or 0) >= soglia]


def _ambiti(db: Session, library: str) -> list:
    """Le biblioteche su cui lavorare: una sola, o tutte quelle registrate."""
    if library != AMBITO_TUTTE:
        return [library]
    return [r[0] for r in db.query(models.LiveLibrary.folder_name).all()]


def _libri_degli_ambiti(ambiti: list):
    """Gli id dei libri delle biblioteche dell'ambito, come sottoquery: serve
    a filtrare sessioni, caratteri e note per ambito senza la colonna della
    biblioteca, che dalla migrazione 30 non c'e' piu'."""
    return (select(LiveBook.id)
            .join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
            .where(models.LiveLibrary.folder_name.in_(list(ambiti))))


def _mappa_libri(db: Session, library: str) -> dict:
    """
    id del libro -> metadati, per ogni biblioteca dell'ambito.

    Fino alla 1.x la chiave era la coppia (biblioteca, numero), perche' il
    numero di Calibre era unico solo dentro una biblioteca; l'id di Kolibre
    e' unico ovunque, e basta da solo.
    """
    unita = {}
    for folder in _ambiti(db, library):
        unita.update(_book_meta_map(folder))
    return unita


def _quanti_letti(db: Session, library: str, user_id: int) -> int:
    """Quanti libri dell'ambito questa persona ha segnato come letti (6.9)."""
    return len(user_books.read_ids(db, user_id, _mappa_libri(db, library).keys()))


def _anno(data_iso) -> int | None:
    """L'anno da una data che puo' essere solo un anno, e puo' essere a.C."""
    if not data_iso:
        return None
    testo = str(data_iso).strip()
    negativo = testo.startswith("-")
    if negativo:
        testo = testo[1:]
    cifre = testo[:4]
    if not cifre.isdigit():
        return None
    return -int(cifre) if negativo else int(cifre)


def _elenco(campo) -> list:
    """I campi di AuthorMetadata che portano piu' valori separati da "; "."""
    if not campo:
        return []
    return [v.strip() for v in str(campo).split(";") if v.strip()]


def _primo_elenco(campo):
    valori = _elenco(campo)
    return valori[0] if valori else None


def libri_letti(db: Session, utente) -> dict:
    """
    I libri spuntati come letti, con l'anagrafica di chi li ha scritti.

    **Perche' un endpoint a se' e non una riga di sessione.** Tutto il resto
    delle statistiche di lettura nasce da `ReadingSession`, e una sessione sa
    quanto hai letto ma non se hai FINITO. "Finito" e' la spunta `letto` sul
    libro, cioe' un fatto del catalogo — e su dati reali i due insiemi non
    coincidono nemmeno per approssimazione: 131 libri spuntati, 109 libri con
    almeno una sessione. Un conteggio di "libri letti" costruito dalle sessioni
    risponderebbe a un'altra domanda e lo farebbe sembrare la stessa.

    **Senza ambito di biblioteca**, di proposito: quanti libri ho letto in vita
    mia non e' una proprieta' di una cartella. Si guardano tutte quelle che
    l'utente puo' leggere.

    L'anagrafica (nascita, nazionalita', genere) arriva da `AuthorMetadata`, che
    il recupero online riempie: su una storia di lettura reale, dei 75 autori
    letti ne conosce 66 per
    la nascita e 67 per nazionalita' e genere — abbastanza per un grafico, non
    abbastanza per tacere su quanti mancano, che e' il motivo per cui
    `senza_anagrafica` viene restituito.

    Di un libro a piu' mani si guarda il PRIMO autore. Una data di nascita non
    si puo' mediare, e attribuire il libro a tutti e tre lo conterebbe tre
    volte in un istogramma che dice "libri".
    """
    from . import author_cards
    anagrafica = author_cards.cards_by_name(db)
    libri = []
    senza = set()
    # Le biblioteche che QUESTA persona puo' leggere, come il docstring
    # dichiara da sempre: il codice invece le prendeva tutte, e un utente con
    # una sola biblioteca condivisa riceveva titolo, autore e anagrafica di
    # ogni libro spuntato «letto» nelle biblioteche private di chiunque altro.
    from . import permessi
    for folder in [b.folder_name for b in permessi.biblioteche_visibili(db, utente)]:
        meta_della_cartella = _book_meta_map(folder)
        # «Letto» e valutazioni di questa persona (6.9, 10.4), non della
        # biblioteca.
        letti = user_books.read_ids(db, utente.id, meta_della_cartella.keys())
        voti = user_books.ratings_of(db, utente.id, letti)
        for book_id, meta in meta_della_cartella.items():
            if book_id not in letti:
                continue
            autori = string_to_authors(meta.get("author") or "")
            primo = autori[0] if autori else "Unknown Author"
            a = anagrafica.get(primo)
            if a is None or not a.birth_date:
                senza.add(primo)
            libri.append({
                "library": folder,
                "book_id": book_id,
                "title": meta.get("title") or "Sconosciuto",
                "author": primo,
                "autori": autori,
                "pages": meta.get("pages") or 0,
                "decade": meta.get("decade"),
                "language": meta.get("language"),
                "rating": user_books.whole_stars(voti[book_id]) if voti.get(book_id) else None,
                "author_birth_year": _anno(a.birth_date) if a else None,
                "author_death_year": _anno(a.death_date) if a else None,
                "author_gender": (a.gender if a else None) or None,
                # Nazionalita' e occupazioni sono liste separate da "; ".
                # Della nazionalita' si prende la PRIMA: Wikidata ne da' spesso
                # piu' d'una (chi ha cambiato paese, e chi e' nato in uno stato
                # che non esiste piu'), e contarle tutte moltiplicherebbe il
                # libro per quante sono. Delle occupazioni si tengono tutte,
                # perche' li' la molteplicita' e' il dato: un filosofo che e'
                # anche romanziere e' entrambe le cose, e un istogramma delle
                # occupazioni conta occupazioni, non libri.
                "author_nationality": _primo_elenco(a.nationality) if a else None,
                "author_occupations": _elenco(a.occupations) if a else [],
            })
    libri.sort(key=lambda b: (b["author"].lower(), b["title"].lower()))
    return {
        "libri": libri,
        "totale": len(libri),
        "senza_anagrafica": sorted(senza),
    }


def compute_summary(db: Session, library: str, user_id: int) -> dict:
    """
    Global + current-year + personal-record counters — same shape as the
    summary of an earlier, unpublished project of mine. Everything here is derived
    straight from ReadingSession (both koreader and web sources, unified);
    "longest book" is the one exception, which is a library-metadata fact
    (page count) rather than a reading-session fact, so it's resolved via
    _book_meta_map instead. Called by refresh_stats_cache (background) —
    GET /api/kolibre/stats/summary just reads the cached result.

    best_year/longest_book_by_time/top_author_by_time/longest_streak are the
    "richer records" added alongside the pie-chart work and the global-stats
    follow-up: the first three (plus total_books_completed) fold into the
    same single pass over `sessions` below (books_by_year/duration_by_book/
    duration_by_author) instead of separate queries; longest_streak is
    derived from that same pass's `by_day` grouping. total_books_completed
    is the one exception needing its own query, since reading-completion
    lives on ReadingPosition (one row per book, latest-wins), a table
    compute_summary otherwise never touches.

    Solo le letture dei libri di Kolibre (N2, F3 blocco C6). Fino alla 1.x
    qui entravano anche le sessioni orfane (`orphan_reading_sessions`), in
    ogni biblioteca: con N2 le letture di un libro estraneo restano nel
    deposito del lettore e si vedono nella pagina «Letture fuori
    biblioteca», non nei totali.
    """
    ambiti = _ambiti(db, library)
    sessions = _senza_rumore(db, db.query(models.ReadingSession).filter(
        models.ReadingSession.user_id == user_id,
        models.ReadingSession.book_id.in_(_libri_degli_ambiti(ambiti))
    ).all())
    if not sessions:
        # Tutto a zero tranne i libri completati: da quando "completato"
        # vuol dire spuntato a mano, non dipende piu' dalle sessioni. Chi ha
        # segnato duecento libri letti e non ha mai sincronizzato un
        # dispositivo deve vedere duecento, non zero.
        return {
            "total_time_seconds": 0, "total_books": 0, "total_pages": 0,
            "total_chars": 0, "chars_time_seconds": 0,
            "note_time_seconds": 0, "chars_new": 0, "chars_reread": 0,
            "thresholds": reading_thresholds.current(db),
            "total_books_completed": _quanti_letti(db, library, user_id),
            "year_time_seconds": 0, "year_books": 0, "year_pages": 0,
            "best_day_seconds": 0, "longest_session_seconds": 0,
            "longest_book_title": None, "longest_book_pages": 0,
            "best_year": None, "best_year_books": 0,
            "longest_book_by_time_title": None, "longest_book_by_time_seconds": 0,
            "top_author_by_time_name": None, "top_author_by_time_seconds": 0,
            "longest_streak_days": 0, "longest_streak_start": None, "longest_streak_end": None,
        }

    year_start = datetime(datetime.utcnow().year, 1, 1)
    year_sessions = [s for s in sessions if s.start_time >= year_start]

    by_day = defaultdict(int)
    for s in sessions:
        by_day[s.start_time.date()] += s.duration

    book_meta = _mappa_libri(db, library)
    # Ogni libro e' identificato dal suo id: vedi _mappa_libri.
    book_ids_read = {s.book_id for s in sessions}

    # Completato = SPUNTATO. Non dedotto.
    #
    # Prima lo decideva ReadingPosition, cioe' "dove sei arrivato": un
    # libro contava come finito solo se un dispositivo aveva spinto una
    # posizione oltre il 98%. Su dati reali quel criterio diceva
    # DUE libri completati dopo 193 ore di lettura — 89 righe di posizione
    # per 105 libri letti, e appena due sopra la soglia. Non era un errore
    # di calcolo: e' che "completato" non era mai stato definito, e la
    # tabella che faceva da giudice non era stata pensata per quel ruolo.
    #
    # Ora esiste la colonna `letto` (vedi connection.py), che una persona
    # spunta. E' l'unica fonte che sa che un libro l'hai finito su carta, o
    # che l'hai abbandonato a pagina 300 e non lo riprenderai. La copertura
    # resta a suggerire chi spuntare (pagina Interventi), mai a decidere.
    #
    # Conseguenza voluta: finche' non si spunta niente il contatore dice
    # zero. Uno zero che vuol dire "non hai ancora detto quali hai finito"
    # e' onesto; un due che vuol dire "il mio giudice e' rotto" no.
    # Dalla 6.9 «Letto» e' per persona (services/user_books.py).
    completed_book_ids = user_books.read_ids(db, user_id, book_meta.keys())

    longest_book_id, longest_book_pages = None, 0
    for chiave in book_ids_read:
        pages = (book_meta.get(chiave) or {}).get("pages") or 0
        if pages > longest_book_pages:
            longest_book_id, longest_book_pages = chiave, pages

    # books-per-year (distinct book ids per calendar year), duration-per-book
    # and duration-per-author, all derived from this same session list.
    books_by_year = defaultdict(set)
    duration_by_book = defaultdict(int)
    duration_by_author = defaultdict(int)
    for s in sessions:
        chiave = s.book_id
        books_by_year[s.start_time.year].add(chiave)
        duration_by_book[chiave] += s.duration
        author = (book_meta.get(chiave) or {}).get("author") or "Unknown Author"
        duration_by_author[author] += s.duration
    # "Anno con più libri letti" = year with the most books actually
    # COMPLETED (per completed_book_ids), not merely touched — same fix as
    # year_books below, same underlying bug.
    best_year, best_year_books = None, 0
    for year, ids in books_by_year.items():
        completed_count = len(ids & completed_book_ids)
        if completed_count > best_year_books:
            best_year, best_year_books = year, completed_count

    longest_time_book_id = max(duration_by_book, key=duration_by_book.get, default=None)
    longest_time_book_seconds = duration_by_book.get(longest_time_book_id, 0)
    longest_book_by_time_title = (
        (book_meta.get(longest_time_book_id) or {}).get("title") if longest_time_book_id else None
    )
    longest_book_by_time_seconds = longest_time_book_seconds

    top_author_name = max(duration_by_author, key=duration_by_author.get, default=None)

    total_books_completed = len(completed_book_ids)

    # Longest run of consecutive calendar days with >=1 reading session,
    # found by sorting by_day's distinct dates once and walking gaps between
    # consecutive entries — reuses the same by_day grouping best_day_seconds
    # already needed, no extra query.
    sorted_days = sorted(by_day.keys())
    longest_streak_days, longest_streak_start, longest_streak_end = 0, None, None
    if sorted_days:
        run_start = sorted_days[0]
        best_len, best_start, best_end = 1, sorted_days[0], sorted_days[0]
        run_len = 1
        for prev_day, curr_day in zip(sorted_days, sorted_days[1:]):
            if (curr_day - prev_day).days == 1:
                run_len += 1
            else:
                run_start = curr_day
                run_len = 1
            if run_len > best_len:
                best_len, best_start, best_end = run_len, run_start, curr_day
        longest_streak_days, longest_streak_start, longest_streak_end = best_len, best_start, best_end

    # Caratteri letti, e il tempo delle sessioni che li hanno.
    #
    # I due numeri viaggiano insieme perche' servono insieme: la velocita' di
    # lettura e' caratteri diviso ore, e dividere i caratteri di ALCUNE
    # sessioni per le ore di TUTTE darebbe una velocita' sistematicamente
    # troppo bassa — tanto piu' bassa quanto meno libri hanno il conteggio
    # del testo. Con tutte e due, chi legge puo' dividere le cose giuste.
    caratteri_per_libro = _chars_map(db, ambiti)
    total_chars = 0
    chars_time_seconds = 0
    # Le voci nuove del 23/11/2026: il tempo nei popup di nota e il testo
    # nuovo/riletto. Esistono solo dove la derivazione ha potuto calcolarle
    # (righe in caratteri, dal 19/11/2026): sono totali PARZIALI dichiarati,
    # non stime spalmate sullo storico.
    note_time_seconds = 0
    chars_new_total = 0
    chars_reread_total = 0
    for s in sessions:
        # La regola unica di ogni pannello: pulito, poi exact, poi stima —
        # vedi caratteri_di_sessione. Cosi' il totale «di sempre» e la somma
        # delle sessioni filtrate per periodo non divergono mai.
        c = caratteri_di_sessione(s, caratteri_per_libro.get(s.book_id))
        if c:
            total_chars += c
            chars_time_seconds += s.duration
        if s.note_time:
            note_time_seconds += s.note_time
        if s.chars_read_clean is not None and s.chars_new is not None:
            chars_new_total += s.chars_new
            chars_reread_total += s.chars_read_clean - s.chars_new

    return {
        "total_time_seconds": sum(s.duration for s in sessions),
        "total_books": len(book_ids_read),
        "total_pages": sum(s.pages_read or 0 for s in sessions),
        "total_chars": total_chars,
        "chars_time_seconds": chars_time_seconds,
        "note_time_seconds": note_time_seconds,
        "chars_new": chars_new_total,
        "chars_reread": chars_reread_total,
        "thresholds": reading_thresholds.current(db),
        "total_books_completed": total_books_completed,
        "year_time_seconds": sum(s.duration for s in year_sessions),
        # I libri davvero FINITI quest'anno, non quelli soltanto aperti —
        # vedi il commento a completed_book_ids qui sopra.
        "year_books": len({s.book_id for s in year_sessions} & completed_book_ids),
        "year_pages": sum(s.pages_read or 0 for s in year_sessions),
        "best_day_seconds": max(by_day.values()) if by_day else 0,
        "longest_session_seconds": max([s.duration for s in sessions], default=0),
        "longest_book_title": (book_meta.get(longest_book_id) or {}).get("title") if longest_book_id else None,
        "longest_book_pages": longest_book_pages,
        "best_year": best_year,
        "best_year_books": best_year_books,
        "longest_book_by_time_title": longest_book_by_time_title,
        "longest_book_by_time_seconds": longest_book_by_time_seconds,
        "top_author_by_time_name": top_author_name,
        "top_author_by_time_seconds": duration_by_author.get(top_author_name, 0),
        "longest_streak_days": longest_streak_days,
        # Giorni di calendario, non istanti: la striscia comincia «il 3
        # ottobre», e un fuso qui inventerebbe un'ora. Vedi istanti.giorno.
        "longest_streak_start": giorno(longest_streak_start),
        "longest_streak_end": giorno(longest_streak_end),
    }


def compute_raw(db: Session, library: str, user_id: int) -> list:
    """
    The cardinal aggregate: one row per reading session, denormalized with
    book title/author/format and device name — same shape as grafidinamici's
    own load_dataframe() JOIN. Feeds the standard weekly/monthly/heatmap
    charts (aggregated client-side) AND the generic chart builder (Statistiche
    → Grafici personalizzati, which pivots over these same rows client-side)
    — designed once, used by both.
    Always the FULL, unfiltered list (this is what gets cached); a caller
    wanting a date range filters this same list in Python, cheap enough not
    to need its own cache entry.

    Solo i libri di Kolibre (N2): niente piu' righe orfane con `book_id`
    nullo, vedi compute_summary.
    """
    ambiti = _ambiti(db, library)
    sessions = _senza_rumore(db, db.query(models.ReadingSession).filter(
        models.ReadingSession.user_id == user_id,
        models.ReadingSession.book_id.in_(_libri_degli_ambiti(ambiti))
    ).order_by(models.ReadingSession.start_time.asc()).all())

    book_meta = _mappa_libri(db, library)
    caratteri_per_libro = _chars_map(db, ambiti)
    device_names = {d.id: d.name for d in db.query(models.Device.id, models.Device.name).all()}
    # La valutazione di questa persona (10.4), in stelle intere come la
    # dava la porta del catalogo.
    voti = user_books.ratings_of(db, user_id, {s.book_id for s in sessions})

    rows = []
    for s in sessions:
        meta = book_meta.get(s.book_id) or {}
        rows.append({
            "date": s.start_time.date().isoformat(),
            "start_time": quando(s.start_time),
            "book_id": s.book_id,
            "book_title": meta.get("title") or "Sconosciuto",
            "author": meta.get("author") or "Unknown Author",
            "format": meta.get("format") or "Sconosciuto",
            "device_name": device_names.get(s.device_id) or ("Web Reader" if s.source == "web" else "Sconosciuto"),
            "source": s.source,
            "duration_seconds": s.duration,
            "pages_read": s.pages_read or 0,
            # Caratteri letti in questa sessione. **La misura vera dove c'e'**
            # (passo 4, 20/11/2026): se la sessione e' stata arricchita dalle
            # righe in caratteri (`exact` = 1) il numero viene dall'indice del
            # server; altrimenti e' la stima di sempre — frazione di libro per
            # quanto e' grande il libro, zero quando manca uno dei due
            # (sessioni vecchie senza frazione, lettore web, o un libro di cui
            # non e' mai stato contato il testo). Le due misure hanno
            # denominatori diversi (il 4% misurato) e qui convivono come
            # CONTEGGI assoluti, mai come percentuali: `exact` dice quale
            # delle due stai guardando.
            "chars_read": caratteri_di_sessione(s, caratteri_per_libro.get(s.book_id)),
            # Le colonne nuove del passo 4, esposte cosi' come sono: vuote
            # sulle sessioni stimate.
            "char_start": s.char_start,
            "char_end": s.char_end,
            "exact": bool(s.exact),
            # Le colonne ripulite del 23/11/2026, cosi' come sono: vuote
            # dove la derivazione non ha potuto calcolarle. `chars_read`
            # qui sopra le usa gia' (regola unica), queste servono al
            # costruttore di grafici e a chi vuole vedere il dettaglio.
            "chars_new": s.chars_new,
            "note_time": s.note_time,
            "duration_clean": s.duration_clean,
            # I metadati del libro viaggiano con la sessione: sono quello che
            # permette di incrociare "quanto ho letto" con "cosa possiedo".
            # None dove il metadato non c'e' (la meta' dei libri non ha tag),
            # perche' un "Sconosciuto" inventato qui diventerebbe una fetta
            # vera nei grafici — vedi _book_meta_map.
            "series": meta.get("series"),
            "tags": meta.get("tags") or [],
            "language": meta.get("language"),
            "publisher": meta.get("publisher"),
            "rating": user_books.whole_stars(voti[s.book_id]) if voti.get(s.book_id) else None,
            "decade": meta.get("decade"),
        })

    rows.sort(key=lambda r: r["start_time"])
    return rows


def compute_timeline(db: Session, library: str, user_id: int, days: int = _TIMELINE_CACHE_DAYS) -> list:
    """date -> total seconds read, for the activity heatmap — same shape as
    the timeline of an earlier, unpublished project of mine. Solo i libri di
    Kolibre (N2): le sessioni orfane non ci sono piu', vedi compute_summary."""
    since = datetime.utcnow() - timedelta(days=days)
    sessions = _senza_rumore(db, db.query(models.ReadingSession).filter(
        models.ReadingSession.user_id == user_id,
        models.ReadingSession.book_id.in_(_libri_degli_ambiti(_ambiti(db, library))),
        models.ReadingSession.start_time >= since,
    ).all())
    by_day = defaultdict(int)
    for s in sessions:
        by_day[s.start_time.date().isoformat()] += s.duration
    return [{"date": d, "total_seconds": secs} for d, secs in sorted(by_day.items())]


def refresh_stats_cache(db: Session, biblioteche: list = None, user_ids: list = None) -> int:
    """
    Recomputes and upserts StatsCache for every registered library — the
    background counterpart GET /api/kolibre/stats/* reads instead of
    calling compute_summary/compute_raw/compute_timeline live on every
    request. Called by the daily maintenance job (services/system_jobs.py),
    right after reprocess_all_device_backups so a freshly-caught-up backup
    is reflected in the SAME cycle, not one cycle later.

    **`biblioteche`: rifare solo quelle che sono cambiate.** Misurato su
    un server vero, un ricalcolo completo costa 772 ms (riassunto +
    grezzo + linea del tempo su quattro biblioteche: 258, 76, 411 e 27
    ms), e si pagava a OGNI sincronizzazione che portasse righe nuove —
    quando una sincronizzazione tocca tipicamente una biblioteca sola.
    Passando l'elenco (lo da' `process_statistics_db` nel suo riassunto,
    campo `biblioteche`) si rifanno solo quelle.

    L'ambito «tutte le biblioteche» si rifa' SEMPRE, perche' e' una
    risposta diversa dalla somma delle altre e cambia appena cambia una
    qualunque di esse. Con `biblioteche=None` si rifa' tutto, che e' il
    comportamento di prima e quello che serve al giro periodico e ai
    ricalcoli chiesti a mano.

    Quello che NON si fa, di proposito: un freno a tempo («non rifarla se
    l'hai rifatta un minuto fa»). Il giro periodico di sicurezza e'
    GIORNALIERO, quindi un ricalcolo saltato lascerebbe un numero
    sbagliato sulla pagina per un giorno intero. Duecento millisecondi non
    valgono una statistica vecchia di ventiquattr'ore.

    **`user_ids`: rifare solo le cache di queste persone** (il ricalcolo
    che una persona chiede per se', services/stats_jobs.py). Le cache degli
    altri non si toccano, nemmeno per buttarle. Con `None`, tutti, come
    sempre.
    """
    global _mappe_dei_libri_in_corso
    libraries = db.query(models.LiveLibrary).all()
    # Una cache per (utente, biblioteca). Si calcola solo per gli utenti che
    # hanno davvero letto qualcosa: per gli altri non c'e' niente da
    # aggregare, e l'endpoint ricade comunque sul calcolo dal vivo — che su
    # zero sessioni costa zero. Senza questo filtro, ogni utente nuovo
    # aggiungerebbe N righe vuote per ogni giro del ciclo.
    utenti = sorted({
        u for (u,) in db.query(models.ReadingSession.user_id).distinct()
        if u is not None
    })
    if user_ids is not None:
        richiesti = set(user_ids)
        utenti = [u for u in utenti if u in richiesti]
    # Anche l'ambito "tutte le biblioteche" ha la sua riga di cache: e' una
    # risposta sua (fino a C6 vi si contavano anche le sessioni orfane,
    # una volta sola) e leggerla dal vivo ad ogni apertura
    # della pagina costerebbe quanto ricalcolare tutto.
    ambiti = [r.folder_name for r in libraries]
    if biblioteche is not None:
        da_rifare = set(biblioteche)
        ambiti = [a for a in ambiti if a in da_rifare]
    if len(libraries) > 1:
        ambiti.append(AMBITO_TUTTE)

    # Le mappe dei libri si costruiscono una volta per biblioteca e valgono
    # per tutto questo ricalcolo (vedi _book_meta_map). Si apre qui e si
    # chiude nel `finally`: fuori da un ricalcolo la cache non esiste, cosi'
    # le pagine che calcolano dal vivo continuano a vedere i metadati
    # aggiornati subito.
    #
    # Due ricalcoli in parallelo (uno da una sincronizzazione, uno dal giro
    # periodico) condividono il dizionario: non e' un problema — i dati sono
    # gli stessi — e al massimo il secondo ricostruisce qualcosa dopo che il
    # primo ha chiuso.
    _mappe_dei_libri_in_corso = {}
    try:
        for user_id in utenti:
            for folder in ambiti:
                summary = compute_summary(db, folder, user_id)
                raw = compute_raw(db, folder, user_id)
                timeline = compute_timeline(db, folder, user_id)
                cache = db.query(models.StatsCache).filter(
                    models.StatsCache.user_id == user_id,
                    models.StatsCache.library == folder,
                ).first()
                if not cache:
                    cache = models.StatsCache(user_id=user_id, library=folder,
                                              summary_json="{}", raw_json="[]", timeline_json="[]")
                    db.add(cache)
                cache.summary_json = json.dumps(summary)
                cache.raw_json = json.dumps(raw)
                cache.timeline_json = json.dumps(timeline)
                cache.computed_at = datetime.utcnow()
        # **La cache di chi non ha piu' letture si butta** (30/11/2026, F1).
        # Il giro qui sopra rifa' solo gli utenti che hanno sessioni: chi
        # ha appena eliminato l'unico libro letto restava con la riga di
        # ieri, che diceva ancora quel libro. Senza la riga l'endpoint
        # calcola dal vivo, e su zero sessioni il conto costa zero.
        vecchie = db.query(models.StatsCache).filter(models.StatsCache.library.in_(ambiti))
        if user_ids is not None:
            vecchie = vecchie.filter(models.StatsCache.user_id.in_(list(user_ids)))
        if utenti:
            vecchie = vecchie.filter(models.StatsCache.user_id.notin_(utenti))
        vecchie.delete(synchronize_session=False)
        db.commit()
    finally:
        _mappe_dei_libri_in_corso = None
    return len(ambiti) * len(utenti)


# ── Il ricalcolo dopo un'eliminazione ────────────────────────────────────
#
# Eliminare un libro cambia le statistiche (le sue sessioni, la copertura,
# il «letto» spuntato), e devono essere giuste subito (F1, 30/11/2026). Ma
# l'eliminazione in blocco dalla Libreria e' una richiesta per libro, in
# parallelo: cento libri sarebbero cento ricalcoli. Le richieste si
# raccolgono in UN ricalcolo, poco dopo l'ultima, su un thread a parte con
# la sua sessione: la risposta all'eliminazione non lo aspetta.

_RICALCOLO_RITARDO = 1.0
_ricalcolo_lock = threading.Lock()
_ricalcolo_timer: Optional[threading.Timer] = None
_ricalcolo_biblioteche: set = set()
_ricalcoli_in_corso = 0


def _esegui_ricalcolo_programmato() -> None:
    global _ricalcolo_timer
    global _ricalcoli_in_corso
    with _ricalcolo_lock:
        biblioteche = sorted(_ricalcolo_biblioteche)
        _ricalcolo_biblioteche.clear()
        _ricalcolo_timer = None
        # Il timer e' gia' None, ma il lavoro comincia adesso: chi aspetta
        # (wait_for_scheduled_refresh) deve vedere anche questo.
        _ricalcoli_in_corso += 1
    from .. import database

    db = database.SessionLocal()
    try:
        refresh_stats_cache(db, biblioteche or None)
    except Exception as exc:
        db.rollback()
        log_message("warning", "stats", f"Statistics refresh after a deletion failed: {exc}")
    finally:
        db.close()
        with _ricalcolo_lock:
            _ricalcoli_in_corso -= 1


def schedule_refresh(biblioteche: list, ritardo: Optional[float] = None) -> None:
    """Chiede un ricalcolo delle statistiche di queste biblioteche, fra poco;
    le richieste che arrivano nel frattempo si uniscono alla stessa."""
    global _ricalcolo_timer
    with _ricalcolo_lock:
        _ricalcolo_biblioteche.update(b for b in biblioteche if b)
        if _ricalcolo_timer is not None:
            _ricalcolo_timer.cancel()
        _ricalcolo_timer = threading.Timer(
            _RICALCOLO_RITARDO if ritardo is None else ritardo, _esegui_ricalcolo_programmato)
        _ricalcolo_timer.daemon = True
        _ricalcolo_timer.start()


def wait_for_scheduled_refresh(timeout: float = 30.0) -> bool:
    """Aspetta che il ricalcolo programmato sia finito (per le prove).
    Torna False se non e' finito in tempo."""
    import time

    fine = time.monotonic() + timeout
    while time.monotonic() < fine:
        with _ricalcolo_lock:
            timer = _ricalcolo_timer
            in_corso = _ricalcoli_in_corso
        if timer is None and not in_corso:
            return True
        if timer is not None:
            timer.join(timeout=0.1)
        else:
            time.sleep(0.05)
    return False


def registra_conteggio_testo(db, book_id: int, file_path: str, fmt: str) -> None:
    """
    Registra caratteri e parole di un libro, se il formato lo permette.

    Va chiamata dove si contano gia' le pagine stimate: il testo viene
    estratto comunque per quello, e prima veniva buttato via. E' il
    conteggio che trasforma una frazione di libro letta in caratteri letti
    — l'unica misura di lettura confrontabile fra libri, dispositivi e
    impostazioni di carattere diverse.

    Silenziosa se il file non si legge o e' un formato senza testo
    estraibile (PDF): meglio nessun dato che un dato inventato, e chi legge
    il conteggio sa gia' gestirne l'assenza ricadendo sulla percentuale.

    Il commit lo fa il chiamante, come per il resto di questo modulo.
    """
    from . import page_counter

    try:
        stats = page_counter.text_stats(file_path, fmt)
    except Exception:
        return
    if not stats:
        return
    riga = db.query(models.BookTextStats).filter(models.BookTextStats.book_id == book_id).first()
    if riga:
        riga.chars = stats["chars"]
        riga.words = stats["words"]
        riga.computed_at = datetime.utcnow()
    else:
        db.add(models.BookTextStats(book_id=book_id, chars=stats["chars"], words=stats["words"]))


def _chars_map(db, ambiti) -> dict:
    """Quanti caratteri ha ogni libro delle biblioteche dell'ambito (una
    cartella, o un elenco di cartelle), in una sola interrogazione: serve a
    tradurre una frazione di libro letta in caratteri letti, e va fatto per
    l'intero elenco di sessioni, non uno alla volta. La chiave e' l'id del
    libro."""
    if isinstance(ambiti, str):
        ambiti = [ambiti]
    return {
        r.book_id: r.chars
        for r in db.query(models.BookTextStats).filter(
            models.BookTextStats.book_id.in_(_libri_degli_ambiti(ambiti))).all()
    }


def _chars_read(fraction, chars) -> int:
    """Caratteri letti da una frazione di libro. Zero se manca un fattore:
    meglio non dire niente che inventare un numero."""
    if not fraction or not chars:
        return 0
    return round(fraction * chars)


def caratteri_di_sessione(sessione, caratteri_libro) -> int:
    """
    La regola UNICA dei caratteri di una sessione, per OGNI pannello
    (decisione del 23/11/2026: Statistiche, scheda del libro e scheda
    dell'autore devono dire gli stessi numeri — era il difetto 8c).

    In ordine: il valore RIPULITO dove c'e' (unione degli intervalli,
    sfoglio scartato — vedi derive_reading_sessions), la misura grezza
    `exact` dove la pulizia non e' stata calcolata, la stima
    frazione x lunghezza del libro in ultima istanza. Chi mostra il numero
    puo' dire la qualita' guardando `exact`.
    """
    if getattr(sessione, "chars_read_clean", None) is not None:
        return sessione.chars_read_clean
    if sessione.exact and sessione.chars_read is not None:
        return sessione.chars_read
    return _chars_read(sessione.fraction_read, caratteri_libro)


# ── Copertura: quanta parte del libro e' stata vista ──────────────────────
#
# Vedi models.BookReadingCoverage per il perche' serva una misura diversa dal
# volume letto. Qui c'e' il come: una mappa di millesimi del libro, unita fra
# letture fatte con impaginazioni diverse.

_BINS = 1024  # multiplo di 8: un bit per millesimo, 128 byte tondi


def _segna_pagina(mappa: bytearray, pagina: int, totale: int) -> None:
    """Segna nella mappa i millesimi coperti da una pagina.

    Una pagina non e' un punto ma un INTERVALLO del libro: con un carattere
    grande puo' valere piu' di un millesimo, con uno piccolo meno di uno.
    Segnare solo il millesimo del suo inizio lascerebbe buchi nella
    copertura di un libro letto per intero con un font grande.
    """
    if not totale or totale <= 0 or pagina < 1:
        return
    inizio = int((pagina - 1) / totale * _BINS)
    fine = max(inizio + 1, int(pagina / totale * _BINS))
    for k in range(max(0, inizio), min(_BINS, fine)):
        mappa[k // 8] |= 1 << (k % 8)


def _conta_bit(mappa: bytes) -> int:
    return sum(bin(b).count("1") for b in mappa)


def aggiorna_copertura(db, user_id: int, book_id: int, mappa: bytearray) -> float:
    """Unisce una mappa di lettura a quella gia' registrata per il libro.

    Unione e mai sostituzione: un backup parziale, o una rilettura di soli
    tre capitoli, non deve cancellare quello che si sapeva gia'. Torna la
    copertura risultante, da 0 a 1.

    L'unione e' PER UTENTE. Unire le mappe di due persone che leggono lo
    stesso libro condiviso darebbe a entrambe una copertura che nessuna delle
    due ha: la copertura dice "quanto di questo libro ho visto io", e
    sommare occhi diversi la rende una misura di nessuno.
    """
    riga = db.query(models.BookReadingCoverage).filter(
        models.BookReadingCoverage.user_id == user_id,
        models.BookReadingCoverage.book_id == book_id,
    ).first()
    unita = bytearray(mappa)
    if riga and riga.bins:
        vecchia = riga.bins
        for i in range(min(len(unita), len(vecchia))):
            unita[i] |= vecchia[i]
    copertura = _conta_bit(unita) / _BINS
    if riga:
        riga.bins = bytes(unita)
        riga.coverage = copertura
        riga.updated_at = datetime.utcnow()
    else:
        db.add(models.BookReadingCoverage(
            user_id=user_id, book_id=book_id,
            bins=bytes(unita), coverage=copertura,
        ))
        # Subito visibile alle chiamate successive nella stessa transazione:
        # senza, una seconda chiamata sullo stesso libro non troverebbe la
        # riga appena aggiunta e ne creerebbe un'altra, che il vincolo di
        # unicita' rifiuta.
        db.flush()
    return copertura


# Quanto puo' essersi spostata una lettura vera fra due spinte di posizione.
#
# Il reader web spinge ogni paio di secondi: in due secondi si gira una
# pagina, che su un libro da trecento pagine e' tre millesimi. Il 2% e' largo
# dieci volte, ed e' voluto — la spinta puo' arrivare in ritardo, o dopo un
# minuto di lettura senza rete. Oltre quella soglia non e' lettura ma un
# salto: aprire il sommario, tornare a una nota, saltare a meta' libro. Un
# salto segna il punto dove sei atterrato e nient'altro, perche' il libro in
# mezzo non l'hai visto — e una copertura che si riempie saltando non misura
# piu' niente.
SALTO_MASSIMO_COPERTURA = 0.02


def segna_lettura_web(db, user_id: int, book_id: int, prima, ora) -> float:
    """
    Segna nella copertura il tratto percorso dal lettore web.

    La copertura si riempiva solo dai backup di KOReader: leggere dentro
    Kolibre non la muoveva di un millesimo, e un libro letto per intero sul
    computer risultava non visto. Il dato per chiuderla c'era gia' —
    `ReadingPosition.percentage` — mancava solo di segnarlo.

    Passa dalla stessa unione di `aggiorna_copertura`, quindi le letture da
    web e da dispositivo si sommano invece di sovrascriversi, ed e' per
    utente come tutto il resto della copertura.
    """
    if ora is None:
        return 0.0
    fine = max(0.0, min(1.0, float(ora) / 100.0))
    inizio = fine
    if prima is not None:
        avanti = fine - max(0.0, min(1.0, float(prima) / 100.0))
        if 0 < avanti <= SALTO_MASSIMO_COPERTURA:
            inizio = fine - avanti

    mappa = bytearray(_BINS // 8)
    primo = int(inizio * _BINS)
    ultimo = max(primo + 1, int(fine * _BINS))
    for k in range(max(0, primo), min(_BINS, ultimo)):
        mappa[k // 8] |= 1 << (k % 8)
    return aggiorna_copertura(db, user_id, book_id, mappa)


# ── Panoramica del catalogo ──────────────────────────────────────────────
#
# Le quattordici statistiche della scheda "Statistiche Libreria" si
# calcolavano nel browser, che per farlo scaricava il catalogo INTERO: su
# una biblioteca da 5.843 libri sono quasi sei megabyte di titoli,
# descrizioni e identificatori, per ricavarne un paio di chilobyte di
# conteggi. Era lo stesso schema che avevamo gia' tolto da Libreria e da
# Autori, rimasto qui.
#
# Il calcolo e' UNO SOLO: queste funzioni sostituiscono quelle in
# statsCompute.ts, che sono state cancellate. Le forme tornate sono le
# stesse che si aspettava l'interfaccia, cosi' la pagina non e' stata
# riscritta ma solo ricollegata.

def _byte_leggibili(n: int) -> str:
    """Stessa resa di formatBytes nel browser, per non cambiare i numeri
    sotto gli occhi di chi li stava guardando."""
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def _in_percento_sul_massimo(conteggi: dict, limite: int = None, etichetta: str = "label") -> list:
    """Le barre sono in proporzione alla PIU' ALTA, non al totale: e' quello
    che le rende leggibili quando una categoria domina le altre."""
    massimo = max(conteggi.values()) if conteggi else 1
    massimo = max(1, massimo)
    voci = sorted(conteggi.items(), key=lambda kv: (-kv[1], kv[0].casefold()))
    if limite:
        voci = voci[:limite]
    return [
        {etichetta: nome, "count": n, "percent": round(n * 100 / massimo)}
        for nome, n in voci
    ]


def panoramica_biblioteca(library: str, byte_grezzi: bool = False, user_id: Optional[int] = None,
                          db: Optional[Session] = None) -> dict:
    """Tutto quello che serve alla scheda "Statistiche Libreria", contato qui
    invece che nel browser.

    Le valutazioni sono quelle di `user_id` (10.4), lette con `db`: senza
    persona, tutti i libri sono «senza valutazione».

    Con `byte_grezzi` lo spazio dei formati e degli autori esce in byte
    (`size_bytes`) invece che gia' scritto per chi legge (`bytesLabel`): e'
    la forma della rotta v1 (api/stats_v1.py), dove a formattare e' il
    client. Senza, la forma di sempre."""

    def spazio(n: int) -> dict:
        return {"size_bytes": n} if byte_grezzi else {"bytesLabel": _byte_leggibili(n)}

    try:
        libri = CalibreLibrary(config.library_path(library)).list_books()
    except Exception:
        return {"total_books": 0}
    voti = user_books.ratings_of(db, user_id, [b["id"] for b in libri]) if db is not None else {}

    formati, spazio_formato = defaultdict(int), defaultdict(int)
    autori_volumi, autori_pagine, autori_spazio = defaultdict(int), defaultdict(int), defaultdict(int)
    serie, lingue, tag = defaultdict(int), defaultdict(int), defaultdict(int)
    valutazioni = {"5": 0, "4": 0, "3": 0, "2": 0, "1": 0, "Unrated": 0}
    lunghezze = {"Corto (< 150 pag)": 0, "Medio (150-400 pag)": 0, "Lungo (> 400 pag)": 0}
    autori_distinti = set()
    completezza = 0

    for b in libri:
        nomi = string_to_authors(b.get("author") or "") or ["Unknown Author"]
        autori_distinti.add(b.get("author") or "")
        dimensione = b.get("size") or 0
        pagine = b.get(f"#{PAGE_COUNT_COLUMN_LABEL}") or 0

        for fmt in b.get("formats") or []:
            formati[fmt] += 1
            spazio_formato[fmt] += dimensione
        for nome in nomi:
            autori_volumi[nome] += 1
            autori_spazio[nome] += dimensione
            if pagine:
                autori_pagine[nome] += pagine
        if b.get("series"):
            serie[b["series"]] += 1
        lingue[b.get("language") or "Sconosciuta"] += 1
        for t in b.get("tags") or []:
            tag[t] += 1

        voto = user_books.whole_stars(voti[b["id"]]) if voti.get(b["id"]) else 0
        if 1 <= voto <= 5:
            valutazioni[str(voto)] += 1
        else:
            valutazioni["Unrated"] += 1

        if pagine:
            if pagine < 150:
                lunghezze["Corto (< 150 pag)"] += 1
            elif pagine <= 400:
                lunghezze["Medio (150-400 pag)"] += 1
            else:
                lunghezze["Lungo (> 400 pag)"] += 1

        # Quattro campi, un quarto ciascuno. Nel browser il quarto
        # controllava `b.isbn`, un campo che l'elenco libri non ha mai
        # esposto: l'ISBN vive dentro `identifiers`. La clausola non poteva
        # quindi mai segnare, e la percentuale era tappata al 75% anche su
        # un libro con i metadati completi. Era stata lasciata cosi' per
        # mostrare lo stesso numero della vecchia interfaccia Vue, che non
        # c'e' piu': qui guarda l'ISBN vero.
        campi = 0
        if (b.get("description") or "").strip():
            campi += 1
        if b.get("tags"):
            campi += 1
        if b.get("series"):
            campi += 1
        if (b.get("identifiers") or {}).get("isbn"):
            campi += 1
        completezza += campi / 4 * 100

    totale_formati = sum(formati.values()) or 1
    totale_byte = sum(spazio_formato.values()) or 1
    massimo_spazio_autore = max(autori_spazio.values(), default=1) or 1

    return {
        "total_books": len(libri),
        "unique_authors": len(autori_distinti),
        "unique_series": len(serie),
        "metadata_percent": round(completezza / len(libri)) if libri else 0,
        # La distribuzione dei formati e' l'unica in percentuale sul TOTALE
        # e non sul massimo: e' una torta, e le fette devono fare cento.
        "formats": [
            {"format": f, "count": n, "percent": round(n * 100 / totale_formati)}
            for f, n in sorted(formati.items(), key=lambda kv: -kv[1])
        ],
        "format_storage": [
            {"format": f, **spazio(b), "percent": round(b * 100 / totale_byte)}
            for f, b in sorted(spazio_formato.items(), key=lambda kv: -kv[1])
        ],
        "top_authors": _in_percento_sul_massimo(autori_volumi, 10, "name"),
        "top_series": _in_percento_sul_massimo(serie, 10, "name"),
        "page_buckets": [
            {"label": k, "count": v, "percent": round(v * 100 / max(1, max(lunghezze.values())))}
            for k, v in lunghezze.items()
        ],
        "author_pages": [
            {"name": v["name"], "pages": v["count"], "percent": v["percent"]}
            for v in _in_percento_sul_massimo(autori_pagine, 10, "name")
        ],
        "author_storage": [
            {"name": nome, **spazio(b), "percent": round(b * 100 / massimo_spazio_autore)}
            for nome, b in sorted(autori_spazio.items(), key=lambda kv: -kv[1])[:10]
        ],
        "ratings": [
            {"label": k, "count": v, "percent": round(v * 100 / max(1, max(valutazioni.values())))}
            for k, v in valutazioni.items()
        ],
        "languages": _in_percento_sul_massimo(lingue),
        "tags": _in_percento_sul_massimo(tag, 10),
    }


# ── Le annotazioni come misura di intensita' ─────────────────────────────

def intensita_annotazioni(db: Session, library: str, utente, limite: int = 10) -> dict:
    """
    Quanto un libro ti ha fatto fermare: annotazioni ogni centomila
    caratteri letti.

    Il tempo misura quanto un libro ti ha trattenuto, non quanto ti ha
    coinvolto. Un libro letto in otto ore senza una sottolineatura e uno
    letto in otto ore con novanta sono due esperienze diverse, e il
    cruscotto le raccontava identiche — in una biblioteca reale 1.023
    evidenziazioni su 69 libri non comparivano nelle statistiche in nessuna
    forma.

    Normalizzata per lunghezza, altrimenti sarebbe solo la classifica dei
    libri lunghi: un saggio breve fittissimo di note deve poter battere un
    romanzo di mille pagine con tre sottolineature.

    I libri senza denominatore vengono ESCLUSI, non stimati. In un caso
    reale sono gli anni 2023-24, che hanno annotazioni ma nessuna sessione
    di lettura registrata: il conteggio caratteri non c'e' e inventarlo
    darebbe una classifica guidata dall'invenzione.
    """
    ambiti = _ambiti(db, library)

    caratteri_letti = defaultdict(int)
    mappa = _chars_map(db, ambiti)
    for s in db.query(models.ReadingSession).filter(
        # Le proprie letture: la classifica e' «quanto un libro ha fatto
        # fermare TE», e sommare le ore di due persone divise per le note
        # di due persone dava un numero di nessuno.
        models.ReadingSession.user_id == utente.id,
        models.ReadingSession.book_id.in_(_libri_degli_ambiti(ambiti)),
    ).all():
        c = _chars_read(s.fraction_read, mappa.get(s.book_id))
        if c:
            caratteri_letti[s.book_id] += c

    note = defaultdict(int)
    for (book_id,) in db.query(models.Highlight.book_id).filter(
        models.Highlight.user_id == utente.id,
        models.Highlight.book_id.in_(_libri_degli_ambiti(ambiti)),
        # Le note cancellate non contano: ogni altra query del progetto
        # filtra deleted_at, questa no — e un libro continuava a classificarsi
        # per cinquanta note che non esistevano piu'.
        models.Highlight.deleted_at.is_(None),
    ).all():
        note[book_id] += 1

    meta = _mappa_libri(db, library)
    righe = []
    senza_denominatore = 0
    for chiave, quante in note.items():
        caratteri = caratteri_letti.get(chiave, 0)
        if caratteri <= 0:
            senza_denominatore += 1
            continue
        righe.append({
            "title": (meta.get(chiave) or {}).get("title") or "Sconosciuto",
            "author": (meta.get(chiave) or {}).get("author") or "Unknown Author",
            "highlights": quante,
            "chars_read": caratteri,
            "per_100k": round(quante * 100_000 / caratteri, 1),
        })

    righe.sort(key=lambda r: -r["per_100k"])
    return {
        "books": righe[:limite],
        "books_total": len(righe),
        "books_without_denominator": senza_denominatore,
        "highlights_total": sum(note.values()),
    }


# ── Statistiche in salita, solo le righe nuove ───────────────────────────
#
# Fino al 28/09/2026 ogni sincronizzazione caricava `statistics.sqlite3`
# intero: 659 KB misurati su un Kindle reale, 10.822 righe che vanno dal
# febbraio 2025, per riportare quello che era successo dall'ultima volta —
# **una riga**, in una giornata normale.
#
# Ora il dispositivo chiede fin dove il server e' arrivato e manda solo le
# righe successive. Misurato sullo stesso file: un giorno 29 byte, una
# settimana di lettura vera 397. Fra le 118 e le ventimila volte piu'
# leggero a seconda di quanto si e' letto.
#
# **Il file resta il deposito.** Le righe non finiscono da qualche altra
# parte: vengono cucite dentro lo stesso `statistics.sqlite3` conservato per
# quel dispositivo, e da li' in poi non cambia niente — l'elaborazione, il
# riprocesso quando una biblioteca viene riscansionata, i backup scaricabili
# leggono tutti quel file come prima. Sostituire il trasporto non doveva
# significare cambiare il modello.
#
# **L'idempotenza e' di KOReader, non nostra**: `page_stat_data` ha
# `UNIQUE (id_book, page, start_time)`, quindi un `INSERT OR IGNORE` rende
# innocuo rimandare due volte le stesse righe — ed e' il motivo per cui la
# finestra di sovrapposizione qui sotto costa zero.

# Quanto si torna indietro rispetto all'ultima riga conosciuta.
#
# Non e' prudenza generica: KOReader scrive una riga quando la pagina viene
# LASCIATA, e un dispositivo puo' restare spento in mezzo. Chiedere
# "start_time > l'ultimo che ho" rischierebbe di saltare una riga scritta in
# ritardo ma datata prima. Un giorno di sovrapposizione costa qualche decina
# di righe che l'INSERT OR IGNORE butta via da sola.
FINESTRA_SOVRAPPOSIZIONE = 86400


def stato_statistiche(db_path: str) -> dict:
    """Da dove il dispositivo deve ripartire, e con cosa confrontarsi."""
    if not os.path.exists(db_path) or os.path.getsize(db_path) == 0:
        return {"disponibile": False, "da": 0, "righe": 0, "somma_durate": 0}
    try:
        conn = sqlite3.connect(db_path)
        try:
            righe, somma, massimo = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(duration), 0), COALESCE(MAX(start_time), 0) "
                "FROM page_stat_data"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        # Un deposito illeggibile non e' un errore da propagare: e' un
        # dispositivo che deve rimandare tutto, ed e' esattamente quello che
        # "non disponibile" gli dice di fare.
        return {"disponibile": False, "da": 0, "righe": 0, "somma_durate": 0}
    return {
        "disponibile": righe > 0,
        "da": max(0, massimo - FINESTRA_SOVRAPPOSIZIONE),
        "righe": righe,
        "somma_durate": somma,
    }


_COLONNE_LIBRO = ("id", "title", "authors", "notes", "last_open", "highlights",
                  "pages", "series", "language", "md5", "total_read_time",
                  "total_read_pages")


def cuci_statistiche(db_path: str, libri: list, righe: list, totali: dict) -> dict:
    """
    Cuce le righe nuove dentro il deposito e dice se il conto torna.

    Il controllo d'integrita' non e' un di piu': il dispositivo dichiara
    quante righe e quanta durata ha in TUTTA la sua tabella, e dopo la
    cucitura i due numeri devono coincidere. Se non coincidono il deposito ha
    un buco — un dispositivo ripristinato da un backup, un file rifatto da
    zero, una sincronizzazione andata persa mesi fa — e l'unica risposta
    onesta e' chiedere il file intero. Meglio una salita da 659 KB ogni tanto
    che una statistica che diverge in silenzio.
    """
    esito = {"righe_aggiunte": 0, "risincronizza": False, "motivo": None}
    if not os.path.exists(db_path) or os.path.getsize(db_path) == 0:
        esito.update(risincronizza=True, motivo="nessun_deposito")
        return esito

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        colonne_presenti = {r[1] for r in cur.execute("PRAGMA table_info(book)")}
        colonne = [c for c in _COLONNE_LIBRO if c in colonne_presenti]
        segnaposto = ", ".join("?" * len(colonne))
        for libro in libri:
            if not isinstance(libro, dict) or libro.get("id") is None:
                continue
            cur.execute(
                f"INSERT OR IGNORE INTO book ({', '.join(colonne)}) VALUES ({segnaposto})",
                [libro.get(c) for c in colonne],
            )

        prima = cur.execute("SELECT COUNT(*) FROM page_stat_data").fetchone()[0]
        da_inserire = [
            tuple(r[:5]) for r in righe
            if isinstance(r, (list, tuple)) and len(r) >= 5
            and all(isinstance(v, int) for v in r[:5])
        ]
        cur.executemany(
            "INSERT OR IGNORE INTO page_stat_data "
            "(id_book, page, start_time, duration, total_pages) VALUES (?, ?, ?, ?, ?)",
            da_inserire,
        )
        dopo, somma = cur.execute(
            "SELECT COUNT(*), COALESCE(SUM(duration), 0) FROM page_stat_data"
        ).fetchone()
        conn.commit()
        esito["righe_aggiunte"] = dopo - prima
    except sqlite3.Error as exc:
        conn.rollback()
        esito.update(risincronizza=True, motivo=f"deposito_illeggibile: {exc}")
        return esito
    finally:
        conn.close()

    righe_dichiarate = totali.get("righe")
    somma_dichiarata = totali.get("somma_durate")
    if isinstance(righe_dichiarate, int) and dopo != righe_dichiarate:
        esito.update(risincronizza=True, motivo=f"righe {dopo} contro {righe_dichiarate}")
    elif isinstance(somma_dichiarata, int) and somma != somma_dichiarata:
        esito.update(risincronizza=True, motivo=f"durate {somma} contro {somma_dichiarata}")
    return esito
