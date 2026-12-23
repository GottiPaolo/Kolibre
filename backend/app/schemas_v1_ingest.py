"""
Le forme delle rotte `/api/v1/ingest` (tappa 3 del piano API, gruppo 2,
sezione 4.5): la sala d'attesa dei file prima della biblioteca
(api/ingest_v1.py).

Le convenzioni sono quelle di schemas_v1.py: chiavi in `snake_case`,
istanti in UTC con la Z nei campi `*_at`, dimensioni con l'unita' nel nome
(`size_bytes`). L'elenco risponde con la busta `{items, pagination}`; un
lavoro messo in coda risponde 202 con `{"job": <Lavoro>}`.

Qui stanno sia le risposte sia i corpi delle richieste: i corpi rifiutano i
campi che non conoscono (`extra="forbid"`), cosi' un nome sbagliato e' un
422 e non un campo ignorato in silenzio.
"""

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .schemas_v1 import Pagination
from .schemas_v1_actions import JobAccepted, MetadataCandidate, MetadataSource


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ── La voce in attesa ────────────────────────────────────────────────────

class IngestItem(_Base):
    """
    Una voce in attesa: un file arrivato nella cartella di ingest, o una
    scheda senza file nata da un ISBN (`record_only`).

    `owner_user_id` e' nullo per le voci «di nessuno» (quelle di prima della
    cartella per utente, o messe a mano nella radice), che vede solo
    l'amministratore. `format` e' nullo per una scheda senza file;
    `supported` dice se il formato si puo' importare (una voce che non si
    puo' importare si puo' solo scartare). `page_count` e `quality_score`
    arrivano in sottofondo poco dopo l'arrivo del file: nulli finche' non ci
    sono. `lookup_in_progress` e' vero finche' le fonti esterne stanno
    ancora completando una voce nata da un ISBN.
    """
    id: int
    owner_user_id: Optional[int]
    owner_username: Optional[str]
    title: str
    authors: list[str]
    filename: Optional[str]
    format: Optional[str]
    size_bytes: int
    description: Optional[str]
    tags: list[str]
    series: Optional[str]
    series_index: Optional[float]
    language: Optional[str]
    isbn: Optional[str]
    page_count: Optional[int]
    quality_score: Optional[int]
    #: Il rapporto della misura della qualita', nella forma del modulo della
    #: qualita' (le chiavi sono ancora quelle di `qualita_json`): si
    #: traduce insieme alle rotte v1 della qualita' (4.6).
    quality: Optional[dict[str, Any]]
    record_only: bool
    supported: bool
    lookup_in_progress: bool
    #: Com'e' andata la ricerca automatica dei metadati di una voce da ISBN
    #: (tappa M6): `applied` (Kolibre ha riempito i campi vuoti col
    #: candidato sicuro), `to_confirm` (ci sono candidati, da scegliere a
    #: mano), null.
    metadata_proposal: Optional[Literal["applied", "to_confirm"]]
    has_cover: bool
    #: Nullo se la voce non ha una copertina.
    cover_url: Optional[str]
    created_at: Optional[str]


class IngestPage(_Base):
    """Una pagina dell'elenco delle voci in attesa, in ordine d'arrivo."""
    items: list[IngestItem]
    pagination: Pagination


class IngestPaginationHint(_Base):
    """Se la pagina Ingest va chiesta a pagine o tutta insieme
    (l'impostazione «ingest_pagination»), sulle voci che chi chiede vede."""
    total: int
    paginated: bool
    page_size: int
    mode: str
    threshold: int


# ── I doppioni ───────────────────────────────────────────────────────────

class IngestDuplicateMatch(_Base):
    """
    Un libro della biblioteca che somiglia a una voce in attesa. `reason`:
      * `exact_file`: lo stesso file (l'impronta) che il libro ha o ha avuto;
      * `same_isbn`: lo stesso ISBN (ISBN-10 e ISBN-13 dello stesso libro
        sono uguali);
      * `similar_metadata`: titolo simile, stesso cognome d'autore.
    Avvisa, non blocca: decidere tocca a chi guarda.
    """
    book_id: int
    title: str
    authors: list[str]
    formats: list[str]
    page_count: Optional[int]
    quality_score: Optional[int]
    reason: Literal["exact_file", "same_isbn", "similar_metadata"]


class IngestDuplicateItem(_Base):
    """Una voce in attesa e i libri della biblioteca che le somigliano."""
    ingest_id: int
    matches: list[IngestDuplicateMatch]


class IngestDuplicates(_Base):
    """Le voci in attesa che somigliano a qualcosa che la biblioteca ha gia':
    solo le voci con almeno un libro simile (al massimo cinque ciascuna)."""
    library_slug: str
    items: list[IngestDuplicateItem]


# ── Le voci da ISBN ──────────────────────────────────────────────────────

class FromIsbnRequest(_Base):
    """Il corpo di `POST /from-isbn`. `library_slug` serve solo all'avviso
    «ce l'hai gia'»: la biblioteca vera si sceglie all'importazione. Senza,
    la prima biblioteca che chi chiede vede."""
    isbns: list[str] = Field(min_length=1)
    library_slug: Optional[str] = None


class FromIsbnRow(_Base):
    """
    L'esito di un ISBN, nell'ordine della richiesta. `status`:
      * `staged`: la voce e' nata (`ingest_id`) e le fonti la completano in
        sottofondo (`job_id`, corsia `network`);
      * `invalid`: la cifra di controllo e' sbagliata, nessuna voce;
      * `repeated`: lo stesso ISBN (anche nell'altra forma, 10 o 13 cifre)
        era gia' nella richiesta, nessuna voce.
    `existing_book_id` e `existing_title`: il libro della biblioteca che ha
    gia' questo ISBN (la voce nasce lo stesso).
    """
    isbn: str
    status: Literal["staged", "invalid", "repeated"]
    ingest_id: Optional[int]
    job_id: Optional[int]
    existing_book_id: Optional[int]
    existing_title: Optional[str]


class FromIsbnResult(_Base):
    library_slug: str
    items: list[FromIsbnRow]


# ── Caricamento ──────────────────────────────────────────────────────────

class RejectedUpload(_Base):
    """Un file non messo in attesa, e perche' (in inglese)."""
    filename: str
    reason: str


class IngestUploaded(_Base):
    """Le voci nate dai file caricati, e i file rifiutati."""
    staged: list[IngestItem]
    rejected: list[RejectedUpload]


# ── Correzioni, scarto, importazione ─────────────────────────────────────

class IngestItemUpdate(_Base):
    """
    Il corpo di `PATCH /{ingest_id}`: le correzioni ai metadati prima
    dell'importazione. Un campo omesso non si tocca; un campo a `null` (o
    `[]` per le liste) si svuota. Il titolo non si svuota. `series` a
    `null` svuota anche `series_index`.
    """
    title: Optional[str] = None
    authors: Optional[list[str]] = None
    description: Optional[str] = None
    tags: Optional[list[str]] = None
    series: Optional[str] = None
    series_index: Optional[float] = None
    language: Optional[str] = None
    isbn: Optional[str] = None


class IngestImportRequest(_Base):
    """Il corpo di `POST /{ingest_id}/import`: la biblioteca di arrivo. I
    metadati sono quelli della voce: si correggono prima, con `PATCH`."""
    library_slug: str


class IngestImported(_Base):
    """La voce e' diventata il libro `book_id` della biblioteca."""
    ingest_id: int
    book_id: int
    library_slug: str


class IngestDiscarded(_Base):
    ingest_id: int


class BulkDeleteRequest(_Base):
    ingest_ids: list[int] = Field(min_length=1)


class BulkDeleteFailure(_Base):
    """Una voce non scartata: `code` e' quello che `DELETE /{ingest_id}`
    avrebbe risposto (`ingest_item_not_found`, `ingest_item_not_pending`)."""
    ingest_id: int
    code: str
    message: str


class BulkDeleteResult(_Base):
    """Le voci scartate e quelle no: ogni voce va per conto suo."""
    deleted: list[int]
    failed: list[BulkDeleteFailure]


class BulkImportRequest(_Base):
    """
    Il corpo di `POST /bulk-import`. `library_slug` e' la biblioteca di
    arrivo; `item_library_slugs` le eccezioni voce per voce (`{"<ingest_id>":
    "<library_slug>"}`). Senza `ingest_ids`, tutte le voci in attesa che chi
    chiede vede e che si possono importare.
    """
    library_slug: str
    ingest_ids: Optional[list[int]] = None
    item_library_slugs: dict[int, str] = Field(default_factory=dict)


# ── I metadati di una voce (piano dei metadati, tappa M5, D7) ────────────

class IngestMetadataCandidates(_Base):
    """La ricerca dei metadati di una voce: come quella di un libro
    (MetadataCandidates), tenuta finche' la voce resta in ingest."""
    ingest_id: int
    found: bool
    cached: bool
    query_title: Optional[str]
    query_author: Optional[str]
    fetched_at: Optional[str]
    candidates: list[MetadataCandidate]
    sources: list[MetadataSource]
    confidence: Literal["sure", "doubtful"]


class IngestBulkImportAccepted(JobAccepted):
    """Il lavoro dell'importazione in blocco, e le voci saltate perche'
    hanno dei candidati da confermare (`skipped_to_confirm`)."""
    skipped_to_confirm: list[int] = Field(default_factory=list)


class IngestMetadataDismissed(_Base):
    """«Nessuno di questi»: la voce non ha piu' candidati da confermare, e si
    importa coi dati che ha."""
    ingest_id: int
    metadata_proposal: Optional[Literal["applied", "to_confirm"]]


class IngestMetadataApplied(_Base):
    """Che cosa e' andato sulla voce (`applied_fields`) e che cosa aspetta
    l'importazione per andare sul libro (`pending_fields`)."""
    ingest_id: int
    applied_fields: list[str]
    pending_fields: list[str]
