"""
Il registro numerato delle migrazioni dello schema.

**Da dove viene (revisione critica del 19/11/2026, punto A4).** Fino a ieri
le migrazioni vivevano in main.py: tre funzioni per ~500 righe che giravano
TUTTE a ogni avvio, ciascuna nel suo `try` perche' la lezione — imparata due
volte, e scritta nei loro docstring — era che «il primo passo che fallisce
salta tutti quelli dopo». Funzionava, con quattro difetti che crescevano a
ogni colonna aggiunta: ~40 `PRAGMA table_info` a ogni avvio anche quando non
c'era niente da fare; l'ordine delle migrazioni implicito nell'ordine delle
chiamate dentro lifespan; un fallimento che passava in silenzio (loggato e
ingoiato, server su); e gli indici «caldi» che esistevano SOLO attraverso la
migrazione, mai dichiarati sui modelli.

**Come funziona.** Una tabella `schema_version` con una riga sola: il numero
dell'ultima migrazione applicata, piu' `applied_at` per rispondere a «quando
e' successo?» guardando il database di un impianto in difficolta'. La lista
MIGRATIONS qui sotto e' ordinata e numerata 1..N; all'avvio
(`apply_pending`, chiamata da main.py) si applicano solo le voci OLTRE il
numero corrente, in ordine, e il numero avanza dopo ognuna. A regime — con
la versione gia' al corrente — il costo dell'avvio e' una SELECT, non
quaranta PRAGMA e una ventina di CREATE INDEX IF NOT EXISTS.

**Se una migrazione fallisce, il server NON parte.** E' un cambio
deliberato rispetto a ieri. Prima l'avvio ingoiava l'errore e partiva
comunque, con una ragione vera: un backend giu' trascina giu' anche il
frontend (healthcheck del container), quindi un errore magari cosmetico
spegneva tutto. Ma l'esperienza ha mostrato il costo dell'alternativa: uno
schema a meta' non si vede all'avvio — si vede nei giorni dopo, come 500 su
rotte a caso, senza che niente dica il perche'. Meglio un avvio che si
ferma e dice chiaro quale voce e' caduta e cosa sistemare, subito e una
volta sola. Il numero resta a quello dell'ultima voce riuscita, quindi
l'avvio successivo riprende esattamente dalla voce caduta; e siccome ogni
voce e' idempotente anche al proprio interno (controlla prima di alterare),
ripeterla dopo una caduta a meta' e' sicuro.

**Un'installazione nuova NON deve essere diversa da una migrata** (vincolo
posto il 19/11/2026). Il modo: su un database appena creato (dopo
create_all) la tabella schema_version non esiste, quindi la versione
corrente e' 0 e TUTTE le migrazioni girano, in ordine. Non e' uno spreco:
e' esattamente quello che queste funzioni hanno sempre fatto — girare tutte,
a ogni avvio, su ogni database, nuovo o vecchio — quindi sono idempotenti
per costruzione e collaudate proprio in questo uso. Su un database nuovo
quasi tutto e' un no-op (create_all ha gia' fatto tabelle e colonne nella
forma finale), ma gli indici «caldi» della voce 1, che sui modelli non sono
dichiarati, nascono cosi' anche sull'installazione nuova, per la stessa
strada di sempre. Dichiararli sui modelli (punto C4 della stessa revisione)
resta un miglioramento separato, NON un prerequisito di questo registro.

**Un database vecchio senza schema_version** e' lo stesso caso: versione 0,
girano tutte, nessun danno. E' il primo avvio di ogni impianto esistente
dopo questo aggiornamento.
"""

import hashlib
import os

from . import database
from .logging_utils import log_message


def add_fraction_read_to_sessions() -> None:
    """
    Aggiunge `fraction_read` alle due tabelle delle sessioni.

    Sta fuori da _ensure_schema_migrations, e non dentro, per una ragione
    imparata a spese: quella funzione e' una sequenza lunga dove il primo
    passo che fallisce salta TUTTI quelli dopo, e l'avvio del server la
    ingoia loggando un avviso. Il risultato e' un database migrato a meta'
    che risponde 500 su ogni statistica, senza che niente lo dica a
    chiaro. Una colonna che serve a una funzione nuova non deve dipendere
    dalla riuscita di migrazioni che non c'entrano.

    Nota del 20/11/2026: oggi questa funzione e' una voce del registro di
    questo modulo. La lezione di cui sopra sopravvive nella regola del
    registro: ogni voce e' separata, e quella che fallisce ferma l'avvio
    dicendo QUALE e' caduta, invece di far saltare in silenzio le altre.
    """
    with database.engine.connect() as conn:
        for tabella in ("reading_sessions", "orphan_reading_sessions"):
            colonne = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({tabella})")}
            if colonne and "fraction_read" not in colonne:
                conn.exec_driver_sql(f"ALTER TABLE {tabella} ADD COLUMN fraction_read FLOAT")
                log_message("info", "system", f"Migrated {tabella}: added missing 'fraction_read' column.")
        conn.commit()


def rebuild_positions_per_user() -> None:
    """
    Aggiunge `user_id` a reading_positions e book_reading_coverage, e sposta
    il vincolo di unicita' da (biblioteca, libro) a (utente, biblioteca,
    libro).

    Perche' serve una RICOSTRUZIONE e non un ALTER: SQLite sa aggiungere una
    colonna, non sa cambiare un vincolo di unicita' dichiarato nella CREATE
    TABLE. Lasciando il vincolo vecchio, due persone non potrebbero avere una
    posizione sullo stesso libro — cioe' proprio la cosa che questa migrazione
    esiste per permettere. Quindi: tabella nuova, copia, scambio.

    L'attribuzione non e' un'ipotesi dove si puo' evitare che lo sia. Una
    posizione spinta da un dispositivo appartiene a chi possiede quel
    dispositivo; una copertura appartiene a chi ha le sessioni di lettura su
    quel libro. Solo dove non c'e' nessuno dei due indizi si ricade sul primo
    amministratore — che oggi, con un impianto a utente singolo, e' comunque
    la risposta giusta.

    Sta fuori da _ensure_schema_migrations per la ragione imparata a spese e
    scritta sopra: quella e' una sequenza lunga dove il primo passo che
    fallisce salta tutti quelli dopo.

    Nota del 20/11/2026: oggi questa funzione e' una voce del registro di
    questo modulo. La lezione di cui sopra sopravvive nella regola del
    registro: ogni voce e' separata, e quella che fallisce ferma l'avvio
    dicendo QUALE e' caduta, invece di far saltare in silenzio le altre.
    """
    with database.engine.connect() as conn:
        primo_admin = conn.exec_driver_sql(
            "SELECT id FROM users WHERE is_admin = 1 ORDER BY id LIMIT 1"
        ).fetchone()
        if not primo_admin:
            primo_admin = conn.exec_driver_sql("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
        # Nessun utente: e' un database appena creato, create_all fara' le
        # tabelle gia' nella forma nuova e non c'e' niente da migrare.
        if not primo_admin:
            return
        ripiego = primo_admin[0]

        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(reading_positions)")}
        if colonne and "user_id" not in colonne:
            conn.exec_driver_sql("""
                CREATE TABLE reading_positions_nuova (
                    id INTEGER NOT NULL PRIMARY KEY,
                    user_id INTEGER REFERENCES users(id),
                    library VARCHAR NOT NULL DEFAULT 'default',
                    calibre_book_id INTEGER NOT NULL,
                    device_id INTEGER REFERENCES devices(id) ON DELETE SET NULL,
                    device_name VARCHAR,
                    percentage FLOAT NOT NULL,
                    progress VARCHAR NOT NULL,
                    coverage_percent FLOAT,
                    updated_at DATETIME,
                    UNIQUE (user_id, library, calibre_book_id)
                )
            """)
            conn.exec_driver_sql(f"""
                INSERT INTO reading_positions_nuova
                    (id, user_id, library, calibre_book_id, device_id, device_name,
                     percentage, progress, coverage_percent, updated_at)
                SELECT p.id,
                       COALESCE((SELECT d.user_id FROM devices d WHERE d.id = p.device_id), {ripiego}),
                       p.library, p.calibre_book_id, p.device_id, p.device_name,
                       p.percentage, p.progress, p.coverage_percent, p.updated_at
                FROM reading_positions p
            """)
            conn.exec_driver_sql("DROP TABLE reading_positions")
            conn.exec_driver_sql("ALTER TABLE reading_positions_nuova RENAME TO reading_positions")
            conn.exec_driver_sql("CREATE INDEX ix_reading_positions_user_id ON reading_positions (user_id)")
            log_message("info", "system", "reading_positions: added user_id and rebuilt the uniqueness constraint.")

        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(book_reading_coverage)")}
        if colonne and "user_id" not in colonne:
            conn.exec_driver_sql("""
                CREATE TABLE book_reading_coverage_nuova (
                    id INTEGER NOT NULL PRIMARY KEY,
                    user_id INTEGER REFERENCES users(id),
                    library VARCHAR NOT NULL DEFAULT 'default',
                    calibre_book_id INTEGER NOT NULL,
                    bins BLOB NOT NULL,
                    coverage FLOAT NOT NULL DEFAULT 0.0,
                    updated_at DATETIME,
                    UNIQUE (user_id, library, calibre_book_id)
                )
            """)
            conn.exec_driver_sql(f"""
                INSERT INTO book_reading_coverage_nuova
                    (id, user_id, library, calibre_book_id, bins, coverage, updated_at)
                SELECT c.id,
                       COALESCE((SELECT s.user_id FROM reading_sessions s
                                 WHERE s.library = c.library
                                   AND s.calibre_book_id = c.calibre_book_id
                                 LIMIT 1), {ripiego}),
                       c.library, c.calibre_book_id, c.bins, c.coverage, c.updated_at
                FROM book_reading_coverage c
            """)
            conn.exec_driver_sql("DROP TABLE book_reading_coverage")
            conn.exec_driver_sql("ALTER TABLE book_reading_coverage_nuova RENAME TO book_reading_coverage")
            conn.exec_driver_sql("CREATE INDEX ix_book_reading_coverage_user_id ON book_reading_coverage (user_id)")
            log_message("info", "system", "book_reading_coverage: added user_id and rebuilt the uniqueness constraint.")

        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(stats_cache)")}
        if colonne and "user_id" not in colonne:
            # Stessa ricostruzione, stessa ragione: `library` era UNIQUE da
            # sola, quindi due utenti non potrebbero avere la propria cache
            # della stessa biblioteca.
            #
            # Le righe vecchie si buttano invece di attribuirle, ed e' una
            # scelta: erano aggregati calcolati su TUTTE le sessioni insieme,
            # quindi non appartengono a nessuno in particolare. Darle al
            # primo amministratore vorrebbe dire mostrargli numeri gonfiati
            # fino al primo ricalcolo. Meglio nessuna cache: l'endpoint
            # ricade sul calcolo dal vivo, e il ciclo di sfondo la rifa'
            # giusta entro pochi secondi dall'avvio.
            conn.exec_driver_sql("DROP TABLE stats_cache")
            conn.exec_driver_sql("""
                CREATE TABLE stats_cache (
                    id INTEGER NOT NULL PRIMARY KEY,
                    user_id INTEGER REFERENCES users(id),
                    library VARCHAR NOT NULL,
                    summary_json TEXT NOT NULL,
                    raw_json TEXT NOT NULL,
                    timeline_json TEXT NOT NULL,
                    computed_at DATETIME,
                    UNIQUE (user_id, library)
                )
            """)
            conn.exec_driver_sql("CREATE INDEX ix_stats_cache_user_id ON stats_cache (user_id)")
            log_message("info", "system",
                        "stats_cache: rebuilt per user (the old rows were aggregated across everyone).")

        conn.commit()


def add_missing_columns_and_hot_indexes() -> None:
    """
    create_all() (in main.py's lifespan) only ever creates TABLES that don't
    exist yet — it never alters an existing one, so a column added to a
    model after app.db was first created (e.g. sync_queue.library, added
    for multi-library device queueing) silently never appears in a real,
    already-running deployment's database. That surfaced as a genuine 500 on
    GET /api/devices ("no such column: sync_queue.library") on a database
    that predated the column. ADD COLUMN is idempotent-checked here so this
    runs safely on every startup, including ones that already have it.
    """
    with database.engine.connect() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(sync_queue)")}
        # Dallo stacco della 7a i modelli non creano piu' sync_queue (la 40 la
        # toglie): un database senza la tabella non ha colonne da aggiungere.
        if existing and "library" not in existing:
            conn.exec_driver_sql("ALTER TABLE sync_queue ADD COLUMN library VARCHAR NOT NULL DEFAULT 'default'")
            conn.commit()
            log_message("info", "system", "Migrated sync_queue: added missing 'library' column.")

        # Permessi (28/09/2026). Le colonne nascono con il valore piu'
        # prudente — nessun permesso — e la migrazione qui sotto
        # (_migra_permessi) li assegna guardando chi c'era gia'.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(users)")}
        for col, ddl in (
            ("is_founder", "ALTER TABLE users ADD COLUMN is_founder BOOLEAN NOT NULL DEFAULT 0"),
            ("can_create_libraries", "ALTER TABLE users ADD COLUMN can_create_libraries BOOLEAN NOT NULL DEFAULT 0"),
            ("can_create_users", "ALTER TABLE users ADD COLUMN can_create_users BOOLEAN NOT NULL DEFAULT 0"),
            ("can_manage_permissions", "ALTER TABLE users ADD COLUMN can_manage_permissions BOOLEAN NOT NULL DEFAULT 0"),
            ("can_register_devices", "ALTER TABLE users ADD COLUMN can_register_devices BOOLEAN NOT NULL DEFAULT 1"),
            ("can_edit_authors", "ALTER TABLE users ADD COLUMN can_edit_authors BOOLEAN NOT NULL DEFAULT 0"),
        ):
            if col not in existing:
                conn.exec_driver_sql(ddl)
                log_message("info", "system", f"Migrated users: added missing '{col}' column.")

        # L'identita' durevole delle note (05/11/2026). La colonna nasce
        # VUOTA e non con un valore predefinito: un `DEFAULT` nell'ALTER
        # TABLE sarebbe lo stesso per tutte le righe, e qui ogni riga vuole
        # un nome suo. A riempirle ci pensa
        # `identita_durevole.assegna_mancanti`, chiamata all'accensione —
        # vedi `lifespan`.
        for tabella in ("highlights", "orphan_highlights"):
            colonne = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({tabella})")}
            if colonne and "id_durevole" not in colonne:
                conn.exec_driver_sql(f"ALTER TABLE {tabella} ADD COLUMN id_durevole VARCHAR")
                # L'indice unico si crea a parte: ALTER TABLE ADD COLUMN in
                # SQLite non accetta UNIQUE. Dopo il riempimento sarebbe
                # troppo tardi per accorgersi di un doppione, quindi si crea
                # prima — su una colonna tutta vuota, dove `NULL` non conta
                # come doppione.
                conn.exec_driver_sql(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS ix_{tabella}_id_durevole "
                    f"ON {tabella} (id_durevole)"
                )
                conn.commit()
                log_message("info", "system", f"Migrated {tabella}: added missing 'id_durevole' column.")

        # «Rimanda questo libro da zero» (05/11/2026): un'istruzione per il
        # plugin degli appunti. Nasce nulla, cioe' «niente da rifare», che e'
        # la verita' per ogni libro deciso prima che questa colonna esistesse.
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(decisioni_di_appunti)")}
        if colonne and "rifai_dal" not in colonne:
            conn.exec_driver_sql("ALTER TABLE decisioni_di_appunti ADD COLUMN rifai_dal DATETIME")
            conn.commit()
            log_message("info", "system", "Migrated decisioni_di_appunti: added missing 'rifai_dal' column.")

        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(libraries)")}
        if "owner_id" not in existing:
            conn.exec_driver_sql("ALTER TABLE libraries ADD COLUMN owner_id INTEGER")
            log_message("info", "system", "Migrated libraries: added missing 'owner_id' column.")

        # Qualita' degli EPUB (14/11/2026). La tabella `qualita_libri` nasce
        # da create_all; qui servono solo le due colonne sulle righe di
        # ingest, che la tabella ce l'hanno gia'.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(ingested_books)")}
        for col, ddl in (
            ("qualita_punteggio", "ALTER TABLE ingested_books ADD COLUMN qualita_punteggio INTEGER"),
            ("qualita_json", "ALTER TABLE ingested_books ADD COLUMN qualita_json TEXT"),
        ):
            if col not in existing:
                conn.exec_driver_sql(ddl)
                log_message("info", "system", f"Migrated ingested_books: added missing '{col}' column.")

        # Sync protocol v2 (cantiere A1): device-level plugin/telemetry fields.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(devices)")}
        device_columns = (
            ("plugin_version", "ALTER TABLE devices ADD COLUMN plugin_version VARCHAR"),
            ("last_seen_at", "ALTER TABLE devices ADD COLUMN last_seen_at DATETIME"),
            ("delete_policy", "ALTER TABLE devices ADD COLUMN delete_policy VARCHAR NOT NULL DEFAULT 'ask'"),
            # Spazio del volume dei libri, dal plugin v0.6.15 (storage_used
            # c'era gia' e nessuno l'aveva mai riempito).
            ("storage_total", "ALTER TABLE devices ADD COLUMN storage_total INTEGER"),
            ("storage_available", "ALTER TABLE devices ADD COLUMN storage_available INTEGER"),
        )
        for col, ddl in device_columns:
            if col not in existing:
                conn.exec_driver_sql(ddl)
                log_message("info", "system", f"Migrated devices: added missing '{col}' column.")

        # Sync protocol v2: device_books becomes the per-device DESIRED state.
        # Pre-existing rows were only ever written as "confirmed on device",
        # so they default to 'synced'.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(device_books)")}
        device_book_columns = (
            ("status", "ALTER TABLE device_books ADD COLUMN status VARCHAR NOT NULL DEFAULT 'synced'"),
            ("delivery_hash", "ALTER TABLE device_books ADD COLUMN delivery_hash VARCHAR"),
            ("device_path", "ALTER TABLE device_books ADD COLUMN device_path VARCHAR"),
            ("device_pages", "ALTER TABLE device_books ADD COLUMN device_pages INTEGER"),
            ("device_pages_updated_at", "ALTER TABLE device_books ADD COLUMN device_pages_updated_at DATETIME"),
            ("requested_by", "ALTER TABLE device_books ADD COLUMN requested_by VARCHAR"),
            ("last_error", "ALTER TABLE device_books ADD COLUMN last_error VARCHAR"),
            ("updated_at", "ALTER TABLE device_books ADD COLUMN updated_at DATETIME"),
            ("removed_at", "ALTER TABLE device_books ADD COLUMN removed_at DATETIME"),
            ("created_at", "ALTER TABLE device_books ADD COLUMN created_at DATETIME"),
        )
        created_at_added = "created_at" not in existing
        for col, ddl in device_book_columns:
            if col not in existing:
                conn.exec_driver_sql(ddl)
                log_message("info", "system", f"Migrated device_books: added missing '{col}' column.")
        if created_at_added:
            # SQLite's ADD COLUMN can't backfill a dynamic default for rows
            # that already existed — synced_at is the closest real value we
            # have for them (better than leaving "Aggiunto" blank).
            conn.exec_driver_sql("UPDATE device_books SET created_at = synced_at WHERE created_at IS NULL")
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_device_books_status ON device_books (status)")
        conn.commit()

        # "Da rivedere" page (Cantiere: pagina dettagliata libri da rivedere):
        # unifies the previously device-local-only "nessun match" case with
        # the already-server-side "match found but skipped" case, plus a
        # web-queued pending action applied by the plugin on its next sync.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(device_flagged_books)")}
        flagged_book_columns = (
            ("match_status", "ALTER TABLE device_flagged_books ADD COLUMN match_status VARCHAR NOT NULL DEFAULT 'flagged_started'"),
            ("local_percent_read", "ALTER TABLE device_flagged_books ADD COLUMN local_percent_read FLOAT"),
            ("local_highlights_count", "ALTER TABLE device_flagged_books ADD COLUMN local_highlights_count INTEGER"),
            ("pending_action", "ALTER TABLE device_flagged_books ADD COLUMN pending_action VARCHAR"),
            ("pending_action_library", "ALTER TABLE device_flagged_books ADD COLUMN pending_action_library VARCHAR"),
            ("pending_action_calibre_book_id", "ALTER TABLE device_flagged_books ADD COLUMN pending_action_calibre_book_id INTEGER"),
            ("pending_action_format", "ALTER TABLE device_flagged_books ADD COLUMN pending_action_format VARCHAR"),
            # Device-reported hash of the local file, needed by the 'pair'
            # action to record it against the chosen book even when it never
            # matches the server's own copy byte-for-byte.
            ("file_hash", "ALTER TABLE device_flagged_books ADD COLUMN file_hash VARCHAR"),
            # Autore indovinato da nome file/cartella lato plugin KOReader
            # (redesign vista Dispositivo) — righe segnalate da un plugin più
            # vecchio di questo campo restano semplicemente NULL.
            ("local_author", "ALTER TABLE device_flagged_books ADD COLUMN local_author VARCHAR"),
        )
        # Dalla migrazione 38 (tappa 4b) la tabella non nasce piu' su un
        # database nuovo: senza tabella non c'e' niente da aggiungere.
        for col, ddl in flagged_book_columns:
            if existing and col not in existing:
                conn.exec_driver_sql(ddl)
                log_message("info", "system", f"Migrated device_flagged_books: added missing '{col}' column.")
        conn.commit()

        # Distinguishes a hash computed from the server's own file
        # (trustworthy) from one merely recorded from a device's own report
        # (manual/fuzzy "Accoppia" — never independently verified) — see
        # book_hash_service.py. Existing rows predate this distinction and
        # were all computed the trustworthy way, hence DEFAULT 1.
        # Senza tabella (un database nuovo, dalla migrazione 38) non si fa niente.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(book_hashes)")}
        if existing and "verified" not in existing:
            conn.exec_driver_sql("ALTER TABLE book_hashes ADD COLUMN verified BOOLEAN NOT NULL DEFAULT 1")
            log_message("info", "system", "Migrated book_hashes: added missing 'verified' column.")
        if existing and "content_fingerprint" not in existing:
            conn.exec_driver_sql("ALTER TABLE book_hashes ADD COLUMN content_fingerprint VARCHAR")
            log_message("info", "system", "Migrated book_hashes: added missing 'content_fingerprint' column.")
        conn.commit()

        # Real reading-stats pipeline (was dead code before — see
        # stats_service.py): reading_sessions predates the `library` column
        # every other book-identifying table already requires.
        # Dalla 52 (A7j, 26/12/2026) `reading_sessions` non nasce piu' con
        # create_all: senza la tabella non c'e' niente da aggiungere.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(reading_sessions)")}
        if existing and "library" not in existing:
            conn.exec_driver_sql("ALTER TABLE reading_sessions ADD COLUMN library VARCHAR NOT NULL DEFAULT 'default'")
            log_message("info", "system", "Migrated reading_sessions: added missing 'library' column.")
        # Le userpatch riportate dal dispositivo (03/11/2026) — vedi
        # models.Device.patch_installate.
        existing_dev = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(devices)")}
        if "patch_installate" not in existing_dev:
            conn.exec_driver_sql("ALTER TABLE devices ADD COLUMN patch_installate VARCHAR")
            log_message("info", "system", "Migrated devices: added missing 'patch_installate' column.")
        # La coda dei dizionari chiesti dal portale (03/11/2026) — vedi
        # models.Device.dizionari_richiesti.
        if "dizionari_richiesti" not in existing_dev:
            conn.exec_driver_sql("ALTER TABLE devices ADD COLUMN dizionari_richiesti VARCHAR")
            log_message("info", "system", "Migrated devices: added missing 'dizionari_richiesti' column.")

        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(reading_positions)")}
        if "coverage_percent" not in existing:
            conn.exec_driver_sql("ALTER TABLE reading_positions ADD COLUMN coverage_percent FLOAT")
            log_message("info", "system", "Migrated reading_positions: added missing 'coverage_percent' column.")
        # Lo stato che il dispositivo dichiara ('reading'/'complete'/
        # 'abandoned') e il giorno in cui lo ha dichiarato — vedi il commento
        # su models.ReadingPosition.stato_lettura.
        for col, ddl in (
            ("stato_lettura", "ALTER TABLE reading_positions ADD COLUMN stato_lettura VARCHAR"),
            ("stato_dichiarato_il", "ALTER TABLE reading_positions ADD COLUMN stato_dichiarato_il DATETIME"),
        ):
            if col not in existing:
                conn.exec_driver_sql(ddl)
                log_message("info", "system", f"Migrated reading_positions: added missing '{col}' column.")
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(reading_sessions)")}
        if existing and "source" not in existing:
            conn.exec_driver_sql("ALTER TABLE reading_sessions ADD COLUMN source VARCHAR NOT NULL DEFAULT 'koreader'")
            log_message("info", "system", "Migrated reading_sessions: added missing 'source' column.")
        conn.commit()

        # Highlight.source: explicit provenance ('device'/'web'/'calibre'),
        # previously only inferable from device_id/cfi_start being set or not.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(highlights)")}
        source_added = "source" not in existing
        annot_id_added = "annot_id" not in existing
        if source_added:
            conn.exec_driver_sql("ALTER TABLE highlights ADD COLUMN source VARCHAR NOT NULL DEFAULT 'web'")
            log_message("info", "system", "Migrated highlights: added missing 'source' column.")
        if annot_id_added:
            conn.exec_driver_sql("ALTER TABLE highlights ADD COLUMN annot_id VARCHAR")
            log_message("info", "system", "Migrated highlights: added missing 'annot_id' column.")
        if source_added:
            # Best-effort backfill for rows that already existed: a device_id
            # means it came from KOReader sync; everything else was either
            # web-created or manual, both already defaulting to 'web'.
            conn.exec_driver_sql("UPDATE highlights SET source = 'device' WHERE device_id IS NOT NULL")
        if "position_status" not in existing:
            conn.exec_driver_sql("ALTER TABLE highlights ADD COLUMN position_status VARCHAR")
            log_message("info", "system", "Migrated highlights: added missing 'position_status' column.")
        conn.commit()

        # Chart builder v2 (Statistiche → Grafici personalizzati): optional
        # secondary grouping/series, its bar mode (grouped/stacked), and
        # persisted client-side filters — see SavedChart's own docstring for
        # why filters is a JSON blob while the rest stayed typed columns.
        # Pre-existing rows come back NULL for all three; the API layer
        # (_serialize_chart) and the frontend both already treat NULL the
        # same as "no secondary grouping / grouped mode / no filters".
        # v3 adds sort_by/sort_order (NULL = legacy ordering policy, see
        # SavedChart's own v3 docstring) — metric/filters_json's richer v3
        # shapes reuse the same untyped columns, no migration needed there.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(saved_charts)")}
        saved_chart_columns = (
            ("group_by_secondary", "ALTER TABLE saved_charts ADD COLUMN group_by_secondary VARCHAR"),
            ("chart_mode", "ALTER TABLE saved_charts ADD COLUMN chart_mode VARCHAR NOT NULL DEFAULT 'grouped'"),
            ("filters_json", "ALTER TABLE saved_charts ADD COLUMN filters_json TEXT"),
            ("sort_by", "ALTER TABLE saved_charts ADD COLUMN sort_by VARCHAR"),
            ("sort_order", "ALTER TABLE saved_charts ADD COLUMN sort_order VARCHAR"),
        )
        # Come `reading_sessions` qui sopra: dalla 52 la tabella non nasce
        # piu' con create_all.
        for col, ddl in saved_chart_columns:
            if existing and col not in existing:
                conn.exec_driver_sql(ddl)
                log_message("info", "system", f"Migrated saved_charts: added missing '{col}' column.")
        conn.commit()

        # Vocabulary Builder: on-demand dictionary lookup (services/
        # dictionary_service.py) — see VocabularyEntry's own docstring for
        # why these are never auto-populated on import.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(vocabulary_entries)")}
        vocabulary_columns = (
            ("definition", "ALTER TABLE vocabulary_entries ADD COLUMN definition TEXT"),
            ("definition_source", "ALTER TABLE vocabulary_entries ADD COLUMN definition_source VARCHAR"),
            ("definition_fetched_at", "ALTER TABLE vocabulary_entries ADD COLUMN definition_fetched_at DATETIME"),
        )
        for col, ddl in vocabulary_columns:
            if col not in existing:
                conn.exec_driver_sql(ddl)
                log_message("info", "system", f"Migrated vocabulary_entries: added missing '{col}' column.")
        conn.commit()

        # Ingest page: editor esteso (serie/lingua/isbn) + copertina reale
        # estratta dall'EPUB (vedi services/metadata_parser.py e
        # services/watcher.py::stage_ingest_file).
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(ingested_books)")}
        ingested_book_columns = (
            ("series", "ALTER TABLE ingested_books ADD COLUMN series VARCHAR"),
            ("series_index", "ALTER TABLE ingested_books ADD COLUMN series_index FLOAT"),
            ("language", "ALTER TABLE ingested_books ADD COLUMN language VARCHAR"),
            ("isbn", "ALTER TABLE ingested_books ADD COLUMN isbn VARCHAR"),
        )
        for col, ddl in ingested_book_columns:
            if col not in existing:
                conn.exec_driver_sql(ddl)
                log_message("info", "system", f"Migrated ingested_books: added missing '{col}' column.")
        conn.commit()

        # Esito dello scraping autori, per non ritentare alla cieca — vedi
        # models.AuthorMetadata per cosa significa ciascuno stato.
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(author_metadata)")}
        author_meta_columns = (
            ("scrape_status", "ALTER TABLE author_metadata ADD COLUMN scrape_status VARCHAR"),
            ("scrape_detail", "ALTER TABLE author_metadata ADD COLUMN scrape_detail VARCHAR"),
            ("scrape_attempts", "ALTER TABLE author_metadata ADD COLUMN scrape_attempts INTEGER NOT NULL DEFAULT 0"),
            ("next_retry_at", "ALTER TABLE author_metadata ADD COLUMN next_retry_at DATETIME"),
            # Anagrafica da Wikidata — vedi models.AuthorMetadata.
            ("wikidata_qid", "ALTER TABLE author_metadata ADD COLUMN wikidata_qid VARCHAR"),
            ("gender", "ALTER TABLE author_metadata ADD COLUMN gender VARCHAR"),
            ("nationality", "ALTER TABLE author_metadata ADD COLUMN nationality VARCHAR"),
            ("birth_date", "ALTER TABLE author_metadata ADD COLUMN birth_date VARCHAR"),
            ("death_date", "ALTER TABLE author_metadata ADD COLUMN death_date VARCHAR"),
            ("occupations", "ALTER TABLE author_metadata ADD COLUMN occupations VARCHAR"),
            ("wikidata_fetched_at", "ALTER TABLE author_metadata ADD COLUMN wikidata_fetched_at DATETIME"),
        )
        for col, ddl in author_meta_columns:
            if col not in existing:
                conn.exec_driver_sql(ddl)
                log_message("info", "system", f"Migrated author_metadata: added missing '{col}' column.")
        if "scrape_status" not in existing:
            # Righe gia' esistenti: si deduce l'esito da cio' che contengono,
            # cosi' il primo giro dopo l'aggiornamento non riparte da zero su
            # seicento autori gia' scaricati.
            conn.exec_driver_sql(
                "UPDATE author_metadata SET scrape_status = CASE "
                "  WHEN image_cached IS NOT NULL THEN 'ok' "
                "  WHEN bio_it IS NOT NULL OR bio_en IS NOT NULL THEN 'no_image' "
                "  WHEN last_scraped_at IS NOT NULL THEN 'no_page' "
                "  ELSE NULL END"
            )
        conn.commit()

        # Indici sulle colonne su cui il progetto filtra sempre. Le tabelle
        # sono nate con il solo indice sulla chiave primaria, quindi ogni
        # "quante evidenziazioni ha questo libro?" e ogni finestra temporale
        # delle statistiche facevano una scansione completa: misurato su una
        # libreria da 1.229 libri, il conteggio evidenziazioni per la pagina
        # Dispositivi passa da 717 ms a 8 ms. Costo: qualche centinaio di KB
        # e una scrittura marginalmente piu' lenta, su tabelle che si leggono
        # ordini di grandezza piu' spesso di quanto si scrivano.
        #
        # deleted_at nell'indice delle evidenziazioni perche' la cancellazione
        # e' logica: ogni query utile porta con se' "deleted_at IS NULL", e
        # tenerla dentro rende l'indice copertura sufficiente per il conteggio.
        for ddl in (
            "CREATE INDEX IF NOT EXISTS ix_highlights_book ON highlights (library, calibre_book_id, deleted_at)",
            "CREATE INDEX IF NOT EXISTS ix_reading_sessions_book ON reading_sessions (library, calibre_book_id)",
            "CREATE INDEX IF NOT EXISTS ix_reading_sessions_start ON reading_sessions (start_time)",
            # Le tre tabelle su cui book_hash_service risolve un hash
            # KOReader, in cascata, a ogni annotazione e a ogni posizione
            # che arriva da un dispositivo.
            "CREATE INDEX IF NOT EXISTS ix_book_hashes_file_hash ON book_hashes (file_hash)",
            "CREATE INDEX IF NOT EXISTS ix_book_hash_history_file_hash ON book_hash_history (file_hash)",
            "CREATE INDEX IF NOT EXISTS ix_device_books_delivery_hash ON device_books (device_id, delivery_hash)",
            "CREATE INDEX IF NOT EXISTS ix_reading_positions_book ON reading_positions (library, calibre_book_id)",
            "CREATE INDEX IF NOT EXISTS ix_device_books_book ON device_books (library, calibre_book_id)",
        ):
            # Le tabelle delle impronte vecchie non nascono piu' su un
            # database nuovo (migrazione 38): il loro indice si salta.
            tabella = ddl.split(" ON ")[1].split(" (")[0]
            if not conn.exec_driver_sql(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (tabella,)).first():
                continue
            conn.exec_driver_sql(ddl)
        conn.commit()


def hash_device_tokens() -> None:
    """
    I token dei dispositivi diventano impronte SHA-256 (20/11/2026,
    revisione critica del 19/11, punto C2/D1).

    **Il problema.** La colonna `devices.device_token` teneva il token in
    chiaro: chi leggeva app.db — o un suo backup — aveva i token funzionanti
    di tutti i lettori. I token d'applicazione la strada giusta ce l'hanno
    dal 05/11 (`token_applicazione.token_hash`); questa voce porta i
    dispositivi sulla stessa.

    **Cosa fa, in due passi idempotenti.**

    1. Rinomina la colonna in `device_token_hash` — il nome che dice il
       vero — e rifa' l'indice unico col nome che create_all darebbe oggi
       (SQLite fa seguire l'indice alla colonna ma non lo rinomina, e il
       vincolo fresh == migrated vale anche per i nomi degli indici). Su un
       database nuovo la colonna nasce gia' col nome giusto e il passo e'
       un no-op.

    2. Trasforma in impronta (`sha256(token).hexdigest()`) ogni valore
       ancora in chiaro. **Il criterio di riconoscimento**: un token in
       chiaro comincia per `kolibre_tok_` (e' cosi' che nasce in
       /register, ed e' il primo controllo di auth.get_current_device: un
       valore senza prefisso non ha mai potuto autenticare); un'impronta
       sono 64 cifre esadecimali e non puo' cominciare cosi' ('k' non e'
       una cifra hex). Quindi rifare girare la voce non doppia-hasha, e i
       valori gia' migrati non si toccano.

    **Nessun riaccoppiamento**: il dispositivo possiede il chiaro e continua
    a mandarlo; sha256(chiaro) ritrova esattamente la riga di prima.
    """
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(devices)")}
        if not colonne:
            return
        if "device_token" in colonne and "device_token_hash" not in colonne:
            conn.exec_driver_sql(
                "ALTER TABLE devices RENAME COLUMN device_token TO device_token_hash"
            )
            conn.exec_driver_sql("DROP INDEX IF EXISTS ix_devices_device_token")
            conn.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_devices_device_token_hash "
                "ON devices (device_token_hash)"
            )
            log_message("info", "system",
                        "devices: renamed device_token to device_token_hash.")
        if "device_token_hash" in colonne or "device_token" in colonne:
            in_chiaro = conn.exec_driver_sql(
                "SELECT id, device_token_hash FROM devices "
                "WHERE device_token_hash LIKE 'kolibre_tok_%'"
            ).fetchall()
            for device_id, token in in_chiaro:
                conn.exec_driver_sql(
                    "UPDATE devices SET device_token_hash = ? WHERE id = ?",
                    (hashlib.sha256(token.encode("utf-8")).hexdigest(), device_id),
                )
            if in_chiaro:
                log_message("info", "system",
                            f"devices: hashed {len(in_chiaro)} clear-text device token(s).")
        conn.commit()


def drop_device_folder_layout() -> None:
    """
    Toglie la colonna `devices.folder_layout` (20/11/2026, revisione
    critica del 19/11, punto B8).

    **Il contesto.** La colonna diceva al plugin KOReader come disporre i
    libri sul dispositivo: "author" (una cartella per autore) o "flat"
    (tutti i file in una cartella sola). Si e' sempre usato solo
    "author" — verificato in sola lettura sul server: TUTTI e 4 i
    dispositivi reali ce l'hanno — e si e' deciso di togliere l'opzione a
    tutto tondo: «crea meno confusione». Il valore non e' piu' una scelta,
    e' IL comportamento: il plugin continua a riceverlo, hardcoded
    "author", dalla risposta del sync (la zeppa sta in services/operations/devices_sync.py e
    muore con la rottura d'API di B1).

    **Perche' un DROP COLUMN semplice basta.** SQLite sa fare
    `ALTER TABLE ... DROP COLUMN` dalla 3.35 (il Python 3.11 di Homebrew ne
    porta una ben piu' nuova), purche' la colonna non compaia in indici,
    vincoli UNIQUE/PK o colonne generate — e `folder_layout` non compare in
    nessuno dei tre: era una Column(String) nuda, senza indice (l'unico
    indice di devices e' quello sull'impronta del token). Niente
    ricostruzione della tabella, al contrario della voce 3.

    **Idempotente per controllo preventivo**: su un database che la colonna
    non ce l'ha piu' — o non l'ha mai avuta, come uno nuovo nato da
    create_all col modello di oggi — e' un no-op, ed e' cosi' che regge il
    vincolo fresh == migrated.
    """
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(devices)")}
        if "folder_layout" in colonne:
            conn.exec_driver_sql("ALTER TABLE devices DROP COLUMN folder_layout")
            log_message("info", "system",
                        "devices: dropped 'folder_layout' (the option is gone; the plugin "
                        "still receives a hardcoded 'author' until the B1 API break).")
        conn.commit()


def add_exact_chars_to_reading_sessions() -> None:
    """
    Le colonne della misura ESATTA su `reading_sessions` (20/11/2026,
    passo 4 delle statistiche in caratteri — decisione del 19/11).

    **Il contesto.** Dal 19/11 il dispositivo manda una riga per pagina
    visitata (tabella `letture_di_pagina`: xpointer piu' conteggio caratteri)
    e il server la risolve in caratteri assoluti col proprio indice. Le
    sessioni pero' continuavano a stimare i caratteri da `fraction_read`
    (che presume ogni pagina lunga uguale — misurato: la pagina 12 su 248 de
    «La linea d'ombra» e' il 4,8% del libro in pagine e l'1,8% in caratteri).
    Queste quattro colonne portano il dato vero sulla sessione, dove c'e':

      * `chars_read`  — caratteri davvero letti (somma delle righe esatte);
      * `char_start`, `char_end` — inizio e fine in caratteri assoluti;
      * `exact`       — il distintivo binario: 0 stimata, 1 esatta.

    **Ammesse vuote per disegno**: le sessioni vecchie, quelle del lettore
    web e quelle dei dispositivi senza plugin 0.24.0 restano stimate
    (`exact` = 0, il default di ogni riga esistente). Nessun backfill qui:
    il riempimento lo fa `letture_service.derive_reading_sessions`, che e'
    idempotente e rieseguibile su tutto lo storico — e' la migrazione a dare
    il posto, non il valore.

    **Idempotente per controllo preventivo**, come ogni voce additiva: su un
    database nuovo le colonne nascono gia' da create_all col modello di oggi
    e il giro e' un no-op (fresh == migrated).
    """
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(reading_sessions)")}
        if not colonne:
            return
        for col, ddl in (
            ("chars_read", "ALTER TABLE reading_sessions ADD COLUMN chars_read INTEGER"),
            ("char_start", "ALTER TABLE reading_sessions ADD COLUMN char_start INTEGER"),
            ("char_end", "ALTER TABLE reading_sessions ADD COLUMN char_end INTEGER"),
            ("exact", "ALTER TABLE reading_sessions ADD COLUMN exact INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in colonne:
                conn.exec_driver_sql(ddl)
                log_message("info", "system",
                            f"reading_sessions: added missing '{col}' column (exact character measure).")
        conn.commit()


def add_owner_to_ingested_books() -> None:
    """
    La colonna `user_id` su `ingested_books` (21/11/2026: la cartella di
    ingest diventa per utente — richiesta del 03/11).

    **Il contesto.** La cartella di ingest era una sola per tutti e la
    tabella dei file in attesa non aveva un proprietario: con due persone,
    la pagina Ingest mostrava a ciascuno i file degli altri. Da oggi dentro
    `data/ingest` c'e' una sottocartella per utente (`<id>-<username>`,
    creata da sola all'avvio e alla creazione dell'utente — vedi
    services/ingest_folders.py), il watcher attribuisce il proprietario dal
    percorso, e l'upload dal web salva nella cartella di chi carica.

    **Nessun backfill, di proposito.** Le righe esistenti restano NULL:
    sono nate quando il proprietario non si registrava, e attribuirle ora
    sarebbe un'ipotesi — la regola del progetto e' non dedurre mai un dato
    dell'utente. NULL significa «di prima, o dalla radice di ingest», e
    quelle righe le vede (e le lavora) solo l'amministratore, com'era di
    fatto ieri per tutto.

    **Idempotente per controllo preventivo**: su un database nuovo la
    colonna e l'indice nascono gia' da create_all col modello di oggi
    (`index=True` sul modello produce lo stesso nome `ix_ingested_books_
    user_id`), e il giro e' un no-op — fresh == migrated, indice compreso.
    """
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(ingested_books)")}
        if not colonne:
            return
        if "user_id" not in colonne:
            conn.exec_driver_sql(
                "ALTER TABLE ingested_books ADD COLUMN user_id INTEGER REFERENCES users(id)"
            )
            log_message("info", "system", "Migrated ingested_books: added missing 'user_id' column.")
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_ingested_books_user_id ON ingested_books (user_id)"
        )
        conn.commit()


def add_pages_to_ingested_books() -> None:
    """
    La colonna `pages` su `ingested_books` (22/11/2026, richiesta esplicita:
    «nell'ingest deve caricare anche le pagine di lunghezza del libro»).

    **Il contesto.** Le pagine si contavano solo all'importazione, quando il
    file entra in biblioteca. Ma il numero serve PRIMA: molto spesso si
    scaricano due copie simili dello stesso libro per tenerne una, e la
    lunghezza e' uno dei criteri per scegliere. Da oggi il conteggio parte
    in sottofondo appena il file e' in attesa (services/ingest_pages.py) e
    si salva qui; le righe esistenti restano NULL e si contano al primo
    caricamento della pagina Ingest (il ripasso in services/operations/ingest.py).

    **Idempotente per controllo preventivo**: su un database nuovo la
    colonna nasce gia' da create_all col modello di oggi e il giro e' un
    no-op — fresh == migrated. Niente indice: non si filtra mai per pagine.
    """
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(ingested_books)")}
        if not colonne:
            return
        if "pages" not in colonne:
            conn.exec_driver_sql("ALTER TABLE ingested_books ADD COLUMN pages INTEGER")
            log_message("info", "system", "Migrated ingested_books: added missing 'pages' column.")
        conn.commit()


def add_record_only_to_ingested_books() -> None:
    """
    Le colonne `record_only` e `pubdate` su `ingested_books` (23/11/2026:
    la scheda fantasma passa da Ingest, per scelta).

    **Il contesto.** L'importazione per ISBN creava la scheda direttamente
    in biblioteca; si e' voluto che creasse invece una voce di Ingest
    come per i file, da importare dopo. Una voce cosi' non ha un file:
    `record_only=1` lo dichiara (file_path resta la stringa vuota), e
    `pubdate` tiene la data trovata dalle fonti fino all'importazione.

    **Idempotente per controllo preventivo**: su un database nuovo le
    colonne nascono da create_all col modello di oggi e il giro e' un
    no-op — fresh == migrated. Le righe esistenti sono tutte file veri:
    il DEFAULT 0 dice esattamente quello.
    """
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(ingested_books)")}
        if not colonne:
            return
        if "record_only" not in colonne:
            conn.exec_driver_sql(
                "ALTER TABLE ingested_books ADD COLUMN record_only BOOLEAN NOT NULL DEFAULT 0"
            )
            log_message("info", "system", "Migrated ingested_books: added missing 'record_only' column.")
        if "pubdate" not in colonne:
            conn.exec_driver_sql("ALTER TABLE ingested_books ADD COLUMN pubdate VARCHAR")
            log_message("info", "system", "Migrated ingested_books: added missing 'pubdate' column.")
        conn.commit()


def drop_google_books_api_key_setting() -> None:
    """
    Cancella l'impostazione `google_books_api_key` da `app_settings`
    (23/11/2026).

    **Il contesto.** La chiave API di Google Books era stata aggiunta la
    mattina stessa per rianimare il cercametadati (l'API ufficiale senza
    chiave risponde 429 in permanenza); si e' deciso di toglierla —
    basta il ripiego sul vecchio feeds di Google, il trucco di Calibre —
    e una chiave eventualmente gia' incollata e' un segreto che non deve
    restare orfano nel database. Da rivalutare in futuro.

    **Idempotente per natura**: un DELETE su una riga che non c'e' e' un
    no-op, e su un database nuovo la tabella e' vuota — fresh == migrated.
    Nel log finisce solo il fatto, mai il valore.
    """
    with database.engine.connect() as conn:
        tabelle = {row[0] for row in conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='app_settings'")}
        if not tabelle:
            return
        esito = conn.exec_driver_sql(
            "DELETE FROM app_settings WHERE key = 'google_books_api_key'")
        if esito.rowcount:
            log_message("info", "system",
                        "Migrated app_settings: removed the stored Google Books API key.")
        conn.commit()


def add_clean_columns_to_reading_sessions() -> None:
    """
    Le quattro colonne dei valori RIPULITI su `reading_sessions`
    (23/11/2026, decisioni sul lavoro delle statistiche).

    **Il contesto.** I grezzi restano grezzi; la pulizia (sfoglio scartato,
    intervalli uniti, delta delle note, tetto della pagina aperta) vive in
    colonne accanto, ricalcolate da zero dalla derivazione. NULL = non
    calcolabile: i pannelli ricadono sulla stima come hanno sempre fatto.

    **Idempotente per controllo preventivo**: su un database nuovo le
    colonne nascono da create_all col modello di oggi — fresh == migrated.
    """
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(reading_sessions)")}
        if not colonne:
            return
        for nome in ("chars_read_clean", "chars_new", "note_time", "duration_clean"):
            if nome not in colonne:
                conn.exec_driver_sql(f"ALTER TABLE reading_sessions ADD COLUMN {nome} INTEGER")
                log_message("info", "system",
                            f"Migrated reading_sessions: added missing '{nome}' column.")
        conn.commit()


def reset_reading_coverage_for_clean_rebuild() -> None:
    """
    Svuota le mappe di copertura, per la ricostruzione pulita
    (23/11/2026, decisione esplicita: scelta (a) — «pazienza se
    perdiamo vecchi dati, soprattutto quelli del web reader»).

    **Il contesto.** Le mappe erano state accese anche dallo sfoglio (che
    da oggi non conta piu') e la mappa e' un OR che non si spegne mai:
    l'unico modo di toglierlo e' ricostruire da zero. Il giro quotidiano,
    che parte all'avvio del server, le ricostruisce subito dai grezzi
    conservati (i backup statistics.sqlite3 e le righe in caratteri). Si
    perdono SOLO i segni del lettore web, che un grezzo non ce l'hanno —
    canale spento di serie, perdita accettata.

    **Idempotente per natura**: un DELETE su una tabella gia' vuota e' un
    no-op, e su un database nuovo non c'e' niente da svuotare.
    """
    with database.engine.connect() as conn:
        tabelle = {row[0] for row in conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='book_reading_coverage'")}
        if not tabelle:
            return
        esito = conn.exec_driver_sql("DELETE FROM book_reading_coverage")
        if esito.rowcount:
            log_message("info", "system",
                        f"Migrated book_reading_coverage: cleared {esito.rowcount} map(s) "
                        "for the clean rebuild (skim marks removed; web marks lost by decision).")
        conn.commit()


#: Le due impronte da scartare: due file `calibre_bookmarks` aperti sul
#: KOReader del macOS, che book_hash_history riconduce a due libri veri e
#: che una «lettura» di una pagina su un totale di una copriva al 100%.
_IMPRONTE_CALIBRE_BOOKMARKS = (
    "c21c87ed931ae5202a8183c7c3c7b0d4",
    "df5830a45a827427a716c2e38fd3ef2c",
)


def discard_calibre_bookmarks_hashes() -> None:
    """
    Scarta le due impronte `calibre_bookmarks` (23/11/2026: «scarta
    pure»), e toglie le mappe dei libri a cui risolvevano.

    **Il contesto.** Non sono libri: sono due file di appoggio aperti sul
    lettore del computer. Risolvevano ai libri 1082 e 1113 tramite lo
    storico delle impronte e li davano letti al 100%. Lo scarto da solo non
    bastava — valeva solo per le impronte sconosciute — e
    `process_statistics_db` adesso lo fa vincere anche su quelle che
    risolvono: al primo giro le due sessioni nate da loro si cancellano, e
    le mappe si ricostruiscono senza di loro. Qui si toglie anche la
    `coverage_percent` delle due posizioni, che ne era la copia; la
    `percentage` della posizione e' un altro dato (dove il lettore dice di
    essere) e resta com'e'.

    **Idempotente, e un no-op altrove**: le impronte si scartano solo se
    questa istanza le conosce davvero (book_hashes o book_hash_history), e
    un INSERT gia' fatto non si ripete. Su un database nuovo non c'e'
    niente — fresh == migrated. Niente nomi di biblioteca: le identita' si
    leggono dalle tabelle.
    """
    with database.engine.connect() as conn:
        tabelle = {row[0] for row in conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        richieste = {"stats_hash_discards", "book_hash_history", "book_hashes"}
        if not richieste <= tabelle:
            return
        scartate = 0
        for md5 in _IMPRONTE_CALIBRE_BOOKMARKS:
            identita = conn.exec_driver_sql(
                "SELECT library, calibre_book_id FROM book_hash_history WHERE file_hash = ? "
                "UNION SELECT library, calibre_book_id FROM book_hashes WHERE file_hash = ?",
                (md5, md5)).fetchall()
            if not identita:
                continue
            gia = conn.exec_driver_sql(
                "SELECT 1 FROM stats_hash_discards WHERE md5 = ?", (md5,)).fetchone()
            if not gia:
                conn.exec_driver_sql(
                    "INSERT INTO stats_hash_discards (md5, created_at) VALUES (?, datetime('now'))",
                    (md5,))
                scartate += 1
            for library, calibre_book_id in identita:
                # Dalla 52 (A7j, 26/12/2026) la tabella non nasce piu' con create_all.
                if "book_reading_coverage" in tabelle:
                    conn.exec_driver_sql(
                        "DELETE FROM book_reading_coverage WHERE library = ? AND calibre_book_id = ?",
                        (library, calibre_book_id))
                if "reading_positions" in tabelle:
                    conn.exec_driver_sql(
                        "UPDATE reading_positions SET coverage_percent = NULL "
                        "WHERE library = ? AND calibre_book_id = ?",
                        (library, calibre_book_id))
        if scartate:
            log_message("info", "system",
                        f"Migrated stats_hash_discards: discarded {scartate} calibre_bookmarks "
                        "hash(es); their coverage maps will be rebuilt without them.")
        conn.commit()


def drop_positions_of_discarded_calibre_bookmarks() -> None:
    """
    Toglie le posizioni di lettura dei due libri a cui risolvevano i file
    `calibre_bookmarks` scartati (24/11/2026: «togli pure la
    posizione»).

    **Il contesto.** La migrazione 13 aveva tolto copertura e sessioni, e
    lasciato la `percentage` delle due posizioni (100%: dove il lettore del
    Mac diceva di essere, cioe' alla fine di un file di una pagina). Quelle
    posizioni non hanno un'altra fonte: si tolgono. Non rinascono perche'
    `push_reading_progress` ora ignora le impronte scartate.

    **Idempotente, e un no-op altrove**: si agisce solo sulle identita' che
    questa istanza ricollega alle due impronte, e solo se le impronte sono
    davvero scartate. Niente nomi di biblioteca: si leggono dalle tabelle.
    """
    with database.engine.connect() as conn:
        tabelle = {row[0] for row in conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        richieste = {"stats_hash_discards", "book_hash_history", "book_hashes", "reading_positions"}
        if not richieste <= tabelle:
            return
        tolte = 0
        for md5 in _IMPRONTE_CALIBRE_BOOKMARKS:
            if not conn.exec_driver_sql(
                    "SELECT 1 FROM stats_hash_discards WHERE md5 = ?", (md5,)).fetchone():
                continue
            identita = conn.exec_driver_sql(
                "SELECT library, calibre_book_id FROM book_hash_history WHERE file_hash = ? "
                "UNION SELECT library, calibre_book_id FROM book_hashes WHERE file_hash = ?",
                (md5, md5)).fetchall()
            for library, calibre_book_id in identita:
                tolte += conn.exec_driver_sql(
                    "DELETE FROM reading_positions WHERE library = ? AND calibre_book_id = ?",
                    (library, calibre_book_id)).rowcount
        if tolte:
            log_message("info", "system",
                        f"Migrated reading_positions: removed {tolte} position(s) of the "
                        "discarded calibre_bookmarks files.")
        conn.commit()


def add_created_at_origin_to_highlights() -> None:
    """
    La colonna `created_at_origin` su `highlights` e `orphan_highlights`
    (26/11/2026, l'ora delle note di KOReader salvata come UTC).

    Serve a due cose: lo script di correzione tocca solo le righe che non
    hanno ancora un'origine (cosi' non sposta mai due volte la stessa), e
    una nota che il plugin 1.0.3 rimanda con l'istante vero si marca 'utc'.

    **Idempotente per controllo preventivo**, come le altre: su un database
    nuovo la colonna nasce da create_all.
    """
    with database.engine.connect() as conn:
        for tabella in ("highlights", "orphan_highlights"):
            colonne = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({tabella})")}
            if colonne and "created_at_origin" not in colonne:
                conn.exec_driver_sql(f"ALTER TABLE {tabella} ADD COLUMN created_at_origin VARCHAR")
                log_message("info", "system",
                            f"Migrated {tabella}: added missing 'created_at_origin' column.")
        conn.commit()


def add_removal_forced_to_device_books() -> None:
    """
    La colonna `removal_forced` su `device_books` (26/11/2026): un libro
    eliminato dalla biblioteca si toglie dai lettori qualunque sia la loro
    regola di rimozione. Le righe esistenti partono da 0: una rimozione gia'
    in coda continua come prima.

    **Idempotente per controllo preventivo**, come le altre: su un database
    nuovo la colonna nasce da create_all.
    """
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(device_books)")}
        if colonne and "removal_forced" not in colonne:
            conn.exec_driver_sql(
                "ALTER TABLE device_books ADD COLUMN removal_forced BOOLEAN NOT NULL DEFAULT 0")
            log_message("info", "system", "Migrated device_books: added missing 'removal_forced' column.")
        conn.commit()


def add_chapter_fingerprint_to_book_hashes() -> None:
    """
    La colonna `chapter_fingerprint` su `book_hashes` e `book_hash_history`
    (30/11/2026, metadati nel file EPUB): l'impronta dei capitoli, vedi
    services/chapter_fingerprint.py. Le righe esistenti partono vuote e si
    riempiono al prossimo calcolo dell'impronta del file.

    **Idempotente per controllo preventivo**, come le altre: su un database
    nuovo la colonna nasce da create_all.
    """
    with database.engine.connect() as conn:
        for tabella in ("book_hashes", "book_hash_history"):
            colonne = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({tabella})")}
            if colonne and "chapter_fingerprint" not in colonne:
                conn.exec_driver_sql(f"ALTER TABLE {tabella} ADD COLUMN chapter_fingerprint VARCHAR")
                log_message("info", "system",
                            f"Migrated {tabella}: added missing 'chapter_fingerprint' column.")
        conn.commit()


def add_epub_alignment_queue() -> None:
    """
    La tabella `epub_da_allineare` (30/11/2026, metadati nel file EPUB, fase
    3): i libri il cui EPUB e' da riallineare a metadata.db, vedi
    services/epub_aligner.py.

    **Idempotente**: CREATE ... IF NOT EXISTS, nella stessa forma che
    create_all produce dal modello (su un database nuovo la tabella c'e'
    gia' e questa voce non fa niente).
    """
    with database.engine.connect() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS epub_da_allineare ("
            " id INTEGER NOT NULL PRIMARY KEY,"
            " library VARCHAR NOT NULL,"
            " calibre_book_id INTEGER NOT NULL,"
            " requested_at DATETIME NOT NULL,"
            " not_before DATETIME,"
            " attempts INTEGER NOT NULL,"
            " last_error VARCHAR,"
            " UNIQUE (library, calibre_book_id)"
            ")"
        )
        conn.commit()


def add_device_conflicts_and_file_requests() -> None:
    """
    Le tabelle `device_conflicts` e `device_file_requests`, e la colonna
    `capabilities` su `devices` (30/11/2026, piano «metadati nel file EPUB»,
    fase 4: vedi services/device_conflicts.py).

    **Idempotente per controllo preventivo**, come le altre: le tabelle si
    creano con `checkfirst` (su un database nuovo le ha gia' fatte
    create_all, indici compresi), la colonna solo se manca.

    Dalla 34 (F3, «un'impronta sola») `device_file_requests` non c'e' piu':
    il modello non esiste, e qui non si crea; la 34 la toglie dove c'e'.
    Lo stato finale di un database che passa di qui e' lo stesso.
    """
    from . import models

    with database.engine.connect() as conn:
        models.DeviceConflict.__table__.create(bind=conn, checkfirst=True)
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(devices)")}
        if colonne and "capabilities" not in colonne:
            conn.exec_driver_sql("ALTER TABLE devices ADD COLUMN capabilities VARCHAR")
            log_message("info", "system", "Migrated devices: added missing 'capabilities' column.")
        conn.commit()


def add_move_identity_and_discard_reason() -> None:
    """
    Le colonne `move_from_*` su `device_books` (F2: il libro traslocato o
    accorpato che il lettore tiene, cambiandogli solo il nome) e
    `reason`/`title` su `stats_hash_discards` (F1: le impronte dei libri
    eliminati, che un lettore non deve far rinascere). 30/11/2026.

    **Idempotente per controllo preventivo**, come le altre: su un database
    nuovo le colonne nascono da create_all.
    """
    aggiunte = {
        "device_books": (("move_from_library", "VARCHAR"),
                         ("move_from_calibre_book_id", "INTEGER"),
                         ("move_from_format", "VARCHAR")),
        "stats_hash_discards": (("reason", "VARCHAR"), ("title", "VARCHAR")),
    }
    with database.engine.connect() as conn:
        for tabella, colonne_nuove in aggiunte.items():
            colonne = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({tabella})")}
            for nome, tipo in colonne_nuove:
                if colonne and nome not in colonne:
                    conn.exec_driver_sql(f"ALTER TABLE {tabella} ADD COLUMN {nome} {tipo}")
                    log_message("info", "system", f"Migrated {tabella}: added missing '{nome}' column.")
        conn.commit()


def add_forced_fields_to_epub_queue() -> None:
    """
    La colonna `forced_fields` su `epub_da_allineare` (A1-h, 01/12/2026): i
    campi che una persona ha cambiato, che vanno nel file anche dove il
    primo allineamento sarebbe prudente. Le righe esistenti partono vuote.

    **Idempotente per controllo preventivo**, come le altre: su un database
    nuovo la colonna nasce da create_all.
    """
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(epub_da_allineare)")}
        if colonne and "forced_fields" not in colonne:
            conn.exec_driver_sql("ALTER TABLE epub_da_allineare ADD COLUMN forced_fields VARCHAR")
            log_message("info", "system", "Migrated epub_da_allineare: added missing 'forced_fields' column.")
        conn.commit()


def add_run_id_to_sync_history() -> None:
    """
    La colonna `run_id` su `device_sync_history` (01/12/2026): l'avvio di
    KOReader che ha aperto la sessione. Un Kindle riavviato a meta' Sync
    restava bloccato per dieci minuti («another sync is already running»).

    **Idempotente per controllo preventivo**, come le altre: su un database
    nuovo la colonna nasce da create_all.
    """
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(device_sync_history)")}
        if colonne and "run_id" not in colonne:
            conn.exec_driver_sql("ALTER TABLE device_sync_history ADD COLUMN run_id VARCHAR")
            log_message("info", "system", "Migrated device_sync_history: added missing 'run_id' column.")
        conn.commit()


def drop_tables_without_code() -> None:
    """
    Toglie tre tabelle che nessuna riga del codice nomina piu' (01/12/2026,
    R4 del report sul modello dei dati):

    - `custom_fonts` e `custom_themes`: il costruttore di temi, tolto il
      02/10/2026 (commit 74758fe) lasciando di proposito le tabelle;
    - `richieste_accoppiamento`: il primo verso dell'accoppiamento (16/11),
      rovesciato il 17/11 (commit bcd6163).

    Sul server erano vuote le prime due; la terza aveva tre righe del 17/11
    senza nessun token in chiaro. Su un database nuovo non nascono (i
    modelli non le descrivono), quindi dopo questa voce l'impianto migrato e
    quello nuovo tornano uguali: fresh == migrated.

    **Idempotente**: DROP TABLE IF EXISTS; gli indici se ne vanno con la
    tabella.
    """
    with database.engine.connect() as conn:
        esistenti = {row[0] for row in conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        for tabella in TABLES_WITHOUT_CODE:
            if tabella in esistenti:
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {tabella}")
                log_message("info", "system", f"Dropped table '{tabella}' (no code uses it).")
        conn.commit()


TABLES_WITHOUT_CODE = ("custom_fonts", "custom_themes", "richieste_accoppiamento")


def create_catalog_tables() -> None:
    """
    Le tabelle del catalogo (app/catalog/models.py), se mancano. Le usa la
    migrazione 24, e le prove che confrontano le due porte sugli stessi
    dati: quelle riempiono il catalogo con import_calibre.run e lasciano i
    metadata.db al loro posto, perche' la porta di Calibre li deve leggere.
    """
    from . import models

    # Passare da app.models (e non solo dal modulo del catalogo) carica
    # anche `libraries`, a cui il catalogo punta: senza, create_all non
    # trova la tabella delle chiavi esterne.
    catalog_models = models.CATALOG_MODELS
    nomi = {m.__tablename__ for m in vars(catalog_models).values()
            if isinstance(m, type) and hasattr(m, "__tablename__")}
    tabelle = [t for t in database.Base.metadata.sorted_tables if t.name in nomi]
    database.Base.metadata.create_all(bind=database.engine, tables=tabelle)


def import_catalog_from_calibre() -> dict:
    """
    Migrazione 24 (Kolibre 2.0, fase F1): il catalogo in app.db, riempito
    dai metadata.db di Calibre. Il lavoro e la verifica stanno in
    app/catalog/import_calibre.py; qui si creano le tabelle del catalogo e
    si fa tutto in una transazione sola.

    Restituisce il rapporto (importazione e verifica): la migrazione a
    vuoto lo scrive.
    """
    from . import config, legacy_orphans
    from .catalog import import_calibre

    create_catalog_tables()
    # Le due tabelle della traduzione (old_book_addresses,
    # library_book_counters) non sono piu' modelli: le crea la migrazione,
    # con la forma congelata in import_calibre, perche' le 26, 28 e 30 le
    # cercano (blocco D-base, 03/12/2026).
    with database.engine.begin() as conn:
        import_calibre.create_translation_tables(conn)

    # Un catalogo gia' pieno vuol dire migrazione gia' fatta: niente copia,
    # niente da mettere da parte (la verifica dice comunque com'e').
    with database.engine.connect() as conn:
        if conn.exec_driver_sql("SELECT COUNT(*) FROM books").scalar():
            return {"import": {"skipped": "catalog already filled"}, "verify": {"clean": True, "libraries": {}}}
        # Le biblioteche di Calibre da portare: quelle registrate, non
        # eliminate, con il loro metadata.db (la stessa scelta che fa
        # l'importazione).
        da_portare, _saltate = import_calibre._libraries_to_import(conn, config.DATA_DIR)

    # 1. Prima di toccare niente, una copia coerente (piano, 10.3 punto 1).
    #    Se non riesce, non si migra: l'eccezione ferma l'avvio.
    #    **Solo se c'e' qualcosa da migrare.** Un impianto nuovo (o uno
    #    senza nessuna biblioteca di Calibre) passa di qui al primo avvio
    #    come tutti — e' il vincolo «nuovo uguale a migrato» — ma non ha
    #    niente da portare: una cartella `prima-della-2.0-…` con dentro un
    #    app.db vuoto sarebbe solo rumore nella cartella dei dati, e lo
    #    stesso vale per il mettere da parte qui sotto.
    copia = _copy_before_catalog(config.DATA_DIR) if da_portare else None

    # 2. La migrazione e la sua verifica, in una transazione: se la
    #    verifica non e' pulita, la transazione si disfa e l'avvio si ferma
    #    dicendo perche'. Un catalogo che non corrisponde a Calibre non
    #    deve diventare quello vivo.
    with database.engine.begin() as conn:
        # 1b. Le righe orfane che la 1.x lasciava cancellando utenti, lettori
        #     e biblioteche (le chiavi esterne non erano accese): dopo la
        #     copia, prima dell'import, perche' la verifica qui sotto le
        #     conta tutte e una sola fermerebbe l'avvio. Vedi legacy_orphans.
        orfani = legacy_orphans.clean(conn) if da_portare else {}
        if orfani:
            log_message("warning", "system", legacy_orphans.describe(orfani))
        rapporto = import_calibre.run(conn, config.DATA_DIR)
        rapporto["orphans"] = orfani
        if "skipped" not in rapporto["import"] and not rapporto["verify"]["clean"]:
            raise RuntimeError(
                "the catalog does not match Calibre's metadata.db after the import: "
                + import_calibre.dumps(rapporto["verify"])[:2000]
            )

    # 3. I metadata.db si mettono da parte: da qui il catalogo e' in app.db.
    #    Restano accanto, con un nome che dice che cosa sono, finche'
    #    l'utente non li toglie (debito della sezione 14 del piano).
    if "skipped" not in rapporto["import"] and da_portare:
        rapporto["set_aside"] = _set_aside_metadata_dbs(config.DATA_DIR)
    rapporto["copy_before"] = copia
    return rapporto


#: Il nome che prende il metadata.db di una biblioteca dopo la migrazione 24.
METADATA_SET_ASIDE = "metadata.db.kolibre-1.7"


def _copy_before_catalog(data_dir: str) -> str:
    """
    La copia prima della migrazione 24: app.db e il metadata.db di ogni
    biblioteca, con l'API di backup di sqlite (coerente anche col server
    acceso), in DATA_DIR/prima-della-2.0-<data e ora>/. Restituisce la
    cartella. Se c'e' gia' una copia (una migrazione caduta a meta' e
    ripresa) se ne fa un'altra: la prima resta la piu' vecchia.
    """
    import glob
    import sqlite3
    import time

    base = os.path.join(data_dir, "prima-della-2.0-" + time.strftime("%Y%m%d-%H%M%S"))
    dest, n = base, 1
    while os.path.exists(dest):
        n += 1
        dest = f"{base}-{n}"
    os.makedirs(dest)

    def copia(da: str, a: str) -> None:
        os.makedirs(os.path.dirname(a), exist_ok=True)
        src = sqlite3.connect(da)
        dst = sqlite3.connect(a)
        try:
            with dst:
                src.backup(dst)
        finally:
            src.close()
            dst.close()

    copia(database.engine.url.database, os.path.join(dest, "app.db"))
    for meta in sorted(glob.glob(os.path.join(data_dir, "libraries", "*", "metadata.db"))):
        cartella = os.path.basename(os.path.dirname(meta))
        copia(meta, os.path.join(dest, "libraries", cartella, "metadata.db"))
    return dest


def _set_aside_metadata_dbs(data_dir: str) -> int:
    import glob
    quanti = 0
    for meta in sorted(glob.glob(os.path.join(data_dir, "libraries", "*", "metadata.db"))):
        for coda in ("", "-wal", "-shm"):
            if os.path.exists(meta + coda):
                os.replace(meta + coda, os.path.join(os.path.dirname(meta), METADATA_SET_ASIDE + coda))
        quanti += 1
    return quanti


def author_cards_on_catalog_authors() -> dict:
    """
    Le schede degli autori (Wikipedia e Wikidata) passano dal nome
    all'autore del catalogo (Kolibre 2.0, F3, blocco C4; piano, sezione
    4.2). Migrazione 25.

    **Da zero.** `author_metadata` teneva una scheda per NOME scritto
    (`author_name`, unico, confronto esatto) e `author_bios` le biografie
    nelle lingue oltre it/en, legate alla scheda. Con la migrazione 24 gli
    autori sono una tabella globale (`authors`, nome unico senza badare alle
    maiuscole): tre autori scritti con maiuscole diverse in due biblioteche
    sono diventati una riga (decisione S15), e la scheda della grafia che ha
    perso non si trovava piu'. Qui la scheda prende `author_id` → authors.id
    (ON DELETE CASCADE, scelta di Paolo), e le biografie la seguono (ON
    DELETE CASCADE verso la scheda).

    **Come si collega.** Ogni scheda va all'autore il cui nome coincide
    senza badare alle maiuscole. Se piu' schede finiscono sullo stesso
    autore (grafie che nella 1.x erano scritte diverse) ne resta UNA, la piu'
    completa: piu' campi pieni (services/author_cards.CAMPI_DELLA_SCHEDA)
    piu' biografie nelle altre lingue; a pari merito quella scritta come
    l'autore, poi la piu' recente. La tenuta PRENDE dalle altre, in
    quell'ordine, i campi che le mancano (foto compresa, se il file c'e') e
    le biografie nelle lingue che non ha: la regola e' una sola,
    services/author_cards.take_missing, la stessa dell'unione di due autori
    (C4a, 02/12/2026: sulla copia vera la scheda tenuta per un autore non
    aveva la foto che l'altra aveva). Le altre poi non si copiano, e il
    rapporto le elenca con quello che hanno dato. Le schede che non trovano
    nessun autore (autori che non hanno piu' libri) non si copiano e si
    contano.

    **Le foto.** Su disco (DATA_DIR/authors) i file hanno il nome che gli
    ha dato chi li ha scritti (lo slug del nome, o il nome codificato per
    gli indirizzi), ma nessuno li cerca per nome: la scheda tiene il nome
    del file in `image_cached`, e la scheda tenuta lo tiene (o lo prende
    dall'altra). Quindi si ritrovano senza toccarli. Non si cancella nessun file: quelli che nessuna
    scheda tenuta indica piu' si contano nel rapporto.

    **Le tabelle si ricostruiscono** (SQLite non sa aggiungere una chiave
    esterna a una tabella esistente): le vecchie si rinominano, le nuove
    nascono dai modelli (cosi' uguali a quelle di un impianto nuovo:
    fresh == migrated), si copia, si tolgono le vecchie. Una transazione
    sola: se qualcosa cade, resta tutto com'era.

    **Idempotente**: se `author_metadata` ha gia' `author_id` (impianto
    nuovo, o migrazione gia' fatta) non fa niente.
    """
    from . import config, models
    from .services.author_cards import completeness, take_missing

    with database.engine.begin() as conn:
        tabelle = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "author_metadata" not in tabelle or "authors" not in tabelle:
            return {"skipped": "no author_metadata or no catalog authors"}
        colonne = [r[1] for r in conn.exec_driver_sql("PRAGMA table_info(author_metadata)")]
        if "author_id" in colonne:
            return {"skipped": "author cards already point to authors.id"}

        # Le biografie piene per scheda: contano nella completezza.
        bios_per_scheda = {}
        bios_prima = 0
        # Tutte le biografie per scheda: servono a dare alla tenuta quelle
        # delle altre nelle lingue che non ha.
        bios_di = {}
        if "author_bios" in tabelle:
            bios_prima = conn.exec_driver_sql("SELECT COUNT(*) FROM author_bios").scalar()
            bios_per_scheda = dict(conn.exec_driver_sql(
                "SELECT author_metadata_id, COUNT(*) FROM author_bios "
                "WHERE bio IS NOT NULL AND bio != '' GROUP BY author_metadata_id").fetchall())
            for r in conn.exec_driver_sql(
                    "SELECT author_metadata_id, lang, bio, wikipedia_url, fetched_at "
                    "FROM author_bios ORDER BY id").mappings():
                bios_di.setdefault(r["author_metadata_id"], []).append(dict(r))

        # `a.name = m.author_name` confronta senza maiuscole: la colonna
        # authors.name e' NOCASE, e in SQLite vince la collazione della
        # colonna a sinistra.
        righe = conn.exec_driver_sql(
            "SELECT m.*, a.id AS _author_id, a.name AS _author_name "
            "FROM author_metadata m LEFT JOIN authors a ON a.name = m.author_name"
        ).mappings().all()

        per_autore = {}
        senza_autore = []
        for r in righe:
            if r["_author_id"] is None:
                senza_autore.append(r)
            else:
                per_autore.setdefault(r["_author_id"], []).append(r)

        def peso(r):
            return (
                completeness(r, bios_per_scheda.get(r["id"], 0)),
                r["author_name"] == r["_author_name"],
                str(r["last_scraped_at"] or ""),
                -r["id"],
            )

        tenute, doppie = [], []
        # Le biografie che una scheda tenuta prende dalle altre: id della
        # tenuta → elenco (si scrivono dopo le sue, sulla tabella nuova).
        bios_prese = {}
        for author_id, gruppo in sorted(per_autore.items()):
            gruppo = sorted(gruppo, key=peso, reverse=True)
            tenuta = dict(gruppo[0])
            sue_bios = list(bios_di.get(tenuta["id"], []))
            scartate = []
            for r in gruppo[1:]:
                campi, bios = take_missing(tenuta, sue_bios, r, bios_di.get(r["id"], []))
                tenuta.update(campi)
                sue_bios += bios
                bios_prese.setdefault(tenuta["id"], []).extend(bios)
                scartate.append({"card": r["id"], "filled": peso(r)[0], "same_spelling": peso(r)[1],
                                 "fields_taken": sorted(campi), "bios_taken": [b["lang"] for b in bios]})
            tenute.append(tenuta)
            if scartate:
                doppie.append({
                    "author_id": author_id,
                    "kept": {"card": gruppo[0]["id"], "filled": peso(gruppo[0])[0],
                             "same_spelling": peso(gruppo[0])[1]},
                    "discarded": scartate,
                })
        id_tenute = {r["id"] for r in tenute}

        # Le foto: si guarda, non si tocca.
        cartella = config.AUTHORS_DIR
        su_disco = set(os.listdir(cartella)) if os.path.isdir(cartella) else None
        usate = {r["image_cached"] for r in tenute if r["image_cached"]}
        scartate_con_foto = {r["image_cached"] for r in righe
                             if r["id"] not in id_tenute and r["image_cached"]}
        foto = {
            "folder_present": su_disco is not None,
            "kept_cards_with_photo": len([r for r in tenute if r["image_cached"]]),
        }
        if su_disco is not None:
            foto.update({
                "files_on_disk": len(su_disco),
                "kept_photo_files_found": len(usate & su_disco),
                "kept_photo_files_missing": len(usate - su_disco),
                "files_no_kept_card_uses": len(su_disco - usate),
                "of_which_from_discarded_or_unlinked_cards": len((scartate_con_foto - usate) & su_disco),
            })

        # La ricostruzione. Prima le biografie (puntano alla scheda), poi la
        # scheda; gli indici hanno nomi globali in SQLite e vanno tolti
        # prima di far nascere quelli nuovi con lo stesso nome.
        if "author_bios" in tabelle:
            conn.exec_driver_sql("ALTER TABLE author_bios RENAME TO _author_bios_before_c4")
        conn.exec_driver_sql("ALTER TABLE author_metadata RENAME TO _author_metadata_before_c4")
        for indice in ("ix_author_bios_id", "ix_author_bios_author_metadata_id",
                       "ix_author_metadata_id", "ix_author_metadata_author_name"):
            conn.exec_driver_sql(f"DROP INDEX IF EXISTS {indice}")
        models.AuthorMetadata.__table__.create(bind=conn)
        models.AuthorBio.__table__.create(bind=conn)

        # Le colonne della tabella nuova: le stesse di prima, con author_id
        # al posto di author_name. Lo stesso id: le biografie lo indicano.
        nuove = [c.name for c in models.AuthorMetadata.__table__.columns]
        if tenute:
            conn.exec_driver_sql(
                f"INSERT INTO author_metadata ({', '.join(nuove)}) VALUES ({', '.join('?' * len(nuove))})",
                [tuple(r["_author_id"] if c == "author_id" else r[c] for c in nuove) for r in tenute],
            )
        bios_tenute = 0
        if "author_bios" in tabelle:
            bios_tenute = conn.exec_driver_sql(
                "INSERT INTO author_bios (id, author_metadata_id, lang, bio, wikipedia_url, fetched_at) "
                "SELECT id, author_metadata_id, lang, bio, wikipedia_url, fetched_at "
                "FROM _author_bios_before_c4 WHERE author_metadata_id IN (SELECT id FROM author_metadata)"
            ).rowcount
            # Quelle prese dalle scartate: lingue che la tenuta non aveva
            # piene (una sua riga vuota in quella lingua si riempie).
            for id_scheda, bios in bios_prese.items():
                for b in bios:
                    conn.exec_driver_sql(
                        "INSERT INTO author_bios (author_metadata_id, lang, bio, wikipedia_url, fetched_at) "
                        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (author_metadata_id, lang) DO UPDATE SET "
                        "bio = excluded.bio, wikipedia_url = excluded.wikipedia_url, "
                        "fetched_at = excluded.fetched_at",
                        (id_scheda, b["lang"], b["bio"], b["wikipedia_url"], b["fetched_at"]))
            conn.exec_driver_sql("DROP TABLE _author_bios_before_c4")
        conn.exec_driver_sql("DROP TABLE _author_metadata_before_c4")

        autori = conn.exec_driver_sql("SELECT COUNT(*) FROM authors").scalar()

    log_message("info", "system",
                f"Author cards moved to the catalog authors: {len(tenute)} kept, "
                f"{sum(len(d['discarded']) for d in doppie)} duplicates and {len(senza_autore)} "
                "without an author not copied.")
    return {
        "cards_before": len(righe),
        "cards_kept": len(tenute),
        "kept_by_case_only": len([r for r in tenute if r["author_name"] != r["_author_name"]]),
        "authors": autori,
        "authors_without_card": autori - len(tenute),
        "authors_with_more_cards": len(doppie),
        "duplicate_cards_discarded": sum(len(d["discarded"]) for d in doppie),
        "cards_without_author_not_copied": len(senza_autore),
        "bios_before": bios_prima,
        "bios_kept": bios_tenute,
        "bios_not_copied": bios_prima - bios_tenute - sum(len(b) for b in bios_prese.values()),
        # C4a: quello che le schede tenute hanno preso dalle scartate.
        "fields_taken_from_discarded": sum(len(s["fields_taken"]) for d in doppie for s in d["discarded"]),
        "photos_taken_from_discarded": sum("image_cached" in s["fields_taken"]
                                           for d in doppie for s in d["discarded"]),
        "bios_taken_from_discarded": sum(len(s["bios_taken"]) for d in doppie for s in d["discarded"]),
        "photos": foto,
        "duplicates": doppie,
    }


def copy_fingerprints_into_one_table() -> dict:
    """
    Le impronte in una tabella sola (Kolibre 2.0, fase F3, blocco C1; piano,
    sezione 7). Migrazione 26.

    **Da zero.** Fino alla 1.7 le impronte dei file dei libri stavano in due
    tabelle: `book_hashes` (la viva di ogni formato) e `book_hash_history`
    (le vecchie, archiviate quando un file veniva riscritto), tutte e due per
    (cartella della biblioteca, numero di Calibre). Dalla 2.0 stanno in
    `book_fingerprints`, che punta al libro del catalogo con una chiave vera
    (app/catalog/models.py). Qui si copiano: la coppia (cartella, numero) si
    traduce nel libro con `old_book_addresses`.

    **Che cosa non passa, e si conta nel rapporto:**
    - le righe di un libro che il catalogo non ha (eliminato, o di una
      biblioteca che non c'e' piu'): non avrebbero a chi appartenere, e il
      piano (principio 5) non tiene cio' che non serve;
    - le righe vuote (senza impronta);
    - nello storico, le impronte uguali alla viva dello stesso formato, e
      le ripetizioni della stessa impronta (si tiene la piu' recente, con
      l'impronta dei capitoli piu' recente che c'e').

    **Le date.** La viva prende `computed_at` come `valid_from`; una storica
    prende `recorded_at` (il momento in cui e' stata archiviata) come
    `valid_until`, e anche come `valid_from`: quando era nata, la 1.x non
    lo scriveva.

    **Idempotente.** Si puo' ripetere: una riga che c'e' gia' (stesso
    libro, formato e impronta) non si riscrive. Se la tabella nuova ha gia'
    una viva diversa per quel formato (il codice nuovo ha girato prima della
    migrazione), la viva di prima diventa storica.

    **Le tabelle vecchie restano dove sono**: le toglie la migrazione di
    pulizia (F6). E' un debito, scritto anche sui loro modelli.
    """
    from sqlalchemy import inspect

    from .catalog.models import BookFingerprint

    BookFingerprint.__table__.create(bind=database.engine, checkfirst=True)
    rapporto = {"live": 0, "historical": 0, "discarded_live": 0, "discarded_historical": 0,
                "discarded_empty": 0, "historical_same_as_live": 0, "historical_repeated": 0,
                "already_there": 0, "discarded_by_library": {}}
    tabelle = set(inspect(database.engine).get_table_names())
    if "book_hashes" not in tabelle or "old_book_addresses" not in tabelle:
        return rapporto

    def scartata(lib_id, chiave):
        per = rapporto["discarded_by_library"].setdefault(
            "unregistered" if lib_id is None else lib_id, {"live": 0, "historical": 0})
        per[chiave] += 1
        rapporto["discarded_" + chiave] += 1

    with database.engine.begin() as conn:
        # (book_id, formato) → la viva che c'e' gia'; (book_id, formato, impronta) → presente
        esistenti = {(r[0], r[1], r[2]) for r in conn.exec_driver_sql(
            "SELECT book_id, format, file_hash FROM book_fingerprints")}
        vive = {(r[0], r[1]): r[2] for r in conn.exec_driver_sql(
            "SELECT book_id, format, file_hash FROM book_fingerprints WHERE valid_until IS NULL")}

        def inserisci(book_id, fmt, impronta, verificata, capitoli, testo, dal, al):
            conn.exec_driver_sql(
                "INSERT INTO book_fingerprints (book_id, format, file_hash, verified, "
                "chapter_fingerprint, content_fingerprint, valid_from, valid_until) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (book_id, fmt, impronta, verificata, capitoli, testo, dal, al))
            esistenti.add((book_id, fmt, impronta))

        adesso = conn.exec_driver_sql("SELECT datetime('now')").scalar()
        traduzione = (
            "LEFT JOIN libraries l ON l.folder_name = h.library "
            "LEFT JOIN old_book_addresses o ON o.library_id = l.id AND o.old_book_id = h.calibre_book_id "
        )
        for lib_id, book_id, fmt, impronta, verificata, capitoli, testo, quando in conn.exec_driver_sql(
            "SELECT l.id, o.book_id, h.format, h.file_hash, h.verified, h.chapter_fingerprint, "
            "h.content_fingerprint, h.computed_at FROM book_hashes h " + traduzione +
            "ORDER BY h.id"
        ).fetchall():
            if not impronta:
                rapporto["discarded_empty"] += 1
                continue
            if book_id is None:
                scartata(lib_id, "live")
                continue
            if (book_id, fmt, impronta) in esistenti:
                rapporto["already_there"] += 1
                continue
            verificata = 1 if verificata is None else int(bool(verificata))
            if (book_id, fmt) in vive:
                # Il codice nuovo ha gia' scritto una viva per questo formato:
                # quella di prima e' storica.
                inserisci(book_id, fmt, impronta, verificata, capitoli, None, quando or adesso, adesso)
                rapporto["historical"] += 1
                continue
            inserisci(book_id, fmt, impronta, verificata, capitoli, testo, quando or adesso, None)
            vive[(book_id, fmt)] = impronta
            rapporto["live"] += 1

        if "book_hash_history" in tabelle:
            # Dalla piu' recente: la prima che passa e' quella che resta.
            for lib_id, book_id, fmt, impronta, capitoli, quando in conn.exec_driver_sql(
                "SELECT l.id, o.book_id, h.format, h.file_hash, h.chapter_fingerprint, h.recorded_at "
                "FROM book_hash_history h " + traduzione +
                "ORDER BY h.recorded_at DESC, h.id DESC"
            ).fetchall():
                if not impronta:
                    rapporto["discarded_empty"] += 1
                    continue
                if book_id is None:
                    scartata(lib_id, "historical")
                    continue
                if vive.get((book_id, fmt)) == impronta:
                    rapporto["historical_same_as_live"] += 1
                    if capitoli:
                        conn.exec_driver_sql(
                            "UPDATE book_fingerprints SET chapter_fingerprint = ? WHERE book_id = ? "
                            "AND format = ? AND file_hash = ? AND chapter_fingerprint IS NULL",
                            (capitoli, book_id, fmt, impronta))
                    continue
                if (book_id, fmt, impronta) in esistenti:
                    rapporto["historical_repeated"] += 1
                    if capitoli:
                        conn.exec_driver_sql(
                            "UPDATE book_fingerprints SET chapter_fingerprint = ? WHERE book_id = ? "
                            "AND format = ? AND file_hash = ? AND chapter_fingerprint IS NULL",
                            (capitoli, book_id, fmt, impronta))
                    continue
                inserisci(book_id, fmt, impronta, 1, capitoli, None, quando or adesso, quando or adesso)
                rapporto["historical"] += 1
    return rapporto


def prune_fingerprint_history() -> dict:
    """
    Il primo giro della potatura dello storico delle impronte (Kolibre 2.0,
    fase F3, blocco C2; piano, sezione 7). Migrazione 27.

    **Da zero.** Dopo la 26 lo storico delle impronte sta in
    `book_fingerprints` (le righe con `valid_until`): migliaia di righe
    scritte dall'allineamento dei metadati dentro gli EPUB, che riscrive il
    file e lascia l'impronta di prima. Ne servono poche: quelle che un
    lettore usa ancora (una copia a bordo, una riga di lettura nel suo
    deposito, un conflitto aperto). La regola e il perche' stanno in
    services/fingerprints.py (`prune_history`); qui la si applica una volta,
    e da F6 la ripetera' ogni notte il manutentore giornaliero.

    **Idempotente** per costruzione: un secondo giro trova solo righe che
    qualcuno usa, e non toglie niente. Su un database nuovo non c'e' niente
    da potare. Le tabelle vecchie (`book_hashes`, `book_hash_history`) non
    si toccano: restano fino alla pulizia di F6.
    """
    from sqlalchemy import inspect

    from .services import fingerprints

    if "book_fingerprints" not in set(inspect(database.engine).get_table_names()):
        return {"pruned": 0, "aborted": "no book_fingerprints table"}
    db = database.SessionLocal()
    try:
        esito = fingerprints.prune_history(db)
        db.commit()
        return esito
    finally:
        db.close()


def end_of_orphans() -> dict:
    """
    La fine delle orfane (Kolibre 2.0, fase F3, blocco C6; piano, sezione
    8; decisione N2). Migrazione 28.

    **Da zero.** Fino alla 1.x un dato che un lettore mandava per un file
    che il server non riconosceva diventava una riga «orfana»: le note in
    `orphan_highlights`, le sessioni di lettura in `orphan_reading_sessions`.
    Una persona poteva poi accoppiare a mano l'impronta del file a un libro
    (`stats_hash_pairings`) o scartarla (`stats_hash_discards`). Con N2
    Kolibre gestisce solo i suoi libri: un dato del lettore entra solo se e'
    di un libro di Kolibre (un'impronta viva o storica), il resto resta nel
    deposito del lettore, e la pagina «Letture fuori biblioteca» lo mostra
    ricalcolandolo. Il codice non usa piu' le quattro tabelle; qui si
    svuotano, senza perdere le decisioni prese:

    - **gli accoppiamenti a mano diventano impronte STORICHE** del libro
      accoppiato (decisione di Paolo): non verificate (vengono dal
      lettore), del formato di un'impronta viva del libro (l'EPUB se c'e'),
      con la data dell'accoppiamento. Non passano: quelli di un libro che
      il catalogo non ha piu', e quelli la cui impronta e' gia' di UN ALTRO
      libro — la 1.x consultava l'accoppiamento solo se nessuna impronta
      rispondeva, quindi quell'accoppiamento non valeva gia' piu', e
      copiarlo farebbe risolvere l'impronta a due libri;
    - **gli scarti si tolgono, e diventano «nascondi»**: il «nascondi»
      della pagina «Letture fuori biblioteca» prende il loro posto. Uno
      scarto era una decisione di una persona («questo file non mi
      interessa»), e una migrazione non la annulla: senza questo, sulla
      copia vera del 02/12 33 delle 35 voci della pagina sarebbero libri
      gia' scartati. Lo scarto valeva per tutti (era per impronta), quindi
      il nascosto nasce per ogni persona che ha un lettore; si rimette con
      un clic («Rimetti»). Ma uno scarto di un'impronta che e' STORICA di un libro vero (il caso
      dei due file `calibre_bookmarks`, 23/11/2026, e della migrazione 13)
      era una decisione su quel libro: «questo file non e' quel libro».
      Senza lo scarto, l'impronta tornerebbe a dare sessioni e posizioni a
      quel libro. Quindi quell'impronta storica si toglie dal libro. Una
      viva non si tocca mai (e' il file del server): si conta;
    - **le note orfane vanno in un file di testo** nella cartella dei dati
      (`note-senza-libro-<data>.txt`), con il loro testo, il commento, il
      capitolo e il file del lettore, cosi' non si perdono; poi si tolgono;
    - **le sessioni orfane si tolgono**: le loro righe sono nei depositi,
      e la pagina le mostra da li'.

    **Idempotente.** La seconda volta le tabelle sono vuote e non c'e'
    niente da fare. Su un impianto nuovo le tabelle non esistono (i
    modelli non ci sono piu').

    **Le tabelle restano**, vuote: il DROP lo fa la pulizia di F6. E' un
    debito, scritto anche in models.py.
    """
    from sqlalchemy import inspect

    from .models import HiddenForeignReading

    HiddenForeignReading.__table__.create(bind=database.engine, checkfirst=True)
    rapporto = {
        "pairings": 0, "pairings_converted": 0, "pairings_already_known": 0,
        "pairings_on_another_book": 0, "pairings_without_book": 0,
        "discards_removed": 0, "discards_book_deleted": 0, "discards_kept_as_hidden": 0,
        "historical_fingerprints_removed": 0, "discards_on_a_live_fingerprint": 0,
        "orphan_notes_to_file": 0, "orphan_notes_file": None,
        "orphan_sessions_removed": 0,
    }
    tabelle = set(inspect(database.engine).get_table_names())
    ha_impronte = {"book_fingerprints", "old_book_addresses", "libraries"} <= tabelle

    with database.engine.begin() as conn:
        adesso = conn.exec_driver_sql("SELECT datetime('now')").scalar()

        if "stats_hash_pairings" in tabelle:
            for md5, cartella, vecchio, quando in conn.exec_driver_sql(
                "SELECT md5, library, calibre_book_id, created_at FROM stats_hash_pairings ORDER BY id"
            ).fetchall():
                rapporto["pairings"] += 1
                book_id = None
                if ha_impronte:
                    book_id = conn.exec_driver_sql(
                        "SELECT o.book_id FROM old_book_addresses o JOIN libraries l ON l.id = o.library_id "
                        "WHERE l.folder_name = ? AND o.old_book_id = ?", (cartella, vecchio)).scalar()
                if book_id is None:
                    rapporto["pairings_without_book"] += 1
                    continue
                di_chi = {r[0] for r in conn.exec_driver_sql(
                    "SELECT book_id FROM book_fingerprints WHERE file_hash = ?", (md5,))}
                if book_id in di_chi:
                    rapporto["pairings_already_known"] += 1
                    continue
                if di_chi:
                    rapporto["pairings_on_another_book"] += 1
                    continue
                formati = [r[0] for r in conn.exec_driver_sql(
                    "SELECT format FROM book_fingerprints WHERE book_id = ? AND valid_until IS NULL "
                    "ORDER BY format", (book_id,))]
                if not formati and "book_files" in tabelle:
                    formati = [r[0] for r in conn.exec_driver_sql(
                        "SELECT format FROM book_files WHERE book_id = ? ORDER BY format", (book_id,))]
                formato = "EPUB" if ("EPUB" in formati or not formati) else formati[0]
                conn.exec_driver_sql(
                    "INSERT INTO book_fingerprints (book_id, format, file_hash, verified, "
                    "chapter_fingerprint, content_fingerprint, valid_from, valid_until) "
                    "VALUES (?, ?, ?, 0, NULL, NULL, ?, ?)",
                    (book_id, formato, md5, quando or adesso, quando or adesso))
                rapporto["pairings_converted"] += 1
            conn.exec_driver_sql("DELETE FROM stats_hash_pairings")

        if "stats_hash_discards" in tabelle:
            colonne = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(stats_hash_discards)")}
            ragione = "reason" if "reason" in colonne else "NULL"
            persone = [r[0] for r in conn.exec_driver_sql(
                "SELECT DISTINCT user_id FROM devices WHERE user_id IS NOT NULL ORDER BY user_id")] \
                if "devices" in tabelle else []
            for md5, perche in conn.exec_driver_sql(
                f"SELECT md5, {ragione} FROM stats_hash_discards ORDER BY id"
            ).fetchall():
                rapporto["discards_removed"] += 1
                if perche == "book_deleted":
                    rapporto["discards_book_deleted"] += 1
                nascosto = False
                for persona in persone:
                    if not conn.exec_driver_sql(
                            "SELECT 1 FROM hidden_foreign_readings WHERE user_id = ? AND md5 = ?",
                            (persona, md5)).first():
                        conn.exec_driver_sql(
                            "INSERT INTO hidden_foreign_readings (user_id, md5, created_at) VALUES (?, ?, ?)",
                            (persona, md5, adesso))
                    nascosto = True
                rapporto["discards_kept_as_hidden"] += int(nascosto)
                if not ha_impronte:
                    continue
                if conn.exec_driver_sql(
                    "SELECT 1 FROM book_fingerprints WHERE file_hash = ? AND valid_until IS NULL",
                    (md5,)).first():
                    rapporto["discards_on_a_live_fingerprint"] += 1
                tolte = conn.exec_driver_sql(
                    "DELETE FROM book_fingerprints WHERE file_hash = ? AND valid_until IS NOT NULL", (md5,))
                rapporto["historical_fingerprints_removed"] += tolte.rowcount or 0
            conn.exec_driver_sql("DELETE FROM stats_hash_discards")

        if "orphan_highlights" in tabelle:
            righe = conn.exec_driver_sql(
                "SELECT h.device_id, d.name, h.local_path, h.file_hash, h.text, h.comment, h.chapter, "
                "h.page, h.color, h.created_at, h.deleted_at, h.id_durevole "
                "FROM orphan_highlights h LEFT JOIN devices d ON d.id = h.device_id "
                "ORDER BY h.device_id, h.local_path, h.page, h.id").fetchall()
            if righe:
                # Lo scrittore del file e' comune con la 30 (D10):
                # services/note_senza_libro.py.
                from .services import note_senza_libro
                percorso = note_senza_libro.scrivi(
                    ["Kolibre: notes without a book (migration 27, the end of orphan notes).",
                     "These notes came from files on your devices that Kolibre never matched to a book.",
                     "From Kolibre 2.0 such notes stay on the device; these were already on the server,",
                     "so their text is kept here.",
                     ""],
                    note_senza_libro.raggruppa(
                        righe,
                        chiave=lambda r: (r[0], r[2]),
                        titolo=lambda r: [f"Device: {r[1] or '?'} (id {r[0]})",
                                          f"File on the device: {r[2]}", f"Fingerprint: {r[3] or '-'}"],
                        nota=lambda r: {"text": r[4], "comment": r[5], "chapter": r[6], "page": r[7],
                                        "colour": r[8], "created": r[9], "deleted": r[10],
                                        "durable_id": r[11]}))
                rapporto["orphan_notes_file"] = os.path.basename(percorso)
                rapporto["orphan_notes_to_file"] = len(righe)
            conn.exec_driver_sql("DELETE FROM orphan_highlights")

        if "orphan_reading_sessions" in tabelle:
            tolte = conn.exec_driver_sql("DELETE FROM orphan_reading_sessions")
            rapporto["orphan_sessions_removed"] = tolte.rowcount or 0

    if any(rapporto[k] for k in ("pairings", "discards_removed", "orphan_notes_to_file",
                                 "orphan_sessions_removed")):
        log_message("info", "system", f"Migration 28 (the end of orphans): {rapporto}")
    return rapporto



#: Le tabelle della lettura che la 29 ripulisce: quelle che l'eliminazione
#: di una biblioteca svuota (services/operations/libraries.py, `delete_library` e
#: `purge_orphans_for_library`), piu' la copertura.
READING_TABLES_OF_A_LIBRARY = (
    "reading_sessions", "book_reading_coverage", "reading_positions",
    "device_books", "stats_cache",
)


def drop_reading_rows_of_deleted_libraries() -> dict:
    """
    Le righe di lettura di una biblioteca eliminata (Kolibre 2.0, tappa
    F3+F4, blocco D0). Migrazione 29.

    **Da zero.** Quando si elimina una biblioteca, il server toglie le sue
    sessioni, posizioni, copie sui lettori e cache, e lascia una lapide
    (`deleted_library_folders`) col nome della cartella. Fino alla 1.x pero'
    non toglieva le impronte storiche dei suoi libri: il deposito di un
    lettore, riletto, ritrovava quelle impronte e ricreava sessioni e
    copertura sul nome della biblioteca che non c'era piu'. Da F3
    l'eliminazione toglie anche le impronte (`forget_library`), quindi le
    righe non tornano; ma quelle gia' ricreate restano, e nessuna pagina
    le mostra o le toglie. Qui si tolgono, per ogni impianto.

    **Quali biblioteche.** Solo quelle con una lapide e senza una riga viva
    in `libraries` con lo stesso nome di cartella. Non basta «non e' in
    `libraries`»: un impianto vecchio puo' avere righe col nome di una
    biblioteca mai registrata (il `default` delle prime versioni), e
    toglierle sarebbe perdere letture vere. Un disco scollegato non conta:
    la biblioteca resta registrata. Il confronto e' esatto, maiuscole
    comprese, come quello del server.

    **Che cosa non si tocca:**
    - la riga di `stats_cache` con la biblioteca `*` (tutte le
      biblioteche): non e' di una biblioteca;
    - le note (`highlights`): sono testo scritto da una persona, e
      l'eliminazione le lascia di proposito; le tratta il cambio dell'id;
    - lo storico vecchio delle impronte (`book_hash_history`): il codice
      non lo legge piu', e la tabella se ne va con la pulizia di F6.

    **Idempotente:** la seconda volta non trova niente.
    """
    from sqlalchemy import inspect

    tabelle = set(inspect(database.engine).get_table_names())
    rapporto = {"libraries": 0}
    if not {"deleted_library_folders", "libraries"} <= tabelle:
        return rapporto
    with database.engine.begin() as conn:
        eliminate = [r[0] for r in conn.exec_driver_sql(
            "SELECT folder_name FROM deleted_library_folders "
            "WHERE folder_name NOT IN (SELECT folder_name FROM libraries) "
            "ORDER BY folder_name")]
        rapporto["libraries"] = len(eliminate)
        for tabella in READING_TABLES_OF_A_LIBRARY:
            tolte = 0
            if tabella in tabelle and eliminate:
                segni = ", ".join("?" for _ in eliminate)
                tolte = conn.exec_driver_sql(
                    f"DELETE FROM {tabella} WHERE library IN ({segni})",
                    tuple(eliminate)).rowcount or 0
            rapporto[tabella] = tolte
    if any(rapporto[t] for t in READING_TABLES_OF_A_LIBRARY):
        log_message("info", "system", f"Migration 29 (reading rows of deleted libraries): {rapporto}")
    return rapporto

def add_plugin_columns_to_app_tokens() -> None:
    """
    Le tre colonne del plugin sul token d'applicazione (03/12/2026, plugin
    Obsidian 1.7.1 e Calibre 2.5.1): `plugin`, `plugin_version`,
    `plugin_seen_at`. Migrazione 32.

    **Da zero.** I plugin di Obsidian e di Calibre parlano col server con un
    token; da queste versioni ogni richiesta porta l'intestazione
    `X-Kolibre-Plugin: obsidian/1.7.1` (o `calibre/...`), e il server la
    scrive sulla riga del token con cui e' arrivata. Serve alla pagina
    Integrazioni per dire, token per token, se il plugin e' da aggiornare —
    come la scheda di un dispositivo dice gia' la versione del plugin
    KOReader.

    **Idempotente per controllo preventivo**, come le altre: su un database
    nuovo le colonne nascono da create_all.
    """
    nuove = (("plugin", "VARCHAR"), ("plugin_version", "VARCHAR"), ("plugin_seen_at", "DATETIME"))
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(token_applicazione)")}
        for nome, tipo in nuove:
            if colonne and nome not in colonne:
                conn.exec_driver_sql(f"ALTER TABLE token_applicazione ADD COLUMN {nome} {tipo}")
                log_message("info", "system", f"Migrated token_applicazione: added missing '{nome}' column.")
        conn.commit()


def _copia_dell_app_db(prefisso: str) -> str:
    """Una copia intera di app.db in `DATA_DIR/<prefisso><data e ora>/app.db`,
    con il backup di SQLite (coerente anche col server acceso), come quella
    della 30 (`cambio_id._copia_prima`). Torna la cartella."""
    import sqlite3
    import time

    from . import config

    base = os.path.join(config.DATA_DIR, prefisso + time.strftime("%Y%m%d-%H%M%S"))
    dest, n = base, 1
    while os.path.exists(dest):
        n += 1
        dest = f"{base}-{n}"
    os.makedirs(dest)
    src = sqlite3.connect(database.engine.url.database)
    dst = sqlite3.connect(os.path.join(dest, "app.db"))
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()
    return dest


def clean_chapter_labels() -> dict:
    """
    La colonna `chapter` delle note diventa l'etichetta del lettore, un pezzo
    solo (Q22, modello (P), 03/12/2026). Migrazione 33.

    **Da zero.** Fino al 03/12/2026 il server scriveva in `chapter` un
    percorso «Parte ▸ Capitolo ▸ Paragrafo», composto dall'indice e dai titoli
    del testo; il plugin Obsidian lo spezzava in titoli annidati. Con (P) il
    capitolo si calcola dal punto della nota quando serve (la voce
    dell'indice, `services/capitoli_delle_note.py`), e `chapter` resta solo
    come etichetta del lettore per le note che una voce non ce l'hanno. Qui,
    dove c'e' « ▸ », si tiene l'ultimo pezzo: il titolo piu' interno, cioe'
    quello che il lettore manda di suo.

    **La stringa di prima non si perde:** prima di toccare una riga si fa una
    copia di app.db in `DATA_DIR/prima-della-pulizia-dei-capitoli-<data>/`,
    come la 30. La copia nasce solo se c'e' davvero qualcosa da cambiare.

    **Il rapporto** conta le righe cambiate (`changed`) e, di queste, quelle
    il cui percorso si perde davvero (`without_index_place`): le note che una
    voce dell'indice non la possono avere, perche' non hanno un CFI o perche'
    il loro libro non ha un EPUB (`book_files`). Per le altre il capitolo
    torna intero dal punto. Restano fuori dal conto, perche' servirebbe
    aprire gli EPUB, le note con un CFI in un EPUB il cui punto non si
    ritrova o che non ha un indice leggibile.

    Scrive SOLO `chapter`, con un UPDATE di una colonna: niente date (l'ORM
    aggiornerebbe `updated_at`). **Idempotente:** la seconda volta non trova
    piu' « ▸ ».
    """
    from sqlalchemy import inspect

    from .services.capitoli_delle_note import SEPARATORE_VECCHIO, etichetta

    rapporto = {"changed": 0, "without_index_place": 0, "copy_before": None}
    tabelle = set(inspect(database.engine).get_table_names())
    if "highlights" not in tabelle:
        return rapporto
    with database.engine.connect() as conn:
        righe = conn.exec_driver_sql(
            "SELECT id, chapter, cfi_start, book_id FROM highlights WHERE instr(chapter, ?) > 0",
            (SEPARATORE_VECCHIO,)).fetchall()
        con_epub = set()
        if "book_files" in tabelle:
            con_epub = {r[0] for r in conn.exec_driver_sql(
                "SELECT DISTINCT book_id FROM book_files WHERE upper(format) = 'EPUB'")}
    cambi = [(r[0], etichetta(r[1]), r[1], r[2], r[3]) for r in righe]
    cambi = [c for c in cambi if c[1] != c[2]]
    if not cambi:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-della-pulizia-dei-capitoli-"))
    with database.engine.begin() as conn:
        for id_, nuovo, vecchio, cfi, book_id in cambi:
            conn.exec_driver_sql("UPDATE highlights SET chapter = ? WHERE id = ?", (nuovo, id_))
            rapporto["changed"] += 1
            pezzi = [p for p in (x.strip() for x in vecchio.split(SEPARATORE_VECCHIO)) if p]
            if len(pezzi) > 1 and (not cfi or book_id not in con_epub):
                rapporto["without_index_place"] += 1
    log_message("info", "system", f"Migration 33 (chapter labels, one piece): {rapporto}")
    return rapporto


def one_fingerprint_only() -> dict:
    """
    «Un'impronta sola» (F3, 08/12/2026): via la sovrascrittura delle copie
    sui lettori. Migrazione 34.

    **Da zero.** Un conflitto (services/device_conflicts.py) e' una copia
    di un libro su un lettore diversa dal file del server. Fino a qui si
    poteva «sovrascrivere» la copia tenendo la `.sdr` di KOReader; per
    decidere se si poteva, il server confrontava i capitoli
    (`device_conflicts.chapters`) e, quando non li sapeva, chiedeva il file
    al lettore (`device_file_requests`). Tolta la sovrascrittura, il
    conflitto e' solo un'informazione, e quello che serve sapere e' se e'
    cambiato solo l'OPF o anche il testo: la colonna `text`.

    Qui, in ordine:
      1. `device_conflicts.text` (se manca), calcolata per le righe APERTE
         dalle impronte della copia del lettore e di quella viva: i
         capitoli, e come ripiego il testo (`_text_of_conflict`); le chiuse
         restano "unknown" (sono storia);
      2. difensivo: le copie in `pending_replace` tornano `synced` e le
         decisioni `overwrite` ancora aperte tornano NULL (sul server non ce
         n'erano, l'08/12/2026); i «da rivedere» con `pending_action =
         'overwrite'` tornano senza azione (la persona decide di nuovo);
      3. via `device_conflicts.chapters` (DROP COLUMN: non e' in nessun
         indice ne' vincolo) e la tabella `device_file_requests`.

    **Idempotente**: ogni passo controlla prima; la seconda volta non trova
    niente da fare. Un database nuovo nasce col modello di oggi (`text`,
    niente `chapters`, niente `device_file_requests`): fresh == migrated.
    Torna i conteggi per il registro.
    """
    rapporto = {"text_added": False, "open": 0, "same": 0, "different": 0, "unknown": 0,
                "pending_replace_reset": 0, "overwrite_decisions_reset": 0,
                "flagged_overwrite_reset": 0, "chapters_dropped": False,
                "file_requests_dropped": 0}
    with database.engine.begin() as conn:
        tabelle = {r[0] for r in conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "device_conflicts" in tabelle:
            colonne = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(device_conflicts)")}
            if "text" not in colonne:
                conn.exec_driver_sql(
                    "ALTER TABLE device_conflicts ADD COLUMN \"text\" VARCHAR NOT NULL DEFAULT 'unknown'")
                rapporto["text_added"] = True
                if "book_fingerprints" in tabelle:
                    aperte = conn.exec_driver_sql(
                        "SELECT id, book_id, format, delivered_hash FROM device_conflicts "
                        "WHERE closed_at IS NULL").fetchall()
                    for id_, book_id, fmt, consegnata in aperte:
                        valore = _text_of_conflict(conn, book_id, fmt, consegnata)
                        conn.exec_driver_sql(
                            "UPDATE device_conflicts SET \"text\" = ? WHERE id = ?", (valore, id_))
                        rapporto["open"] += 1
                        rapporto[valore] += 1
            if "decision" in colonne:
                rapporto["overwrite_decisions_reset"] = conn.exec_driver_sql(
                    "UPDATE device_conflicts SET decision = NULL, decided_at = NULL "
                    "WHERE decision = 'overwrite' AND closed_at IS NULL").rowcount or 0
            if "chapters" in colonne:
                conn.exec_driver_sql("ALTER TABLE device_conflicts DROP COLUMN chapters")
                rapporto["chapters_dropped"] = True
        if "device_books" in tabelle:
            rapporto["pending_replace_reset"] = conn.exec_driver_sql(
                "UPDATE device_books SET status = 'synced' WHERE status = 'pending_replace'").rowcount or 0
        if "device_flagged_books" in tabelle:
            rapporto["flagged_overwrite_reset"] = conn.exec_driver_sql(
                "UPDATE device_flagged_books SET pending_action = NULL, pending_action_book_id = NULL, "
                "pending_action_format = NULL WHERE pending_action = 'overwrite'").rowcount or 0
        if "device_file_requests" in tabelle:
            rapporto["file_requests_dropped"] = conn.exec_driver_sql(
                "SELECT COUNT(*) FROM device_file_requests").scalar() or 0
            conn.exec_driver_sql("DROP TABLE device_file_requests")
    log_message("info", "system", f"Migration 34 (one fingerprint only): {rapporto}")
    return rapporto


def _text_of_conflict(conn, book_id, fmt, delivered_hash) -> str:
    """Il valore di `text` per un conflitto aperto, in SQL puro: la stessa
    regola di device_conflicts.compute_text (la migrazione non usa l'ORM,
    perche' il codice di domani non cambi quello che fa una voce gia'
    spedita). Prima la stessa impronta di file, poi l'impronta dei capitoli
    (la prova piu' forte: ogni documento dello spine), poi quella del testo
    come ripiego."""
    viva = conn.exec_driver_sql(
        "SELECT file_hash, chapter_fingerprint, content_fingerprint FROM book_fingerprints "
        "WHERE book_id = ? AND format = ? AND valid_until IS NULL", (book_id, fmt)).fetchone()
    if viva is None or not delivered_hash:
        return "unknown"
    if delivered_hash == viva[0]:
        return "same"

    def della_copia(colonna):
        # Prima lo stesso libro, poi qualunque riga con quell'impronta (la
        # viva prima, poi le storiche dalla piu' recente).
        riga = conn.exec_driver_sql(
            f"SELECT {colonna} FROM book_fingerprints WHERE book_id = ? AND format = ? "
            f"AND file_hash = ? AND {colonna} IS NOT NULL", (book_id, fmt, delivered_hash)).fetchone()
        if riga is None:
            riga = conn.exec_driver_sql(
                f"SELECT {colonna} FROM book_fingerprints WHERE file_hash = ? AND {colonna} IS NOT NULL "
                "ORDER BY valid_until IS NOT NULL, valid_until DESC, id DESC LIMIT 1",
                (delivered_hash,)).fetchone()
        return riga[0] if riga else None

    for posto, colonna in ((1, "chapter_fingerprint"), (2, "content_fingerprint")):
        copia = della_copia(colonna) if viva[posto] else None
        if viva[posto] and copia:
            return "same" if copia == viva[posto] else "different"
    return "unknown"


def read_flag_per_user() -> dict:
    """
    «Letto» diventa per persona (6.9, Q55 strada B, 11/12/2026). Migrazione 35.

    **Da zero.** Fino a qui «Letto» era la colonna `letto` di ogni
    biblioteca, una spunta per libro condivisa da chi vede la biblioteca.
    Dalla 6.9 sta in `user_books`, una riga per persona e libro (vedi
    models.UserBook). Qui si riempie la tabella con quello che si sa gia':

      (a) i libri spuntati nella colonna di oggi vanno al **proprietario
          della biblioteca** (Q57: chi li ha spuntati non e' scritto da
          nessuna parte), come scelta fatta a mano;
      (b) i «finito» (`complete`) gia' arrivati dai lettori accendono
          «Letto» per chi li ha mandati, come dichiarazione del lettore.

    Un libro che ha tutte e due resta con la (a). Una biblioteca senza
    proprietario non da' le sue spunte a nessuno: si contano
    (`without_owner`). Anche i libri nel cestino portano la loro spunta:
    se tornano, la ritrovano.

    **La colonna della biblioteca resta com'e', coi suoi valori**: niente si
    cancella. Kolibre non ne legge piu' i valori (services/user_books.py).
    Toglierla e' un passo a parte (debito, nel resoconto della 6.9).

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-di-letto-per-persona-<data>/`, come la 33; solo se c'e'
    qualcosa da portare. **Idempotente:** INSERT OR IGNORE sulla coppia
    (persona, libro), e le coppie che ci sono gia' non si contano: la
    seconda volta non trova niente da portare, e non fa nemmeno la copia.
    """
    from sqlalchemy import inspect

    rapporto = {"from_column": 0, "from_devices": 0, "without_owner": 0, "copy_before": None}
    tabelle = set(inspect(database.engine).get_table_names())
    if "user_books" not in tabelle:
        # La crea create_all prima delle migrazioni: senza, non c'e' niente
        # da fare (un database di prova costruito a mano).
        return rapporto
    da_colonna, senza_proprietario, da_lettori = [], 0, []
    with database.engine.connect() as conn:
        gia = {(r[0], r[1]) for r in conn.exec_driver_sql("SELECT user_id, book_id FROM user_books")}
        if {"custom_columns", "custom_values", "books", "libraries"} <= tabelle:
            for book_id, owner_id in conn.exec_driver_sql(
                "SELECT v.book_id, l.owner_id FROM custom_values v "
                "JOIN custom_columns c ON c.id = v.column_id "
                "JOIN books b ON b.id = v.book_id "
                "JOIN libraries l ON l.id = b.library_id "
                "WHERE c.label = 'letto' AND v.v_int = 1"
            ).fetchall():
                if owner_id is None:
                    senza_proprietario += 1
                elif (owner_id, book_id) not in gia:
                    da_colonna.append((owner_id, book_id))
        if "reading_positions" in tabelle:
            da_lettori = [r for r in conn.exec_driver_sql(
                "SELECT user_id, book_id, stato_dichiarato_il FROM reading_positions "
                "WHERE stato_lettura = 'complete' AND user_id IS NOT NULL AND book_id IS NOT NULL"
            ).fetchall() if (r[0], r[1]) not in gia]
    rapporto["without_owner"] = senza_proprietario
    if not da_colonna and not da_lettori:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-di-letto-per-persona-"))
    with database.engine.begin() as conn:
        for owner_id, book_id in da_colonna:
            rapporto["from_column"] += conn.exec_driver_sql(
                "INSERT OR IGNORE INTO user_books "
                "(user_id, book_id, read, read_source, read_changed_at, read_declared_on) "
                "VALUES (?, ?, 1, 'manual', datetime('now'), NULL)", (owner_id, book_id)).rowcount
        for user_id, book_id, dichiarato_il in da_lettori:
            rapporto["from_devices"] += conn.exec_driver_sql(
                "INSERT OR IGNORE INTO user_books "
                "(user_id, book_id, read, read_source, read_changed_at, read_declared_on) "
                "VALUES (?, ?, 1, 'device', datetime('now'), ?)",
                (user_id, book_id, dichiarato_il)).rowcount
    log_message("info", "system", f"Migration 35 (read flag per person): {rapporto}")
    return rapporto


def add_scopes_to_app_tokens() -> dict:
    """
    La colonna `scopes` sui token d'applicazione (tappa 0 del piano API,
    punto 5a, 11/12/2026). Migrazione 36.

    **Da zero.** Un token d'applicazione (`kolibre_app_...`) e' quello con cui
    i plugin di Obsidian e di Calibre, e domani la CLI e il server MCP,
    parlano col server. Oggi ogni token puo' tutto quello che puo' la
    persona. Il server MCP vorra' token piu' stretti («solo lettura»): la
    colonna nasce adesso, con «full» per tutti i token che ci sono, e cosi'
    nulla cambia per loro. Vedi models.TokenApplicazione.scopes.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-degli-ambiti-dei-token-<data>/`, come la 33; solo se la
    colonna manca. **Idempotente:** con la colonna gia' presente non fa
    niente (e su un database nuovo la colonna nasce da create_all).
    """
    rapporto = {"added": False, "tokens": 0, "copy_before": None}
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(token_applicazione)")}
    if not colonne or "scopes" in colonne:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-degli-ambiti-dei-token-"))
    with database.engine.begin() as conn:
        conn.exec_driver_sql(
            "ALTER TABLE token_applicazione ADD COLUMN scopes VARCHAR NOT NULL DEFAULT 'full'")
        rapporto["added"] = True
        rapporto["tokens"] = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM token_applicazione").scalar()
    log_message("info", "system", f"Migration 36 (scopes on application tokens): {rapporto}")
    return rapporto


def pages_become_a_book_field() -> dict:
    """
    Le pagine diventano un campo vero dei libri (Q42, tappa 2 del piano API,
    11/12/2026). Migrazione 37.

    **Da zero.** Le pagine stimate dal server stavano nella colonna
    personalizzata `pages` di ogni biblioteca (`custom_values`). Dalla tappa
    2 stanno in `books.page_count`: si ordinano in SQL, hanno un tipo, e la
    porta del catalogo le serve ancora col nome `#pages`, quindi il sito, le
    statistiche e il campo che arriva al lettore non cambiano
    (catalog/native_columns.py).

    Qui: la colonna, la vista `live_books` rifatta perche' la veda, e la
    copia dei valori. I valori restano anche in `custom_values` (debito,
    tappa 4b).

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-delle-pagine-nei-libri-<data>/`, come la 33; solo se
    la colonna manca. **Idempotente:** con la colonna presente, copia solo
    i valori che mancano (nessuno, la seconda volta) e non fa la copia.
    """
    from sqlalchemy import inspect

    from .catalog.models import LIVE_BOOKS_VIEW_SQL
    from .catalog.native_columns import copy_pages_to_books

    rapporto = {"added": False, "copied": 0, "copy_before": None}
    if "books" not in set(inspect(database.engine).get_table_names()):
        return rapporto
    with database.engine.connect() as conn:
        colonne = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(books)")}
    if "page_count" not in colonne:
        rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-delle-pagine-nei-libri-"))
        with database.engine.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE books ADD COLUMN page_count INTEGER")
            # La vista si rifa': cosi' vede la colonna nuova su ogni SQLite.
            conn.exec_driver_sql("DROP VIEW IF EXISTS live_books")
            conn.exec_driver_sql(LIVE_BOOKS_VIEW_SQL)
        rapporto["added"] = True
    with database.engine.begin() as conn:
        rapporto["copied"] = copy_pages_to_books(conn)
    if rapporto["added"] or rapporto["copied"]:
        log_message("info", "system", f"Migration 37 (pages become a book field): {rapporto}")
    return rapporto


#: Le tabelle della 1.x che nessun codice usa piu' (tappa 4b del piano API,
#: elenco approvato il 12/12/2026). Su un database nuovo non nascono.
LEGACY_TABLES = (
    "book_hashes", "book_hash_history",
    "orphan_highlights", "orphan_reading_sessions", "stats_hash_pairings", "stats_hash_discards",
    "device_flagged_books",
)


def drop_legacy_tables() -> dict:
    """
    La pulizia della tappa 4b del piano API (12/12/2026). Migrazione 38.
    Tre lavori, dopo una copia sola di app.db:

    **1. Le tabelle della 1.x rimaste senza codice.** Con la 2.0 i loro dati
    sono passati altrove, e le tabelle sono rimaste solo negli impianti
    migrati:

    - `book_hashes` e `book_hash_history`: le impronte dei file, copiate in
      `book_fingerprints` dalla migrazione 26;
    - `orphan_highlights`, `orphan_reading_sessions`, `stats_hash_pairings`,
      `stats_hash_discards`: le note e le letture senza libro e i loro
      accoppiamenti, svuotate dalla 28 («la fine delle orfane»);
    - `device_flagged_books`: i «da rivedere» dei lettori, ritirati nella
      tappa 4 (vuota sul server vero, nessun plugin dalla 1.0.0 in su la
      scrive).

    Le migrazioni di prima che le nominano (26, 27, 28, 30) girano prima di
    questa, quindi le trovano ancora.

    **2. Le pagine rimaste in `custom_values`.** Dalla 37 le pagine stanno
    in `books.page_count`; i valori di prima erano rimasti anche nella
    colonna personalizzata `pages`, senza che nessuno li leggesse. Prima si
    ricopiano quelle che il libro non ha ancora (`copy_pages_to_books`, la
    stessa della 37: non si perde niente), poi si tolgono. La colonna
    `pages` resta definita: e' il nome con cui il valore viaggia (`#pages`).

    **3. I numeri delle note non si riusano piu'.** `highlights.id` era un
    INTEGER PRIMARY KEY semplice: cancellata per sempre la nota col numero
    piu' alto, la nota nuova dopo prendeva lo stesso numero, e il plugin di
    Obsidian, che riconosce le note dal numero, poteva dare a un blocco
    vecchio il testo della nota nuova. Con AUTOINCREMENT SQLite non riusa
    mai un numero gia' dato. La tabella si rifa' (SQLite non aggiunge
    AUTOINCREMENT a una tabella esistente) con la forma del modello, e i
    numeri restano tutti uguali: se il controllo trova una differenza, la
    migrazione cade e non cambia niente. (Il numero dell'ultima nota
    cancellata per sempre PRIMA di questa migrazione non si conosce piu':
    quello solo potrebbe ancora tornare, una volta.)

    **E una tabella nuova**, `device_unconverted_copies` (le copie che la
    conversione delle chiavi lascia com'erano, per la scheda Inventario del
    lettore; api/device_sync_v1_keys.py): con la forma del modello, se
    manca. Non tocca dati e non chiede la copia.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-della-pulizia-della-tappa-4-<data>/`; solo se c'e'
    qualcosa da fare fra i primi tre lavori. **Idempotente:** la seconda volta non trova niente, e
    non fa la copia. Su un database nuovo non c'e' niente da fare:
    fresh == migrated.
    """
    import sqlite3

    from . import models

    rapporto = {"dropped": {}, "pages_removed": 0, "pages_copied": 0,
                "highlights_rebuilt": False, "unconverted_table_created": False, "copy_before": None}
    with database.engine.begin() as conn:
        if not conn.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE type = 'table' "
                                    "AND name = 'device_unconverted_copies'").first():
            models.DeviceUnconvertedCopy.__table__.create(bind=conn)
            rapporto["unconverted_table_created"] = True
    with database.engine.connect() as conn:
        esistenti = {r[0] for r in conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        da_togliere = [t for t in LEGACY_TABLES if t in esistenti]
        righe = {t: conn.exec_driver_sql(f'SELECT COUNT(*) FROM "{t}"').scalar() for t in da_togliere}
        pagine = 0
        if {"custom_values", "custom_columns"} <= esistenti:
            pagine = conn.exec_driver_sql(
                "SELECT COUNT(*) FROM custom_values WHERE column_id IN "
                "(SELECT id FROM custom_columns WHERE label = 'pages')").scalar()
        definizione = conn.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'highlights'").scalar()
    da_rifare = bool(definizione) and "AUTOINCREMENT" not in definizione.upper()
    if not da_togliere and not pagine and not da_rifare:
        if rapporto["unconverted_table_created"]:
            log_message("info", "system", f"Migration 38 (stage 4b cleanup): {rapporto}")
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-della-pulizia-della-tappa-4-"))

    if da_togliere or pagine:
        from .catalog.native_columns import copy_pages_to_books, drop_pages_from_custom_values
        with database.engine.begin() as conn:
            for tabella in da_togliere:
                conn.exec_driver_sql(f'DROP TABLE IF EXISTS "{tabella}"')
            if pagine:
                rapporto["pages_copied"] = copy_pages_to_books(conn)
                rapporto["pages_removed"] = drop_pages_from_custom_values(conn)
        rapporto["dropped"] = righe

    if da_rifare:
        conn = sqlite3.connect(database.engine.url.database, isolation_level=None)
        try:
            _highlights_con_autoincrement(conn)
        finally:
            conn.close()
        rapporto["highlights_rebuilt"] = True
    log_message("info", "system", f"Migration 38 (stage 4b cleanup): {rapporto}")
    return rapporto


def _highlights_con_autoincrement(conn) -> None:
    """
    Rifa' `highlights` con la forma del modello (INTEGER PRIMARY KEY
    AUTOINCREMENT), coi numeri di prima. Una transazione sola, con le
    chiavi esterne spente come nella 30; prima di confermare controlla che
    righe e numeri siano gli stessi e che nessuna chiave esterna sia rotta.
    `conn` e' una connessione sqlite3 in autocommit.
    """
    from sqlalchemy.schema import CreateIndex, CreateTable

    from . import models

    tabella = models.Highlight.__table__
    crea = str(CreateTable(tabella).compile(database.engine)).strip()
    crea = crea.replace("CREATE TABLE highlights", "CREATE TABLE highlights__nuova", 1)
    indici = [str(CreateIndex(i).compile(database.engine)).strip() for i in tabella.indexes]
    nuove = [c.name for c in tabella.columns]
    vecchie = [r[1] for r in conn.execute("PRAGMA table_info(highlights)")]
    fuori = [c for c in vecchie if c not in nuove]
    if fuori:
        raise RuntimeError(f"Migration 38: highlights has columns the model does not know: {fuori}")
    viste = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'view' AND sql LIKE '%highlights%'"
                         ).fetchall()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN")
    try:
        for nome, _sql in viste:
            conn.execute(f'DROP VIEW "{nome}"')
        conn.execute(crea)
        colonne = ", ".join(f'"{c}"' for c in vecchie)
        conn.execute(f"INSERT INTO highlights__nuova ({colonne}) SELECT {colonne} FROM highlights")
        prima = conn.execute("SELECT COUNT(*), COALESCE(SUM(id), 0), MAX(id) FROM highlights").fetchone()
        dopo = conn.execute("SELECT COUNT(*), COALESCE(SUM(id), 0), MAX(id) FROM highlights__nuova").fetchone()
        diversi = conn.execute("SELECT COUNT(*) FROM (SELECT id FROM highlights EXCEPT "
                               "SELECT id FROM highlights__nuova)").fetchone()[0]
        if prima != dopo or diversi:
            raise RuntimeError(f"Migration 38: highlight numbers changed while rebuilding ({prima} -> {dopo})")
        conn.execute("DROP TABLE highlights")
        conn.execute("ALTER TABLE highlights__nuova RENAME TO highlights")
        for ddl in indici:
            conn.execute(ddl)
        for _nome, sql in viste:
            conn.execute(sql)
        rotte = conn.execute("PRAGMA foreign_key_check").fetchall()
        if rotte:
            raise RuntimeError(f"Migration 38: {len(rotte)} foreign key violations, first: {rotte[:5]}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _una_fonte_per_lettore() -> dict:
    from . import migrazioni_delle_letture
    return migrazioni_delle_letture.una_fonte_per_lettore()


def _copia_le_letture_di_pagina() -> dict:
    from . import migrazioni_delle_letture
    return migrazioni_delle_letture.copia_le_letture_di_pagina()


def _mancante_dal() -> dict:
    from . import migrazioni_delle_letture
    return migrazioni_delle_letture.mancante_dal()


def _il_bersaglio_della_nota() -> dict:
    from . import migrazioni_delle_letture
    return migrazioni_delle_letture.il_bersaglio_della_nota()


def _lo_storico_di_koreader() -> dict:
    from . import migrazioni_delle_letture
    return migrazioni_delle_letture.lo_storico_di_koreader()


def _il_token_del_browser() -> dict:
    from . import migrazioni_delle_letture
    return migrazioni_delle_letture.il_token_del_browser()


# ── Come si aggiunge la prossima migrazione ──────────────────────────────
# 1. Scrivi qui sopra una funzione idempotente (controlla prima di alterare;
#    su un database nuovo deve essere un no-op o produrre lo stesso schema
#    che create_all produce gia' — e' il vincolo fresh == migrated).
# 2. Aggiungila IN FONDO alla lista, con il numero successivo e un titolo
#    breve in inglese (finisce nei log e negli errori).
# 3. Mai riordinare, mai togliere, mai modificare una voce gia' spedita: i
#    database in giro ricordano solo un numero, e quel numero promette che
#    tutto cio' che viene prima e' gia' stato fatto cosi' com'era.
def _switch_book_ids() -> dict:
    from . import cambio_id
    return cambio_id.switch_book_ids()


def _library_trash() -> dict:
    from . import library_trash_migration
    return library_trash_migration.run()


def quality_default_and_rating_per_person() -> dict:
    """
    Migrazione 39, due rifiniture (13/12/2026) in una migrazione sola, cosi'
    la copia di app.db prima di scrivere e' una.

    **(Q62) La qualita' accesa di nascita.** Il valore di partenza
    dell'interruttore della qualita' passa da spento ad acceso
    (services/app_settings.QUALITA_DI_NASCITA). Una biblioteca senza
    un'impostazione sua vale per quel valore: senza far niente, quelle che
    c'erano gia' si accenderebbero tutte insieme al deploy. Qui si scrive
    «spenta» per ognuna di loro, cosi' restano come erano e il nuovo valore
    vale solo per le biblioteche create dopo. Quelle con un'impostazione
    sua (accesa o spenta) non si toccano. Anche le biblioteche nel cestino:
    se tornano, tornano come erano.

    **(10.4) La valutazione per persona**, come «Letto» nella 35. Fino a qui
    la valutazione era `books.rating`, una per libro, la stessa per chiunque
    vedesse la biblioteca. Dalla 10.4 sta in `user_books.rating`, per
    persona e libro (vedi models.UserBook). Le colonne nuove si aggiungono
    a `user_books` (create_all non aggiunge colonne a una tabella che c'e'
    gia'), e le valutazioni di oggi vanno al **proprietario della
    biblioteca** (Q63). Una biblioteca senza proprietario non le da' a
    nessuno: si contano (`without_owner`). Anche i libri nel cestino portano
    la loro. Chi ha gia' una valutazione sua per quel libro la tiene.

    **`books.rating` resta com'e', coi suoi valori**: niente si cancella, ma
    Kolibre non la legge e non la scrive piu' (services/user_books.py).

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-della-valutazione-per-persona-<data>/`, solo se c'e'
    qualcosa da fare. **Idempotente:** la seconda volta le colonne ci sono,
    ogni biblioteca ha la sua impostazione e ogni valutazione e' gia'
    passata: non trova niente, e non fa nemmeno la copia.
    """
    from sqlalchemy import inspect

    rapporto = {"columns_added": [], "libraries_pinned_off": 0, "ratings_to_owner": 0,
                "without_owner": 0, "copy_before": None}
    ispettore = inspect(database.engine)
    tabelle = set(ispettore.get_table_names())
    colonne_mancanti = []
    if "user_books" in tabelle:
        presenti = {c["name"] for c in ispettore.get_columns("user_books")}
        colonne_mancanti = [(n, t) for n, t in (("rating", "INTEGER"), ("rating_changed_at", "DATETIME"))
                            if n not in presenti]
    da_spegnere, voti, senza_proprietario = [], [], 0
    with database.engine.connect() as conn:
        if {"libraries", "app_settings"} <= tabelle:
            chiavi = {r[0] for r in conn.exec_driver_sql(
                "SELECT key FROM app_settings WHERE key LIKE 'qualita_enabled_%'")}
            da_spegnere = [f"qualita_enabled_{r[0]}" for r in conn.exec_driver_sql(
                "SELECT folder_name FROM libraries") if f"qualita_enabled_{r[0]}" not in chiavi]
        if {"books", "libraries", "user_books"} <= tabelle:
            for book_id, owner_id, voto in conn.exec_driver_sql(
                "SELECT b.id, l.owner_id, b.rating FROM books b JOIN libraries l ON l.id = b.library_id "
                "WHERE b.rating IS NOT NULL AND b.rating > 0"
            ).fetchall():
                if owner_id is None:
                    senza_proprietario += 1
                else:
                    voti.append((owner_id, book_id, int(voto)))
    rapporto["without_owner"] = senza_proprietario
    if voti and not colonne_mancanti:
        # Le coppie che hanno gia' una valutazione non si contano: la
        # seconda volta non c'e' niente da portare.
        with database.engine.connect() as conn:
            gia = {(r[0], r[1]) for r in conn.exec_driver_sql(
                "SELECT user_id, book_id FROM user_books WHERE rating IS NOT NULL")}
        voti = [v for v in voti if (v[0], v[1]) not in gia]
    if not colonne_mancanti and not da_spegnere and not voti:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-della-valutazione-per-persona-"))
    with database.engine.begin() as conn:
        for nome, tipo in colonne_mancanti:
            conn.exec_driver_sql(f"ALTER TABLE user_books ADD COLUMN {nome} {tipo}")
            rapporto["columns_added"].append(nome)
        for chiave in da_spegnere:
            rapporto["libraries_pinned_off"] += conn.exec_driver_sql(
                "INSERT OR IGNORE INTO app_settings (key, value_json) VALUES (?, ?)",
                (chiave, '{"enabled": false}')).rowcount
        for owner_id, book_id, voto in voti:
            # La riga di «Letto» puo' esserci gia': le si aggiunge la
            # valutazione, se non ne ha una.
            aggiornate = conn.exec_driver_sql(
                "UPDATE user_books SET rating = ?, rating_changed_at = datetime('now') "
                "WHERE user_id = ? AND book_id = ? AND rating IS NULL", (voto, owner_id, book_id)).rowcount
            if not aggiornate:
                aggiornate = conn.exec_driver_sql(
                    "INSERT OR IGNORE INTO user_books (user_id, book_id, read, rating, rating_changed_at) "
                    "VALUES (?, ?, 0, ?, datetime('now'))", (owner_id, book_id, voto)).rowcount
            rapporto["ratings_to_owner"] += aggiornate
    log_message("info", "system", f"Migration 39 (quality default, rating per person): {rapporto}")
    return rapporto


def drop_sync_queue() -> dict:
    """
    Migrazione 40 (stacco della 7a, dicembre 2026): via `sync_queue`.

    **Da zero.** `sync_queue` era la coda degli invii a un lettore della 1.x:
    «manda questo libro», «togli quello». Dal protocollo v2 dei lettori il
    posto di un libro su un lettore sta in `device_books` (lo stato voluto),
    e la coda non la scriveva piu' nessuno; l'ultima riga di codice che la
    toccava (la cancellazione insieme a un lettore) e' andata via con lo
    stacco, insieme al modello. Sul server vero era vuota.

    **Prima del DROP**, se la tabella c'e', una copia di app.db in
    `DATA_DIR/prima-della-40-sync-queue-<data>/`, come le altre migrazioni
    che tolgono qualcosa. **Idempotente:** la seconda volta la tabella non
    c'e' e non si fa niente, nemmeno la copia. Su un database nuovo la
    tabella non nasce (il modello non c'e'): fresh == migrated.

    Un impianto della 1.x la ha ancora quando arriva qui: la migrazione 24
    ne toglie le righe orfane (app/legacy_orphans.py) e la 40 toglie la
    tabella.
    """
    rapporto = {"dropped_rows": None, "copy_before": None}
    with database.engine.connect() as conn:
        if not conn.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE type = 'table' "
                                    "AND name = 'sync_queue'").first():
            return rapporto
        rapporto["dropped_rows"] = conn.exec_driver_sql("SELECT COUNT(*) FROM sync_queue").scalar()
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-della-40-sync-queue-"))
    with database.engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS sync_queue")
    log_message("info", "system", f"Migration 40 (sync_queue dropped): {rapporto}")
    return rapporto

def add_tipo_to_app_tokens() -> dict:
    """
    Migrazione 41 (S6, 15/12/2026): la colonna `tipo` sui token
    d'applicazione, `app` per tutti quelli che ci sono.

    **Da zero.** Dalla S6 il frontend entra con un token suo, come gli altri
    client, che sta nella stessa tabella dei token d'applicazione: `web`
    (`kolibre_web_...`, scade dopo 30 giorni senza uso) accanto ad `app`
    (`kolibre_app_...`, i plugin e i programmi, senza scadenza). I token che
    ci sono sono tutti `app`, e per loro non cambia niente. Vedi
    models.TokenApplicazione.tipo.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-del-tipo-dei-token-<data>/`, come la 36; solo se la
    colonna manca. **Idempotente:** con la colonna gia' presente non fa
    niente (e su un database nuovo la colonna nasce da create_all).
    """
    rapporto = {"added": False, "tokens": 0, "copy_before": None}
    with database.engine.connect() as conn:
        colonne = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(token_applicazione)")}
    if not colonne or "tipo" in colonne:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-del-tipo-dei-token-"))
    with database.engine.begin() as conn:
        conn.exec_driver_sql(
            "ALTER TABLE token_applicazione ADD COLUMN tipo VARCHAR NOT NULL DEFAULT 'app'")
        rapporto["added"] = True
        rapporto["tokens"] = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM token_applicazione").scalar()
    log_message("info", "system", f"Migration 41 (type on application tokens): {rapporto}")
    return rapporto


def rebuild_finished_history() -> dict:
    """
    Migrazione 51 (statistiche A2, 23/12/2026): la storia dei «finito».

    **Da zero.** `finiti_il` (nata da create_all) tiene ogni volta che una
    persona ha finito un libro. Prima c'era solo l'ultimo «Letto» di
    `user_books`: qui se ne ricava un «finito» per ogni libro letto, segnato
    `ricostruita` (services/storia_dei_finiti.ricostruisci). Dal lettore il
    giorno e' quello dichiarato e l'ora si cerca come per un «finito» nuovo
    (l'arrivo, se e' del giorno; poi l'ultima lettura arrivata in fondo);
    a mano, il clic.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-della-storia-dei-finiti-<data>/`, solo se c'e' un libro
    da ricostruire. **Idempotente:** chi ha gia' una riga si salta. Il
    rapporto dice quanti, senza i libri.
    """
    from .services import storia_dei_finiti

    with database.engine.connect() as conn:
        tabelle = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"user_books", "finiti_il"} <= tabelle:
            return {"device": 0, "manual": 0, "skipped": 0, "copy_before": None}
        da_fare = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM user_books u WHERE u.read = 1 AND NOT EXISTS "
            "(SELECT 1 FROM finiti_il f WHERE f.user_id = u.user_id AND f.book_id = u.book_id)").scalar()
    if not da_fare:
        return {"device": 0, "manual": 0, "skipped": 0, "copy_before": None}
    copia = os.path.basename(_copia_dell_app_db("prima-della-storia-dei-finiti-"))
    db = database.SessionLocal()
    try:
        rapporto = storia_dei_finiti.ricostruisci(db)
        db.commit()
    finally:
        db.close()
    rapporto["copy_before"] = copia
    log_message("info", "system", f"Migration 51 (finished history rebuilt): {rapporto}")
    return rapporto


COLONNE_DEI_CARATTERI = (("carattere_inizio", "INTEGER"), ("carattere_fine", "INTEGER"),
                         ("caratteri_del_libro", "INTEGER"), ("caratteri_dal_cfi", "VARCHAR"),
                         ("stato_caratteri", "VARCHAR"))


def add_character_columns_to_highlights() -> dict:
    """
    Migrazione 50 (statistiche A2, 23/12/2026): le note in caratteri.

    **Da zero.** La Book Map mette le evidenziazioni sul libro nella misura
    delle righe di lettura: caratteri dal principio del libro, contati sul
    testo dell'EPUB del server. Le cinque colonne le scrive il convertitore
    delle posizioni (services/highlight_position.py); qui nascono vuote, e
    il giro periodico le riempie per le note gia' convertite.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-dei-caratteri-delle-note-<data>/`, solo se manca una
    colonna. **Idempotente:** con le colonne gia' li' non fa niente. Su un
    database nuovo nascono da create_all.
    """
    rapporto = {"added": [], "copy_before": None}
    with database.engine.connect() as conn:
        esiste = conn.exec_driver_sql(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'highlights'").scalar()
        if not esiste:
            return rapporto
        colonne = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(highlights)")}
    mancano = [(n, t) for n, t in COLONNE_DEI_CARATTERI if n not in colonne]
    if not mancano:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-dei-caratteri-delle-note-"))
    with database.engine.begin() as conn:
        for nome, tipo in mancano:
            conn.exec_driver_sql(f"ALTER TABLE highlights ADD COLUMN {nome} {tipo}")
    rapporto["added"] = [n for n, _t in mancano]
    log_message("info", "system", f"Migration 50 (highlights in characters): {rapporto}")
    return rapporto


def drop_book_cover_in_file() -> dict:
    """
    Migrazione 49 (correzione di M7b, 23/12/2026): via `book_cover_in_file`.

    **Da zero.** M7b aveva fatto della casella «Scrivi la copertina anche nel
    file EPUB» un'impostazione del libro, ricordata in questa tabella: accesa,
    la copertina andava nel file a ogni cambio. La correzione: e' una
    domanda del momento, come sostituire l'autore scaricato. Vale per la
    copertina che si sta applicando e per quella volta sola, e la porta la
    richiesta stessa (`cover_in_file` di apply-metadata, che accoda il campo
    `cover` nel lavoro di allineamento).

    **Le caselle accese oggi si perdono, ed e' voluto.** Una copertina gia'
    scritta nel file resta: nessuna riscrittura la tocca, perche' senza la
    richiesta l'allineatore non guarda la copertina. Il rapporto dice quante
    righe c'erano, senza i libri.

    **Idempotente:** senza la tabella non fa niente.
    """
    with database.engine.begin() as conn:
        esiste = conn.exec_driver_sql(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'book_cover_in_file'").scalar()
        if not esiste:
            return {"dropped": False, "rows": 0}
        righe = conn.exec_driver_sql("SELECT COUNT(*) FROM book_cover_in_file").scalar() or 0
        conn.exec_driver_sql("DROP TABLE book_cover_in_file")
    rapporto = {"dropped": True, "rows": righe}
    log_message("info", "system", f"Migration 49 (drop book_cover_in_file): {rapporto}")
    return rapporto


def libraries_without_owner_to_founder() -> dict:
    """
    Migrazione 42 (Q91, 15/12/2026): nessuna biblioteca senza proprietario.

    **Da zero.** Fino a qui una biblioteca poteva restare senza proprietario:
    l'importazione la creava cosi', e togliere una persona lasciava le sue
    a NULL (o, dove `owner_id` non ha la chiave esterna, come negli impianti
    nati prima della migrazione che la dichiara, con l'id di una persona che
    non c'e' piu', che la prossima persona con quell'id avrebbe ereditato).
    La regola (Q91): nessuna biblioteca senza proprietario. Queste passano al fondatore; da qui le strade che creano o
    cambiano una biblioteca mettono sempre un proprietario.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-dei-proprietari-<data>/`; solo se c'e' qualcosa da fare.
    **Idempotente:** senza biblioteche da sistemare, o senza un fondatore,
    non fa niente (e lo dice).
    """
    rapporto = {"libraries": [], "founder_id": None, "copy_before": None}
    with database.engine.connect() as conn:
        tabelle = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"libraries", "users"} <= tabelle:
            return rapporto
        fondatore = conn.exec_driver_sql(
            "SELECT id FROM users WHERE is_founder = 1 ORDER BY id LIMIT 1").scalar()
        orfane = [r[0] for r in conn.exec_driver_sql(
            "SELECT id FROM libraries WHERE owner_id IS NULL "
            "OR owner_id NOT IN (SELECT id FROM users) ORDER BY id")]
    rapporto["founder_id"] = fondatore
    if not orfane or fondatore is None:
        rapporto["libraries_left"] = orfane
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-dei-proprietari-"))
    with database.engine.begin() as conn:
        for lib_id in orfane:
            conn.exec_driver_sql("UPDATE libraries SET owner_id = ? WHERE id = ?", (fondatore, lib_id))
    rapporto["libraries"] = orfane
    log_message("info", "system", f"Migration 42 (libraries without an owner go to the founder): {rapporto}")
    return rapporto


#: Le tabelle delle statistiche di prima, tolte dalla 52 (A7j, 26/12/2026;
#: elenco approvato il 22/12 per le sessioni e la loro cache, il 23/12 per i
#: grafici salvati e i suggerimenti rifiutati, il 26/12 per la copertura).
#: Su un database nuovo non nascono.
OLD_STATS_TABLES = ("reading_sessions", "stats_cache", "saved_charts", "suggerimenti_rifiutati",
                    "book_reading_coverage")


def drop_reading_sessions() -> dict:
    """
    Migrazione 52 (A7j, 26/12/2026): via le tabelle delle statistiche di
    prima.

    **Da zero.** Fino alla fase di analisi delle statistiche (A7) le letture
    erano `reading_sessions`, sessioni a quindici minuti ricostruite dai
    depositi dei lettori, e le pagine Statistiche leggevano una cache per
    persona e biblioteca (`stats_cache`). Ora le statistiche di lettura si
    calcolano dalle righe di lettura (`righe_di_lettura`), e il codice che
    scriveva e leggeva queste tabelle e' stato tolto. Con loro vanno via i
    grafici salvati del costruttore (`saved_charts`, tolto il 23/12) e i
    rifiuti del suggerimento «segna letto» (`suggerimenti_rifiutati`, tolto
    lo stesso giorno), e la copertura (`book_reading_coverage`, la mappa di
    quanta parte di un libro si e' vista: dopo le sessioni la scriveva solo
    il lettore web, e nessuno la leggeva). I dati delle sessioni dei lettori sono ancora nei
    depositi (`statistics.sqlite3` di ogni lettore) e nelle righe; quelli
    del lettore web erano solo qui, e si perdono (decisione del 22/12).

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-della-pulizia-delle-sessioni-<data>/`; solo se c'e'
    almeno una delle tabelle. I DROP sono in una transazione sola, aperta a
    mano (vedi sotto): o vanno via tutte, o nessuna. **Idempotente:** la seconda volta non trova
    niente, e non fa la copia. Su un database nuovo non c'e' niente da fare.
    """
    rapporto = {"dropped": {}, "copy_before": None}
    with database.engine.connect() as conn:
        esistenti = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
        da_togliere = [t for t in OLD_STATS_TABLES if t in esistenti]
        righe = {t: conn.exec_driver_sql(f'SELECT COUNT(*) FROM "{t}"').scalar() for t in da_togliere}
    if not da_togliere:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-della-pulizia-delle-sessioni-"))
    # **Il BEGIN e' scritto a mano.** Il driver sqlite di Python apre da se'
    # una transazione solo prima di INSERT, UPDATE e DELETE: un DROP dentro
    # `engine.begin()` si conferma da solo, uno per uno, e se il terzo cade
    # i primi due sono gia' andati (misurato dalla prova
    # la_migrazione_52_toglie_le_sessioni, 4b). Con BEGIN IMMEDIATE i DROP
    # stanno nella stessa transazione: o tutti, o nessuno.
    with database.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            for tabella in da_togliere:
                conn.exec_driver_sql(f'DROP TABLE "{tabella}"')
        except BaseException:
            conn.rollback()
            raise
        conn.commit()
    rapporto["dropped"] = righe
    log_message("info", "system", f"Migration 52 (drop the old statistics tables): {rapporto}")
    return rapporto


MIGRATIONS = [
    # Le prime tre voci sono il trasloco (20/11/2026) delle tre funzioni che
    # main.py chiamava a ogni avvio, nello stesso ordine di allora.
    (1, "additive columns and hot indexes (2025-2026 history)", add_missing_columns_and_hot_indexes),
    (2, "fraction_read on both reading-session tables", add_fraction_read_to_sessions),
    (3, "per-user reading positions, coverage and stats cache", rebuild_positions_per_user),
    (4, "device tokens become SHA-256 fingerprints", hash_device_tokens),
    (5, "drop devices.folder_layout (the option is gone)", drop_device_folder_layout),
    (6, "exact character columns on reading_sessions", add_exact_chars_to_reading_sessions),
    (7, "owner column on ingested_books", add_owner_to_ingested_books),
    (8, "pages column on ingested_books", add_pages_to_ingested_books),
    (9, "record_only and pubdate columns on ingested_books", add_record_only_to_ingested_books),
    (10, "drop the stored Google Books API key", drop_google_books_api_key_setting),
    (11, "clean-value columns on reading_sessions", add_clean_columns_to_reading_sessions),
    (12, "clear coverage maps for the clean rebuild", reset_reading_coverage_for_clean_rebuild),
    (13, "discard the two calibre_bookmarks hashes", discard_calibre_bookmarks_hashes),
    (14, "drop positions of the discarded calibre_bookmarks", drop_positions_of_discarded_calibre_bookmarks),
    (15, "created_at_origin on highlights", add_created_at_origin_to_highlights),
    (16, "removal_forced on device_books", add_removal_forced_to_device_books),
    (17, "chapter_fingerprint on book_hashes and book_hash_history", add_chapter_fingerprint_to_book_hashes),
    (18, "epub_da_allineare queue table", add_epub_alignment_queue),
    (19, "device_conflicts, device_file_requests and devices.capabilities",
     add_device_conflicts_and_file_requests),
    (20, "device_books.move_from_* and stats_hash_discards.reason/title",
     add_move_identity_and_discard_reason),
    (21, "epub_da_allineare.forced_fields", add_forced_fields_to_epub_queue),
    (22, "device_sync_history.run_id", add_run_id_to_sync_history),
    (23, "drop custom_fonts, custom_themes and richieste_accoppiamento", drop_tables_without_code),
    # La 24 e' il catalogo della 2.0 (import_catalog_from_calibre qui
    # sopra). E' rimasta «in prova» (IN_PROVA) per tutta F2, finche' la
    # porta del catalogo non e' diventata l'unica; e' entrata nell'avvio
    # alla fine di F2 (decisione D3 del piano).
    (24, "the catalog in app.db, from Calibre's metadata.db", import_catalog_from_calibre),
    # Da F3 le migrazioni della 2.0 entrano qui subito, sul ramo di lavoro:
    # il deploy si fa da un ramo fermo per ogni tappa (kolibre-2.0-f2,
    # ...), quindi una migrazione nell'avvio non raggiunge un impianto
    # prima che la sua tappa sia pronta.
    (25, "author cards point to the catalog authors (authors.id)", author_cards_on_catalog_authors),
    (26, "fingerprints in one table (book_fingerprints)", copy_fingerprints_into_one_table),
    (27, "prune the fingerprint history nobody uses", prune_fingerprint_history),
    (28, "the end of orphans: pairings become fingerprints, orphan notes go to a file",
     end_of_orphans),
    (29, "drop reading rows of deleted libraries", drop_reading_rows_of_deleted_libraries),
    # Il cambio dell'id dei libri (tappa F3+F4): app/cambio_id.py. E' stata
    # «in prova» finche' D2-D10 non hanno portato i modelli e il codice sulle
    # chiavi nuove; entra nell'avvio con la tappa (03/12/2026).
    (30, "book ids: every reading row points to its book", _switch_book_ids),
    # Il cestino delle biblioteche (Q13 b): app/library_trash_migration.py.
    (31, "the library trash: deleted_at, live_libraries, no more tombstones", _library_trash),
    (32, "plugin, plugin_version and plugin_seen_at on application tokens",
     add_plugin_columns_to_app_tokens),
    # Il capitolo si calcola dal punto (Q22, modello (P)): `chapter` resta
    # solo come etichetta del lettore, un pezzo.
    (33, "highlights.chapter keeps only the reader's label (last piece)", clean_chapter_labels),
    # «Un'impronta sola» (F3): via la sovrascrittura, `text` al posto di
    # `chapters`, via le richieste del file al lettore.
    (34, "one fingerprint only: device_conflicts.text, no overwrite, no file requests",
     one_fingerprint_only),
    # «Letto» per persona (6.9): `user_books`, dalle spunte della colonna e
    # dai «finito» dei lettori.
    (35, "read flag per person: user_books from the library column and the readers", read_flag_per_user),
    # Gli ambiti dei token d'applicazione (tappa 0 del piano API): «full»
    # per tutti, il controllo arriva col server MCP.
    (36, "scopes on application tokens, 'full' for all", add_scopes_to_app_tokens),
    # Le pagine diventano un campo vero dei libri (Q42, tappa 2).
    (37, "books.page_count: the pages become a book field", pages_become_a_book_field),
    # La pulizia della tappa 4b del piano API: le tabelle della 1.x senza
    # codice, le pagine rimaste in custom_values, e AUTOINCREMENT sulle note.
    (38, "stage 4b cleanup: 1.x tables, pages in custom_values, highlight numbers never reused, "
         "device_unconverted_copies",
     drop_legacy_tables),
    # Le rifiniture dopo il piano API (13/12/2026): la qualita' accesa di
    # nascita senza toccare le biblioteche che c'erano (Q62), e la
    # valutazione per persona (10.4).
    (39, "quality on for new libraries only, rating per person in user_books",
     quality_default_and_rating_per_person),
    # Lo stacco della 7a: via la coda degli invii della 1.x, che dal
    # protocollo v2 dei lettori non scriveva piu' nessuno.
    (40, "drop sync_queue, the 1.x send queue", drop_sync_queue),
    # S6: il frontend entra con un token suo (`web`) nella tabella dei token
    # d'applicazione.
    (41, "type on application tokens: app for all, web for browsers", add_tipo_to_app_tokens),
    (42, "libraries without an owner go to the founder", libraries_without_owner_to_founder),
    # Statistiche T1: le righe di lettura per fonte, che sopravvive al
    # lettore (app/migrazioni_delle_letture.py).
    (43, "reading sources: one per reader, and the tables of reading rows", _una_fonte_per_lettore),
    (44, "reading rows: copy letture_di_pagina into righe_di_lettura, then drop it",
     _copia_le_letture_di_pagina),
    (45, "righe_di_lettura.mancante_dal: since when a row has no book, for the retry cap", _mancante_dal),
    (46, "righe_di_lettura.bersaglio: the note a note row points to (format 2 target)",
     _il_bersaglio_della_nota),
    # Statistiche T3: lo storico di KOReader nelle righe di lettura.
    (47, "KOReader history: statistics.sqlite3 rows before the plugin into righe_di_lettura",
     _lo_storico_di_koreader),
    # Statistiche T4: una fonte di righe per browser.
    (48, "fonti_di_lettura.token_id: one reading source per browser", _il_token_del_browser),
    # M7b, corretta il 23/12/2026: la copertina nel file e' una
    # domanda del momento, non un'impostazione del libro.
    (49, "drop book_cover_in_file: the cover goes into the file one request at a time", drop_book_cover_in_file),
    # Statistiche A2: le note in caratteri, per la Book Map.
    (50, "highlights in characters: carattere_inizio, carattere_fine, caratteri_del_libro, caratteri_dal_cfi, "
         "stato_caratteri", add_character_columns_to_highlights),
    # Statistiche A2: la storia dei «finito», ricostruita dall'ultimo «Letto».
    (51, "finished history: one entry per book read, rebuilt from user_books", rebuild_finished_history),
    # Statistiche A7j: via le sessioni, la loro cache, i grafici salvati, i
    # suggerimenti rifiutati e la copertura.
    (52, "drop the old statistics tables: reading_sessions, stats_cache, saved_charts, suggerimenti_rifiutati, "
         "book_reading_coverage", drop_reading_sessions),
]


#: **Le migrazioni in prova.** Esistono, si provano con la migrazione a
#: vuoto (app/migra_a_vuoto.py) sulle copie dei dati veri, ma l'avvio del
#: server NON le applica. Ci e' stata la 24 (il catalogo) per tutta F2.
#: Da F3 non serve piu': ogni tappa di deploy ha il suo ramo fermo, e le
#: migrazioni nuove entrano in MIGRATIONS sul ramo di lavoro. La lista resta
#: per chi dovesse provare una migrazione senza farla girare all'avvio.
IN_PROVA = []


def _ensure_version_table(conn) -> None:
    """La tabella la crea il registro stesso, non create_all: cosi' esiste
    anche sui database nati prima di lei, ed e' il registro l'unico a
    scriverla."""
    conn.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        " version INTEGER NOT NULL,"
        " applied_at DATETIME"
        ")"
    )


def current_version() -> int:
    """La versione corrente dello schema: 0 se la tabella manca o e' vuota
    (database nuovo, oppure vecchio ma di prima del registro — i due casi
    si trattano apposta allo stesso modo, vedi il docstring del modulo)."""
    with database.engine.connect() as conn:
        _ensure_version_table(conn)
        conn.commit()
        row = conn.exec_driver_sql("SELECT version FROM schema_version LIMIT 1").fetchone()
        return row[0] if row else 0


def _set_version(number: int) -> None:
    with database.engine.connect() as conn:
        updated = conn.exec_driver_sql(
            "UPDATE schema_version SET version = ?, applied_at = datetime('now')",
            (number,),
        ).rowcount
        if not updated:
            conn.exec_driver_sql(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, datetime('now'))",
                (number,),
            )
        conn.commit()


def apply_pending() -> list:
    """
    Applica, in ordine, le migrazioni oltre la versione corrente.

    Restituisce le voci applicate, come (numero, titolo, risposta della
    funzione, secondi): main.py la ignora, la migrazione a vuoto
    (app/migra_a_vuoto.py) scrive nel rapporto quella della 24, che e' il
    rapporto dell'importazione e della verifica del catalogo.

    Chiamata da main.py all'avvio, dopo create_all e SENZA rete di
    sicurezza: una voce che fallisce ferma il giro, lascia la versione al
    numero dell'ultima riuscita, logga in modo inequivocabile QUALE voce e'
    caduta e perche', e rilancia l'eccezione — il server non parte su uno
    schema a meta'. Il perche' per esteso sta nel docstring del modulo.
    """
    # La promessa «mai riordinare, mai rinumerare» si controlla qui, una
    # volta per avvio: costa niente e trasforma un errore di distrazione
    # nell'elenco in un messaggio chiaro invece che in un database storto.
    numbers = [number for number, _, _ in MIGRATIONS]
    if numbers != list(range(1, len(MIGRATIONS) + 1)):
        raise RuntimeError(
            f"MIGRATIONS must be numbered 1..{len(MIGRATIONS)} in order, got {numbers}"
        )

    current = current_version()
    latest = numbers[-1] if numbers else 0

    if current > latest:
        # Un database toccato da un build piu' nuovo di questo codice. Non
        # e' questo registro a poterci fare qualcosa: si lascia stare, e lo
        # si dice.
        log_message(
            "warning", "system",
            f"Schema version {current} is newer than this build's latest migration ({latest}): "
            "leaving the schema alone.",
        )
        return []

    import time

    applied = []
    for number, title, fn in MIGRATIONS:
        if number <= current:
            continue
        t0 = time.monotonic()
        try:
            result = fn()
        except Exception as exc:
            log_message(
                "error", "system",
                f"SCHEMA MIGRATION {number} ('{title}') FAILED: {exc} — the schema stays at "
                f"version {number - 1} and the server will NOT start. Fix the cause and restart: "
                "the registry resumes from this same migration.",
            )
            raise
        _set_version(number)
        applied.append((number, title, result, round(time.monotonic() - t0, 1)))
        log_message("info", "system", f"Schema migration {number} ('{title}') applied.")
    return applied


# ── Un database nuovo nasce gia' all'ultima versione ─────────────────────
#
# **Perche'** (03/12/2026, cambio dell'id dei libri). Fino alla 1.x un
# database nuovo e uno vecchio di prima del registro arrivavano tutti e due
# a versione 0, e si applicava tutto: ogni migrazione doveva essere un no-op
# su un database nuovo. Con la 30 non regge piu': le migrazioni di prima
# parlano di (cartella, numero), e su un database nato con `book_id`
# rimettono le colonne vecchie (la 1 aggiunge `reading_sessions.library`
# «se manca», la 20 `device_books.move_from_*`).
#
# **Come, senza indovinare.** `create_all` dice, alla fine, quali tabelle ha
# appena creato. Se le ha create TUTTE, il database era vuoto: e' nato
# adesso, con la forma dei modelli di oggi, che e' gia' quella dell'ultima
# migrazione. Allora si scrive subito l'ultima versione nel registro, nello
# stesso momento. Un database vecchio senza registro ha gia' le sue tabelle:
# create_all ne crea solo alcune (o nessuna), il registro resta a 0, e la
# storia si ripercorre come sempre.
from sqlalchemy import event as _event  # noqa: E402


@_event.listens_for(database.Base.metadata, "after_create")
def _nuovo_database_all_ultima_versione(target, connection, tables=(), **_kw) -> None:
    create = {t.name for t in tables or ()}
    tutte = set(target.tables)
    if not tutte or create != tutte:
        return
    _ensure_version_table(connection)
    ultima = MIGRATIONS[-1][0] if MIGRATIONS else 0
    if connection.exec_driver_sql("SELECT COUNT(*) FROM schema_version").scalar():
        return
    connection.exec_driver_sql(
        "INSERT INTO schema_version (version, applied_at) VALUES (?, datetime('now'))", (ultima,))

