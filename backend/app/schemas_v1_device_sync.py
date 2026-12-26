"""
Le forme di `/api/v1/device-sync`: il protocollo del lettore (tappa 4 del
piano API, parte 4.1; sezione 4.12 del piano).

**Da zero.** Un lettore e' un e-reader con KOReader e il plugin di Kolibre.
Il plugin parla col server con il suo token permanente (`kolibre_tok_...`):
manda le note, la posizione di lettura, le pagine contate, le statistiche,
i backup dei file di KOReader, l'inventario della cartella dei libri; chiede
il catalogo, i dizionari, i file di un ripristino. Fino alla 7a le rotte
vecchie (`/api/kolibre/devices/...` e `GET /api/devices/me`) servivano i
plugin fino alla 1.0.14; dalla 1.1.0 il plugin parla solo con queste.

**Che cosa cambiava rispetto alle rotte vecchie: solo la forma.** Chiavi in
inglese e `snake_case` (`righe_aggiunte` -> `rows_added`, `filigrana` ->
`watermark`, `stato` -> `reading_status`...), istanti con la Z (`*_at`),
dimensioni con l'unita' nel nome (`size_bytes`), le collezioni nella busta
`{items, pagination}`, una forma sola per indirizzo dove la vecchia ne aveva
due. I campi finti delle rotte vecchie non ci sono: `orphaned` delle note
(sempre zero), `migrated_highlights` dell'accoppiamento automatico (sempre
zero), `stats` delle statistiche incrementali (sempre nullo), `risincronizza`
(lo dice gia' `status`), `id` di `identify-file` (era `calibre_book_id`
ripetuto).

**Le chiavi dei libri sono quelle nuove** (strada A, api/device_sync_v1_keys.py):
un libro si dice con `book_id` (l'id del libro in Kolibre, `books.id`,
unico in tutte le biblioteche) e `format`, la chiave `"<book_id>:<FORMATO>"`
del manifesto del plugin 1.1.0. `library` resta solo dove sceglie CHE
COSA sfogliare (il catalogo) o DOVE mettere un libro nuovo
(`books/upload`). Una richiesta con le chiavi vecchie (`library` +
`calibre_book_id`) riceve il 409 `key_conversion_required`.

Le richieste: i corpi hanno un modello con `extra="forbid"` al primo livello.
Gli elementi degli elenchi che il plugin legge dai file di KOReader (note,
righe delle statistiche, file dell'inventario...) restano dizionari liberi:
la loro forma la decide KOReader, e il server ne legge le chiavi che
conosce.
"""

from typing import Any, Literal, Optional

from pydantic import Field

from .schemas_v1 import Pagination, _Base, _FromKOReader
from .schemas_v1_devices import InventorySummary


# ── Le richieste ─────────────────────────────────────────────────────────

class BookIdentity(_Base):
    """Il libro come lo dice il lettore: per chiave (`book_id`, piu'
    `format`) oppure per impronta (`hash`)."""
    hash: Optional[str] = None
    book_id: Optional[int] = None
    format: Optional[str] = None


class ProgressPush(BookIdentity):
    """
    La posizione di lettura (alla KOSync): `percentage` fra 0 e 1,
    `progress` la posizione di KOReader (un XPointer). `reading_status` e'
    lo stato dichiarato in KOReader (`reading`, `complete`, `abandoned`; un
    altro valore si ignora), `reading_status_date` il giorno
    (`YYYY-MM-DD`) in cui e' stato dichiarato. `reading_status_seen_at`
    (dal plugin 1.3.1, statistiche A2): l'istante UTC in cui il plugin ha
    visto quello stato, anche senza rete; serve alla storia dei «finito».
    """
    percentage: Optional[float] = None
    progress: Optional[Any] = None
    reading_status: Optional[str] = None
    reading_status_date: Optional[str] = None
    reading_status_seen_at: Optional[str] = None


class PagesPush(_FromKOReader):
    """Le pagine contate sul lettore: `books` e' un elenco di
    `{hash | book_id + format, pages}`."""
    books: list[dict] = Field(default_factory=list)


class BookRemovedRequest(BookIdentity):
    """Il libro che questo lettore non vuole piu' (senza `format`: in tutti
    i formati che ha)."""


class BookDeliveredRequest(_Base):
    """Il libro che il lettore ha scaricato da se' dal catalogo: la chiave
    della copia (`book_id`, `format`), e facoltativi percorso e impronta."""
    book_id: Optional[int] = None
    format: Optional[str] = None
    path: Optional[str] = None
    hash: Optional[str] = None


class ReadingCharsPush(_FromKOReader):
    """
    Le letture misurate in caratteri. `format_version` e' la versione del
    formato delle righe (quella di `reading-chars/state`); `rows` sono
    vettori nell'ordine di `fields`. `fields` e `unreadable_rows` (le righe
    che il lettore non e' riuscito a leggere dal suo file) sono informativi:
    il server non li usa.
    """
    format_version: Optional[int] = None
    rows: list[Any] = Field(default_factory=list)
    fields: Optional[list[str]] = None
    unreadable_rows: Optional[int] = None


class ReadingsPush(_FromKOReader):
    """
    Le righe di lettura dei formati 2 e 3 (statistiche T1; il 3 dal plugin
    1.3.2, dove la pagina non comprende le note): `format` e' 2 o 3,
    `device_time` l'ora del lettore in epoch (il server ne annota lo
    scarto, non corregge niente), `rows` le righe, una per oggetto. Le
    righe non hanno un modello qui di proposito: una riga storta non fa
    cadere l'invio, si rifiuta da sola e si conserva col motivo, cosi' il
    lettore la puo' cancellare. I campi di una riga sono in
    docs/api/device-sync.md, «Reading rows».
    """
    format: Optional[int] = None
    device_time: Optional[int] = None
    rows: list[Any] = Field(default_factory=list)


class HighlightsPush(_FromKOReader):
    """Le note lette dai file `.sdr` di KOReader: ogni elemento ha
    `{hash, book_id, format, text, comment, chapter, page, pos0, pos1,
    color, path, datetime, datetime_utc}` (le chiavi di KOReader, piu' la
    chiave della copia). La funzione di services/operations che le riceve
    le chiama `annotations`, come la rotta vecchia fino alla 7a."""
    highlights: list[dict] = Field(default_factory=list)


class AutoPairRequest(_Base):
    """Un file del lettore riconosciuto per contenuto (`identify-file`):
    da ora la sua impronta porta a quel libro."""
    local_path: Optional[str] = None
    file_hash: Optional[str] = None
    book_id: Optional[int] = None
    format: Optional[str] = None


class StatsTotals(_Base):
    """Quante righe e quanta durata (secondi) ha TUTTA la tabella
    `page_stat_data` del lettore, dopo le righe nuove."""
    rows: Optional[int] = None
    duration_sum: Optional[int] = None


class StatsPush(_FromKOReader):
    """Le righe nuove di `page_stat_data` di KOReader (`[id_book, page,
    start_time, duration, total_pages]`), i libri a cui si riferiscono
    (le colonne della tabella `book` di KOReader) e i totali della tabella
    intera, per il controllo dei buchi."""
    books: list[Any] = Field(default_factory=list)
    rows: list[Any] = Field(default_factory=list)
    totals: StatsTotals = Field(default_factory=StatsTotals)


class RestoreRequestCreate(_Base):
    source_device_id: int


class RestoreRequestComplete(_FromKOReader):
    """I file che il lettore ha scritto davvero."""
    files_applied: list[str] = Field(default_factory=list)


class InventoryPush(_FromKOReader):
    """La fotografia della cartella dei libri: ogni elemento ha `{path,
    hash, format, size, percent_finished, status, status_modified,
    annotations, pages, last_xpointer}`."""
    files: list[dict] = Field(default_factory=list)


class DictionaryAck(_Base):
    """Il dizionario e' arrivato intero sul lettore."""
    language: Optional[str] = None


class ScanUnmatchedRequest(_FromKOReader):
    """Tutti i file della cartella dei libri che il lettore non sa a che
    libro portano: `{hash, format, path}`, piu' quello che il plugin vuole
    vedersi rimandare indietro intatto in `unmatched`."""
    items: list[dict] = Field(default_factory=list)


#: Quanti nomi d'autore in una richiesta di `authors/resolve`: le cartelle
#: d'autore di un lettore sono qualche centinaio; il plugin manda a pezzi.
AUTHORS_RESOLVE_MAX = 2000


class AuthorsResolveRequest(_Base):
    """I nomi degli autori di cui il lettore vuole l'id (i nomi delle sue
    cartelle d'autore)."""
    names: list[str] = Field(min_length=1, max_length=AUTHORS_RESOLVE_MAX)


# ── Le risposte ──────────────────────────────────────────────────────────

class Ok(_Base):
    """Fatto, e non c'e' altro da dire."""
    status: Literal["ok"]


class DeviceSelf(_Base):
    """Il lettore che chiede, come lo vede il server: serve al «ci sei?»
    del plugin. Il token non c'e': il server ne tiene solo l'impronta."""
    id: int
    name: str
    model: str
    hardware_id: Optional[str]
    is_default: bool
    last_sync_at: Optional[str]
    last_backup_at: Optional[str]
    last_seen_at: Optional[str]
    plugin_version: Optional[str]
    delete_policy: str
    write_folder_cover: bool
    storage_used_bytes: Optional[int]
    storage_total_bytes: Optional[int]
    storage_available_bytes: Optional[int]


class DeviceLibrary(_Base):
    """Una biblioteca che chi possiede il lettore vede. `library` e' la
    cartella, quella da mettere nelle richieste; `can_edit` dice se ci si
    possono aggiungere libri."""
    name: str
    library: str
    can_edit: bool


class DeviceLibraryPage(_Base):
    items: list[DeviceLibrary]
    pagination: Pagination


class SiblingDevice(_Base):
    """Un altro lettore della stessa persona (per scegliere da quale
    ripristinare)."""
    id: int
    name: str
    model: str


class SiblingDevicePage(_Base):
    items: list[SiblingDevice]
    pagination: Pagination


class ServerCapabilities(_Base):
    server_version: str
    capabilities: list[str]


class PagesReceived(_Base):
    """`unresolved` conta anche i libri che il server non gestisce su
    questo lettore: non ha dove scrivere il numero."""
    updated: int
    unresolved: int


class BookRemoved(_Base):
    status: Literal["ok"]
    #: Le copie (righe di `device_books`) tolte.
    removed: int


class BookDelivered(_Base):
    status: Literal["ok"]
    #: La copia nata o ritrovata (la riga di `device_books`).
    copy_id: int


class ReadingProgress(_Base):
    """
    Dove e' arrivata la lettura di questo libro, per chi possiede il
    lettore. Senza nessuna posizione salvata tutto e' nullo. Una posizione
    che viene da un altro lettore (`is_own_device` falso) si propone, non si
    applica.
    """
    percentage: Optional[float]
    progress: Optional[str]
    device_name: Optional[str]
    updated_at: Optional[str]
    is_own_device: Optional[bool]
    reading_status: Optional[str]
    #: Solo il giorno, `YYYY-MM-DD`.
    reading_status_date: Optional[str]


class ReadingCharsState(_Base):
    """Da quale istante (epoch) mandare le letture in caratteri: l'ultimo
    noto meno un giorno di sovrapposizione, 0 su un deposito vuoto."""
    since: int
    rows: int
    format_version: int


class ReadingsState(_Base):
    """Da quale numero ripartire: `last_n` e' l'ultimo numero di riga
    confermato per questo lettore (0 se nessuno). Un lettore senza un
    contatore suo, appena installato o azzerato, riparte da `last_n + 1`."""
    format: int
    last_n: int
    server_time: int


class RejectedReadingRow(_Base):
    """Una riga rifiutata e conservata: `n` (vuoto se la riga non ne aveva
    uno valido) e il motivo, un codice inglese (`unknown_type`,
    `negative_duration`, `unknown_book`, `missing_n`, ...)."""
    n: Optional[int]
    reason: str


class ReadingsReceived(_Base):
    """
    `confirmed_up_to` e' il piu' grande N tale che ogni riga fino a N e'
    stata presa, o rifiutata e conservata: il lettore cancella fino li'.
    Una riga mancante ferma la conferma, e il lettore la rimanda. Un `n`
    gia' confermato e' un doppione (`duplicates`), non un rifiuto.
    `reason` c'e' solo quando l'invio intero e' rifiutato
    (`unknown_format: ...`, `rows_not_a_list`, `too_many_rows`): allora
    non si prende niente e la conferma resta quella di prima.
    """
    confirmed_up_to: int
    added: int
    duplicates: int
    rejected: list[RejectedReadingRow]
    server_time: int
    reason: Optional[str]


class ReadingCharsReceived(_Base):
    """
    `watermark` e' l'ultimo istante (epoch) che il server **ha**: il lettore
    pota solo quello che sta sotto. `reason` c'e' solo quando l'invio e'
    stato rifiutato in blocco (`unknown_format_version: ...`,
    `rows_not_a_list`); allora `rows_total` e' nullo.
    """
    status: Literal["ok"]
    rows_added: int
    duplicates: int
    rejected: int
    watermark: int
    rows_total: Optional[int]
    reason: Optional[str]


class HighlightsReceived(_Base):
    """
    Cos'e' successo alle note mandate. Le note di un file che Kolibre non
    riconosce restano sul lettore: le conta `not_collected`, e `orphan_paths`
    dice da quali file (il plugin prova a riconoscerli per contenuto).
    `unresolved` sono quelle senza percorso o di un libro eliminato,
    `kept_deleted` quelle che il sito ha cancellato e restano cancellate.
    """
    status: Literal["ok"]
    created: int
    updated: int
    unresolved: int
    not_collected: int
    kept_deleted: int
    orphan_paths: list[str]


class CatalogSectionEntry(_Base):
    """Un autore, una serie o un'etichetta, e quanti libri lo portano."""
    name: str
    count: int


class CatalogSectionPage(_Base):
    items: list[CatalogSectionEntry]
    pagination: Pagination
    #: L'epoca degli id dei libri (services/device_moves.IDS_EPOCH).
    ids_epoch: str


class CatalogBook(_Base):
    """Un libro come lo vede il lettore che sfoglia il catalogo."""
    book_id: int
    title: str
    author: Optional[str]
    #: L'id dell'autore il cui nome e' esattamente `author` (per la foto
    #: della cartella, `/api/v1/authors/{author_id}/photo/thumbnail`); null
    #: se il libro ha piu' autori («A & B») o nessuno.
    author_id: Optional[int]
    formats: list[str]
    series: Optional[str]
    series_index: Optional[float]
    tags: list[str]
    rating: Optional[float]
    #: Solo il giorno, `YYYY-MM-DD`.
    pub_date: Optional[str]
    has_cover: bool
    size_bytes: Optional[int]
    #: Le pagine stimate dal server.
    server_pages: Optional[int]


class CatalogPage(_Base):
    items: list[CatalogBook]
    pagination: Pagination
    ids_epoch: str


class DiscoverBooks(_Base):
    """«Da scoprire»: libri che su questo lettore non ci sono."""
    items: list[CatalogBook]
    ids_epoch: str


class BackupFileState(_Base):
    filename: str
    size_bytes: int
    #: MD5 **intero** del file (non quello parziale dei libri).
    hash: str


class BackupState(_Base):
    """I file di backup che il server ha gia' per questo lettore."""
    items: list[BackupFileState]
    pagination: Pagination


class VocabularySummary(_Base):
    words_added: int
    words_updated: int


class BackupReceived(_Base):
    """Il file e' arrivato. Il riassunto c'e' solo per
    `vocabulary_builder.sqlite3`. (Fino ad A7j, 26/12/2026, c'era anche
    `stats`, quello delle sessioni nate da `statistics.sqlite3`: il plugin
    non l'ha mai letto.)"""
    status: Literal["ok"]
    size_bytes: int
    vocabulary: Optional[VocabularySummary]


class StatsState(_Base):
    """Da dove ripartire con le statistiche (`since`, epoch), e i due conti
    del deposito del server con cui il lettore controlla che non ci siano
    buchi."""
    available: bool
    since: int
    rows: int
    duration_sum: int


class StatsReceived(_Base):
    """
    `status: "ok"`: le righe sono entrate. `status: "resync"`: il conto non
    torna, serve il file intero (`reason` dice perche'), e `rows_added` e' 0.
    """
    status: Literal["ok", "resync"]
    rows_added: int
    reason: Optional[str]


class RestoreRequestCreated(_Base):
    status: Literal["ok"]
    id: int


class DiagnosticReceived(_Base):
    """Il nome lo sceglie il server."""
    filename: str
    size_bytes: int


class InventoryReceived(_Base):
    status: Literal["ok"]
    summary: InventorySummary


class DictionaryFile(_Base):
    name: str
    size_bytes: int
    sha256: str


class DictionaryManifest(_Base):
    language: str
    display_name: str
    files: list[DictionaryFile]


class ScanCandidate(_Base):
    book_id: int
    title: Optional[str]
    author: Optional[str]
    #: L'id dell'autore il cui nome e' esattamente `author` (per la foto
    #: della cartella, `/api/v1/authors/{author_id}/photo/thumbnail`); null
    #: se il libro ha piu' autori («A & B») o nessuno.
    author_id: Optional[int]


class ScanMatched(_Base):
    hash: str
    path: Optional[str]
    format: Optional[str]
    candidates: list[ScanCandidate]


class ScanIgnored(_Base):
    """Il file di un libro eliminato o nel cestino: non si propone."""
    hash: str
    path: Optional[str]
    format: Optional[str]
    reason: Literal["deleted_from_library", "in_trash"]
    title: Optional[str]


class ScanResult(_Base):
    """`unmatched` sono le voci mandate dal lettore, rimandate intatte."""
    matched: list[ScanMatched]
    unmatched: list[dict]
    ignored: list[ScanIgnored]


class FileIdentification(_Base):
    """
    Il file e' stato riconosciuto per contenuto (`matched` vero, e i campi
    del libro), oppure no (`matched` falso e `reason`:
    `unsupported_format`, `extraction_failed`, `no_match`).
    """
    matched: bool
    reason: Optional[Literal["unsupported_format", "extraction_failed", "no_match"]]
    book_id: Optional[int]
    title: Optional[str]
    author: Optional[str]
    #: L'id dell'autore il cui nome e' esattamente `author` (per la foto
    #: della cartella, `/api/v1/authors/{author_id}/photo/thumbnail`); null
    #: se il libro ha piu' autori («A & B») o nessuno.
    author_id: Optional[int]
    formats: list[str]


class DeviceBookUploaded(_Base):
    """
    Il file del lettore e' questo libro, ed e' accoppiato al lettore.
    `already_present` vero: lo stesso file era gia' in una biblioteca
    visibile, e non si e' importato niente.
    """
    status: Literal["ok"]
    book_id: int
    format: str
    title: Optional[str]
    author: Optional[str]
    #: L'id dell'autore il cui nome e' esattamente `author` (per la foto
    #: della cartella, `/api/v1/authors/{author_id}/photo/thumbnail`); null
    #: se il libro ha piu' autori («A & B») o nessuno.
    author_id: Optional[int]
    hash: Optional[str]
    already_present: bool


class AuthorResolved(_Base):
    """Un nome e il suo autore: `author_id` null se il nome non e' di
    nessun autore che chi possiede il lettore vede."""
    name: str
    author_id: Optional[int]


class AuthorsResolved(_Base):
    """Un elemento per ogni nome distinto della richiesta, nel suo ordine.

    **Solo `{items}`, senza `pagination`, di proposito** (pm, 12/12/2026):
    e' la risposta a una domanda (questi nomi, quali id?), non una
    collezione da sfogliare; la sua misura la decide chi chiede (al piu'
    2000 nomi)."""
    items: list[AuthorResolved]
