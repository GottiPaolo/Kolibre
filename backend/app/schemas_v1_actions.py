"""
Le forme delle rotte `/api/v1/books` della tappa 3 (gruppo 1) che non sono
l'elenco e il dettaglio del libro: copertine e file, lettura, indice,
metadati da fuori, libri sui lettori, azioni (api/books_v1_actions.py).

Le convenzioni sono quelle di schemas_v1.py: chiavi in `snake_case`,
istanti in UTC con la Z nei campi `*_at`, giorni `YYYY-MM-DD`, durate e
dimensioni con l'unita' nel nome (`duration_seconds`, `size_bytes`). Una
collezione risponde con la busta `{items, pagination}`. Una rotta che mette
in coda un lavoro risponde 202 con `{"job": <Lavoro>}`, la forma di
`/api/v1/jobs`.

Qui stanno sia le risposte sia i corpi delle richieste: i corpi rifiutano i
campi che non conoscono (`extra="forbid"`), cosi' un nome sbagliato in una
richiesta e' un 422 e non un campo ignorato in silenzio.
"""

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .schemas_risposte import Job
from .schemas_v1 import Contributor, Pagination


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ── I lavori in coda ─────────────────────────────────────────────────────

class JobAccepted(_Base):
    """La risposta 202 di una rotta che mette in coda un lavoro: il lavoro,
    nella forma di `GET /api/v1/jobs/{job_id}`."""
    job: Job


# ── Lettura ──────────────────────────────────────────────────────────────

class ReadingPosition(_Base):
    """
    Dove chi chiede e' arrivato nel libro. `progress` va da 0 a 1. `cfi` e'
    il punto esatto per il lettore web (epub.js), e c'e' solo se l'ultima
    posizione l'ha scritta il lettore web. Tutto nullo se non c'e' ancora
    nessuna posizione (non un 404).
    """
    progress: Optional[float]
    cfi: Optional[str]
    device_name: Optional[str]
    updated_at: Optional[str]


class ReadingPositionUpdate(_Base):
    """Il corpo di `PUT .../reading-position`."""
    progress: float = Field(ge=0, le=1)
    cfi: Optional[str] = None


class ReadingPositionWritten(_Base):
    """
    L'esito di `PUT .../reading-position`. `recorded` e' falso quando le
    Impostazioni escludono il lettore web da posizioni e statistiche: la
    richiesta e' valida, ma non lascia traccia (`reason` lo dice).
    """
    recorded: bool
    reason: Optional[str]


class ReadingProgressItem(_Base):
    """La posizione di chi chiede su un libro della biblioteca."""
    book_id: int
    progress: Optional[float]
    device_name: Optional[str]
    updated_at: Optional[str]


class ReadingProgressPage(_Base):
    items: list[ReadingProgressItem]
    pagination: Pagination


class RecomputedPages(_Base):
    book_id: int
    page_count: int


# ── File e conversione ───────────────────────────────────────────────────

class ConvertRequest(_Base):
    """Il corpo di `POST .../convert`: il formato d'arrivo (`mobi`, `pdf`,
    `txt`, `html`), e quello di partenza se non si vuole il preferito."""
    target_format: str
    source_format: Optional[str] = None


class ConvertedFormat(_Base):
    """Il formato nuovo, aggiunto al libro."""
    book_id: int
    format: str
    size_bytes: int


class BulkConvertRequest(_Base):
    book_ids: list[int] = Field(min_length=1)
    target_format: str


# ── Indice ───────────────────────────────────────────────────────────────

class TocEntry(_Base):
    """
    Una voce dell'indice. `dest` e' un indirizzo dentro l'EPUB
    (`c1.xhtml#cap1`) o il numero di pagina di un PDF, come testo. `level`
    parte da 0. `valid` dice se la destinazione esiste davvero (nullo se non
    si sa).
    """
    title: str
    dest: str
    level: int
    valid: Optional[bool] = None


class BookToc(_Base):
    #: `EPUB` o `PDF`.
    format: str
    entries: list[TocEntry]


class TocCharacterEntry(_Base):
    """Una voce dell'indice coi suoi caratteri dal principio del libro, nella
    misura delle righe di lettura (statistiche A2). `exact` e' falso se
    l'ancora non si e' trovata: la voce comincia allora all'inizio del suo
    file. La fine e' l'inizio della voce dopo che non e' sua figlia."""
    order: int
    title: str
    level: int
    char_start: int
    char_end: int
    exact: bool


class TocCharacters(_Base):
    """L'indice in caratteri. `status`: `ok`, `no_toc` (l'indice non si legge
    o e' vuoto: `entries` vuoto, `book_chars` c'e'), `not_epub`,
    `book_missing` (il file non c'e'), `failed` (il testo non si legge)."""
    status: Literal["ok", "no_toc", "not_epub", "book_missing", "failed"]
    book_chars: Optional[int]
    entries: list[TocCharacterEntry]


class TocDestinationFile(_Base):
    href: str
    anchors: list[str]


class TocDestinations(_Base):
    """Dove l'indice puo' puntare: per un EPUB `files`, per un PDF
    `page_count`; l'altro e' nullo."""
    format: str
    files: Optional[list[TocDestinationFile]]
    page_count: Optional[int]


class TocDestinationPreview(_Base):
    """Il contenuto HTML grezzo di un file dell'EPUB, per scegliere il punto
    esatto di una destinazione. JSON, non HTML: l'HTML sta in `html`."""
    format: str
    href: str
    html: str


class TocAnchorRequest(_Base):
    """Il punto cliccato: il file (`href`) e il cammino dell'elemento da
    `<body>`, indice per indice."""
    href: str = Field(min_length=1)
    path: list[int]


class TocAnchor(_Base):
    anchor_id: str


class TocGenerateRequest(_Base):
    """`major_headings` (solo h1), `all_headings` (h1-h6) o `files` (una
    voce per file)."""
    mode: Literal["major_headings", "all_headings", "files"]


class TocEntryInput(_Base):
    title: str
    dest: str
    level: int = Field(default=0, ge=0)


class TocReplaceRequest(_Base):
    """Il corpo di `PUT .../toc`: l'indice intero, al posto di quello che
    c'e'. `format` sceglie il file (EPUB o PDF) se il libro li ha tutti e due."""
    format: Optional[Literal["EPUB", "PDF"]] = None
    entries: list[TocEntryInput]


class TocSaved(_Base):
    book_id: int
    format: str


# ── Metadati da fuori ────────────────────────────────────────────────────

class MetadataSource(_Base):
    """Com'e' andata una fonte: `ok`, `error`, `quota` (limite del giorno
    raggiunto) o `slow` (non ha risposto in tempo). `fields_found` sono i
    campi pieni del suo candidato migliore, `candidates_found` quanti
    candidati ha dato (la griglia delle fonti, tappa M5)."""
    name: str
    status: str
    detail: Optional[str]
    fields_found: int
    candidates_found: int


class MetadataCandidate(_Base):
    """
    Un candidato trovato dalle fonti. `candidate_id` e' la sua posizione
    nella ricerca tenuta in cache: si passa ad `apply-metadata`. `level` e'
    `work` quando i valori sono dell'opera (Wikidata) e non dell'edizione,
    altrimenti `edition`.
    """
    candidate_id: int
    source: str
    title: Optional[str]
    authors: list[str]
    identifiers: dict[str, str]
    description: Optional[str]
    tags: list[str]
    publisher: Optional[str]
    language: Optional[str]
    pub_date: Optional[str]
    cover_url: Optional[str]
    level: Literal["edition", "work"]
    #: I campi dell'edizione (tappa M3): dai cataloghi delle biblioteche.
    #: Ci sono sempre, vuoti quando la fonte non li conosce.
    subtitle: Optional[str]
    contributors: list[Contributor]
    collection: Optional[str]
    collection_number: Optional[str]
    original_title: Optional[str]
    original_language: Optional[str]
    first_published: Optional[int]
    #: Da quale fonte viene ogni campo, quando il candidato unisce piu'
    #: fonti (tappa M4).
    field_sources: dict[str, str]
    #: La pagina del libro su una delle sue fonti, se la fonte ne ha una
    #: (tappa M5).
    page_url: Optional[str]


class MetadataCandidates(_Base):
    """
    L'ultima ricerca dei metadati di un libro, tenuta per 30 giorni (D6).
    `found` e' falso se non c'e' una ricerca valida (mai fatta, o scaduta):
    allora gli elenchi sono vuoti e gli istanti nulli. `query_title` e
    `query_author` sono quelli con cui si e' cercato.
    """
    book_id: int
    found: bool
    cached: bool
    query_title: Optional[str]
    query_author: Optional[str]
    fetched_at: Optional[str]
    expires_at: Optional[str]
    candidates: list[MetadataCandidate]
    sources: list[MetadataSource]
    #: `sure` quando c'e' una sola edizione candidata e il suo ISBN e'
    #: quello del libro, `doubtful` altrimenti (D15 (b), tappa M4).
    confidence: Literal["sure", "doubtful"]


class MetadataFetchRequest(_Base):
    """`refresh` vero rifa' la ricerca anche se ce n'e' una valida in cache."""
    refresh: bool = False


class ApplyMetadataRequest(_Base):
    """
    Il corpo di `POST .../apply-metadata`. Con `candidate_id` si prendono i
    valori di quel candidato della ricerca in cache, tutti o solo quelli in
    `fields`; un valore scritto qui accanto vince su quello del candidato.
    Senza `candidate_id` si applicano i valori scritti qui. Si applicano solo
    i valori non vuoti: identificatori e tag si aggiungono a quelli che il
    libro ha, non li sostituiscono.
    """
    candidate_id: Optional[int] = None
    #: Vero: si applicano solo i campi che il libro ha vuoti (D9 (c): un
    #: campo pieno non si sovrascrive senza chiedere). Tappa M4.
    only_empty: Optional[bool] = None
    fields: Optional[list[Literal["title", "authors", "pub_date", "identifiers", "description",
                                  "publisher", "language", "tags", "cover_url", "subtitle",
                                  "contributors", "collection", "collection_number", "original_title",
                                  "original_language", "first_published"]]] = None
    title: Optional[str] = None
    authors: Optional[list[str]] = None
    pub_date: Optional[str] = None
    identifiers: Optional[dict[str, str]] = None
    description: Optional[str] = None
    publisher: Optional[str] = None
    language: Optional[str] = None
    tags: Optional[list[str]] = None
    cover_url: Optional[str] = None
    subtitle: Optional[str] = None
    contributors: Optional[list[Contributor]] = None
    collection: Optional[str] = None
    collection_number: Optional[str] = None
    original_title: Optional[str] = None
    original_language: Optional[str] = None
    first_published: Optional[int] = None
    #: Vero: la copertina applicata in questa richiesta va anche nel file
    #: EPUB (la casella «Scrivi la copertina anche nel file EPUB», M7b,
    #: corretta il 23/12/2026). Vale per questa volta sola: Kolibre non se
    #: la ricorda. Solo per un libro con un EPUB e con una copertina nella
    #: richiesta (422 altrimenti); mai per una voce in ingest.
    cover_in_file: Optional[StrictBool] = None


class AppliedMetadata(_Base):
    book_id: int
    applied_fields: list[str]
    #: Con una copertina nella richiesta (M8, 27/12/2026): vero se e' stata
    #: messa davvero. Una che non si scarica non ferma gli altri campi, e
    #: qui si vede. Nullo senza una copertina nella richiesta.
    cover_applied: Optional[bool] = None
    #: Perche' la copertina non e' stata messa: cover_too_large,
    #: image_too_many_pixels, unsupported_image_format (l'immagine),
    #: invalid_image_url (l'indirizzo: non https, la rete di casa, un nome
    #: che non si risolve), image_download_failed (lo scaricamento). Nullo
    #: se e' andata bene o se non c'era una copertina.
    cover_error: Optional[str] = None


class CoverCandidate(_Base):
    cover_url: str
    source: Optional[str]


class CoverCandidates(_Base):
    """Le copertine trovate per un ISBN (normalizzato in `isbn`). Non si
    salva niente: la copertina si applica con `apply-metadata`."""
    book_id: int
    isbn: str
    candidates: list[CoverCandidate]


# ── Sui lettori ──────────────────────────────────────────────────────────

class BookIdsRequest(_Base):
    book_ids: list[int]


class BookTitleAuthor(_Base):
    """Un autore di un libro, nell'ordine del libro (il primo e' il
    principale): l'id porta alla scheda `/autori/{author_id}`."""
    author_id: int
    name: str


class BookTitle(_Base):
    """Titolo, biblioteca, autori e pagine di un libro (statistiche A6: i
    libri dell'anno; porting P4: i dieci autori con piu' tempo; i record: il
    libro piu' lungo)."""
    book_id: int
    title: str
    library_slug: str
    authors: list[BookTitleAuthor]
    page_count: Optional[int]


class BookTitles(_Base):
    """I libri chiesti che chi chiede puo' leggere, in ordine di id; gli altri
    (che non ci sono, nel cestino, o di una biblioteca che non legge) in
    `missing`, senza dire quale dei tre: un libro altrui non si rivela."""
    books: list[BookTitle]
    missing: list[int]


class DeviceRef(_Base):
    device_id: int
    device_name: str


class BookDevicePresence(_Base):
    book_id: int
    devices: list[DeviceRef]


class DevicePresence(_Base):
    """Su quali lettori sta ogni libro chiesto (tutti i lettori, non solo
    quelli di chi chiede), nell'ordine degli id; `devices` vuoto se nessuno."""
    books: list[BookDevicePresence]


class DeletionImpactRequest(_Base):
    """`trash`: i libri sono vivi e vanno nel cestino. `forever`: i libri
    sono nel cestino e si cancellano davvero."""
    book_ids: list[int]
    mode: Literal["trash", "forever"] = "trash"


class DeletionCounts(_Base):
    notes: int
    positions: int
    page_reads: int
    devices: int


class BookDeletionImpact(DeletionCounts):
    book_id: int


class DeletionImpact(_Base):
    """Che cosa si nasconde (cestino) o sparisce (per sempre) eliminando
    questi libri. `totals` conta i lettori distinti."""
    mode: Literal["trash", "forever"]
    explanation: str
    books: list[BookDeletionImpact]
    totals: DeletionCounts


class MoveImpactOperation(_Base):
    """Un libro da traslocare: la biblioteca d'arrivo, e il libro d'arrivo
    se si accorpa a uno che c'e' gia' (nullo per «copia ed elimina»)."""
    book_id: int
    target_library_slug: str
    target_book_id: Optional[int] = None


class MoveImpactRequest(_Base):
    operations: list[MoveImpactOperation] = Field(max_length=500)


class MoveTarget(_Base):
    """Dove va il libro: `existing` (un libro che c'e' gia') o `new_copy`
    (una copia che nascera', `book_id` nullo)."""
    kind: str
    library_slug: str
    book_id: Optional[int]


class DeviceCopyFate(_Base):
    """Che cosa succede a una copia sul lettore: `same_file` o
    `same_chapters` (resta senza riscaricarla), `removed` (si toglie, il
    motivo in `reason`)."""
    device_id: int
    device_name: str
    format: str
    case: str
    reason: Optional[str]


class MoveImpactItem(_Base):
    library_slug: Optional[str]
    book_id: int
    target: MoveTarget
    devices: list[DeviceCopyFate]


class MoveImpact(_Base):
    """Un esito per operazione, nello stesso ordine."""
    operations: list[MoveImpactItem]


# ── Azioni ───────────────────────────────────────────────────────────────

class FileFingerprint(_Base):
    format: str
    file_hash: str


class RecomputedFingerprints(_Base):
    """Le impronte dei file del libro, ricalcolate dai file come sono."""
    book_id: int
    fingerprints: list[FileFingerprint]


class TransferRequest(_Base):
    """La biblioteca d'arrivo di una copia o di uno spostamento."""
    target_library_slug: str = Field(min_length=1)


class TransferredBook(_Base):
    """
    Il libro nella biblioteca d'arrivo (`book_id`, `library_slug`).
    `formats` sono i formati copiati, o quelli aggiunti al libro che c'era
    gia'. `merged` e' vero quando uno spostamento ha trovato lo stesso libro
    gia' nella biblioteca d'arrivo e ci ha accorpato l'originale
    (`notes_migrated` quante note sono passate); l'originale di uno
    spostamento va nel cestino.
    """
    source_book_id: int
    book_id: int
    library_slug: str
    formats: list[str]
    merged: bool
    notes_migrated: Optional[int]


# ── La coda del gruppo 1 (le rotte che il sito chiedeva ancora alle vecchie)

class ConvertInfo(_Base):
    """Se il server sa convertire (`ebook-convert`), e verso quali formati."""
    available: bool
    version: Optional[str]
    supported_targets: list[str]


class FormatRemoved(_Base):
    """Il formato tolto, e quante copie sui lettori ora vanno tolte."""
    book_id: int
    format: str
    device_copies: int


class RawDescription(_Base):
    """La descrizione **com'e' nel catalogo**, senza ripulitura: e' quella che
    l'editor dei metadati modifica e rimanda. Per mostrarla si usa la
    `description` del dettaglio, che e' ripulita."""
    book_id: int
    html: Optional[str]


class BulkConvertItem(_Base):
    """Un libro della conversione in blocco: in corso, saltato o fallito."""
    id: int
    title: Optional[str]
    reason: Optional[str] = None


class BulkConvertUser(_Base):
    id: int
    username: str


class BulkConvertParams(_Base):
    library_slug: Optional[str] = None
    target_format: Optional[str] = None


class BulkConvertStatus(_Base):
    """
    L'ultima conversione in blocco, libro per libro (la coda dei lavori ne
    ha l'avanzamento, qui ci sono anche i saltati e gli errori col motivo).
    Senza un giro mai avviato: `job_id` nullo e conteggi a zero. A chi non
    l'ha avviato, e non e' amministratore, arriva senza titoli ne' motivi.
    Si ferma con `POST /api/v1/jobs/{job_id}/cancel`.
    """
    job_id: Optional[int]
    running: bool
    started_by: Optional[BulkConvertUser]
    started_by_you: bool
    started_at: Optional[str]
    finished_at: Optional[str]
    total: int
    processed: int
    succeeded: int
    failed: int
    skipped: int
    current: Optional[BulkConvertItem]
    errors: list[BulkConvertItem]
    skips: list[BulkConvertItem]
    stop_requested: bool
    interrupted: bool
    params: BulkConvertParams
