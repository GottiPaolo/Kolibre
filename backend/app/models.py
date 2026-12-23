"""
I modelli del database, e LA politica delle lingue del progetto (A5, 20/11/2026).

Nel codice convivono due lingue: 29 tabelle con nomi inglesi, 17 italiane,
e lo stesso misto in servizi, schemi e frontend. E' la traccia di un cambio
di rotta a meta' progetto, e rinominare l'esistente sarebbe solo
rimescolamento: non si fa.

**La regola, decisa il 20/11/2026 ed enunciata qui e solo qui:
il codice NUOVO nasce in INGLESE.** Vale per gli identificatori — tabelle,
colonne, classi, funzioni, file, variabili — in tutto il progetto: backend,
frontend e plugin. I commenti e i docstring restano nella lingua in cui
ragiona chi li scrive (qui quasi sempre l'italiano): sono prosa, non API.
Un'estensione di codice esistente segue il file che estende — una colonna
nuova di una tabella italiana puo' nascere italiana, perche' la coerenza
locale conta piu' della regola — ma tutto cio' che nasce da zero, nasce
inglese.
"""

import secrets
from datetime import datetime

from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Float, Index, LargeBinary, Text, UniqueConstraint, event
from sqlalchemy import text as sql_text
from sqlalchemy.orm import relationship
from .catalog.models import ViewBase
from .database import Base

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    fullname = Column(String, nullable=True)
    photo_url = Column(String, nullable=True)
    is_admin = Column(Boolean, default=False)
    # ── Permessi legati all'ACCOUNT ──────────────────────────────────────
    #
    # Distinti da quelli legati alla coppia utente-biblioteca
    # (LibraryPermission qui sotto): rispondono a domande di tipo diverso.
    # "Posso modificare questa biblioteca?" dipende da quale biblioteca;
    # "posso crearne una?" no.
    #
    # Il fondatore ha un flag suo e non e' "l'utente con id 1": scelta del
    # 28/09/2026. Un id non e' un ruolo — basta una migrazione che
    # rinumera, o un primo utente cancellato, perche' il proprietario
    # dell'impianto diventi qualcun altro senza che nessuno l'abbia deciso.
    is_founder = Column(Boolean, default=False, nullable=False)
    can_create_libraries = Column(Boolean, default=False, nullable=False)
    can_create_users = Column(Boolean, default=False, nullable=False)
    can_manage_permissions = Column(Boolean, default=False, nullable=False)
    can_register_devices = Column(Boolean, default=True, nullable=False)
    # Gli autori sono UNA tabella per tutte le biblioteche (decisione del
    # 28/09: l'autore e' un fatto del mondo, non della tua biblioteca),
    # quindi modificarli e' un permesso dell'account e non della
    # condivisione — non avrebbe senso poter correggere la biografia di
    # Dostoevskij "solo dentro la biblioteca di Anna".
    can_edit_authors = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    devices = relationship("Device", back_populates="user", cascade="all, delete-orphan")
    highlights = relationship("Highlight", back_populates="user", cascade="all, delete-orphan")
    reading_sessions = relationship("ReadingSession", back_populates="user", cascade="all, delete-orphan")

class Device(Base):
    __tablename__ = "devices"

    id = Column(Integer, primary_key=True, index=True)
    # **L'impronta SHA-256 del token, non il token** (20/11/2026, revisione
    # critica del 19/11, punto C2/D1). Fino a ieri qui stava il
    # `kolibre_tok_…` in chiaro: chiunque leggesse app.db — o un suo backup —
    # aveva i token funzionanti di tutti i lettori. Adesso vale la stessa
    # regola della gemella `TokenApplicazione.token_hash`: il valore in
    # chiaro esiste UNA volta, quando nasce (registrazione, o rotazione per
    # lo zip preconfigurato), viene consegnato al dispositivo e mai piu'
    # riletto dal server. Chi si presenta col token lo fa passare per la
    # stessa SHA-256 (`auth.impronta_del_token`) e si cerca l'impronta.
    # La colonna si chiama col nome vero: la rinomina dal vecchio
    # `device_token` e' la voce 4 del registro (migrations.py).
    device_token_hash = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False)
    model = Column(String, nullable=False)
    hardware_id = Column(String, nullable=True)  # physical device id reported by KOReader, distinct from our own PK
    is_default = Column(Boolean, default=False)
    last_sync_at = Column(DateTime, nullable=True)
    last_backup_at = Column(DateTime, nullable=True)
    # Spazio del volume che ospita i libri, in byte, misurato dal plugin
    # (util.diskUsage su books_dir) a ogni handshake dalla v0.6.15. Prima
    # esisteva solo storage_used e nessuno l'ha mai riempito: la scheda del
    # dispositivo ha detto "non riportato" per tutta la vita del campo.
    storage_used = Column(Integer, nullable=True)
    storage_total = Column(Integer, nullable=True)
    storage_available = Column(Integer, nullable=True)
    # Le userpatch che il dispositivo ha nella sua cartella `patches/`, come
    # il plugin le riporta a ogni handshake: un JSON `[{"file":…,"sha256":…}]`.
    #
    # **Perche' l'impronta e non la versione dichiarata.** Una patch
    # modificata senza cambiarle nome ne' numero — cioe' il caso normale
    # mentre la si sviluppa — dev'essere riconosciuta come «da aggiornare»,
    # e solo l'impronta lo dice.
    #
    # **Perche' una colonna di testo e non una tabella.** Non e' uno stato che
    # il server possiede: e' una fotografia di cosa c'era sul dispositivo
    # l'ultima volta che si e' fatto vivo, e vale solo insieme a
    # `last_sync_at`. Una tabella suggerirebbe che sia un registro con una
    # storia, e non lo e'.
    #
    # NULL vuol dire **«il dispositivo non lo ha detto»** (plugin piu'
    # vecchio), che e' diverso da «nessuna patch installata»: la scheda
    # distingue i due casi, come fa gia' per lo spazio su disco.
    patch_installate = Column(String, nullable=True)
    # I dizionari che si e' chiesto dal portale di mandare a QUESTO lettore
    # (JSON, elenco di codici di lingua: `["it","en"]`). E' una coda, non uno
    # stato: il dispositivo la svuota man mano che li installa.
    #
    # Perche' una coda e non un comando immediato: il server non puo'
    # raggiungere un e-reader — e' il lettore che si fa vivo, quando ha la
    # rete e quando e' accesso. Qualunque "manda adesso" sarebbe una bugia.
    # NULL o vuoto vogliono dire la stessa cosa qui ("niente da mandare"),
    # al contrario di patch_installate: quella e' un'informazione che il
    # dispositivo riporta, e li' "non lo ha detto" conta.
    dizionari_richiesti = Column(String, nullable=True)
    # Qui fino al 20/11/2026 c'era `folder_layout` ("author"/"flat"): il
    # layout delle cartelle sul dispositivo. Non si e' mai usato altro
    # che "author" (verificato sui 4 lettori reali) e l'opzione e' stata
    # rimossa a tutto tondo (punto B8 della revisione del 19/11) — la voce 5
    # del registro droppa la colonna. Il plugin pero' il campo lo legge
    # ancora dalla risposta del sync: la zeppa sta in services/operations/devices_sync.py.
    write_folder_cover = Column(Boolean, nullable=False, default=True)
    # Sync protocol v2 bookkeeping: version string reported by the plugin at
    # each /sync handshake, and the last time ANY device-token request hit the
    # server (updated in auth.get_current_device, the single choke point).
    plugin_version = Column(String, nullable=True)
    last_seen_at = Column(DateTime, nullable=True)
    # Server-driven deletion policy for this device:
    # "auto"  — the plugin deletes without asking;
    # "ask"   — the plugin prompts the user (default, per §7 decisions);
    # "never" — the server never even sends removes[] to this device.
    delete_policy = Column(String, nullable=False, default="ask")
    # Che cosa sa fare il plugin di questo lettore, come l'ha dichiarato
    # nell'ultimo handshake v2 (`["move_batch", "move_identity",
    # "stats_purge", ...]`), in JSON. Serve fuori dall'handshake (i cambi di
    # nome, le statistiche da togliere). Un handshake v2 senza il campo vuol
    # dire «plugin che non sa fare niente di questo» e scrive `[]`; NULL vuol dire «non si e' ancora fatto
    # vivo da quando la colonna esiste». Vedi services/device_conflicts.py.
    capabilities = Column(String, nullable=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    user = relationship("User", back_populates="devices")

# `SyncQueue` (la coda di invii della 1.x) non c'e' piu': la migrazione 40
# toglie la tabella. Il posto di un libro su un lettore e' `DeviceBook`.


class DeviceBook(Base):
    """
    Per-device DESIRED state for one (book, format) — sync protocol v2's core
    table (the BookOrbit-Kobo "snapshot" concept, our own implementation).
    Each row says what the server wants on the device and what the device last
    reported. Lifecycle by `status`:
      pending_send      — queued from the web UI, plugin must download it;
      synced            — server and device agree the file is on the device;
      pending_delete    — queued for removal; once the device CONFIRMS the
                          delete the row is DELETED (trace stays in
                          DeviceSyncHistory), it never lingers as a tombstone;
      delete_declined   — the user on the device refused the removal (GUI can
                          re-queue or drop it);
      removed_by_device — the device reported the file gone on its own; the
                          row stays until the GUI archives it;
      send_failed       — last delivery attempt failed (see last_error);
      pending_move      — il nome che la copia ha sul lettore
                          (`device_key_*`) non e' quello giusto per il
                          libro (cartella della sua biblioteca, id,
                          formato), e il lettore deve solo rinominare la
                          voce del suo manifesto (`moves[]`,
                          services/device_moves.py). Il file e' a bordo,
                          come `synced`.

    Il libro e' `book_id`, chiave esterna vera su `books` (vedi
    app/cambio_id.py). E' facoltativo (ON DELETE SET NULL): la riga deve
    sopravvivere al libro finche' il lettore non ha tolto il file, e la
    rimozione usa il nome che la copia ha sul lettore.
    """
    __tablename__ = "device_books"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="SET NULL"), nullable=True)
    format = Column(String, nullable=False)
    # Stamped once, when the row is first created, and never touched again —
    # unlike synced_at (bumped on every re-sync confirmation), this is the
    # actual "added to this device" date the web UI wants to show.
    created_at = Column(DateTime, default=datetime.utcnow)
    synced_at = Column(DateTime, default=datetime.utcnow)
    status = Column(String, nullable=False, default="synced", index=True)
    # KOReader partial-MD5 of the file the server handed out, stamped when the
    # row is offered in sends[] — lets a later handshake prove the device holds
    # exactly the delivered file even after Calibre rewrites the library copy.
    delivery_hash = Column(String, nullable=True)
    device_path = Column(String, nullable=True)   # on-device filesystem path, as reported
    device_pages = Column(Integer, nullable=True)  # page count computed on-device (GUI display only)
    device_pages_updated_at = Column(DateTime, nullable=True)
    requested_by = Column(String, nullable=True)  # 'server' (queued from web UI) | 'device' (on-device catalog download / adoption)
    last_error = Column(String, nullable=True)    # last delivery/deletion error reported by the plugin
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    removed_at = Column(DateTime, nullable=True)  # when the device reported the file missing
    # La rimozione e' FORZATA: il libro e' stato eliminato dalla biblioteca, e
    # il lettore lo toglie qualunque sia la sua regola di rimozione
    # (26/11/2026: «la rimozione dai device deve essere forzata per
    # compatibilita'»). Solo l'eliminazione vera: il trasloco e l'accorpamento
    # dei doppioni seguono la regola del dispositivo. Vedi
    # book_records.release_book e devices/sync._build_removes.
    removal_forced = Column(Boolean, default=False, nullable=False)
    # Il nome che la copia ha SUL LETTORE (cartella, numero, formato), che
    # puo' non essere quello giusto per il libro: se e' diverso il server
    # manda un cambio di nome (`moves[]`). Nulle per una copia che sul
    # lettore non c'e' ancora. Prendono il posto delle `move_from_*` di F2:
    # vedi app/cambio_id.py.
    device_key_library = Column(String, nullable=True)
    device_key_number = Column(Integer, nullable=True)
    device_key_format = Column(String, nullable=True)

    __table_args__ = (
        UniqueConstraint("device_id", "book_id", "format"),
        # Gli indici «caldi» della migrazione 1, sulle colonne nuove.
        Index("ix_device_books_book", "book_id"),
        Index("ix_device_books_delivery_hash", "device_id", "delivery_hash"),
    )


class DeviceManifestKey(Base):
    """
    Le chiavi dell'ULTIMO manifesto ricevuto da un lettore (cambio dell'id
    dei libri, D10, 03/12/2026): (biblioteca, numero) di ogni voce di
    `managed_books`, anche di quelle che il server non riconosce. Si
    sostituiscono tutte a ogni manifesto nuovo (devices/sync.py,
    `_remember_manifest_keys`); una Sync «leggera», senza manifesto, le
    lascia com'erano. Servono a M3 per richiesta
    (`services/operations/devices_shared.stale_device_key`): una chiave del manifesto che
    non e' il nome giusto di nessuna copia del lettore indicherebbe, col
    suo numero, un altro libro.

    Una tabella e non una colonna su `devices`: la copertina la chiede ogni
    riquadro della griglia del catalogo, e la domanda e' «questo lettore ha
    nel manifesto il numero N?», che l'indice (device_id, number) risponde
    senza leggere e decodificare un elenco intero; e la cascata sul
    lettore la toglie con lui. Nasce da `create_all` anche su un database
    esistente: vuota, si riempie al primo manifesto.
    """
    __tablename__ = "device_manifest_keys"

    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False)
    library = Column(String, nullable=False)
    number = Column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("device_id", "library", "number"),
        Index("ix_device_manifest_keys_number", "device_id", "number"),
    )


class DeviceUnconvertedCopy(Base):
    """
    Le copie che un lettore NON ha potuto convertire alle chiavi v1 (tappa
    4, 12/12/2026): l'elenco che la scheda Inventario del lettore mostra.

    **Da zero.** Il plugin 1.1.0 converte il suo manifesto dalle chiavi
    vecchie (`"<biblioteca>:<numero>:<FORMATO>"`) a quelle nuove
    (`"<book_id>:<FORMATO>"`) chiedendo al server la tabella
    (api/device_sync_v1_keys.py). Le voci che non si convertono (libro
    sconosciuto, libro in una biblioteca che chi possiede il lettore non
    legge, due voci verso lo stesso libro) restano sul lettore com'erano: il
    plugin non le cancella mai. Il plugin le manda nell'ack della
    conversione, e il server le scrive qui, col motivo che dice LUI (rifatto
    con lo stesso risolutore della tabella: `reason`); quello del plugin
    resta accanto (`device_reason`), solo da leggere.

    **Solo un elenco da mostrare.** Nessuna riga di questa tabella entra in
    una decisione del protocollo (invii, rimozioni, cambi di nome): `path` e
    `file_hash` sono quello che il lettore ha raccontato, informativi.
    L'ack che porta l'elenco e' la fotografia intera: le righe del lettore
    che non ci sono piu' se ne vanno; un ack senza elenco non tocca niente.

    `library`, `number`, `format` sono letti dalla chiave vecchia (nulli se
    non si legge, es. `"hash:<impronta>"`). `book_id` e' il libro quando il
    server lo trova (`not_visible`, `duplicate_target`); chi lo mostra
    controlla se il proprietario del lettore lo vede.
    """
    __tablename__ = "device_unconverted_copies"

    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False)
    old_key = Column(String, nullable=False)
    library = Column(String, nullable=True)
    number = Column(Integer, nullable=True)
    format = Column(String, nullable=True)
    reason = Column(String, nullable=False)
    device_reason = Column(String, nullable=True)
    path = Column(String, nullable=True)
    file_hash = Column(String, nullable=True)
    # Indicizzato: eliminando un libro, il SET NULL trova le righe senza
    # scorrere la tabella (pm, 12/12/2026).
    book_id = Column(Integer, ForeignKey("books.id", ondelete="SET NULL"), nullable=True, index=True)
    first_seen_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    last_seen_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("device_id", "old_key"),
    )


class DeviceSyncHistory(Base):
    """
    One row per v2 sync session: opened by
    POST /sync, updated by /sync/ack batches, closed by /sync/finish. Sessions
    left 'open' for more than an hour are lazily marked 'abandoned' by the
    next handshake; at most 100 rows are kept per device (pruned at finish).
    """
    __tablename__ = "device_sync_history"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(String, unique=True, nullable=False)
    started_at = Column(DateTime, default=datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)
    outcome = Column(String, default="open")  # open | ok | partial | error | abandoned
    plugin_version = Column(String, nullable=True)
    # L'avvio di KOReader che ha aperto la sessione (plugin 1.0.9): una
    # sessione aperta da un avvio diverso viene da un KOReader che non c'e'
    # piu' (riavviato a meta' Sync) e non deve bloccare la prossima.
    run_id = Column(String, nullable=True)
    trigger = Column(String, nullable=True)  # free-form string from the plugin: manual | auto_open | auto_resume | ...
    books_reported = Column(Integer, default=0)
    downloads_requested = Column(Integer, default=0)
    downloads_ok = Column(Integer, default=0)
    downloads_failed = Column(Integer, default=0)
    deletes_requested = Column(Integer, default=0)
    deletes_done = Column(Integer, default=0)
    deletes_declined = Column(Integer, default=0)
    removed_by_device = Column(Integer, default=0)
    pages_reported = Column(Integer, default=0)
    detail_json = Column(Text, nullable=True)


class DeviceConflict(Base):
    """
    Un episodio di conflitto fra la copia di un libro su un lettore e il
    file del server (services/device_conflicts.py, piano «metadati nel file
    EPUB», fase 4).

    La copia del lettore e' una riga `device_books` con l'impronta misurata
    alla consegna (`delivery_hash`); il file del server ha la sua impronta
    viva (`book_fingerprints`). Se le due sono diverse la riga nasce qui,
    e resta APERTA finche' la copia non lascia il lettore o le due impronte
    non tornano uguali. «Lasciare com'e'» non e' un'azione: e' il difetto, e
    la riga resta come promemoria (decisione presa apposta).

    Le righe chiuse restano: sono la storia. Al massimo una riga aperta per
    copia (indice parziale `ix_device_conflicts_one_open`).

    Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py).
    Dalla migrazione 30 anche `device_book_id` e' una chiave esterna, con
    CASCADE: quando la riga di `device_books` sparisce (il lettore ha
    confermato la rimozione) se ne va anche il suo conflitto. Fino alla 1.x
    non lo era, perche' la storia del conflitto sopravvivesse alla copia.
    """
    __tablename__ = "device_conflicts"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    device_book_id = Column(Integer, ForeignKey("device_books.id", ondelete="CASCADE"),
                            nullable=False, index=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    format = Column(String, nullable=False)
    opened_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    # Le due impronte che si sono viste diverse (aggiornate se cambiano
    # mentre la riga e' aperta).
    delivered_hash = Column(String, nullable=True)
    server_hash = Column(String, nullable=True)
    # "same" | "different" | "unknown": la copia del lettore ha lo stesso
    # testo del file del server (differiscono solo i metadati, l'OPF)?
    # Dall'impronta del testo (`book_fingerprints.content_fingerprint`):
    # solo un'informazione per chi decide (F3, «un'impronta sola»). Il
    # default anche nello schema, perche' la colonna nasce con ALTER TABLE
    # su un database vecchio (migrazione 34): fresh == migrated.
    text = Column(String, nullable=False, default="unknown", server_default="unknown")
    # None | "retry_rename" | "remove" | "remove_and_resend".
    decision = Column(String, nullable=True)
    decided_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)
    # "left_device" | "device_updated" | "server_matches_device" |
    # "server_file_gone".
    close_reason = Column(String, nullable=True)

    __table_args__ = (
        Index("ix_device_conflicts_one_open", "device_book_id", unique=True,
              sqlite_where=sql_text("closed_at IS NULL")),
        Index("ix_device_conflicts_book", "book_id", "format"),
    )


class ReadingPosition(Base):
    """Latest known reading position for a book, kosync-style: whichever
    device pushes last (by wall-clock updated_at) wins the "current" spot;
    conflict prompting on pull is left to the client, this just stores the
    latest push and who made it.

    PER UTENTE dal 24/09/2026. "Vince l'ultimo che scrive" e' la regola
    giusta fra i DISPOSITIVI di una stessa persona — il Kindle e il lettore
    web che si passano il segnalibro sono esattamente questo — ed e' la
    regola sbagliata fra persone diverse: con una biblioteca condivisa, due
    lettori dello stesso libro si spostavano il segnalibro a vicenda ogni due
    secondi, senza che niente lo segnalasse. La chiave era
    (biblioteca, libro), adesso e' (utente, libro).

    Dov'e' arrivata una persona e' un dato personale per definizione: questo
    non dipende da nessuna delle decisioni ancora aperte su chi possiede una
    biblioteca e con chi la condivide.

    Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py);
    dalla migrazione 30 `user_id` e' obbligatorio, con CASCADE."""
    __tablename__ = "reading_positions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    device_name = Column(String, nullable=True)
    percentage = Column(Float, nullable=False)
    progress = Column(String, nullable=False)  # page number (paged docs) or xpointer (reflow docs)
    # How much of the book was actually VISITED (distinct pages seen /
    # total pages), from statistics.sqlite3 page_stat_data — distinct from
    # `percentage` above (furthest point reached, kept live by the KOSync
    # push endpoint): a reader can jump straight to page 300 (percentage
    # jumps too) without ever having actually read pages 1-299 (coverage
    # stays low). Populated by stats_service.process_statistics_db,
    # monotonically (never decreases). Never overwrites `percentage`/
    # `progress` — those stay exclusively KOSync's, this is purely additive.
    coverage_percent = Column(Float, nullable=True)
    # Quello che il DISPOSITIVO dichiara sul libro, non quello che il server
    # deduce.
    #
    # Finora "finito" era una nostra supposizione: la pagina Interventi
    # propone di segnare un libro come letto quando la copertura supera il
    # 90% (vedi services/operations/interventions.py), che e' una stima, e sbaglia in due
    # direzioni — un libro saltato a meta' e poi finito, un saggio di cui si
    # leggono tre capitoli su dieci. KOReader intanto la risposta la ha, e
    # ce l'ha dalla persona: quando chiude un libro chiede «segnarlo come
    # finito?», e la risposta finisce nel suo sidecar (`summary.status`).
    # Nessuno gliela chiedeva.
    #
    # I valori sono i SUOI, non tradotti: 'reading', 'complete',
    # 'abandoned'. Tradurli vorrebbe dire inventare un vocabolario parallelo
    # e dover decidere cosa fare di un valore nuovo che KOReader aggiungesse
    # domani.
    #
    # `stato_dichiarato_il` e' la data che KOReader scrive accanto allo stato
    # (`summary.modified`, che e' solo un giorno, senza ora): e' il giorno in
    # cui la persona ha detto «finito», non il giorno in cui noi lo abbiamo
    # saputo — quello e' `updated_at`.
    #
    # La data di INIZIO non sta qui di proposito: KOReader non ne tiene una
    # (mette `status = 'reading'` appena il libro viene aperto, anche solo
    # per sfogliarlo), e noi abbiamo qualcosa di meglio — le sessioni di
    # lettura vere, con le loro durate (`ReadingSession`). Da quelle la data
    # di inizio si RICAVA, con una regola che si puo' cambiare senza toccare
    # il dispositivo: la prima sessione, o la prima che superi una certa
    # durata, cioe' la prima vera e non quella in cui il libro e' stato
    # aperto e richiuso.
    stato_lettura = Column(String, nullable=True)
    stato_dichiarato_il = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "book_id"),
        Index("ix_reading_positions_book", "book_id"),
    )


class SupersededReadingPosition(Base):
    """
    Una posizione di lettura che ha perso uno scontro, conservata (tappa 1b
    del piano API, voce «ricollocare note e letture» dell'8/12).

    **Da zero.** Quando due libri diventano uno (l'accorpamento dei doppioni,
    o lo spostamento su un libro gia' presente), una persona puo' avere una
    posizione su tutti e due. `reading_positions` ne tiene una sola per
    persona e libro: resta la piu' recente (book_records.
    _risolvi_le_posizioni_che_si_scontrano). Fino alla 1b l'altra si
    buttava, in silenzio. Ora finisce qui, com'era, col libro da cui veniva:
    niente si perde, e il rapporto del lavoro `book.verify_placements` la
    conta fra le «conservate».
    """
    __tablename__ = "superseded_reading_positions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    #: Il libro che resta.
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    #: Il libro da cui veniva la posizione (puo' non esserci piu').
    from_book_id = Column(Integer, nullable=True)
    device_id = Column(Integer, nullable=True)
    device_name = Column(String, nullable=True)
    percentage = Column(Float, nullable=True)
    progress = Column(String, nullable=True)
    coverage_percent = Column(Float, nullable=True)
    stato_lettura = Column(String, nullable=True)
    stato_dichiarato_il = Column(DateTime, nullable=True)
    #: Quando era stata scritta l'ultima volta, e quando ha perso.
    updated_at = Column(DateTime, nullable=True)
    superseded_at = Column(DateTime, nullable=False, default=datetime.utcnow)

class UserBook(Base):
    """
    Quello che UNA persona dice di UN libro (6.9, Q55 strada B, 11/12/2026).
    «Letto» e, dalla 10.4 (13/12/2026), la valutazione, nella stessa riga.

    **Da zero.** Fino alla 6.9 «Letto» era una colonna della biblioteca
    (`#letto`): una per libro, la stessa per chiunque vedesse la
    biblioteca. In una biblioteca condivisa il libro finito da una persona
    risultava finito anche per l'altra. Ora sta qui, per persona e libro
    (il libro e' di una biblioteca sola, quindi e' anche per persona e
    biblioteca). La colonna `letto` della biblioteca resta, coi suoi valori
    di prima: non si cancella niente, ma Kolibre non li legge piu'. La
    definizione della colonna serve ancora come posto in cui la webapp
    mostra, filtra e ordina «Letto», con il valore di chi guarda
    (vedi services/user_books.py).

    **Chi accende «Letto».** Il lettore, quando dichiara il libro finito
    (`complete`), e la persona a mano dal sito, in tutte e due le
    direzioni. Il lettore non lo spegne mai, e una scelta fatta a mano
    vince sulla stessa dichiarazione del lettore: la regola sta in
    `user_books.apply_device_status`.

    **Niente riga vuol dire non letto e senza valutazione**, come la spunta
    mai messa di prima. Una riga puo' esserci solo per la valutazione, con
    `read` falso.
    """
    __tablename__ = "user_books"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    read = Column(Boolean, nullable=False, default=False)
    # Chi ha deciso l'ultimo valore: "device" (il «finito» del lettore) o
    # "manual" (una persona dal sito).
    read_source = Column(String, nullable=True)
    read_changed_at = Column(DateTime, nullable=True)
    # Il giorno della dichiarazione del lettore che l'ha acceso
    # (`stato_dichiarato_il`), se e' stato il lettore.
    read_declared_on = Column(DateTime, nullable=True)
    # La valutazione di questa persona (10.4, 13/12/2026), sulla scala di
    # Calibre: da 0 a 10, due punti per stella, quindi anche le mezze. None
    # vuol dire nessuna valutazione. Fino alla 10.4 era una per libro
    # (`books.rating`), la stessa per chiunque vedesse la biblioteca: la
    # migrazione 39 l'ha data al proprietario, e da li' Kolibre non legge ne'
    # scrive piu' quella colonna (services/user_books.py).
    rating = Column(Integer, nullable=True)
    rating_changed_at = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("user_id", "book_id", name="uq_user_books_user_book"),)

#: 31 caratteri: le cifre da 2 a 9 e le minuscole senza `i`, `l`, `o`.
#: Niente caratteri ambigui, perche' questo nome finisce dentro un link che
#: una persona legge, ripete ad alta voce e a volte ricopia a mano.
ALFABETO_DUREVOLE = "23456789abcdefghjkmnpqrstuvwxyz"


def sorteggia_id_durevole() -> str:
    """
    Dieci caratteri a caso: il nome durevole di una nota.

    **Sta qui, accanto alla colonna, e non nel servizio** perche' e' il
    `default=` della colonna stessa: cosi' il nome lo mette il database e
    nessun punto di creazione futuro puo' dimenticarsene. Le note nascono in
    cinque posti diversi (il lettore web, la sincronizzazione da un
    dispositivo, l'arrivo di un'orfana, la copia di un libro in un'altra
    biblioteca, la creazione a mano) e il sesto che qualcuno aggiungera' non
    deve sapere niente di tutto questo.

    **Non controlla che sia libero**, e la scelta e' consapevole: il
    `default=` di una colonna non ha una sessione con cui interrogare il
    database. Dieci caratteri sono 8,2 * 10^14 combinazioni — con un milione
    di note la probabilita' che due coincidano, in tutta la vita
    dell'impianto, e' intorno a sei su diecimila — e l'indice e' **unico**,
    quindi il caso impossibile fallisce a voce alta invece di sovrascrivere
    silenziosamente l'identita' di un'altra nota. Chi assegna molti nomi in
    fila (la migrazione di un database che esisteva prima della colonna) usa
    invece `identita_durevole.nuovo()`, che il controllo lo fa.
    """
    return "".join(secrets.choice(ALFABETO_DUREVOLE) for _ in range(10))


class Highlight(Base):
    """
    Unified annotation store: a highlight/note can come from the web reader
    (cfi_start/cfi_end), KOReader (koreader_pos0/koreader_pos1/page), or be
    entered manually — whichever positions are relevant get filled in, the
    others stay null.

    Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py).
    """
    __tablename__ = "highlights"
    # AUTOINCREMENT: un numero di nota non si riusa mai, nemmeno dopo aver
    # cancellato per sempre la nota piu' recente (migrazione 38). Il plugin
    # di Obsidian riconosce le note dal numero.
    __table_args__ = (Index("ix_highlights_book", "book_id", "deleted_at"), {"sqlite_autoincrement": True})

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    # Il nome che non cambia mai, e che va **fuori** da qui: nel marcatore di
    # un file di Obsidian, in un link dentro un appunto. `id` resta la chiave
    # veloce dentro al database, ma non e' un'identita': e' il numero di riga,
    # si muove quando una riga viene rifatta e SQLite lo **riusa** dopo una
    # cancellazione vera. Vedi `services/identita_durevole.py` per i tre modi
    # misurati in cui si muove. Nullable perche' un database che esisteva
    # prima della colonna la riempie alla prima accensione
    # (`assegna_mancanti`), non perche' una nota possa restare senza nome.
    id_durevole = Column(String, nullable=True, unique=True, index=True,
                         default=sorteggia_id_durevole)
    text = Column(String, nullable=False)
    comment = Column(String, nullable=True)
    chapter = Column(String, nullable=True)
    page = Column(Integer, nullable=True)
    cfi_start = Column(String, nullable=True)
    cfi_end = Column(String, nullable=True)
    koreader_pos0 = Column(String, nullable=True)
    koreader_pos1 = Column(String, nullable=True)
    # Calibre Desktop's own built-in viewer annotation id (its `annot_id`/
    # uuid) — the dedup/update key for imports from Calibre's native
    # `annotations` table, same role koreader_pos0 plays for device sync.
    annot_id = Column(String, nullable=True)
    # Where this highlight came from — 'device' (KOReader sync), 'web'
    # (Kolibre's own reader), or 'calibre' (Calibre Desktop's built-in
    # viewer, imported via the Calibre plugin). Added after device_id/
    # cfi_start already existed and were the only clue; this makes the
    # source explicit instead of inferred.
    source = Column(String, nullable=False, default="web")
    # Result of lazily converting a device highlight's koreader_pos0/1
    # (crengine xpointer — an addressing scheme epub.js can't read) into a
    # real cfi_start/cfi_end — see services/highlight_position.py. None =
    # never attempted (web/calibre highlights already have a real CFI and
    # never need this); 'exact'/'repaired' = cfi_start/cfi_end are usable;
    # 'failed' = conversion was tried and could not resolve a position,
    # deliberately never retried automatically (a missing/corrupt EPUB
    # would otherwise redo the same failing work on every page load).
    position_status = Column(String, nullable=True)
    color = Column(String, default="yellow")  # yellow, green, blue, pink, orange
    created_at = Column(DateTime, default=datetime.utcnow)
    # Da dove viene `created_at` (26/11/2026). Fino al plugin 1.0.2 l'ora
    # di KOReader arrivava come ora LOCALE del lettore e si salvava come se
    # fosse UTC (un'ora o due avanti, a seconda dell'ora legale). 'utc' = presa
    # dall'istante che il plugin 1.0.3 calcola sul lettore col suo fuso;
    # 'corretta' = spostata dallo script di correzione una tantum degli
    # orari delle note; NULL = come
    # e' sempre stata (orario del server, del web, di Calibre, o ancora da
    # correggere).
    created_at_origin = Column(String, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    deleted_at = Column(DateTime, nullable=True)  # soft delete (trash / restore)

    user = relationship("User", back_populates="highlights")


class HiddenForeignReading(Base):
    """
    «Nascondi»: un libro letto su un lettore, che Kolibre non riconosce, e
    che la persona non vuole piu' vedere nella pagina «Letture fuori
    biblioteca» (N8, F3 blocco C3, 02/12/2026).

    **Da zero.** Con N2 Kolibre gestisce solo i suoi libri: le letture di un
    file che non e' un libro della biblioteca restano nel deposito del
    lettore (BACKUPS_DIR/<device_id>/statistics.sqlite3) e non diventano
    righe. La pagina le RICALCOLA ogni volta dai depositi
    (services/foreign_readings.py). Questa tabella non e' una lettura: e'
    una scelta della persona, l'unica cosa della pagina che il deposito non
    sa dire. Prende il posto dello «Scarta» delle sessioni orfane
    (`stats_hash_discards`, tolta col blocco C6).

    Per persona e per impronta: la stessa impronta e' lo stesso file su
    tutti i lettori della persona, e un'altra persona puo' volerlo vedere.
    """
    __tablename__ = "hidden_foreign_readings"
    __table_args__ = (UniqueConstraint("user_id", "md5"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    md5 = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


# **Le orfane non ci sono piu'** (N2, F3 blocco C6, 02/12/2026). Qui stavano
# `OrphanHighlight` e `OrphanReadingSession` (note e sessioni di un file che
# il server non riconosceva) e, piu' sotto, `StatsHashPairing` e
# `StatsHashDiscard` (l'accoppiamento e lo scarto a mano delle loro
# impronte). Con N2 un dato del lettore entra solo se e' di un libro di
# Kolibre; il resto resta nel deposito del lettore, e la pagina «Letture
# fuori biblioteca» lo mostra ricalcolandolo (services/foreign_readings.py).
# La migrazione 27 (migrations.py, `end_of_orphans`) ha trasformato gli
# accoppiamenti in impronte storiche, gli scarti in «nascondi» (qui sotto),
# messo le note orfane
# in un file di testo e tolto le sessioni orfane.
#
# **DEBITO:** le quattro tabelle (`orphan_highlights`,
# `orphan_reading_sessions`, `stats_hash_pairings`, `stats_hash_discards`)
# restano nei database gia' esistenti, vuote e non piu' usate dal codice:
# le toglie (DROP TABLE) la migrazione di pulizia di F6. Costo: quattro
# tabelle morte nello schema fino ad allora. Un impianto nuovo non le ha.

class DeviceRestoreRequest(Base):
    """
    "Resetta a stato di dispositivo" (task #266): eredita lo stato locale
    (statistics.sqlite3, dizionario del vocabolario, impostazioni reader,
    ecc.) da un ALTRO dispositivo già registrato, leggendo dal suo backup
    già presente sul server — mai dal dispositivo sorgente fisico stesso.
    Pensato per il caso "ho rotto/smarrito un dispositivo, il nuovo deve
    tornare allo stato del backup", non per la convivenza di due device.

    Tre conferme distinte, mai applicazione silenziosa: il device
    target la crea, un admin la conferma sul frontend, poi il device
    target la esegue solo dopo un'ulteriore conferma locale dell'utente.
    Una sola richiesta non completata per target alla volta — crearne una
    nuova sostituisce quella precedente (vedi create_device_restore_request
    in services/operations/devices_diagnostics.py).
    """
    __tablename__ = "device_restore_requests"

    id = Column(Integer, primary_key=True, index=True)
    target_device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False)
    source_device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False)
    status = Column(String, nullable=False, default="pending_admin")  # pending_admin | confirmed_admin | done
    requested_at = Column(DateTime, default=datetime.utcnow)
    confirmed_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    files_applied = Column(Text, nullable=True)  # JSON: lista dei file effettivamente trovati/copiati


# Qui stavano `StatsHashPairing`, `StatsHashDiscard` e `DISCARD_BOOK_DELETED`:
# vedi la nota sulle orfane piu' sopra.


class DeviceStatsPurge(Base):
    """
    «Togli dalle tue statistiche le righe di questo libro»: un ordine per un
    lettore, nato quando un libro e' stato eliminato dalla biblioteca (D3,
    01/12/2026, strada d4).

    **Da zero.** KOReader tiene le statistiche di lettura in
    `statistics.sqlite3`, e le tiene per sempre, anche dopo che il file del
    libro e' stato cancellato. Il server ne conserva una copia intera per
    ogni lettore (il «deposito», BACKUPS_DIR/<device_id>/statistics.sqlite3)
    e la rielabora tutta a ogni giro. Eliminare un libro toglie le sue
    sessioni dal server; ma alla rielaborazione successiva le righe del
    deposito le farebbero tornare, come «Sessioni senza libro». Fino al
    30/11 le fermava una riga permanente in `stats_hash_discards`; adesso
    il lettore stesso cancella quelle righe, e il server le toglie dal
    deposito **dopo** la sua conferma (prima, il conto delle righe non
    tornerebbe e il lettore ricaricherebbe il file intero, righe comprese).

    Una riga per lettore e per impronta. Le impronte sono **tutte** quelle
    del libro (la viva, lo storico, quelle misurate alla consegna): dopo una
    sostituzione KOReader tiene nella `.sdr` l'impronta vecchia, e le
    statistiche vivono sotto quella. L'ordine va ai lettori che hanno
    **avuto** quel file (copia consegnata, inventario, note, deposito) e a
    quelli delle persone che **vedono** la biblioteca, anche senza copia: un
    lettore puo' aver letto il libro da un file suo. Agli altri lettori
    dell'impianto no (N3, 02/12/2026; fino al 01/12 andava a tutti): vedi
    services/stats_purges.py.

    **Finche' l'ordine aspetta**, le sessioni di quel lettore con quelle
    impronte si saltano (stats_service.process_statistics_db), come faceva
    lo scarto. **La riga sparisce** quando il lettore conferma
    (services/stats_purges.apply_ack), oppure dopo `stats_purges.PURGE_TTL`
    (60 giorni) senza conferma: un lettore che non si sincronizza piu' non
    tiene in vita l'ordine per sempre, e da li' in poi le sue righe sono
    letture fuori biblioteca (N2), da nascondere a mano se si vuole.

    Serve anche a riconoscere, finche' la rimozione forzata non e' arrivata
    a quel lettore, i file e le note del libro eliminato
    (stats_purges.protected_hashes): e' l'unico posto dove le impronte
    storiche del libro sopravvivono alla sua eliminazione.
    """
    __tablename__ = "device_stats_purges"
    __table_args__ = (UniqueConstraint("device_id", "md5"),)

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    md5 = Column(String, nullable=False, index=True)
    #: Dalla migrazione 30 la riga non dice piu' quale libro era (la coppia
    #: cartella-numero se n'e' andata senza sostituta, vedi app/cambio_id.py):
    #: il libro eliminato non esiste piu', e bastano impronta e titolo.
    format = Column(String, nullable=True)
    #: Il titolo del libro eliminato, per dirlo a chi rimanda il file.
    title = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class TrashedBookCopy(Base):
    """
    Le copie sui lettori di un libro messo nel cestino (cambio dell'id,
    blocco D10, piano 8.9): chi l'aveva, in che formato e in che stato.

    **Perche' serve.** Mettere un libro nel cestino lo toglie SUBITO dai
    lettori (la rimozione di oggi, `pending_delete` forzata); quando il
    lettore conferma, la sua riga `device_books` sparisce. Al ripristino la
    copia non torna da sola: la finestra propone di rimandarla ai lettori che
    l'avevano, e questa tabella e' l'unico posto che se li ricorda. Se il
    lettore non ha ancora fatto la Sync, la rimozione si annulla e la copia
    riprende lo stato di prima (`previous_status`). Alla cancellazione vera
    gli stessi lettori ricevono l'ordine «togli le statistiche» anche se la
    loro riga non c'e' piu' (services/stats_purges.py).

    Nasce col cestino, quindi non e' nella migrazione 30: la crea
    `create_all` su un database nuovo e su uno vecchio. Se ne va col libro
    (cancellazione vera) o col ripristino.
    """
    __tablename__ = "trashed_book_copies"
    __table_args__ = (UniqueConstraint("book_id", "device_id", "format"),)

    id = Column(Integer, primary_key=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    format = Column(String, nullable=False)
    previous_status = Column(String, nullable=False)
    trashed_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ReadingSession(Base):
    """One grouped reading session (15-minute-gap grouping of
    KOReader's raw page_stat_data rows — see stats_service.process_statistics_db).
    Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py)."""
    __tablename__ = "reading_sessions"
    __table_args__ = (
        Index("ix_reading_sessions_book", "book_id"),
        Index("ix_reading_sessions_start", "start_time"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False)
    device_id = Column(Integer, nullable=True)
    start_time = Column(DateTime, nullable=False)
    duration = Column(Integer, nullable=False)  # duration in seconds
    pages_read = Column(Integer, default=0)
    # Quanto LIBRO e' stato letto in questa sessione, da 0 a 1.
    #
    # Le pagine di KOReader non sono un'unita' di misura: dipendono dal corpo
    # del carattere, dai margini e dallo schermo. Su dati reali un'opera in
    # piu' volumi ha dodici impaginazioni diverse in cronologia, da 2.687 a
    # 7.342 pagine: una "pagina" vale fino a 2,7 volte un'altra dello stesso
    # libro, e sommarle fra libri diversi non significa niente.
    #
    # KOReader pero' registra, riga per riga, anche il totale di pagine di
    # QUEL momento (page_stat_data.total_pages): 1/total_pages e' quindi la
    # frazione di libro di quella pagina, ed e' indipendente dal carattere.
    # Questa colonna somma quelle frazioni. Moltiplicata per il conteggio
    # caratteri del libro (BookTextStats) da' i caratteri letti.
    #
    # NULL per le sessioni importate prima di questa colonna e per quelle del
    # lettore web, che non contano pagine affatto.
    fraction_read = Column(Float, nullable=True)
    # 'koreader' | 'web' — same role as Highlight.source: distinguishes a
    # batch-imported KOReader session (device_id always set, from a
    # statistics.sqlite3 backup) from a live tick recorded straight off the
    # browser reader's own reading-position pushes (device_id always NULL,
    # same as ReadingPosition's own "Web Reader" convention) — needed because
    # device_id alone can't disambiguate a hypothetical future NULL-device
    # KOReader edge case from an intentional web session.
    source = Column(String, nullable=False, default="koreader")

    # ── La misura ESATTA, dove c'e' (passo 4 delle statistiche in caratteri,
    # 20/11/2026 — decisione del 19/11). ──────────────────────────────────
    #
    # Le tre colonne qui sotto vengono dalle righe grezze `letture_di_pagina`
    # risolte dal server (stato_conversione = 'exact'), sommate dentro la
    # finestra temporale della sessione da
    # `letture_service.derive_reading_sessions`. Sono AMMESSE VUOTE di
    # proposito: le sessioni nate prima del 19/11/2026, quelle del lettore
    # web e quelle dei dispositivi senza il plugin 0.24.0 restano stimate da
    # `fraction_read` x BookTextStats.chars, come sono sempre state.
    #
    # **I due contatori non si mescolano** (misurato: 314.361 caratteri nella
    # vista collassata dell'indice del server contro i 327.577 di
    # BookTextStats sullo stesso libro, il 4%): `chars_read` qui e' SEMPRE
    # nella misura dell'indice del server (carattere_inizio/fine delle righe),
    # mai in quella di BookTextStats. Chi mostra un totale puo' affiancare le
    # due misure come conteggi assoluti — e' quello che fa compute_raw, con
    # `exact` a dire quale delle due stai guardando — ma una percentuale si fa
    # solo col denominatore della propria misura.
    #: Caratteri davvero letti nella sessione: somma degli intervalli
    #: (carattere_fine - carattere_inizio) delle righe di PAGINA esatte nella
    #: finestra. Le righe di NOTA (genere 'n') NON sono sommate: il tempo e i
    #: caratteri dei popup di nota sono un dato a parte per disegno — vedi
    #: derive_reading_sessions.
    chars_read = Column(Integer, nullable=True)
    #: Dove la sessione comincia e finisce nel libro, in caratteri assoluti
    #: dell'indice del server (min/max sulle righe esatte della finestra).
    char_start = Column(Integer, nullable=True)
    char_end = Column(Integer, nullable=True)
    #: Il distintivo binario: 0 = i caratteri di questa sessione sono una
    #: STIMA (fraction_read), 1 = sono la misura ESATTA qui sopra. Una
    #: colonna 0/1 e non uno stato a parole, per scelta (20/11/2026).
    exact = Column(Integer, nullable=False, default=0)

    # ── I valori RIPULITI, accanto ai grezzi (D4a, decisioni del
    # 23/11/2026). Tutte ammesse vuote: NULL = non calcolabile per questa
    # sessione (niente righe esatte nella finestra), e i pannelli ricadono
    # sulla stima come hanno sempre fatto. Le scrive derive_reading_sessions,
    # ricalcolandole DA ZERO a ogni giro: cambiare una soglia e rigirare la
    # derivazione riscrive tutto lo storico, perche' il grezzo resta. ──────
    #: I caratteri della sessione DOPO la pulizia: sfoglio scartato (velocita'
    #: oltre la soglia, o durata <=2s), intervalli UNITI invece che sommati
    #: (ogni tratto di testo conta una volta, anche riletto con un altro
    #: corpo del carattere), finestra allungata (regola 1) e ultima pagina
    #: chiusa alla fine del libro (regola 4). Puo' essere 0: una sessione di
    #: solo sfoglio ha caratteri puliti zero, ed e' un'informazione vera.
    chars_read_clean = Column(Integer, nullable=True)
    #: La parte di chars_read_clean MAI coperta dalle sessioni precedenti
    #: dello stesso libro (cronologia per utente+libro, unione cumulativa in
    #: caratteri assoluti). Il riletto non si salva: e' la differenza
    #: chars_read_clean - chars_new. Distinguibile solo dal 19/11/2026, da
    #: quando esistono le righe in caratteri.
    chars_new = Column(Integer, nullable=True)
    #: Secondi passati nei popup di nota dentro la finestra della sessione.
    #: Il canale del tempo di KOReader quel tempo lo somma alla pagina ferma
    #: sotto: qui diventa una voce sua (D5), SOLO nei valori ripuliti — la
    #: colonna duration resta quella di sempre.
    note_time = Column(Integer, nullable=True)
    #: La durata ripulita, costruita dalle righe del canale dei caratteri:
    #: per ogni pagina, durata meno il tempo dei popup sopra di lei, poi il
    #: tetto (larghezza / velocita' lenta, mai sotto 120 s). E' la misura di
    #: tempo DELLO STESSO canale di chars_read_clean: i due si dividono per
    #: una velocita' onesta. NON sostituisce duration nei totali di tempo —
    #: i due canali misurano con tagli diversi e non si mescolano.
    duration_clean = Column(Integer, nullable=True)

    user = relationship("User", back_populates="reading_sessions")


class VocabularyEntry(Base):
    """
    One row per KOReader Vocabulary Builder word, imported wholesale from a
    device's vocabulary_builder.sqlite3 backup (see main.lua's
    BACKUP_FILES_SETTINGS — already backed up before this table existed,
    just never parsed) by
    services.vocabulary_service.process_vocabulary_db, same pattern as
    process_statistics_db for statistics.sqlite3.

    KOReader's own `vocabulary` table has `word` (not an id) as its PRIMARY
    KEY — one row per unique word PER DEVICE, globally across every book
    read on it, not per (word, book). Looking the same word up again just
    updates review_time/due_time/review_count/streak_count in place; it
    never creates a second row, even in a different book. `(device_id,
    word)` mirrors that exact identity here.

    definition/definition_source/definition_fetched_at (added later) are
    deliberately NOT populated from the device import — KOReader itself
    never persists a definition (confirmed against a real device file), it
    looks the word up live, on-device, in whatever dictionaries happen to be
    installed there. These three columns are filled ONLY by an explicit
    server-side lookup (services/dictionary_service.py, "Cerca definizione"
    in the frontend), one word at a time — never automatically on import,
    to avoid firing a burst of external HTTP calls (and hitting Wiktionary's
    rate limits) every time a device uploads a backup with hundreds of
    words. NULL means "never looked up", not "no definition exists".

    book_title is the device's own self-reported string (KOReader's
    `title.name`, joined via `title_id` at parse time) — NOT resolved to a
    real (library, calibre_book_id) the way ReadingSession/Highlight are,
    because this table has nothing hash-based to resolve from (no md5
    anywhere in vocabulary_builder.sqlite3) — always shown as plain text on
    the device page, never a book link.
    """
    __tablename__ = "vocabulary_entries"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False)
    word = Column(String, nullable=False)
    book_title = Column(String, nullable=True)
    context_before = Column(Text, nullable=True)
    context_after = Column(Text, nullable=True)
    # The actual inflected form KOReader found highlighted in the text (e.g.
    # "mefistofelica"), when different from the dictionary-lookup `word`
    # (e.g. "mefistofelico") — KOReader itself only sets this when they
    # differ, NULL otherwise (falls back to `word` for display).
    highlight = Column(String, nullable=True)
    create_time = Column(DateTime, nullable=False)
    review_time = Column(DateTime, nullable=True)
    due_time = Column(DateTime, nullable=True)
    review_count = Column(Integer, nullable=False, default=0)
    streak_count = Column(Integer, nullable=False, default=0)

    # Server-side dictionary lookup (services/dictionary_service.py), fetched
    # on demand — see this model's own docstring for why it's never
    # auto-populated on import. definition_source is the Wiktionary edition
    # that answered (e.g. "it.wiktionary.org"), shown next to the definition
    # so a wrong-language guess is obvious rather than silently misleading.
    definition = Column(Text, nullable=True)
    definition_source = Column(String, nullable=True)
    definition_fetched_at = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("device_id", "word"),)


class WebVocabularyEntry(Base):
    """
    Vocabulary Builder entries added from Kolibre's OWN web reader (word
    lookup while reading an EPUB in the browser), not imported from a
    device's vocabulary_builder.sqlite3.

    Deliberately a SEPARATE table from VocabularyEntry rather than making
    that table's device_id nullable: this project has no real migration
    system (see app/migrations.py — additive ALTER TABLE
    ADD COLUMN only), and SQLite can't relax an existing NOT NULL column on
    a live production table without a full rebuild. Same reasoning, same
    fix, as OrphanHighlight being a separate table from Highlight instead of
    making Highlight.calibre_book_id nullable (see that model's own
    docstring) — a new table sidesteps the problem entirely.

    Unlike VocabularyEntry.book_title (a device's own self-reported string,
    unresolvable to a real book — see that model's docstring), a web-reader
    lookup happens INSIDE an already-open Kolibre book, so `book_id` is a
    real reference here, not a display string — the centralized Vocabulary
    Builder page (GET /api/kolibre/vocabulary) can link straight back to the
    book. Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py).

    review_time/due_time/review_count/streak_count mirror VocabularyEntry
    field-for-field (even though nothing writes them yet) so the unified
    API response has one shape regardless of origin, ready for a future
    review/flashcard feature without another schema change later.

    Unique per (user_id, word): a web-reader lookup is user-initiated, not
    per-device — looking the same word up again from any book just updates
    this one row in place, same "one row per unique word" identity
    VocabularyEntry itself already uses (there per-device, here per-user).
    """
    __tablename__ = "web_vocabulary_entries"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    word = Column(String, nullable=False)
    context_before = Column(Text, nullable=True)
    context_after = Column(Text, nullable=True)
    highlight = Column(String, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.utcnow)
    review_time = Column(DateTime, nullable=True)
    due_time = Column(DateTime, nullable=True)
    review_count = Column(Integer, nullable=False, default=0)
    streak_count = Column(Integer, nullable=False, default=0)

    definition = Column(Text, nullable=True)
    definition_source = Column(String, nullable=True)
    definition_fetched_at = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("user_id", "word"),)


class StatsCache(Base):
    """
    Precomputed reading-stats aggregates for one library — refreshed
    periodically in the background (the `system.daily_maintenance` job,
    services/system_jobs.py, once a day) instead of recomputed on every page
    load. GET /api/kolibre/stats/* just reads this row; the actual
    aggregation logic lives in stats_service.compute_summary/compute_raw/
    compute_timeline, called by the background loop.

    summary/raw/timeline are stored as JSON text in one row per library
    rather than three separate cache tables — nothing here is ever queried
    by SQL, it's read back out whole and json.loads()'d, so there's no
    benefit to a more granular schema.

    PER UTENTE dal 24/09/2026, come ReadingPosition e BookReadingCoverage
    prima di lei. Le sessioni di lettura hanno sempre avuto un utente, ma
    questa cache no: le aggregava tutte insieme, quindi su una biblioteca
    condivisa il cruscotto avrebbe mostrato a ciascuno le ore, la striscia e
    i libri completati di tutti. Una riga per (utente, biblioteca).
    """
    __tablename__ = "stats_cache"
    __table_args__ = (UniqueConstraint("user_id", "library"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    library = Column(String, nullable=False)
    summary_json = Column(Text, nullable=False)
    raw_json = Column(Text, nullable=False)
    timeline_json = Column(Text, nullable=False)
    computed_at = Column(DateTime, default=datetime.utcnow)


class AuthorPagesCache(Base):
    """
    Precomputed sum of estimated page count per author, across every book by
    that author in every library on the server — backs the "Pagine" column
    on the Autori table (frontend-react's AuthorsPage.tsx).

    GET /api/kolibre/authors' own list_authors already opens every library's
    metadata.db and joins books_authors_link in ONE pass per request, just
    to get book_count — doing the same PLUS a join against each library's
    `pages` custom-column value table (see calibre/connection.py's
    PAGE_COUNT_COLUMN_LABEL/_ensure_page_count_column) on every single page
    load would be pure waste for a number that only actually changes when a
    book is added or removed. So, same idea as StatsCache above: a cache row
    read back by the endpoint instead of recomputed inline. Two differences
    from StatsCache on purpose:
      - one single row, not one per library — author totals are already a
        cross-library view (an author can have books in more than one
        library, summed together), same as list_authors' own `counts` dict.
      - invalidated (not recomputed) at every book-add/book-remove call site
        (see services/author_stats_service.py's docstring for the full
        list): those call sites only flip `dirty`, a one-row write with no
        library scanning — the actual recompute happens lazily, at most
        once, on the next GET /api/kolibre/authors that finds dirty=True.
        A real recompute on every single mutation would be its own version
        of the exact waste this cache exists to avoid: upload_library_book
        (the Calibre Desktop plugin's per-book sync endpoint) can fire
        hundreds of times in a row during one full-library sync, and an
        eager full cross-library recompute after each call would make that
        sync dramatically slower for a number nobody's necessarily even
        about to look at.

    pages_json is the whole {author_name: total_pages} map as JSON text,
    same "write once, json.loads() back out whole, never queried by SQL"
    reasoning as StatsCache's own blobs.
    """
    __tablename__ = "author_pages_cache"

    id = Column(Integer, primary_key=True, index=True)
    pages_json = Column(Text, nullable=False)
    dirty = Column(Boolean, nullable=False, default=True)
    computed_at = Column(DateTime, default=datetime.utcnow)


class Library(Base):
    """Registry of Calibre-compatible library folders known to this server."""
    __tablename__ = "libraries"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False)
    folder_name = Column(String, unique=True, nullable=False)  # directory name under LIBRARIES_DIR
    path = Column(String, nullable=False)  # absolute path to the library folder (may be external, zero-copy)
    # User-controlled display/priority order (Impostazioni → Librerie ▲▼).
    # The library with the lowest sort_order is THE default: whichever
    # endpoint needs a library and none was specified (ingest, bare API calls
    # without ?library=) falls back to it — no separate "is this the special
    # one" flag, no folder name is privileged over any other.
    sort_order = Column(Integer, default=0, nullable=False)
    # Chi la possiede. Nullable perche' una biblioteca puo' sopravvivere al
    # suo proprietario (l'utente cancellato non porta con se' i libri), e
    # perche' all'atto della migrazione una biblioteca senza proprietario
    # deve poter esistere per un istante invece di bloccare l'avvio.
    # Cancellarla resta del solo proprietario: decisione del 28/09.
    owner_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    # Il cestino delle biblioteche (Q13 b, migrazione 31): una biblioteca
    # eliminata resta qui, con la cartella, i libri, le note, le letture e i
    # permessi, ma per il resto del server non c'e'. Le letture passano dalla
    # vista `live_libraries` (qui sotto); il lavoro sta in
    # services/library_trash.py.
    deleted_at = Column(DateTime, nullable=True)
    deleted_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


# ── La vista delle biblioteche vive ─────────────────────────────────────
#
# **Perche'** (cestino delle biblioteche, Q13 b). Come per i libri
# (`live_books`, app/catalog/models.py): invece di nascondere una biblioteca
# nel cestino punto per punto, ogni LETTURA passa da `live_libraries`, cioe'
# `libraries` senza quelle nel cestino. Solo il modello, il cestino
# (services/library_trash.py) e le migrazioni usano `libraries`; gli altri
# punti che la devono vedere lo dichiarano col commento `anche-nel-cestino:`.
# La prova `nessuno_legge_libraries_senza_la_vista` cerca chi se ne dimentica.
#
# **Come nasce.** Su un database nuovo la crea l'ascoltatore qui sotto, dopo
# le tabelle; su uno vecchio la migrazione 31 (app/library_trash_migration.py),
# che aggiunge anche le due colonne. Lo stesso testo, da una costante sola.
LIVE_LIBRARIES_VIEW_SQL = (
    "CREATE VIEW IF NOT EXISTS live_libraries AS SELECT * FROM libraries WHERE deleted_at IS NULL")


class LiveLibrary(ViewBase):
    """La vista `live_libraries`: le biblioteche che non sono nel cestino. Solo
    lettura: chi scrive su una biblioteca viva prende la riga con
    `library_trash.live_row`."""
    __tablename__ = "live_libraries"

    id = Column(Integer, primary_key=True)
    name = Column(String)
    folder_name = Column(String)
    path = Column(String)
    sort_order = Column(Integer)
    owner_id = Column(Integer)
    created_at = Column(DateTime)
    deleted_at = Column(DateTime)
    deleted_by = Column(Integer)


def create_live_libraries_view(connection) -> None:
    """La vista, se `libraries` c'e' e ha gia' la colonna del cestino (su un
    database di prima della 31 la colonna la aggiunge la 31)."""
    columns = {r[1] for r in connection.exec_driver_sql("PRAGMA table_info(libraries)")}
    if "deleted_at" in columns:
        connection.exec_driver_sql(LIVE_LIBRARIES_VIEW_SQL)


@event.listens_for(Base.metadata, "after_create")
def _create_live_libraries_view(target, connection, **_kw) -> None:
    create_live_libraries_view(connection)


class LibraryPermission(Base):
    """
    Cosa puo' fare UNA persona su UNA biblioteca.

    L'esistenza della riga e' gia' il permesso di leggere: non c'e' un
    `can_read`, perche' una riga che dice "non puo' fare niente" e l'assenza
    della riga sono la stessa cosa, e tenerle distinte vorrebbe dire
    spiegare la differenza a chi guarda la tabella dei permessi.

    Il proprietario non ha bisogno di una riga: possedere le comprende
    tutte. Il fondatore nemmeno — sta fuori da ogni limitazione, ed e' l'unico.
    """
    __tablename__ = "library_permissions"
    __table_args__ = (UniqueConstraint("user_id", "library_id"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    library_id = Column(Integer, ForeignKey("libraries.id", ondelete="CASCADE"), nullable=False, index=True)
    can_edit = Column(Boolean, default=False, nullable=False)
    # Condividere a sua volta: dare a un terzo l'accesso che si ha.
    can_share = Column(Boolean, default=False, nullable=False)
    # Gestire i permessi ALTRUI su questa biblioteca — piu' di condividere:
    # comprende togliere.
    can_manage = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class IngestedBook(Base):
    """A file detected in the ingest/watched folder, staged for review before import."""
    __tablename__ = "ingested_books"

    id = Column(Integer, primary_key=True, index=True)
    file_path = Column(String, nullable=False)
    filename = Column(String, nullable=False)
    file_format = Column(String, nullable=False)
    file_size_bytes = Column(Integer, nullable=True)
    file_hash = Column(String, nullable=True, index=True)
    # Il proprietario del file in attesa (21/11/2026, voce 7 del registro):
    # un file in `ingest/<id>-<utente>/` appartiene a quell'utente, uno
    # caricato dal web a chi lo ha caricato. **NULL e' una risposta, non un
    # buco**: significa «di prima, o dalla radice di ingest» — le righe nate
    # prima di questa colonna e i file messi a mano nella radice non si
    # attribuiscono mai a nessuno per deduzione. Le righe NULL le vede solo
    # l'amministratore (vedi services/operations/ingest.py).
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)

    title = Column(String, nullable=False, default="Unknown Title")
    author = Column(String, nullable=True)
    description = Column(Text, nullable=True)
    tags = Column(String, nullable=True)  # CSV
    cover_path = Column(String, nullable=True)
    # Auto-estratti da metadata_parser.py quando presenti nell'EPUB (calibre:series/
    # calibre:series_index, dc:language, dc:identifier scheme=ISBN); editabili
    # nell'editor metadati esteso e applicati al libro Calibre solo all'importazione
    # (vedi import_book_from_ingest) — mai persistiti prima, a differenza di
    # description/tags sopra che restano anche se l'utente scarta senza importare.
    series = Column(String, nullable=True)
    series_index = Column(Float, nullable=True)
    language = Column(String, nullable=True)
    isbn = Column(String, nullable=True)
    # Una voce SENZA file (23/11/2026, scelta precisa: la scheda fantasma
    # «si crea una voce in ingest come per gli altri libri e dopo la si
    # importa»). Nasce dall'importazione per ISBN o dal plugin Calibre per
    # un libro solo-record: file_path e' la stringa vuota, i metadati sono
    # tutti qui, e all'importazione diventa una scheda Calibre senza
    # formati. Tutto cio' che presuppone un file (aprire, scaricare,
    # contare pagine, misurare qualita') per queste righe non esiste.
    record_only = Column(Boolean, nullable=False, default=False)
    # La data di pubblicazione trovata dalle fonti ISBN (solo l'anno e'
    # affidabile): sul file vero non serve — la porta l'EPUB — ma una voce
    # senza file non ha altro posto dove tenerla fino all'importazione.
    pubdate = Column(String, nullable=True)
    # Le pagine del file in attesa, contate in sottofondo appena il file
    # arriva (services/ingest_pages.py; 22/11/2026, richiesta esplicita:
    # il numero serve a scegliere fra due copie simili PRIMA di importare,
    # quindi deve essere gia' qui quando si guarda la pagina — stesso
    # ragionamento della qualita' qui sotto). `None` finche' il conteggio
    # non e' arrivato, e per sempre per un formato che non si sa leggere.
    # E' un'anteprima: il numero che finisce nella colonna #pages di
    # Calibre si conta all'importazione, sul file spostato.
    pages = Column(Integer, nullable=True)

    status = Column(String, default="pending", index=True)  # pending, confirmed, rejected
    # Mai scritta da nessuno: era pensata per marcare un file come doppione di
    # un libro preciso. Il controllo doppioni della pagina Ingest (28/09/2026,
    # `ingest.py::ingest_duplicati`) NON la usa di proposito — calcola i
    # candidati al momento e non li registra, perche' un avviso registrato
    # diventa una decisione presa: il giorno in cui il libro somigliante viene
    # accorpato o cancellato, questa colonna direbbe ancora "doppione di 412".
    duplicate_book_id = Column(Integer, nullable=True)
    error_message = Column(String, nullable=True)

    # La qualita' del file, misurata appena il file viene messo in lista
    # (services/qualita_job.py) e non quando qualcuno apre la pagina: serve a
    # scegliere fra due versioni dello stesso libro PRIMA di importarlo.
    # Sta qui e non in `qualita_libri` perche' queste righe sono di passaggio
    # e muoiono con l'importazione; all'importazione il risultato si travasa
    # di la', se il file nel frattempo non e' cambiato, cosi' un libro appena
    # importato non si rianalizza. Il JSON intero per la stessa ragione
    # scritta su QualitaLibro.risultato.
    qualita_punteggio = Column(Integer, nullable=True)
    qualita_json = Column(Text, nullable=True)

    detected_at = Column(DateTime, default=datetime.utcnow)
    processed_at = Column(DateTime, nullable=True)


class AuthorMetadata(Base):
    """
    La scheda di un autore presa da Wikipedia e Wikidata (biografia, foto,
    date, nazionalita', occupazioni), una per persona, in tutte le
    biblioteche.

    **Punta all'autore del catalogo, non al suo nome** (Kolibre 2.0, blocco
    C4 di F3; piano, sezione 4.2). Fino alla 1.7 la scheda si legava a un
    nome scritto (`author_name`) e si cercava per nome ESATTO: quando la
    migrazione 24 ha unito in una riga sola gli autori scritti con maiuscole
    diverse in due biblioteche (decisione S15), la grafia che ha perso ha
    perso anche la sua scheda. Oggi `author_id` va a `authors.id` con
    ON DELETE CASCADE (scelta di Paolo: eliminato l'autore, si elimina la
    scheda; vale sulle connessioni con le chiavi esterne accese, cioe' quella
    della porta del catalogo, che e' l'unica a eliminare autori). Una
    rinomina dell'autore non tocca la scheda: l'id resta.

    Il nome si legge dall'autore (`author_name`, una proprieta' in sola
    lettura); per cercare una scheda da un nome c'e' services/author_cards.py,
    che lo risolve nell'autore senza badare alle maiuscole.
    """
    __tablename__ = "author_metadata"

    id = Column(Integer, primary_key=True, index=True)
    author_id = Column(Integer, ForeignKey("authors.id", ondelete="CASCADE"),
                       unique=True, index=True, nullable=False)
    # "Author" e' la classe del catalogo (app/catalog/models.py).
    author = relationship("Author", lazy="joined")
    bio_it = Column(Text, nullable=True)
    bio_en = Column(Text, nullable=True)
    wikipedia_url_it = Column(String, nullable=True)
    wikipedia_url_en = Column(String, nullable=True)
    image_cached = Column(String, nullable=True)  # filename under config.AUTHORS_DIR
    last_scraped_at = Column(DateTime, nullable=True)

    # Esito dell'ultimo tentativo. `last_scraped_at` da solo diceva soltanto
    # "ci abbiamo provato", e mescolava cose che vanno trattate in modo
    # opposto: una voce che su Wikipedia non esiste (inutile riprovare), una
    # che esiste ma senza foto (inutile riprovare per la foto, ma vale la
    # pena ogni tanto: le foto vengono aggiunte), e un rifiuto temporaneo per
    # troppe richieste (va riprovato, ed e' il caso piu' frequente).
    #   'ok'       bio e immagine
    #   'no_image' pagina trovata, nessuna immagine da nessuna fonte
    #   'no_page'  nessuna voce su Wikipedia con quel nome
    #   'blocked'  rifiutati per limite di richieste (429)
    #   'error'    rete o risposta illeggibile
    scrape_status = Column(String, nullable=True)
    # Frase leggibile sull'ultimo esito, per la pagina Autori e per i log:
    # "HTTP 429", "nessuna immagine su it/en/Wikidata", "timeout".
    scrape_detail = Column(String, nullable=True)
    # Fallimenti consecutivi, per allungare progressivamente l'attesa.
    scrape_attempts = Column(Integer, nullable=False, default=0)
    # Prima di questo istante non ha senso ritentare. NULL = nessuna attesa
    # imposta (mai provato, o riuscito).
    next_retry_at = Column(DateTime, nullable=True)

    # ── Dati anagrafici da Wikidata ──────────────────────────────────────
    # Raggiunto attraverso la pagina Wikipedia che gia' salviamo: da un
    # articolo all'elemento Wikidata il passaggio e' meccanico e senza
    # ambiguita', ed e' il motivo per cui questi campi si riempiono al 97-99%
    # mentre cercare gli stessi dati per nome sarebbe un disastro di omonimi.
    # Misurato sulla biblioteca vera: 511 autori su 529 con URL agganciati.
    wikidata_qid = Column(String, nullable=True)
    # Etichetta italiana della proprieta' P21 ("sesso o genere"): "maschio",
    # "femmina", "uomo transgender"... Si salva l'etichetta e non un codice
    # perche' l'insieme dei valori non e' chiuso e non tocca a noi deciderlo.
    gender = Column(String, nullable=True)
    # P27, cittadinanza. Piu' valori separati da "; " (chi ha cambiato paese,
    # e chi e' nato in uno stato che non esiste piu': Wikidata registra
    # "Regno d'Italia" e "Impero russo", il che e' corretto ma va normalizzato
    # prima di farci una statistica).
    nationality = Column(String, nullable=True)
    birth_date = Column(String, nullable=True)   # ISO, "1821-11-11"; puo' essere solo l'anno
    death_date = Column(String, nullable=True)   # NULL anche per i viventi: vedi wikidata_fetched_at
    # P106, occupazione. Non l'avevi chiesta ma c'e' sul 99% ed e' il campo
    # piu' interessante per capire CHE COSA leggi (filosofi, romanzieri...).
    occupations = Column(String, nullable=True)
    # Distingue "mai interrogato Wikidata" da "interrogato, non aveva nulla":
    # senza, un autore senza data di morte sarebbe indistinguibile da un
    # autore mai cercato, e si ritenterebbe all'infinito.
    wikidata_fetched_at = Column(DateTime, nullable=True)

    # Le biografie nelle lingue oltre it/en (23/11/2026): vedi AuthorBio.
    extra_bios = relationship("AuthorBio", back_populates="author_metadata", cascade="all, delete-orphan")

    @property
    def author_name(self) -> str:
        """Il nome dell'autore com'e' scritto oggi nel catalogo."""
        return self.author.name if self.author is not None else None


class AuthorBio(Base):
    """
    Biografia di un autore in UNA lingua di Wikipedia (23/11/2026).

    Le due colonne storiche `AuthorMetadata.bio_it`/`bio_en` restano al loro
    posto e continuano a riempirsi: sono la coppia su cui vivono l'editing a
    mano e tutto il pregresso. Le lingue OLTRE it/en stanno qui, una riga per
    (autore, lingua), cosi' aggiungere una lingua nelle impostazioni non
    aggiunge colonne. La tabella e' nuova di zecca: nasce da create_all come
    le altre tabelle nuove (es. qualita_libri), senza migrazione.
    """
    __tablename__ = "author_bios"

    id = Column(Integer, primary_key=True, index=True)
    # CASCADE dal C4 di F3: la scheda se ne va con l'autore, e le sue
    # biografie con lei.
    author_metadata_id = Column(Integer, ForeignKey("author_metadata.id", ondelete="CASCADE"),
                                nullable=False, index=True)
    # Codice lingua di Wikipedia ("de", "fr", "pt-br"...): lo stesso che
    # compare nel dominio <lang>.wikipedia.org.
    lang = Column(String, nullable=False)
    bio = Column(Text, nullable=True)
    wikipedia_url = Column(String, nullable=True)
    fetched_at = Column(DateTime, nullable=True)

    author_metadata = relationship("AuthorMetadata", back_populates="extra_bios")

    __table_args__ = (UniqueConstraint("author_metadata_id", "lang", name="uq_author_bio_lang"),)


class PendingCalibreWrite(Base):
    """Fallback queue for metadata.db writes that failed after exhausting in-process retries."""
    __tablename__ = "pending_calibre_writes"

    id = Column(Integer, primary_key=True, index=True)
    library_path = Column(String, nullable=False)
    op_type = Column(String, nullable=False)
    payload_json = Column(Text, nullable=False)
    attempts = Column(Integer, default=0)
    last_error = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    resolved_at = Column(DateTime, nullable=True)


class EpubDaAllineare(Base):
    """
    I libri il cui EPUB e' da riallineare ai metadati di metadata.db (piano
    «metadati nel file EPUB», fase 3). Una riga per libro: chi accoda di
    nuovo un libro gia' in coda ne aggiorna la riga. La consuma il
    lavoratore di services/epub_aligner.py, che la cancella quando il file
    e' a posto (scritto, gia' uguale, o da saltare: firmato, cifrato, OPF non
    sicuro) e la tiene, con `attempts` e `last_error`, quando la scrittura
    fallisce — fino a un massimo di tentativi.

    Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py).
    """
    __tablename__ = "epub_da_allineare"

    id = Column(Integer, primary_key=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    # L'ultima volta che qualcuno l'ha chiesto: se cambia mentre il
    # lavoratore scrive, la riga resta (c'e' una richiesta piu' nuova).
    requested_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    # Non prima di: lascia assestare una modifica fatta di piu' scritture
    # (un salvataggio dal pannello ne fa fino a otto) e distanzia i tentativi.
    not_before = Column(DateTime, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(String, nullable=True)
    # I campi che una persona ha appena cambiato (A1-h, 01/12/2026),
    # separati da virgole: per loro non valgono le cautele del primo
    # allineamento (opf_writer.MANUAL_OVERRIDES), perche' una correzione
    # fatta a mano va sempre nel file.
    forced_fields = Column(String, nullable=True)

    __table_args__ = (UniqueConstraint("book_id"),)


class SavedChart(Base):
    """
    A user-built chart from the Statistics chart builder (CRUD under
    /api/kolibre/stats/charts) — stores only the builder's *configuration*
    (chart type + data source + group-by + aggregation), never the computed
    data itself: reopening a saved chart re-aggregates fresh from GET
    /stats/raw or /stats/timeline every time, same as every other stats
    widget on this page (no separate cache/invalidation story needed).
    Typed columns rather than a JSON config blob — this v1's shape is small
    and fixed, so a JSON blob would only cost greppability/indexability for
    no real flexibility gained yet. Additive new table, no
    migrations.py entry needed (see OrphanReadingSession's own
    docstring: create_all() alone is enough for a brand new table, the
    registry only matters for ALTER TABLE on an EXISTING one).

    v2 (chart builder deepening — independent X/Y, optional secondary
    grouping/series with a bar mode, client-side filters): three columns
    added on an EXISTING table, so THOSE do need a migrations.py
    entry (see that module's own docstring) — group_by_secondary/
    chart_mode/filters_json below. filters_json breaks from the "typed
    columns" reasoning above on purpose: filters are a small, genuinely
    open-ended bag (date range + N multi-selects, more may be added later)
    rather than a fixed enum, same tradeoff StatsCache.summary_json already
    made for this codebase. Existing rows predate all three and come back
    NULL — the frontend/backend both treat NULL the same as "no secondary
    grouping / grouped mode / no filters", i.e. exactly today's behaviour.

    v3 (the ask was the same power as grafidinamici — assi liberi,
    aggregazioni multiple, filtri a livelli, ordinamento): `metric`'s
    string values grew richer (e.g. "duration:avg", "distinct_authors")
    and `filters_json` now holds a nested AND/OR rule tree instead of a
    flat object — neither needs a migration here, since both were already
    untyped/opaque (see above). sort_by/sort_order are the one genuinely
    NEW top-level field, hence the two ALTER TABLEs below. Existing rows
    come back NULL for both, which the frontend treats as "no explicit
    sort" — i.e. the exact legacy ordering policy (chronological asc for
    time axes, value desc for categorical), so old saved charts render
    identically.
    """
    __tablename__ = "saved_charts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    library = Column(String, nullable=False, default="default")
    name = Column(String, nullable=False)
    chart_type = Column(String, nullable=False)  # 'bar' | 'line' | 'pie'
    data_source = Column(String, nullable=False)  # 'raw' | 'timeline'
    group_by = Column(String, nullable=False)  # asse X — 'day' | 'week' | 'month' | 'author' | 'format' | 'device' | 'source' | 'book_title'
    metric = Column(String, nullable=False, default="duration_sum")  # asse Y — legacy 'duration_sum'|'session_count'|'pages_sum' o v3 'duration:avg'|'distinct_authors'|...
    group_by_secondary = Column(String, nullable=True)  # dimensione "raggruppa per" (serie), stesso set di group_by — NULL = nessuna (comportamento v1)
    chart_mode = Column(String, nullable=False, default="grouped")  # 'grouped' | 'stacked' — usato solo da bar quando group_by_secondary è impostato
    filters_json = Column(Text, nullable=True)  # blob JSON: v1/v2 oggetto piatto o v3 albero di regole AND/OR — NULL = nessun filtro
    sort_by = Column(String, nullable=True)  # 'label' | 'value' — NULL = policy legacy (vedi docstring v3)
    sort_order = Column(String, nullable=True)  # 'asc' | 'desc' — NULL = policy legacy
    created_at = Column(DateTime, default=datetime.utcnow)


class AppSetting(Base):
    """Global key/value app settings (JSON-encoded value), e.g. page-count mode."""
    __tablename__ = "app_settings"

    key = Column(String, primary_key=True)
    value_json = Column(Text, nullable=False)


class PreferenzeUtente(Base):
    """
    Le preferenze di UNA PERSONA, in un oggetto JSON — il gemello per persona
    di AppSetting, che fa la stessa cosa per l'impianto.

    Ci entra solo quello che e' della persona e non dello schermo: il criterio
    sta in `services/preferenze_utente.py` e, per intero, in
    `docs/inventario-regole-nel-browser.md`. Oggi dentro c'e' la lingua
    dell'interfaccia, e quasi nient'altro merita di entrarci — la dimensione
    del testo nel lettore, la larghezza di una colonna, il formato della data
    dipendono dallo schermo e dal sistema su cui il client gira, e spostarle
    qui vorrebbe dire imporre a un telefono le scelte fatte su un portatile.

    Una riga per persona, non una per preferenza: il client le vuole tutte
    insieme all'avvio, e una preferenza nuova non deve chiedere una
    migrazione dello schema.
    """
    __tablename__ = "preferenze_utente"

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    valore_json = Column(Text, nullable=False, default="{}")


class BookTextStats(Base):
    """
    Quanti caratteri e quante parole ha un libro.

    Vive qui e non come colonna personalizzata di Calibre di proposito: e' un
    dato di servizio di Kolibre, non un metadato del libro, e la biblioteca
    dell'utente non deve riempirsi di colonne che non ha chiesto.

    Serve a una cosa sola ma importante: trasformare la frazione di libro
    letta (ReadingSession.fraction_read) in caratteri letti, che e' l'unica
    misura di lettura confrontabile fra libri, dispositivi e impostazioni di
    carattere diverse.

    Si riempie dove si contano gia' le pagine — all'importazione e con
    "Ricalcola le pagine stimate" — perche' il testo, per contare le pagine,
    viene estratto comunque: prima lo si buttava via.

    Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py).
    """
    __tablename__ = "book_text_stats"
    __table_args__ = (UniqueConstraint("book_id"),)

    id = Column(Integer, primary_key=True, index=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    chars = Column(Integer, nullable=False)
    words = Column(Integer, nullable=False)
    computed_at = Column(DateTime, default=datetime.utcnow)


class BookReadingCoverage(Base):
    """
    Quanta PARTE di un libro e' stata vista almeno una volta.

    Distinta da ReadingSession.fraction_read, che e' un'altra domanda:
    quella somma quanto si e' letto (e rileggendo supera il 100%, giustamente
    — quei caratteri li hai letti due volte), questa dice fin dove si e'
    arrivati. Su dati reali un libro ha volume 157% e copertura 89%: letto
    una volta e ripassato molto. Mostrare il 157% chiamandolo "percentuale
    del libro" era sbagliato, e in uso si vedeva subito.

    Il conto non puo' essere fatto sulle pagine: cambiando il corpo del
    carattere le stesse parole prendono numeri di pagina diversi, e le pagine
    distinte di un'impaginazione non si possono unire a quelle di un'altra.
    Si usa invece la POSIZIONE normalizzata: ogni pagina occupa l'intervallo
    [(p-1)/totale, p/totale) del libro, e si segnano i millesimi che copre.
    Quella misura e' la stessa sotto qualunque impaginazione, quindi le
    letture fatte con impostazioni diverse si sommano correttamente.

    `bins` e' quella mappa: 1024 bit, 128 byte per libro. Si conserva (invece
    del solo totale) perche' l'unione va fatta con le letture future, e da un
    numero solo non si puo' riottenere.

    Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py);
    dalla migrazione 30 `user_id` e' obbligatorio, con CASCADE.
    """
    __tablename__ = "book_reading_coverage"
    __table_args__ = (UniqueConstraint("user_id", "book_id"),)

    BINS = 1024  # deve dire il vero: la costante che lavora e' stats_service._BINS

    id = Column(Integer, primary_key=True, index=True)
    # Per utente per la stessa ragione di ReadingPosition: quanta parte di un
    # libro hai visto tu non ha niente a che vedere con quanta ne ha vista
    # un'altra persona sullo stesso libro condiviso. Unire le due mappe
    # darebbe a entrambi una copertura che nessuno dei due ha.
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    bins = Column(LargeBinary, nullable=False)
    coverage = Column(Float, nullable=False, default=0.0)
    updated_at = Column(DateTime, default=datetime.utcnow)


class DuplicatiDistinti(Base):
    """
    "Questi due NON sono lo stesso libro."

    Senza ricordarlo, la ricerca dei doppioni ripropone ogni volta le stesse
    coppie gia' esaminate, e chi ha una biblioteca vera smette di usarla
    dopo il secondo giro: il valore di una coda di lavoro sta tutto nel
    fatto che si accorcia.

    Serve davvero, non e' difensivo: i falsi positivi legittimi esistono e
    sono comuni. Due volumi di un'opera in piu' tomi hanno spesso lo stesso
    titolo e lo stesso autore; un'antologia e il racconto che le da' il
    nome pure; e un libro in due traduzioni diverse e' un caso in cui la
    risposta giusta dipende da chi possiede la biblioteca, non dai dati.

    La coppia e' registrata ORDINATA (vedi chiave_coppia): "A e B sono
    distinti" e "B e A sono distinti" sono la stessa affermazione, e
    scriverle come due righe vorrebbe dire non ritrovarne una delle due.

    I due libri sono `book_a` e `book_b`, chiavi esterne vere su `books`
    con CASCADE (vedi app/cambio_id.py).
    """

    __tablename__ = "duplicati_distinti"
    __table_args__ = (UniqueConstraint("chiave"),)

    id = Column(Integer, primary_key=True, index=True)
    # "id minore|id maggiore", vedi chiave_coppia.
    chiave = Column(String, nullable=False, index=True)
    book_a = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    book_b = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    deciso_il = Column(DateTime, default=datetime.utcnow)


class SuggerimentoRifiutato(Base):
    """
    "Questo libro non me lo suggerire piu'."

    Gemella di `DuplicatiDistinti`, e per la stessa ragione: il valore di una
    coda di lavoro sta nel fatto che si accorcia. L'elenco dei libri che
    sembrano letti non e' una lista salvata — si ricalcola a ogni apertura
    della pagina da quanto del libro risulta attraversato — quindi senza un
    posto dove scrivere "questo no", un suggerimento sbagliato torna per
    sempre (segnalato il 03/11/2026: «metti che mi suggerisce un
    libro che io non voglio marcare, poi rimane li' a vita?»).

    I falsi positivi sono comuni e legittimi, non sono un difetto da
    correggere: un saggio di cui si leggono tre capitoli su dieci puo'
    superare la soglia di copertura senza essere stato letto, e un libro
    sfogliato tutto in cinque minuti pure.

    **Per utente**, a differenza dei doppioni. Un doppione e' un fatto della
    biblioteca, uguale per tutti; «l'ho letto» e' di chi legge, e la stessa
    pagina lo dice gia' mostrando solo la copertura di chi guarda.

    **Si puo' riprendere**: la riga si cancella, e il suggerimento torna.
    Una decisione presa per sbaglio non deve essere definitiva — e' la stessa
    accortezza dei doppioni, dove «non sono lo stesso libro» si disfa.

    Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py).
    """

    __tablename__ = "suggerimenti_rifiutati"
    __table_args__ = (UniqueConstraint("user_id", "book_id", "tipo"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    # Quale suggerimento si e' rifiutato. Oggi uno solo ("da_segnare_letto"),
    # ma la colonna c'e' da subito: la pagina Interventi ha sette voci e
    # ognuna prima o poi vorra' lo stesso bottone, e aggiungerla dopo
    # vorrebbe dire una migrazione invece di una stringa nuova.
    tipo = Column(String, nullable=False, default="da_segnare_letto")
    deciso_il = Column(DateTime, default=datetime.utcnow)


def chiave_coppia(id_a: int, id_b: int) -> str:
    """La chiave di una coppia, indipendente dall'ordine in cui arriva.

    **Formula congelata:** e' la stessa che scrive la migrazione 30
    (`MIN(book_a, book_b) || '|' || MAX(book_a, book_b)`, app/cambio_id.py).
    Cambiarla qui vorrebbe dire non ritrovare piu' le coppie gia' decise."""
    return f"{min(id_a, id_b)}|{max(id_a, id_b)}"


class EntitaDistinte(Base):
    """
    "Queste due grafie sono due cose diverse."

    Gemella di [DuplicatiDistinti], e nasce dalla stessa constatazione: una
    coda di lavoro vale quanto la sua capacita' di accorciarsi. La pagina
    Entita' propone le grafie che si somigliano, ma l'algoritmo non sa
    distinguere un refuso da un omonimo — "Giuseppe Berta" e "Giuseppe Berto"
    sono uno storico e un romanziere — e senza un posto dove ricordare quel
    "no" la stessa coppia torna a ogni apertura della pagina, per sempre.
    Riscontrato in uso il 30/09/2026, dopo una pulizia in cui otto coppie su
    oltre trecento erano proprio di questo tipo.

    **La decisione e' condivisa, non personale.** I metadati della biblioteca
    sono gli stessi per tutti, e un'unione fatta da uno la vedono tutti: un
    rifiuto che valesse solo per chi l'ha espresso lascerebbe il suggerimento
    in piedi per gli altri, che lo unirebbero. Si registra chi ha deciso —
    serve a ricostruire il perche', non a limitare la validita'.

    **Non per biblioteca.** "Berta e Berto sono due persone" e' un'affermazione
    sul mondo, non su una cartella, e i gruppi si formano guardando tutte le
    biblioteche insieme proprio perche' il disordine dei nomi non si fermava
    al loro confine.

    La coppia e' registrata ORDINATA, come per i doppioni: "A e B sono
    distinti" e "B e A sono distinti" sono la stessa affermazione. Qui la
    coppia ordinata E' la chiave — non serve inventarne una di sintesi, e si
    evita il problema di scegliere un separatore che nessun nome contenga.
    """

    __tablename__ = "entita_distinte"
    __table_args__ = (UniqueConstraint("tipo", "valore_a", "valore_b"),)

    id = Column(Integer, primary_key=True, index=True)
    # 'autori' | 'serie' | 'tag' | 'editori'
    tipo = Column(String, nullable=False, index=True)
    valore_a = Column(String, nullable=False)
    valore_b = Column(String, nullable=False)
    deciso_da = Column(String, nullable=True)
    deciso_il = Column(DateTime, default=datetime.utcnow)


def coppia_ordinata(a: str, b: str) -> tuple:
    """I due estremi in ordine, cosi' che la coppia non dipenda da come arriva."""
    return tuple(sorted([a, b]))


class DoppioniScansione(Base):
    """
    L'ultima ricerca di doppioni, tenuta da parte.

    Serve perche' quella ricerca e' CARA: per decidere se due file sono lo
    stesso legge i file dal disco e ne calcola lo SHA-256. Rifarla a ogni
    apertura della pagina Interventi vuol dire aspettare, e rifarla dopo
    ogni azione vuol dire che l'azione sembra non aver fatto niente —
    il difetto riscontrato era "si carica ogni volta che la apro... e inoltre
    non pare aggiornarsi reattivamente".

    Una riga per AMBITO (una biblioteca, o "*" per tutte): sono domande
    diverse e non si possono servire con la stessa risposta. La cache si
    aggiorna in due modi, e il secondo e' quello che rende la pagina viva:
    per intero quando si chiede una nuova ricerca, e per SOTTRAZIONE quando
    si accorpa o si dichiara una coppia distinta — li' il gruppo esce
    dall'elenco subito, senza rileggere un solo byte.
    """

    __tablename__ = "doppioni_scansione"
    __table_args__ = (UniqueConstraint("ambito"),)

    id = Column(Integer, primary_key=True, index=True)
    ambito = Column(String, nullable=False, index=True)
    risultato_json = Column(Text, nullable=False)
    calcolato_il = Column(DateTime, default=datetime.utcnow)


class FileSulDispositivo(Base):
    """
    L'inventario: ogni file di libro che un lettore ha nella sua cartella.

    **Perche' esiste** (05/11/2026). Fino a oggi il server sapeva solo quello
    che *lui* aveva consegnato (`DeviceBook`) e quello che il dispositivo non
    aveva saputo accoppiare (i «da rivedere», tolti nella tappa 4). Dei file che ci sono
    davvero la' sopra non sapeva niente — e per questo non poteva accorgersi
    della cosa piu' banale: lo **stesso libro presente in due copie**. Il
    difetto che le creava e' stato chiuso nel plugin 0.12.0; questa tabella
    serve a vedere e pulire quelle che ci sono.

    **Non e' uno strumento di emergenza.** Il plugin la camminata della
    cartella la fa gia' in quattro posti diversi (`_scanLocalBooks`:
    inizializza libreria, spinta di tutte le annotazioni, carico della
    sincronizzazione, calcolo dell'avanzamento) e ogni volta butta il
    risultato. Qui quel risultato resta, e diventa il dato da cui partono
    cose che oggi non si possono fare: dire «questo file lo gestisco, ma
    sotto un altro nome», far guardare al controllo del legame anche i file
    del dispositivo e non solo le righe del server, e adottare un lettore
    che ha gia' una vita.

    **E' un'istantanea, non uno storico**: un nuovo inventario sostituisce
    quello di prima per quel dispositivo. Un file che non viene piu'
    riportato non c'e' piu', e tenerne la riga direbbe una cosa falsa.

    **I campi del sidecar sono la ragione per cui questa tabella vale.**
    KOReader tiene la lettura — quanto hai letto, se l'hai finito, le note —
    in una cartella accanto al file. Senza quei numeri «quale delle due copie
    cancello» non ha risposta; con quelli ce l'ha, e misurata: su un libro
    vero le due copie erano 3367 minuti contro 24.
    """

    __tablename__ = "file_sul_dispositivo"
    __table_args__ = (UniqueConstraint("device_id", "local_path"),)

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    local_path = Column(String, nullable=False)
    #: Il partial-MD5 di KOReader. **Nullo si puo'**: su un file illeggibile
    #: il calcolo non riesce, e dirlo e' meglio che non riportare il file.
    file_hash = Column(String, nullable=True, index=True)
    format = Column(String, nullable=False)
    size_bytes = Column(Integer, nullable=True)

    # ── Quello che dice il sidecar, nullo se il file non e' mai stato aperto
    #: Frazione fra 0 e 1.
    percent_finished = Column(Float, nullable=True)
    #: `reading`, `complete`, `abandoned` — la risposta che la persona ha
    #: dato alla domanda «segno questo libro come finito?».
    stato_lettura = Column(String, nullable=True)
    #: La data che KOReader scrive accanto allo stato, `YYYY-MM-DD`.
    stato_modificato = Column(String, nullable=True)
    #: **Quante**, non quali: l'inventario e' una misura, le annotazioni
    #: viaggiano per conto loro.
    annotazioni = Column(Integer, nullable=True)
    pagine = Column(Integer, nullable=True)
    #: L'XPointer di KOReader dell'ultima posizione.
    ultima_posizione = Column(String, nullable=True)

    visto_il = Column(DateTime, default=datetime.utcnow)


class TokenApplicazione(Base):
    """
    Un token con cui un'**applicazione** parla col server a nome di una
    persona: il plugin Obsidian, uno script, un domani un client nativo.

    **Perche' esiste** (05/11/2026). Il plugin Obsidian si collegava con nome
    utente e password, riceveva un token di sessione che vale sette giorni, e
    poi — per non chiedere di riaccedere ogni settimana — **conservava la
    password** nel proprio `data.json`. Quel file sta dentro il vault: cioe'
    dentro la cartella che la gente sincronizza fra computer, a volte in un
    repository git.

    Non era una svista, era il rimedio a un difetto vero («ogni tanto mi
    salta la connessione e devo riaccedere»). Ma metteva la password
    dell'intero account in un posto che viaggia. Questo token lo sostituisce:
    si ottiene una volta con la password, non scade, **si revoca**, e non da'
    accesso a niente di piu' di quello che l'account puo' fare.

    E' lo stesso disegno che i dispositivi KOReader hanno da sempre
    (`Device.device_token_hash`), portato alle applicazioni — con una
    differenza che non c'e' piu'.

    **Qui si conserva l'impronta, non il token.** Un token nasce per vivere
    sul computer (o sull'e-reader) di qualcun altro, e se un giorno il
    database del server finisse in mano a qualcuno non deve regalargli degli
    accessi funzionanti. I dispositivi il loro lo tenevano in chiaro —
    l'incoerenza era scritta nel backlog — e dal 20/11/2026 (voce 4 del
    registro delle migrazioni) seguono questa stessa strada.

    **Revocare non cancella la riga.** Si scrive `revocato_il` e la riga
    resta: «questo token e' stato spento il giorno tale» e' un'informazione,
    e una riga cancellata non la racconta. L'elenco mostra solo i vivi.
    """

    __tablename__ = "token_applicazione"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    #: Come l'ha chiamato chi l'ha creato: «Obsidian sul portatile». Serve a
    #: sapere quale spegnere quando se ne hanno tre.
    nome = Column(String, nullable=False)
    #: **L'impronta SHA-256 del token, non il token.** Si cerca per impronta:
    #: chi presenta il token lo fa passare per la stessa funzione e si
    #: confronta il risultato.
    token_hash = Column(String, nullable=False, unique=True, index=True)
    creato_il = Column(DateTime, default=datetime.utcnow)
    #: Aggiornato a ogni uso, ed e' la sola cosa che dice se un token serve
    #: ancora o e' stato dimenticato su un computer che non c'e' piu'.
    ultimo_uso_il = Column(DateTime, nullable=True)
    revocato_il = Column(DateTime, nullable=True)
    #: **Il plugin che usa questo token, e la sua versione** (migrazione 32,
    #: 03/12/2026). Li dichiara il plugin stesso con l'intestazione
    #: `X-Kolibre-Plugin: obsidian/1.7.1` (o `calibre/...`) su ogni
    #: richiesta, e il server li scrive qui (`auth._ricorda_il_plugin`).
    #: Servono alla pagina Integrazioni per dire se quel plugin e' da
    #: aggiornare. Vuoti finche' il token non ha mai dichiarato niente:
    #: «versione sconosciuta».
    plugin = Column(String, nullable=True)
    plugin_version = Column(String, nullable=True)
    #: Quando il token ha dichiarato per la prima volta QUESTA coppia
    #: (plugin, versione): si scrive solo quando la coppia cambia, non a ogni
    #: richiesta. Per sapere quando e' stato usato l'ultima volta c'e'
    #: `ultimo_uso_il`.
    plugin_seen_at = Column(DateTime, nullable=True)
    #: **Che cosa puo' fare questo token** (tappa 0 del piano API, migrazione
    #: 36, 11/12/2026). Oggi «full» per tutti, vecchi e nuovi: un token fa
    #: tutto quello che puo' fare la persona. Gli ambiti piu' stretti
    #: (`read`, `write:metadata`, ...) servono al server MCP: si sceglieranno
    #: creando il token (tappa 3) e il server li controllera' (tappa 6). Fino
    #: ad allora la colonna si legge soltanto, e nessuno la controlla.
    scopes = Column(String, nullable=False, default="full", server_default="full")
    #: **Di che tipo e' il token** (S6, migrazione 41, 15/12/2026): `app` per
    #: i plugin e i programmi (`kolibre_app_...`, senza scadenza), `web` per
    #: un browser col frontend (`kolibre_web_...`, scade dopo 30 giorni senza
    #: uso: `auth.WEB_TOKEN_IDLE_DAYS`). Un token web vale come sessione vera
    #: (crea inviti e token); uno app no.
    tipo = Column(String, nullable=False, default="app", server_default="app")


class RimandoDiNota(Base):
    """
    «Quel nome, da adesso, significa quest'altro.»

    **Perche' serve.** Un `id_durevole` non cambia mai, ma due note possono
    diventare **una**: succede quando un libro viene riaccoppiato altrove e al
    libro nuovo quella stessa posizione c'e' gia' (vedi
    `_migrate_device_highlights_to_new_book`). Una delle due righe se ne va, e
    con lei se ne andrebbe il suo nome — cioe' si romperebbe un link che qualcuno
    aveva incollato in un appunto due anni prima, o un marcatore in un file di
    Obsidian.

    L'identita' durevole da sola protegge il futuro; questa tabella protegge
    **il passato**. Si scrive solo nei due casi rari (fusione, e una
    promozione che finisce in una nota che c'era gia'), quindi resta piccola:
    non e' un registro di tutto, e' l'elenco delle volte in cui due nomi sono
    diventati lo stesso.

    `vecchio` e' unico perche' un nome non puo' significare due cose. Si segue
    a catena (`identita_durevole.risolvi`) con un tetto, perche' un anello
    chiuso non deve diventare un giro infinito dentro una richiesta web.
    """

    __tablename__ = "rimandi_di_nota"

    id = Column(Integer, primary_key=True, index=True)
    vecchio = Column(String, nullable=False, unique=True, index=True)
    nuovo = Column(String, nullable=False, index=True)
    creato_il = Column(DateTime, default=datetime.utcnow)


class ClienteDiAppunti(Base):
    """
    Chi tiene le note fuori da Kolibre: per ora un vault Obsidian.

    **Nessuna registrazione**, per decisione del 05/11/2026: si installa
    il plugin e funziona. Allora chi e'? **Il token d'applicazione con cui
    parla.** Quel token ha gia' un nome — quello che l'utente scrive quando lo
    crea, «Obsidian sul portatile» — quindi la pagina puo' dire di chi sta
    parlando senza avergli chiesto niente in piu'. Chi accede con nome e
    password (server vecchio) non ha un token: ricade su una riga sola per
    account, `token_id` nullo.

    **E' una fotografia, non uno specchio**, e per questo porta `visto_il`: il
    server non sa cosa c'e' nel vault adesso, sa cosa c'era quando il plugin
    gliel'ha raccontato. La pagina mostra la data accanto ai conti. Un
    registro spacciato per specchio e' precisamente il difetto del manifesto
    che ha messo 21 libri in doppia copia sul Kindle.
    """

    __tablename__ = "clienti_di_appunti"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    #: Il token con cui si e' presentato, che e' anche il suo nome. Nullo per
    #: chi accede con nome e password.
    token_id = Column(Integer, ForeignKey("token_applicazione.id", ondelete="CASCADE"),
                      nullable=True, index=True)
    #: Quando ha raccontato l'ultima volta. **Senza questa data i conti
    #: mentono**, perche' nessuno sa di quando sono.
    visto_il = Column(DateTime, default=datetime.utcnow)
    #: Quanti file e quanti blocchi conteneva quel racconto. Ridondanti —
    #: si contano da `blocchi_di_appunti` — ma la pagina li mostra in testa e
    #: contarli a ogni apertura e' lavoro per niente.
    file_visti = Column(Integer, default=0)
    note_viste = Column(Integer, default=0)

    __table_args__ = (UniqueConstraint("user_id", "token_id"),)


class BloccoDiAppunti(Base):
    """
    Un blocco dentro un file del vault, come il plugin l'ha raccontato.

    Tre campi sono il cuore del confronto a tre vie: `id_durevole` dice **di
    quale nota** parla quel blocco (e sopravvive al rifacimento della riga nel
    database), `impronta_base` e' quello che Kolibre aveva scritto l'ultima
    volta, `impronta_attuale` e' com'e' adesso nel file. Dal terzo valore —
    com'e' adesso sul server — escono i quattro casi, e solo uno ha bisogno
    dell'utente.

    `testo_attuale` si riempie **solo quando le due impronte non
    corrispondono**, cioe' solo per i pochi blocchi che l'utente ha ritoccato:
    serve alla pagina per mostrare i due testi affiancati, e mandare il testo
    di milleduecento blocchi a ogni sincronizzazione per poi non guardarlo
    sarebbe sprecato.

    **Una riga per (cliente, nota)**: un blocco spostato a mano in
    un'altra parte del file resta lo stesso blocco, perche' lo si riconosce
    dal nome e non dalla posizione.
    """

    __tablename__ = "blocchi_di_appunti"

    id = Column(Integer, primary_key=True, index=True)
    cliente_id = Column(Integer, ForeignKey("clienti_di_appunti.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    #: Il file nel vault, come lo chiama il plugin. Serve alla pagina per
    #: dire dove sta una nota, e a riconoscere che due blocchi stanno insieme.
    percorso = Column(String, nullable=False)
    id_durevole = Column(String, nullable=False, index=True)
    impronta_base = Column(String, nullable=True)
    impronta_attuale = Column(String, nullable=True)
    testo_attuale = Column(String, nullable=True)
    visto_il = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("cliente_id", "id_durevole"),)


class NotaConsegnata(Base):
    """
    Una nota che questo client ha **ricevuto almeno una volta**.

    **Il difetto da cui nasce** (06/11/2026). `BloccoDiAppunti` e' una
    fotografia: dice cosa c'e' nel vault adesso, e il racconto nuovo
    sostituisce il vecchio. Giusto, ed e' il motivo per cui un file
    cancellato torna «non creato» invece di restare «in pari» per sempre. Ma
    una fotografia **non sa dire cosa c'era prima**: «questo libro non ha
    nessun blocco nel vault» e' identico, carattere per carattere, a «questo
    libro non ha mai avuto un file». Due situazioni opposte, lo stesso dato —
    ed e' per questo che il plugin ricreava ogni file che l'utente cancellava e
    rimetteva ogni nota che togliesse a mano. Non per insistenza: non aveva
    modo di distinguere.

    Questa tabella e' la seconda memoria, di natura diversa: non «cosa c'e'
    adesso» ma **«cosa ti ho gia' consegnato»**. Da qui escono due stati che
    prima erano uno: `mai_consegnata` (da scrivere) e `togliata_da_te` (da
    lasciare in pace).

    **La consegna e' provata dalla fotografia stessa**: una nota che e'
    comparsa in un racconto e' stata consegnata. Questo registro e' l'unione
    di tutte le fotografie nel tempo, quindi non serve nessun protocollo in
    piu' col plugin — e nasce da se', riempito dal primo racconto che arriva.
    Conseguenza da sapere: i file cancellati **prima** che il registro
    esistesse vengono ricreati una volta sola, e dalla seconda restano
    cancellati.

    Le righe non si cancellano mai. Se una nota viene eliminata per sempre in
    Kolibre la sua riga resta orfana, e non fa danno: i conti partono sempre
    dalle note che il server ha, quindi una riga che non corrisponde a niente
    non compare da nessuna parte.
    """

    __tablename__ = "note_consegnate"

    id = Column(Integer, primary_key=True, index=True)
    cliente_id = Column(Integer, ForeignKey("clienti_di_appunti.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    #: Il nome durevole della nota. Non il numero di riga: quello si muove.
    id_durevole = Column(String, nullable=False, index=True)
    consegnata_il = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("cliente_id", "id_durevole"),)


class DecisioneDiAppunti(Base):
    """
    Una decisione dell'utente su un libro: «non mandarlo», o «rimandalo da zero».

    **Sta nel server e non nel plugin** perche' e' una regola sui dati, non una
    preferenza di quel computer: se domani ci fosse un secondo client, un
    libro bloccato deve restare bloccato per tutti. E perche' il server non
    puo' scrivere nel vault, quindi una decisione qui non e' un'azione: e'
    un'**istruzione** che il plugin esegue al prossimo giro.

    Un libro bloccato **non si cancella dal vault**: il file che c'e' resta
    dov'e', intoccato. Bloccare vuol dire «smetti di aggiornarlo», non
    «buttalo» — e quello che l'utente ci ha scritto dentro non si tocca mai.

    Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py), e
    dalla migrazione 30 e' obbligatorio: un file non ancora accoppiato non
    ha un libro, e non si puo' bloccare (una semplificazione consapevole:
    sono pochi, e passeggeri per natura).
    """

    __tablename__ = "decisioni_di_appunti"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    bloccato = Column(Boolean, nullable=False, default=False)
    #: Il titolo al momento della decisione. Non e' l'identita' — quella e'
    #: `book_id` — ma serve a far combaciare la decisione col
    #: raggruppamento del plugin, che per i file usa il titolo.
    titolo = Column(String, nullable=True)
    deciso_il = Column(DateTime, default=datetime.utcnow)
    #: «Rifai il file di questo libro da zero», con la data in cui l'ho
    #: chiesto. Nullo quando non c'e' niente da rifare.
    #:
    #: **E' un'istruzione, e si spegne quando il plugin dice di averla
    #: eseguita** (nell'inventario, campo `rifatti`). Non quando il server la
    #: manda: il server non sa se il plugin e' arrivato in fondo, e se si
    #: spegnesse all'invio un plugin interrotto a meta' lascerebbe il file
    #: come l'ha trovato con l'istruzione gia' consumata. Se invece il
    #: plugin crolla, l'istruzione resta e si riprova al giro dopo.
    #:
    #: Rifare il file **cancella quello che hai scritto tu dentro quei
    #: blocchi**: e' il senso del comando, e la pagina lo dice prima di
    #: chiederlo.
    rifai_dal = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("user_id", "book_id"),)


class DecisioneDiNota(Base):
    """
    Come si risolve il conflitto su **una** nota.

    **Da zero.** Un conflitto vero e' quando lo stesso brano e' cambiato in
    tutte due le parti rispetto all'ultima volta che Kolibre l'ha scritto: tu
    hai corretto un refuso nel vault e nel frattempo e' cambiato anche sul
    server (una risincronizzazione dal lettore, una modifica dal browser).
    Nessuno dei due puo' decidere da se' chi ha ragione.

    Si e' deciso (05/11/2026) che **si risolve dalla pagina di Kolibre e
    il plugin esegue**. Quindi qui non si scrive un testo: si scrive **quale
    delle due versioni vince**, e il plugin al prossimo giro fa la cosa che
    ne segue.

    - `kolibre`: il plugin riscrive la parte sopra il marcatore con il testo
      del server. Quello che hai scritto **sotto** il marcatore resta, come
      sempre.
    - `mio`: il plugin non tocca il testo e aggiorna solo la base del
      marcatore a quello che c'e' nel file — cosi' da quel momento il brano
      del vault e' la nuova base e il conflitto non si ripresenta ogni volta.

    La decisione e' per nota (`id_durevole`) e non per libro: due note dello
    stesso libro possono andare in direzioni diverse.

    Si cancella quando il plugin dice di averla eseguita, per la stessa
    ragione scritta su `DecisioneDiAppunti.rifai_dal`.
    """

    __tablename__ = "decisioni_di_nota"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    #: Il nome durevole della nota. Non il numero di riga: quello si muove.
    id_durevole = Column(String, nullable=False, index=True)
    #: "kolibre" oppure "mio". Vedi SCELTE_DI_CONFLITTO.
    scelta = Column(String, nullable=False)
    deciso_il = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("user_id", "id_durevole"),)


#: Le sole due risposte possibili a un conflitto. Un insieme chiuso: una
#: scelta scritta a mano che non e' una di queste viene rifiutata, invece di
#: finire nel database e non voler dire niente per nessuno.
SCELTE_DI_CONFLITTO = ("kolibre", "mio")


class QualitaLibro(Base):
    """
    Quanto e' fatto bene l'EPUB di un libro, e che difetti ha.

    Vive qui e non come colonna personalizzata di Calibre per la stessa
    ragione di `BookTextStats`: e' un giudizio di Kolibre sul FILE, non un
    metadato dell'opera, e la biblioteca dell'utente non deve riempirsi di
    colonne che non ha chiesto.

    **Due risposte, non una** (vedi `services/qualita_epub.py`):
    `punteggio` dice quanto e' fatto bene il libro, `pronto` dice se KOReader
    lo apre cosi' com'e'. Sono indipendenti: un libro sano impacchettato
    male ha 99 e non e' pronto. Tenerle separate e' la ragione per cui ci
    sono due colonne e non una somma.

    **Il risultato intero sta in `risultato`, in JSON.** Le colonne a parte
    sono solo quelle su cui si ordina e si filtra: mettere una colonna per
    ogni misura vorrebbe dire una migrazione a ogni regola nuova, e le regole
    cambieranno (`VERSIONE`). Chi legge il JSON ignora i campi che non
    conosce, cosi' una dimensione o un difetto nuovo non obbliga a toccare
    ne' il database ne' il frontend.

    **`versione`** e' la versione della MISURA che ha prodotto questa riga.
    Quando il modulo cambia, le righe piu' vecchie si rimettono in coda da
    sole (a bassa priorita'): senza questo numero resterebbero in giro
    punteggi di due epoche diverse, indistinguibili fra loro.

    **`file_byte` e `file_mtime` sono l'impronta**, non un hash: costano zero
    e il caso che conta davvero — Kolibre che riscrive l'EPUB per metterci il
    conteggio delle pagine — cambia tutti e due. Un hash vero vorrebbe
    rileggere il file intero a ogni controllo, per una cache.

    **`stato`** e' "ok" oppure "errore_analisi": un libro che fa cadere
    l'analisi, o che sfora il tempo massimo, si registra come tale e non
    riprova all'infinito. Un file rotto non deve poter fermare la coda.

    Il libro e' `book_id`, chiave esterna vera (vedi app/cambio_id.py).
    """
    __tablename__ = "qualita_libri"
    __table_args__ = (UniqueConstraint("book_id"),)

    id = Column(Integer, primary_key=True, index=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)

    #: "ok" oppure "errore_analisi".
    stato = Column(String, nullable=False, default="ok")
    #: Da 0 a 100. Resta 0 anche per un libro illeggibile: lo dice `stato`.
    punteggio = Column(Integer, nullable=True, index=True)
    pronto = Column(Boolean, nullable=True, index=True)
    versione = Column(String, nullable=False)
    analizzato_il = Column(DateTime, default=datetime.utcnow)

    #: Il formato analizzato: oggi solo EPUB. Gli altri non hanno riga.
    formato = Column(String, nullable=True)
    file_byte = Column(Integer, nullable=True)
    file_mtime = Column(Float, nullable=True)

    #: Il risultato intero di `qualita_epub()`, come JSON. Vedi sopra.
    risultato = Column(Text, nullable=True)
    #: Perche' l'analisi e' fallita, quando `stato` e' "errore_analisi".
    errore = Column(String, nullable=True)



class InvitoDiAccoppiamento(Base):
    """
    «Io, dal server, invito un programma a entrare: questo e' il suo codice.»

    **Da zero: a che domanda risponde** (16/11/2026, per il client nativo;
    **rovesciata il 17/11/2026**). Un programma che gira
    sul computer di una persona — il client nativo di Kolibre, uno script —
    deve avere una credenziale per parlare col server. I modi che c'erano non
    vanno bene nessuno dei due: dargli la **password dell'account** vuol dire
    scriverla su quel computer (e' il difetto che il plugin Obsidian aveva: la
    teneva dentro il vault, cioe' dentro la cartella che si sincronizza fra
    computer), e fargli **incollare a mano un token** vuol dire chiedere a una
    persona di maneggiare una credenziale che non scade: si copia male, resta
    negli appunti, finisce in un messaggio.

    La terza strada e' un **invito**: dal server nasce un codice usa e getta a
    vita breve, la persona lo porta nel programma, e il programma lo scambia
    con un token suo. La password non passa mai per il programma.

    ────────────────────────────────────────────────────────────────────
    PERCHE' L'INVITO PARTE DAL SERVER, E NON LA RICHIESTA DAL PROGRAMMA
    ────────────────────────────────────────────────────────────────────

    La prima versione, del 16/11, andava **nell'altro verso**: il programma
    bussava a una rotta aperta, il server apriva una richiesta in attesa, e
    nel sito compariva una riga da confermare. E' stata fermata il giorno
    dopo, con questa ragione: *«non mi piace l'idea che qualsiasi client puo'
    mandarmi una richiesta… tutto deve partire dal server»*.

    Non e' una preferenza di gusto, ed ecco la differenza in concreto:

      * **in quel verso, chiunque raggiungesse il server poteva far comparire
        una riga nel pannello dell'amministratore.** La riga non apriva niente da sola —
        ci voleva la conferma — ma il modo di far sbagliare una persona e'
        esattamente quello: mettergli davanti qualcosa da confermare nel
        momento in cui si aspetta di dover confermare qualcosa. Per questo
        quella versione aveva un tetto alle richieste in attesa: serviva a non
        riempire il pannello, cioe' era una toppa su un verso sbagliato;
      * **in questo verso non c'e' niente da confermare.** Nessuno che non sia
        gia' entrato puo' far nascere un invito, e quindi nessuno puo' far
        comparire niente. La rotta aperta rimasta (il riscatto) **non scrive
        un bel niente** se il codice non e' uno di quelli creati
        dall'amministratore.

    E c'e' una seconda ragione, dello stesso giorno: *«il collegamento di nuovi
    device dovrebbe poter essere effettuato anche senza frontend»*. Un invito
    che nasce dal server nasce anche da **una riga di comando sul server**
    (`python3 -m backend.app.invita`, vedi quel file), e un server senza
    interfaccia web — o con l'interfaccia web rotta — resta collegabile.

    ────────────────────────────────────────────────────────────────────
    IL CODICE NON SI CONSERVA: SI CONSERVA LA SUA IMPRONTA
    ────────────────────────────────────────────────────────────────────

    Qui c'e' **un solo segreto**, e questo e' il cambiamento che conta
    rispetto al 16/11. Allora ce n'erano due: un `codice` corto da leggere con
    gli occhi, e un `biglietto` di 32 byte che era quello che davvero
    autorizzava a ritirare il token. Servivano due chiavi perche' il programma
    chiedeva **prima** e ritirava **dopo**: fra le due cose c'era una finestra
    di minuti in cui il codice era l'unica cosa in giro, e sei caratteri non
    si difendono da chi li prova a macchina.

    Adesso il programma scambia il codice col token **in una sola richiesta**,
    la sua. Non c'e' nessuna finestra, quindi non serve una seconda chiave —
    ma il codice e' diventato **la** credenziale, e due cose seguono da qui:

      1. **e' lungo dieci caratteri, non sei.** Dieci caratteri su un alfabeto
         di ventinove sono circa 4·10^14 possibilita' (quasi 49 bit):
         indovinarlo a macchina non e' una strada, nemmeno senza nessun
         limite di tentativi. Sei caratteri erano 594 milioni, che con un
         server lento sono tanti e con uno veloce no — e un numero che
         dipende da quanto e' veloce il server non e' una difesa;
      2. **in questa tabella non c'e' scritto da nessuna parte.** Si tiene
         `codice_hash`, l'impronta SHA-256: il riscatto rifa' l'impronta di
         quello che gli arriva e cerca quella. Quindi **un database che
         finisse in mano a qualcuno non regala nessun accesso**, ed e'
         esattamente la cosa che la versione del 16/11 non poteva promettere
         — la' il token nasceva alla conferma e aspettava in chiaro su una
         riga, perche' il programma non era presente quando era nato. Era
         segnato fra le cose aperte; **questo verso lo chiude per costruzione,
         non con una toppa.**

    **Il prezzo, dichiarato:** il codice si vede **una volta sola**, quando
    nasce. Il sito non puo' rimostrarlo e il server non e' in grado di
    ridirlo. Chi lo perde ne fa un altro — un clic, quindici minuti — ed e'
    la stessa regola dei token delle applicazioni, per la stessa ragione.

    ────────────────────────────────────────────────────────────────────
    L'INVITO E' DI CHI LO CREA
    ────────────────────────────────────────────────────────────────────

    `user_id` c'e' **dal primo istante**, e non e' un dettaglio: dice a nome di
    chi parlera' il programma, e dice di chi e' l'invito. Nella versione del
    16/11 non poteva esserci — una richiesta arrivata da fuori non era di
    nessuno finche' qualcuno non la confermava — e la conseguenza era che
    **chiunque fosse entrato vedeva le richieste di chiunque altro**, cioe' il
    nome e l'indirizzo del programma di un altro account. Era la terza cosa
    segnata fra le aperte; anche questa si chiude qui da se'.

    Il token che nasce da un invito e' un **`TokenApplicazione`**
    (`kolibre_app_…`), non un token di dispositivo (`kolibre_tok_…`): la
    ragione, misurata e non di gusto, e' in testa a `services/operations/accoppiamento.py`.
    """

    __tablename__ = "inviti_accoppiamento"

    id = Column(Integer, primary_key=True, index=True)

    #: **L'impronta SHA-256 del codice, non il codice.** Vedi sopra: il codice
    #: e' l'unica credenziale di questo giro, quindi non si conserva in
    #: chiaro. Unica: due inviti non possono avere lo stesso codice, e il
    #: riscatto cerca per impronta.
    codice_hash = Column(String, nullable=False, unique=True, index=True)

    #: Come l'utente ha chiamato questo invito, se gli ha dato un nome: «il
    #: portatile», «lo script dei backup». Diventa il nome del token
    #: nell'elenco dei token dell'account, che e' il posto da cui si spegne —
    #: quindi un nome messo qui e' un nome che si ritrova fra sei mesi.
    nome = Column(String, nullable=True)
    #: Da dove e' nato: "site" oppure "terminal". Non serve al codice, serve a
    #: chi guarda l'elenco e si chiede «questo me lo ricordo?».
    origine = Column(String, nullable=False, default="site")

    #: Come il programma si e' presentato **al riscatto**: «Kolibre client
    #: (MacBook-Air)». Nullo finche' nessuno ha riscattato. E' testo di
    #: un programma che il sito mostra, quindi si ripulisce e si taglia prima
    #: di scriverlo (vedi `services/operations/accoppiamento.py`).
    nome_client = Column(String, nullable=True)
    #: «macOS 15», «Linux»: quello che il programma dichiara di se'. Puo'
    #: mancare.
    piattaforma = Column(String, nullable=True)
    #: Da dove e' arrivato il riscatto, **come il server lo vede**. E' il
    #: solo modo di rispondere, dopo, alla domanda «chi ha usato quell'invito?»
    #: — e l'unica cosa in questa riga che il programma non si e' raccontato
    #: da solo.
    ip_riscatto = Column(String, nullable=True)

    creato_il = Column(DateTime, default=datetime.utcnow, index=True)
    #: Dopo questo istante il codice non apre piu' niente. Quindici minuti per
    #: difetto: il tempo di portare dieci caratteri da uno schermo a un altro,
    #: non il tempo di dimenticarselo acceso.
    scade_il = Column(DateTime, nullable=False)

    #: Quando il programma l'ha scambiato col token. **Un invito vale una
    #: volta sola**: da qui in poi non apre piu' niente.
    riscattato_il = Column(DateTime, nullable=True)
    #: Quando l'utente l'ha spento a mano, dal sito. Vale anche prima della
    #: scadenza, ed e' la risposta a «ho fatto un codice e non lo uso piu'».
    revocato_il = Column(DateTime, nullable=True)

    #: **A nome di chi parlera' il programma**, e di chi e' questo invito.
    #: Noto dal primo istante: vedi sopra.
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    #: Il token nato dal riscatto, per poter risalire da un invito al token
    #: che ha prodotto (e viceversa, quando si guarda un token e si vuole
    #: sapere da dove e' venuto).
    token_applicazione_id = Column(Integer, nullable=True)


class FonteDiLettura(Base):
    """
    Una fonte di righe di lettura: un lettore, il lettore web, o l'import
    delle statistiche di KOReader (statistiche T1, dicembre 2026).

    **Perche' una tabella a parte dal lettore** (Q78). Eliminare un lettore
    non deve portarsi via le sue letture: sono della persona, non del
    dispositivo. La fonte resta, con `device_id` vuoto, `eliminata_il`
    pieno e il nome che il lettore aveva; le sue righe restano con lei.

    **Il numero di riga e' per fonte** (D3, pm 16/12/2026). Il lettore numera
    le sue righe (`n`) e il server conferma per numero: `ultimo_n` e' il
    piu' alto confermato. Un plugin reinstallato chiede `last_n` e riparte
    da li'; un lettore registrato di nuovo e' una fonte nuova, e il suo
    numero riparte senza collidere.

    **La copia delle statistiche di KOReader** di un lettore eliminato (Q94):
    non si cancella finche' lo storico non e' importato. Sta in
    `backups/eliminati/<id del lettore>-<data e ora>/`, e
    `copia_statistiche` lo dice.
    """
    __tablename__ = "fonti_di_lettura"
    __table_args__ = (
        # Una fonte per browser (T4): il token del browser la riconosce.
        Index("uq_fonti_di_lettura_token", "token_id", unique=True),
    )

    TIPO_LETTORE = "device"
    TIPO_WEB = "web"
    TIPO_IMPORT_KOREADER = "koreader_import"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="SET NULL"), nullable=True,
                       unique=True)
    #: Il token del browser, per una fonte `web` (statistiche T4, migrazione
    #: 48): ogni browser ha la sua fonte, e quindi il suo numero di riga. Un
    #: token tolto (uscita, revoca) lascia la fonte, come un lettore
    #: eliminato, e le sue righe restano.
    token_id = Column(Integer, ForeignKey("token_applicazione.id", ondelete="SET NULL"), nullable=True)
    tipo = Column(String, nullable=False, default=TIPO_LETTORE)
    #: Il nome del lettore, copiato: resta anche dopo l'eliminazione.
    nome = Column(String, nullable=True)
    #: Il primo giorno di righe dal plugin (serve all'import, T3: le righe
    #: di KOReader prima di questo giorno vengono dalle sue statistiche).
    primo_giorno_plugin = Column(DateTime, nullable=True)
    ultimo_invio_il = Column(DateTime, nullable=True)
    #: Secondi, ora del lettore meno ora del server, all'ultimo invio.
    ultimo_scarto_orologio = Column(Integer, nullable=True)
    eliminata_il = Column(DateTime, nullable=True)
    #: L'ultimo numero di riga confermato (formato 2); 0 se nessuno.
    ultimo_n = Column(Integer, nullable=False, default=0)
    #: Dove sta la copia di statistics.sqlite3 di un lettore eliminato,
    #: relativa a BACKUPS_DIR (Q94); vuoto se non c'e'.
    copia_statistiche = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class RigaDiLettura(Base):
    """
    Una riga di lettura: una pagina, una nota, un'apertura o una chiusura,
    da qualunque fonte (statistiche T1, dicembre 2026). Prende il posto di
    `letture_di_pagina` (migrazione 44), che teneva solo le pagine e le note
    del formato 1 di KOReader.

    **Le righe sono la prova, le sessioni il risultato.** Come prima:
    sessioni, tempo e caratteri letti si calcolano dalle righe, e si
    ricalcolano quando cambiano le regole. Le righe non si correggono mai:
    l'orologio del lettore si annota (`scarto_orologio`), non si aggiusta.

    **Il lettore manda le POSIZIONI, il server conta i caratteri.**
    `inizio` e `fine` sono indirizzi nel testo (per KOReader gli xpointer di
    crengine, `tipo_indirizzo = 'xpointer'`); i caratteri assoluti
    (`carattere_inizio`, `carattere_fine`) li calcola il server con la mappa
    del libro (`MappaDeiCaratteri`). `caratteri_dal_lettore` e' la stessa
    misura fatta dal lettore: le due non si mescolano (4% di scarto misurato,
    vedi services/letture_service.py).

    **Due chiavi uniche.** Le righe del formato 2 hanno il numero `n`:
    `(fonte, n)` e' unica. Quelle del formato 1 e dell'import di KOReader non
    lo hanno (in SQLite un NULL non collide), e per loro vale la chiave di
    prima, `(fonte, origine, tipo, istante, pagina)`, solo dove `n` e' vuoto.

    **La fonte non si cancella in cascata** (Q78): `fonte_id` non ha azione,
    e una fonte con righe non si puo' togliere da sola. Se ne va solo con la
    persona, insieme alle sue righe.
    """
    __tablename__ = "righe_di_lettura"
    __table_args__ = (
        UniqueConstraint("fonte_id", "n", name="uq_righe_di_lettura_fonte_n"),
        Index("uq_righe_di_lettura_senza_n", "fonte_id", "origine", "tipo", "istante", "pagina",
              unique=True, sqlite_where=sql_text("n IS NULL")),
        Index("ix_righe_di_lettura_libro_istante", "book_id", "istante"),
    )

    # I tipi di riga.
    PAGINA = "page"
    NOTA = "note"
    APERTURA = "open"
    CHIUSURA = "close"
    SOSPENSIONE = "suspend"
    RIPRESA = "resume"
    TIPI = (PAGINA, NOTA, APERTURA, CHIUSURA, SOSPENSIONE, RIPRESA)
    #: I tipi senza durata: segnano un momento.
    TIPI_ISTANTANEI = (APERTURA, CHIUSURA, SOSPENSIONE, RIPRESA)

    # Le origini.
    DAL_PLUGIN = "plugin"
    DAL_WEB = "web"
    DALL_IMPORT_KOREADER = "koreader_import"

    # Gli stati della conversione in caratteri (6.4: `book_missing` e
    # `not_epub` erano un solo `libro_assente`).
    ESATTA = "exact"
    SENZA_TESTO = "no_text"
    LIBRO_MANCANTE = "book_missing"
    NON_EPUB = "not_epub"
    FALLITA = "failed"
    #: Un indirizzo che il server non sa ancora convertire in caratteri (il
    #: CFI del lettore web, T4): la riga tiene tempo e posizione grezzi.
    NON_CONVERTIBILE = "unsupported_address"

    id = Column(Integer, primary_key=True)
    fonte_id = Column(Integer, ForeignKey("fonti_di_lettura.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # ── Dal lettore ──
    n = Column(Integer, nullable=True)
    sessione = Column(Integer, nullable=True)
    tipo = Column(String, nullable=False, default=PAGINA)
    istante = Column(DateTime, nullable=False, index=True)
    durata = Column(Integer, nullable=False, default=0)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=True, index=True)
    impronta = Column(String, nullable=True, index=True)
    inizio = Column(String, nullable=True)
    fine = Column(String, nullable=True)
    tipo_indirizzo = Column(String, nullable=True)
    #: Solo per le note: dove sta la nota a cui porta il richiamo (`inizio`
    #: e' il richiamo nel testo). Dice QUALE nota, non e' una posizione
    #: letta, e la conversione non lo tocca. Migrazione 46.
    bersaglio = Column(String, nullable=True)
    caratteri_dal_lettore = Column(Integer, nullable=True)
    pagina = Column(Integer, nullable=True)
    pagine = Column(Integer, nullable=True)

    # ── Dal server ──
    origine = Column(String, nullable=False, default=DAL_PLUGIN)
    formato = Column(Integer, nullable=False, default=2)
    carattere_inizio = Column(Integer, nullable=True)
    carattere_fine = Column(Integer, nullable=True)
    caratteri_del_libro = Column(Integer, nullable=True)
    stato_conversione = Column(String, nullable=True, index=True)
    convertita_il = Column(DateTime, nullable=True)
    #: Da quando la riga e' `book_missing` (la prima volta, non l'ultima): il
    #: ritento ha un tetto (letture_service.ritenta_fallite, migrazione 45).
    #: Si svuota quando la riga si converte.
    mancante_dal = Column(DateTime, nullable=True)
    scarto_orologio = Column(Integer, nullable=True)
    ricevuta_il = Column(DateTime, default=datetime.utcnow)


class RigaRifiutata(Base):
    """
    Una riga che il server non ha preso, conservata com'e' arrivata, col
    motivo (codice inglese: `unknown_type`, `negative_duration`,
    `unknown_book`, ...). Conservarla e' cio' che permette di confermarla:
    il lettore la cancella, e il server l'ha ancora (statistiche T1).
    """
    __tablename__ = "righe_rifiutate"

    id = Column(Integer, primary_key=True)
    fonte_id = Column(Integer, ForeignKey("fonti_di_lettura.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    n = Column(Integer, nullable=True)
    ricevuta_il = Column(DateTime, default=datetime.utcnow)
    motivo = Column(String, nullable=False)
    #: La riga com'e' arrivata, in JSON.
    riga = Column(Text, nullable=False)
    formato = Column(Integer, nullable=True)


class MappaDeiCaratteri(Base):
    """
    Dove comincia ogni capitolo di un EPUB nel testo, e quanto e' lungo in
    tutto: una riga per impronta del file (ROADMAP 6.7, D2 del 16/12/2026).

    Prima la conversione rileggeva l'EPUB intero a ogni lotto. La mappa
    dipende solo dal file, quindi l'impronta e' la chiave: un file cambiato
    ha un'impronta nuova e una mappa nuova, e quella vecchia non si usa
    piu'. `versione` e' la versione dell'indice del testo: se l'indice
    cambia, le mappe vecchie si rifanno.
    """
    __tablename__ = "mappe_dei_caratteri"

    impronta = Column(String, primary_key=True)
    versione = Column(Integer, nullable=False, default=1)
    #: JSON: l'inizio di ogni capitolo, in caratteri.
    offsets = Column(Text, nullable=False)
    totale = Column(Integer, nullable=False)
    creata_il = Column(DateTime, default=datetime.utcnow)


class Job(Base):
    """
    Un lavoro in sottofondo, nella coda unica (tappa 1 del piano API,
    sezione 5; il motore sta in services/jobs.py).

    **Da zero.** Il server fa molte cose fuori dalla richiesta: contare le
    pagine di un file appena arrivato, misurarne la qualita', cercare un
    ISBN nelle fonti esterne. Fino alla 1a ogni cosa aveva il suo thread, in
    memoria: invisibile, perso a ogni riavvio, e senza tetto (300 file
    nell'ingest volevano dire 600 thread insieme). Qui ogni lavoro e' una
    riga: si vede, sopravvive al riavvio, e lo eseguono pochi lavoratori per
    corsia (`lane`): `fast` per un libro o una voce sola, `bulk` per le
    biblioteche intere, `network` per le fonti esterne. Un lavoro lungo non
    fa mai aspettare uno breve, perche' non ne occupa i lavoratori.

    Gli stati: `scheduled` (aspetta `run_after`), `queued`, `running`,
    `cancelling`, `succeeded`, `failed`, `cancelled`.
    """
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True)
    kind = Column(String, nullable=False)
    lane = Column(String, nullable=False)
    priority = Column(Integer, nullable=False, default=100)
    trigger_source = Column(String, nullable=False, default="hook")
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    library_id = Column(Integer, ForeignKey("libraries.id", ondelete="CASCADE"), nullable=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=True)
    ingest_id = Column(Integer, ForeignKey("ingested_books.id", ondelete="CASCADE"), nullable=True)
    #: Due lavori con la stessa chiave non girano mai insieme (`book:12`).
    resource_lock = Column(String, nullable=True)
    #: Un lavoro ancora in attesa con la stessa chiave non si raddoppia: si
    #: aggiorna (`run_after`, `payload_json`) e si restituisce quello.
    dedupe_key = Column(String, nullable=True)
    run_after = Column(DateTime, nullable=False, default=datetime.utcnow)
    depends_on_job_id = Column(Integer, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)
    parent_job_id = Column(Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=True)
    status = Column(String, nullable=False, default="queued")
    cancel_requested = Column(Boolean, nullable=False, default=False)
    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=1)
    progress_current = Column(Integer, nullable=True)
    progress_total = Column(Integer, nullable=True)
    progress_message = Column(String, nullable=True)
    payload_json = Column(Text, nullable=False, default="{}")
    result_json = Column(Text, nullable=True)
    error_code = Column(String, nullable=True)
    error_message = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    #: Oltre questo istante la riga si toglie dallo storico (7 giorni per
    #: un hook riuscito, 30 per il resto).
    expires_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("idx_jobs_claim", "lane", "status", "run_after", "priority", "id"),
        Index("idx_jobs_dedupe", "dedupe_key",
              sqlite_where=sql_text("status IN ('scheduled', 'queued')")),
        Index("idx_jobs_lock", "resource_lock", sqlite_where=sql_text("status = 'running'")),
        Index("idx_jobs_book", "book_id", "status"),
        Index("idx_jobs_ingest", "ingest_id", "status"),
        Index("idx_jobs_library", "library_id", "created_at"),
        Index("idx_jobs_expires", "expires_at", sqlite_where=sql_text("expires_at IS NOT NULL")),
    )


class MetadataSearchCache(Base):
    """
    I candidati dei metadati scaricati dalle fonti esterne per un libro, da
    riguardare senza richiederli (decisione D6 del piano API, Q58).

    **Da zero.** «Cerca metadati» chiede titolo e autore del libro a Open
    Library, Google Books e Wikidata: una ricerca lenta (fino a qualche
    secondo) e soggetta ai limiti delle fonti. Prima il risultato si perdeva
    appena chiusa la finestra; ora `POST /api/v1/books/{book_id}/metadata-
    candidates/fetch` lo tiene qui, e `GET .../metadata-candidates` lo
    rilegge: il sito, la CLI e l'MCP possono riesaminare e applicare un
    candidato senza interrogare di nuovo le fonti.

    **Una riga per libro**, l'ultima ricerca. `query_title` e
    `query_author` sono il titolo e l'autore con cui si e' cercato: se il
    libro nel frattempo li ha cambiati, la ricerca successiva non riusa la
    riga ma la rifa'. `result_json` e' la risposta delle fonti com'era
    (`metadata_scraper.cerca_metadati_con_esito`).

    **Scade dopo 30 giorni** (`expires_at`): una riga scaduta non si legge
    piu', e la toglie la manutenzione del giorno (services/metadata_cache.py,
    `prune`). Tabella nuova, nasce da `create_all`: nessuna migrazione.
    """
    __tablename__ = "metadata_search_cache"
    __table_args__ = (UniqueConstraint("book_id"),)

    id = Column(Integer, primary_key=True, index=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    query_title = Column(String, nullable=False, default="")
    query_author = Column(String, nullable=False, default="")
    result_json = Column(Text, nullable=False, default="{}")
    fetched_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False, index=True)


class IngestMetadataChoice(Base):
    """
    La ricerca dei metadati di una voce in ingest, e quello che la persona
    ne ha scelto (piano dei metadati, tappa M5, D7, 22/12/2026).

    **Da zero.** Una voce in ingest non e' ancora un libro: ha titolo,
    autore, descrizione, etichette, lingua, ISBN, data e copertina, ma non
    l'editore, la collana, i contributori ne' gli altri campi dell'edizione
    (M1). Quando la persona applica un candidato alla voce, i campi che la
    voce ha si scrivono subito su di lei; gli altri aspettano qui
    (`chosen_json`, con la fonte di ogni campo in `chosen_sources_json`) e
    vanno sul libro quando la voce si importa
    (services/ingest_metadata.py). La riga se ne va quando la voce si
    importa o si scarta (in cascata). Tabella nuova, nasce da create_all.
    """
    __tablename__ = "ingest_metadata_choices"

    ingest_id = Column(Integer, ForeignKey("ingested_books.id", ondelete="CASCADE"), primary_key=True)
    query_title = Column(String, nullable=False, default="")
    query_author = Column(String, nullable=False, default="")
    query_isbn = Column(String, nullable=False, default="")
    #: La risposta delle fonti, come metadata_search_cache.result_json.
    result_json = Column(Text, nullable=False, default="{}")
    fetched_at = Column(DateTime, nullable=True)
    #: I campi scelti che la voce non puo' tenere, coi nomi di apply-metadata.
    chosen_json = Column(Text, nullable=False, default="{}")
    #: La fonte di ogni campo scelto (anche di quelli scritti sulla voce).
    chosen_sources_json = Column(Text, nullable=False, default="{}")
    chosen_at = Column(DateTime, nullable=True)


class MetadataSourceHealth(Base):
    """
    Come sta una fonte dei metadati (piano dei metadati, tappa M2,
    22/12/2026): una riga per fonte (services/metadata_sources.py).

    `consecutive_failures` conta gli errori, i blocchi e le risposte lente
    di fila; arrivato a FALLIMENTI_PER_LA_PAUSA la fonte si mette in pausa
    da se' fino a `paused_until`, e le ricerche la saltano. Una risposta
    buona azzera il conto. `last_check_*` e' l'ultimo controllo con il caso
    di prova della fonte (un libro noto). Tabella nuova, nasce da
    create_all: nessuna migrazione.
    """
    __tablename__ = "metadata_source_health"

    source = Column(String, primary_key=True)
    consecutive_failures = Column(Integer, nullable=False, default=0)
    paused_until = Column(DateTime, nullable=True)
    last_ok_at = Column(DateTime, nullable=True)
    last_failure_at = Column(DateTime, nullable=True)
    #: found/empty/error/quota/slow/blocked, come nel registro.
    last_failure = Column(String, nullable=True)
    last_check_at = Column(DateTime, nullable=True)
    last_check_ok = Column(Boolean, nullable=True)
    last_check_fields = Column(Integer, nullable=True)


class MetadataSourceCache(Base):
    """
    La risposta di una fonte a una domanda, per non rifarla (tappa M2): una
    riga per fonte e domanda (`query_key`, l'impronta di titolo, autore o
    ISBN: la domanda in chiaro non si tiene). Scade dopo
    metadata_sources.CACHE_GIORNI; la manutenzione del giorno toglie le
    scadute. Solo le risposte vere (trovata o vuota), mai un errore.
    Tabella nuova, nasce da create_all.
    """
    __tablename__ = "metadata_source_cache"
    __table_args__ = (UniqueConstraint("source", "query_key"),)

    id = Column(Integer, primary_key=True)
    source = Column(String, nullable=False)
    query_key = Column(String, nullable=False)
    result_json = Column(Text, nullable=False, default="[]")
    fetched_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)


# Le tabelle del catalogo della 2.0 stanno in un modulo a parte
# (app/catalog/models.py); importarle qui le registra su Base, cosi'
# create_all le conosce come tutte le altre.
from .catalog import models as _catalog_models  # noqa: E402
CATALOG_MODELS = _catalog_models
