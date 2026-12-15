"""
Le forme di `/api/v1/devices`: i lettori visti dal sito (tappa 3 del piano
API, gruppo 3, parte 3c; sezione 4.11 del piano).

**Da zero.** Un lettore e' un e-reader con KOReader e il plugin di Kolibre.
La persona che lo possiede lo registra dal sito (e riceve una volta sola il
token da copiare nel plugin), poi da qui decide quali libri mandargli e
quali togliergli, guarda le copie che ha a bordo, i suoi backup, i registri
di diagnostica, l'inventario della cartella dei libri, e mette in coda i
dizionari. Il lettore legge queste decisioni alla sincronizzazione
successiva: qui si scrive solo cosa dovra' fare.

Fino alla 7a le rotte vecchie (`/api/devices/...`) rispondevano con chiavi in parte
italiane (`dizionari_richiesti`, `patches_riportate`, `aggiornato_il`,
`parole_tolte`...) e con istanti senza fuso. Qui ci sono le stesse
informazioni con i nomi della nuova API: chiavi in inglese e `snake_case`,
istanti con la Z (`*_at`), elenchi nella busta `{items, pagination}`, byte
con l'unita' nel nome. Ogni modello eredita `_Base` (`extra="forbid"`).

Il glossario: una **copia** (`copy`) e' una riga di `device_books`, cioe'
un libro in un formato su un lettore (o in viaggio verso di lui, o in
attesa di lasciarlo); il suo `id` e' quello che va in
`/copies/{copy_id}`.
"""

from typing import Literal, Optional

from pydantic import Field

from .schemas_v1 import Pagination, _Base

#: La regola delle rimozioni sul lettore: `ask` chiede alla persona sul
#: lettore, `auto` toglie senza chiedere, `never` non toglie (tranne le
#: rimozioni forzate di un libro eliminato).
DeletePolicy = Literal["ask", "auto", "never"]

#: Lo stato di una copia. `status` dice cosa il server **vuole**, non cosa
#: c'e': `pending_send` «da mandare», `send_failed` «l'invio non e'
#: riuscito», `synced` «a bordo», `pending_delete` «da togliere»,
#: `delete_declined` «il lettore ha detto no», `removed_by_device` «tolta
#: sul lettore» (aspetta che la persona ne prenda atto), `pending_move` «a
#: bordo, cambia nome».
CopyStatus = Literal["synced", "pending_send", "send_failed", "pending_delete",
                     "delete_declined", "removed_by_device", "pending_move"]


# ── Le richieste ─────────────────────────────────────────────────────────

class DeviceCreate(_Base):
    """`POST /api/v1/devices`: il nome e il modello che la persona sceglie,
    e un identificativo dell'hardware facoltativo."""
    name: str = Field(min_length=1)
    model: str
    hardware_id: Optional[str] = None


class DeviceUpdate(_Base):
    """`PATCH /api/v1/devices/{device_id}`: solo i campi mandati cambiano
    (un campo a `null` vale come non mandato: la regola della rotta
    vecchia, tenuta dopo la 7a)."""
    name: Optional[str] = None
    model: Optional[str] = None
    write_folder_cover: Optional[bool] = None
    delete_policy: Optional[DeletePolicy] = None


class QueueRequest(_Base):
    """
    `POST /api/v1/devices/{device_id}/queue`: un libro da mandare
    (`send`) o da togliere (`remove`). `format` e' facoltativo: per l'invio
    si sceglie il primo formato del libro, per la rimozione valgono tutte
    le copie di quel libro sul lettore.
    """
    book_id: int = Field(gt=0)
    action: Literal["send", "remove"]
    format: Optional[str] = None


class BulkQueueBook(_Base):
    book_id: int = Field(gt=0)
    format: Optional[str] = None


class BulkQueueRequest(_Base):
    """`POST /api/v1/devices/{device_id}/queue/bulk`: l'invio di piu' libri.
    Partono solo quelli che sul lettore mancano; gli altri tornano in
    `skipped` col motivo."""
    action: Literal["send"]
    books: list[BulkQueueBook] = Field(min_length=1)


class CopyPairRequest(_Base):
    """`POST .../copies/{copy_id}/pair`: il libro giusto per questa copia
    (`format` facoltativo: di difetto quello della copia)."""
    book_id: int = Field(gt=0)
    format: Optional[str] = None


class RestoreConfirmRequest(_Base):
    """La richiesta da confermare, col suo id: una richiesta gia'
    sostituita da una piu' recente non si conferma per sbaglio."""
    request_id: int


class DictionaryQueueRequest(_Base):
    """Il codice di lingua del dizionario da mandare (`it`, `en`...)."""
    language: str = Field(min_length=1)


# ── Le risposte ──────────────────────────────────────────────────────────

class DevicePatch(_Base):
    """
    Una userpatch di KOReader che il server ha, con lo stato su quel lettore:
    `up_to_date` (c'e', identica), `outdated` (c'e', un'altra versione),
    `missing` (non c'e').
    """
    file: str
    name: str
    description: str
    version: str
    status: Literal["up_to_date", "outdated", "missing"]


class RestoreRequest(_Base):
    """
    «Rimetti su questo lettore il backup di quell'altro». Nasce dal lettore,
    la conferma la persona dal sito (`pending_admin` → `confirmed_admin`), e
    la chiude il lettore quando ha copiato i file.
    """
    id: int
    source_device_id: int
    #: Nullo se il lettore di partenza e' stato cancellato nel frattempo.
    source_device_name: Optional[str]
    status: Literal["pending_admin", "confirmed_admin"]
    requested_at: Optional[str]
    confirmed_at: Optional[str]


class DeviceCopy(_Base):
    """
    Una copia: un libro in un formato su un lettore. Titolo, autore,
    avanzamento e note sono quelli della biblioteca e di chi possiede il
    lettore. `book_id` e' nullo quando il libro e' stato eliminato e la
    copia aspetta di lasciare il lettore; `device_key` e' il nome che la
    copia ha sul lettore (`biblioteca:numero:FORMATO`) quando non e' quello
    giusto.
    """
    id: int
    book_id: Optional[int]
    library_slug: Optional[str]
    format: str
    device_key: Optional[str]
    title: Optional[str]
    author: Optional[str]
    cover_url: Optional[str]
    #: `true` quando non c'e' nessuna impronta forzata da segnalare.
    hash_verified: bool
    status: CopyStatus
    created_at: Optional[str]
    #: Contate sul lettore; nulle con un plugin che non le riporta.
    device_pages: Optional[int]
    device_path: Optional[str]
    #: `server` se l'invio l'ha chiesto il sito, `device` se il libro l'ha
    #: preso il lettore dal catalogo di bordo.
    requested_by: Optional[str]
    last_error: Optional[str]
    #: Percentuale intera di chi possiede il lettore.
    progress_percent: int
    highlights_count: int


class Device(_Base):
    """
    Un lettore come lo vede la persona che lo possiede. **Il token non
    c'e'**: si vede una volta sola, alla registrazione.

    `patches` e' vuota quando il lettore non le ha riportate:
    `patches_reported` distingue «non lo ha detto» da «nessuna patch». I tre
    `storage_*_bytes` sono nulli con un plugin che non li misura (nullo non
    e' zero). `queued_dictionaries` e' una coda: si svuota quando i
    dizionari arrivano.
    """
    id: int
    name: str
    model: str
    hardware_id: Optional[str]
    is_default: bool
    last_sync_at: Optional[str]
    last_backup_at: Optional[str]
    last_seen_at: Optional[str]
    plugin_version: Optional[str]
    delete_policy: DeletePolicy
    write_folder_cover: bool
    patches: list[DevicePatch]
    patches_reported: bool
    queued_dictionaries: list[str]
    storage_used_bytes: Optional[int]
    storage_total_bytes: Optional[int]
    storage_available_bytes: Optional[int]
    backup_file_count: int
    pending_restore_request: Optional[RestoreRequest]
    #: Uguale per tutti i lettori: un dato da mostrare, non una preferenza.
    supported_formats: list[str]
    copies: list[DeviceCopy]


class DevicePage(_Base):
    items: list[Device]
    pagination: Pagination


class DeviceRegistered(Device):
    """Il lettore appena registrato, **e questa e' l'unica volta che si vede
    il suo token** (`kolibre_tok_...`): il server ne conserva l'impronta."""
    device_token: str


class DeviceDeleted(_Base):
    """Il lettore e' cancellato, con le sue copie, il suo storico e i suoi
    backup."""
    device_id: int
    name: str


class QueueResult(_Base):
    """
    L'esito di `queue`: le copie di quel libro sul lettore **dopo** la
    modifica. Vuota se si e' tolto un libro che non era ancora partito (la
    rimozione annulla l'invio).
    """
    device_id: int
    book_id: int
    action: Literal["send", "remove"]
    copies: list[DeviceCopy]


class QueuedBook(_Base):
    book_id: int
    format: str


class SkippedBook(_Base):
    """
    Un libro che l'invio multiplo NON ha accodato, e perche':
    `already_on_device`, `removal_pending` (e' ancora a bordo, in attesa di
    essere tolto), `already_queued`, `no_format` (il libro non ha formati),
    `not_found` (il libro non c'e', o e' di una biblioteca che la persona
    non legge).
    """
    book_id: int
    reason: Literal["already_on_device", "removal_pending", "already_queued", "no_format", "not_found"]


class BulkQueueResult(_Base):
    """Le due liste insieme coprono tutti i libri chiesti."""
    device_id: int
    queued: list[QueuedBook]
    skipped: list[SkippedBook]


class VocabularyForgotten(_Base):
    """
    Le parole del vocabolario di quel lettore buttate, e se anche la copia
    del file di KOReader conservata fra i backup e' andata via:
    `snapshot_removed` falso vuol dire che al prossimo giro sui backup le
    parole tornano.
    """
    device_id: int
    words_removed: int
    snapshot_removed: bool


class SyncSession(_Base):
    """
    Una sessione di sincronizzazione. `outcome` passa da `open` a uno dei
    quattro finali; `abandoned` lo scrive il server per una sessione che
    nessuno ha chiuso.
    """
    id: int
    session_id: str
    started_at: Optional[str]
    finished_at: Optional[str]
    outcome: Literal["open", "ok", "partial", "error", "abandoned"]
    plugin_version: Optional[str]
    #: Testo libero del plugin: `manual`, `auto_open`, `auto_resume`...
    trigger: Optional[str]
    books_reported: int
    downloads_requested: int
    downloads_ok: int
    downloads_failed: int
    deletes_requested: int
    deletes_done: int
    deletes_declined: int
    removed_by_device: int
    pages_reported: int
    #: JSON scritto dal plugin, come testo: il server non lo interpreta.
    detail_json: Optional[str]


class SyncSessionPage(_Base):
    items: list[SyncSession]
    pagination: Pagination


class CopyRemovalAcknowledged(_Base):
    """La copia tolta sul lettore e' stata archiviata: la riga non c'e' piu'."""
    device_id: int
    copy_id: int


class CopyPendingCancelled(_Base):
    """
    L'azione in attesa annullata. Un invio non ancora partito sparisce
    (`device_copy` nullo); una rimozione torna `synced`.
    """
    device_id: int
    copy_id: int
    device_copy: Optional[DeviceCopy]


class CopyPaired(_Base):
    """La copia ora indica il libro scelto. Se il lettore aveva gia' una
    copia di quel libro in quel formato, la copia vecchia si fonde in
    quella, e `device_copy` e' quella."""
    device_id: int
    device_copy: DeviceCopy
    #: Le note passate dal libro di prima a quello scelto: un conteggio vero,
    #: come nella rotta vecchia del sito fino alla 7a.
    migrated_highlights: int


class DeviceFile(_Base):
    """Un file conservato sul server per un lettore (un backup, un registro
    di diagnostica)."""
    filename: str
    size_bytes: int
    modified_at: str


class DeviceFilePage(_Base):
    items: list[DeviceFile]
    pagination: Pagination


class RestoreRequestConfirmed(_Base):
    device_id: int
    restore_request: RestoreRequest


class RestoreRequestCancelled(_Base):
    device_id: int
    #: La richiesta annullata (al massimo una e' aperta per lettore).
    restore_request_id: int


class DictionaryQueue(_Base):
    """La coda dei dizionari del lettore **dopo** la modifica."""
    device_id: int
    queued_dictionaries: list[str]


# ── L'inventario ─────────────────────────────────────────────────────────

class InventoryFile(_Base):
    """
    Un file della cartella dei libri del lettore, con quello che il suo
    «sidecar» di KOReader dice della lettura (nulli per un file mai
    aperto).
    """
    local_path: str
    format: str
    #: L'impronta parziale di KOReader; nulla se il lettore non e' riuscito
    #: a calcolarla.
    file_hash: Optional[str]
    size_bytes: Optional[int]
    #: Frazione fra 0 e 1.
    percent_finished: Optional[float]
    #: `reading`, `complete`, `abandoned`.
    reading_status: Optional[str]
    #: Il giorno in cui la persona ha cambiato lo stato, com'e' scritto nel
    #: sidecar.
    status_modified: Optional[str]
    highlights_count: Optional[int]
    pages: Optional[int]
    last_position: Optional[str]
    seen_at: Optional[str]
    #: Vero se l'impronta e' quella viva del server: il file e' identico a
    #: quello che il server ha adesso (la prova piu' forte per scegliere la
    #: copia da tenere).
    live_fingerprint: bool


class ReadingValue(_Base):
    """Quanto «vale» una copia quando si sceglie quale tenere, nell'ordine
    in cui i criteri contano."""
    live_fingerprint: bool
    highlights_count: int
    percent_finished: float
    size_bytes: int


class InventoryDuplicate(_Base):
    """Lo stesso libro in piu' file, con la copia da tenere gia' scelta."""
    library_slug: str
    book_id: int
    format: str
    keep: InventoryFile
    #: Mai vuota.
    discard: list[InventoryFile]
    kept_reading: ReadingValue
    discarded_reading: ReadingValue


class InventoryToReview(_Base):
    """Piu' file ricondotti allo stesso libro, ma almeno uno non sembra quel
    libro: una domanda, non una proposta."""
    library_slug: str
    book_id: int
    format: str
    files: list[InventoryFile]
    #: I percorsi il cui nome non corrisponde ai titoli del libro.
    suspicious_paths: list[str]


class InventorySummary(_Base):
    files_read: int
    recognized: int
    books_in_multiple_copies: int
    #: Le copie che si toglierebbero tenendone una per libro.
    extra_copies: int
    #: Non riconosciuti: **non sono candidati alla cancellazione**.
    unknown: int
    #: Gli sconosciuti con note, da salvare prima di toccare niente.
    to_save: int
    to_review: int


class UnconvertedCopy(_Base):
    """
    Una copia che il lettore non ha potuto convertire alle chiavi v1 (plugin
    1.1.0): sul lettore c'e' ancora, col nome vecchio, e il plugin non la
    tocca. Solo da mostrare: il server non decide niente da queste righe.
    """
    #: La chiave vecchia com'era nel manifesto (`"<biblioteca>:<numero>:<FORMATO>"`).
    old_key: str
    #: Il motivo secondo il server: `unknown_book` (non sa a che libro
    #: porta), `not_visible` (il libro sta in una biblioteca che chi possiede
    #: il lettore non legge), `duplicate_target` (un'altra copia ha preso la
    #: stessa chiave nuova).
    reason: Literal["unknown_book", "not_visible", "duplicate_target"]
    #: Percorso e impronta come li ha raccontati il lettore: informativi.
    path: Optional[str]
    file_hash: Optional[str]
    #: Il libro, solo se il server lo trova E chi possiede il lettore lo
    #: vede; altrimenti nulli tutti e due.
    book_id: Optional[int]
    book_title: Optional[str]
    first_seen_at: Optional[str]
    last_seen_at: Optional[str]


class DeviceInventory(_Base):
    """
    L'inventario della cartella dei libri del lettore, confrontato adesso
    con quello che il server sa. Su un lettore che non l'ha mai mandato:
    tutto a zero e `updated_at` nullo.
    """
    updated_at: Optional[str]
    summary: InventorySummary
    duplicates: list[InventoryDuplicate]
    to_review: list[InventoryToReview]
    unknown: list[InventoryFile]
    to_save: list[InventoryFile]
    #: Le copie che il lettore non ha potuto convertire alle chiavi v1
    #: (vuoto finche' un plugin 1.1.0 non le ha mandate).
    unconverted_copies: list[UnconvertedCopy]
