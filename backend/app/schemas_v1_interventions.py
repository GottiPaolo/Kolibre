"""
Le forme delle richieste e delle risposte di `/api/v1/interventions`
(tappa 3 del piano API, parte 3c, sezione 4.10): la pagina Interventi.

**Da zero.** La pagina Interventi del sito raccoglie le cose che aspettano
una decisione di una persona: i libri che risultano letti e non sono
spuntati, i possibili doppioni di una biblioteca, le copie rimaste sui
lettori di libri che non ci sono piu', le biblioteche con un nome riservato,
il legame fra le impronte dei file e i lettori, i conflitti fra il file del
server e la copia su un lettore. Fino alla 7a le rotte vecchie
(`/api/kolibre/interventions/...`) rispondevano con chiavi in parte italiane
(`gruppi`, `coppie`, `righe`, `da_ricalcolare`...); qui le stesse cose hanno
nomi inglesi in `snake_case`, gli istanti in UTC con la «Z» e gli elenchi
nella busta `{items, pagination}`.

Ogni modello eredita `_Base` (`extra="forbid"`): una chiave in piu' nella
risposta e' un errore che la prova della forma vede.
"""

from typing import Literal, Optional, Union

from pydantic import Field

from .schemas_v1 import Pagination, _Base


# ── Proposte di lettura ──────────────────────────────────────────────────

class CoverageReason(_Base):
    """«Questo libro l'hai attraversato quasi tutto»: una deduzione dalle
    sessioni di lettura. `coverage` e' la frazione letta, da 0 a 1."""
    kind: Literal["coverage"]
    coverage: float


class ColumnReason(_Base):
    """«In una tua colonna c'e' scritto che l'hai letto»: una decisione
    gia' presa a mano. `column` e' l'etichetta senza il `#`, `value` il
    valore come testo."""
    kind: Literal["column"]
    column: str
    value: str


class ReadSuggestion(_Base):
    """Un libro che risulta letto e non e' spuntato come letto da chi
    chiede. I libri con un motivo `column` vengono per primi."""
    book_id: int
    title: str
    author: str
    reasons: list[Union[CoverageReason, ColumnReason]]


class ReadSuggestionPage(_Base):
    """Le proposte di lettura di una biblioteca. `already_marked_count`:
    quanti libri della biblioteca chi chiede ha gia' segnato come letti."""
    library_slug: str
    items: list[ReadSuggestion]
    pagination: Pagination
    already_marked_count: int


class BookIdRequest(_Base):
    book_id: int


class ReadSuggestionRejected(_Base):
    """Il libro non verra' piu' proposto a chi chiede (non e' segnato come
    letto: e' solo tolto dalle proposte)."""
    book_id: int


class ReadSuggestionRestored(_Base):
    """`restored`: quante proposte rifiutate sono tornate (0 o 1)."""
    book_id: int
    restored: int


# ── Doppioni ─────────────────────────────────────────────────────────────

class LibraryRequest(_Base):
    """Il corpo dei comandi su una biblioteca intera."""
    library_slug: str


class DuplicateMember(_Base):
    """
    Un libro di un gruppo di possibili doppioni. Solo gli EPUB si sanno
    misurare: per gli altri formati `quality_score`, `quality_dimensions`,
    `readable` e `is_ready` sono nulli («non lo so», non zero).
    """
    library_slug: str
    book_id: int
    title: Optional[str]
    author: Optional[str]
    formats: list[str]
    size_bytes: int
    added_at: Optional[str]
    #: Il formato su cui si e' misurato: il preferito fra quelli del libro.
    main_format: Optional[str]
    #: Lo SHA-256 intero del file principale.
    sha256: Optional[str]
    quality_score: Optional[int]
    #: Il punteggio, da 0 a 100, di ogni dimensione della misura.
    quality_dimensions: Optional[dict[str, int]]
    readable: Optional[bool]
    is_ready: Optional[bool]


class DuplicateActions(_Base):
    """
    Che cosa si puo' fare sul gruppo. `automatic` e' vero solo per i file
    identici byte per byte (`suggestion` `identical_files`);
    `better_quality` e' un suggerimento da confermare. `held_back_book_ids`
    sono i libri che si sarebbero scartati e non si propongono, perche'
    hanno note o sessioni di lettura.
    """
    automatic: bool
    suggestion: Optional[Literal["identical_files", "better_quality"]]
    keep_book_id: Optional[int]
    discard_book_ids: list[int]
    held_back_book_ids: list[int]


class DuplicateGroup(_Base):
    """
    Un gruppo di libri della stessa biblioteca che potrebbero essere lo
    stesso. `match`: `exact_file` (lo stesso file in due libri, un doppione
    certo) o `similar_metadata` (titolo e autore affini, un indizio); nullo
    in una ricerca conservata prima della 2.0. `group_key` si rimanda con
    «sono diversi» per togliere subito il gruppo dalla ricerca conservata.
    """
    group_key: str
    title: Optional[str]
    author: Optional[str]
    match: Optional[Literal["exact_file", "similar_metadata"]]
    exact_file_formats: list[str]
    members: list[DuplicateMember]
    #: I sottoinsiemi di membri con lo stesso file (gli id dei libri).
    identical_book_ids: list[list[int]]
    best_book_id: Optional[int]
    actions: DuplicateActions


class DuplicateScan(_Base):
    """
    L'ultima ricerca dei doppioni di una biblioteca, conservata. `scanned_at`
    e' nullo e `never_scanned` vero se non e' mai stata fatta. I gruppi sono
    al piu' 200: `not_shown` dice quanti ne sono rimasti fuori.
    `active_job_id` e' la ricerca in coda o in corso, se c'e'.
    """
    library_slug: str
    never_scanned: bool
    scanned_at: Optional[str]
    total_groups: int
    not_shown: int
    groups: list[DuplicateGroup]
    active_job_id: Optional[int]


class BookPair(_Base):
    book_a: int
    book_b: int


class DistinctPairsRequest(_Base):
    """«Questi non sono lo stesso libro.» `group_key` (facoltativa) toglie
    subito il gruppo dalla ricerca conservata della biblioteca."""
    library_slug: str
    pairs: list[BookPair] = Field(min_length=1)
    group_key: Optional[str] = None


class DistinctPairsRecorded(_Base):
    recorded: int


class DistinctPairSide(_Base):
    """Uno dei due libri di una coppia. `title` e `author` sono nulli se il
    libro non si e' potuto leggere."""
    library_slug: Optional[str]
    library_name: Optional[str]
    book_id: int
    title: Optional[str]
    author: Optional[str]


class DistinctPair(_Base):
    pair_id: int
    book_a: DistinctPairSide
    book_b: DistinctPairSide
    decided_at: Optional[str]


class DistinctPairPage(_Base):
    """Le coppie «sono diversi» con tutti e due i libri in biblioteche che
    chi chiede legge, la piu' recente prima."""
    items: list[DistinctPair]
    pagination: Pagination


class DistinctPairRemoved(_Base):
    """La coppia e' ritirata: alla prossima ricerca potra' tornare fra i
    doppioni."""
    pair_id: int


class BookMergeRequest(_Base):
    """Accorpare: i libri di `merge_book_ids` si accorpano in
    `keep_book_id` (note, letture e copie sui lettori passano a lui)."""
    library_slug: str
    keep_book_id: int
    merge_book_ids: list[int] = Field(min_length=1)


class BookMergeResult(_Base):
    """`trashed_book_ids`: i libri accorpati, ora nel cestino dei libri
    (30 giorni). `migrated_notes`: le note passate al libro tenuto."""
    merged: int
    migrated_notes: int
    trashed_book_ids: list[int]


class MergeIdenticalResult(_Base):
    """I gruppi di file identici accorpati in un colpo. `left`: i gruppi
    non toccati (file diversi, o libri da scartare con note o letture)."""
    merged: int
    migrated_notes: int
    left: int


# ── Copie rimaste sui lettori ────────────────────────────────────────────

class OrphanedDeviceCopy(_Base):
    """
    Un libro che un lettore di chi chiede ha in carico e che in biblioteca
    non c'e' piu'. Il libro non c'e', quindi non c'e' un `book_id`: della
    copia resta il nome che ha sul lettore (`device_key_library` e
    `device_key_number`). `path_belongs_to_live_book` vero vuol dire che quel
    file e' la copia di un libro vivo: si puo' solo dimenticare la riga,
    non far togliere il file.
    """
    device_book_id: int
    device_id: int
    device_name: str
    delete_policy: str
    device_key_library: str
    device_key_number: int
    format: str
    status: str
    device_path: Optional[str]
    path_belongs_to_live_book: bool
    created_at: Optional[str]
    updated_at: Optional[str]


class OrphanedDeviceCopyPage(_Base):
    items: list[OrphanedDeviceCopy]
    pagination: Pagination


class DeviceBookIdsRequest(_Base):
    device_book_ids: list[int]


class OrphanedCopiesForgotten(_Base):
    """Le righe tolte dal conto del server. Il file sul lettore non si
    tocca."""
    forgotten: int


class RemovalScheduled(_Base):
    """
    Le rimozioni messe in coda per il lettore (le esegue alla prossima
    sincronizzazione). Si rifiutano le copie che sono il file di un libro
    vivo (`refused_live_book`) e quelle di un lettore che non accetta
    rimozioni (`refused_device_policy`); `forgettable_ids` sono gli id delle
    prime, su cui si puo' solo dimenticare la riga.
    """
    scheduled: int
    refused_live_book: int
    refused_device_policy: int
    forgettable_ids: list[int]


# ── Biblioteche con un nome riservato ────────────────────────────────────

class ReservedLibrarySlug(_Base):
    """Una biblioteca la cui cartella e' un nome riservato del sito: va
    rinominata."""
    library_slug: str
    library_name: Optional[str]


class ReservedLibrarySlugPage(_Base):
    items: list[ReservedLibrarySlug]
    pagination: Pagination


# ── La salute del legame coi lettori ─────────────────────────────────────

class FingerprintToRecompute(_Base):
    """Un'impronta registrata che non descrive il file che c'e'. `verified`:
    era una riga «verificata» (peggio: mente)."""
    book_id: int
    library_slug: str
    format: str
    title: Optional[str]
    recorded_hash: str
    actual_hash: str
    verified: bool


class UnrecognizedDeviceCopy(_Base):
    """Una copia che un lettore dichiara di avere e la cui impronta di
    consegna non si risolve piu'. `has_identity` vero: il libro si
    riconosce comunque per nome."""
    device_book_id: int
    device_id: int
    device_name: Optional[str]
    book_id: Optional[int]
    library_slug: Optional[str]
    format: Optional[str]
    device_path: Optional[str]
    delivery_hash: Optional[str]
    has_identity: bool


class MissingFile(_Base):
    """Un'impronta di un file che non c'e' piu'. `book_in_library` falso:
    nemmeno il libro c'e' piu'."""
    book_id: int
    library_slug: str
    format: str
    title: Optional[str]
    book_in_library: bool


class DeviceHealth(_Base):
    """
    Lo stato dell'ultimo controllo del legame coi lettori, o di quello in
    corso (`running`). `job_id` e' il suo lavoro nella coda (nullo se non e'
    mai partito); `current_library_slug` la biblioteca che sta guardando.
    `unreadable_library_slugs`: le biblioteche che non si sono potute
    aprire, sui cui libri il controllo non dice niente.
    """
    job_id: Optional[int]
    running: bool
    total: int
    done: int
    current_library_slug: Optional[str]
    fingerprints_to_recompute: list[FingerprintToRecompute]
    unrecognized_device_copies: list[UnrecognizedDeviceCopy]
    missing_files: list[MissingFile]
    unreadable_library_slugs: list[str]
    started_at: Optional[str]
    finished_at: Optional[str]


class FingerprintItem(_Base):
    book_id: int
    format: str = "EPUB"


class FingerprintItemsRequest(_Base):
    """Le voci del controllo su cui agire (dal suo `fingerprints_to_recompute`
    o `missing_files`)."""
    items: list[FingerprintItem] = Field(min_length=1)


class MissingFilesForgotten(_Base):
    """`removed`: le impronte tolte. `file_returned`: quelle lasciate perche'
    nel frattempo il file e' ricomparso (un disco ricollegato)."""
    removed: int
    file_returned: int


# ── Conflitti coi lettori ────────────────────────────────────────────────

ConflictAction = Literal["retry_rename", "remove", "remove_and_resend"]


class DeviceConflict(_Base):
    """
    Un conflitto aperto su un lettore di chi chiede: la copia sul lettore non
    e' piu' il file del server (`kind` `file`), o e' rimasta col nome di
    prima (`kind` `name`). `text`: `same` se differiscono solo i metadati,
    `different` se il testo e' cambiato, `unknown` se il server non lo sa.
    `decision` e' nullo finche' nessuno decide. `reading_seconds`,
    `last_read_at` e `notes_count` sono di quel lettore su quel libro.
    """
    id: int
    device_id: int
    device_name: str
    device_book_id: int
    device_book_status: Optional[str]
    kind: Literal["file", "name"]
    book_id: int
    library_slug: Optional[str]
    format: str
    title: Optional[str]
    author: Optional[str]
    text: Literal["same", "different", "unknown"]
    decision: Optional[ConflictAction]
    decided_at: Optional[str]
    proposed_actions: list[ConflictAction]
    reading_seconds: int
    last_read_at: Optional[str]
    notes_count: int
    opened_at: Optional[str]
    delivered_hash: Optional[str]
    server_hash: Optional[str]


class DeviceConflictPage(_Base):
    items: list[DeviceConflict]
    pagination: Pagination


class ResolveConflictRequest(_Base):
    action: ConflictAction


class ResolveByBookRequest(_Base):
    """La stessa decisione su un libro, su tutti i lettori di chi chiede."""
    book_id: int
    format: str = "EPUB"
    action: ConflictAction


class RefusedConflict(_Base):
    conflict_id: int
    reason: str


class ConflictsResolved(_Base):
    """`applied`: le decisioni prese; `refused`: quelle che non si potevano
    prendere, col motivo (in inglese)."""
    applied: int
    refused: list[RefusedConflict]
