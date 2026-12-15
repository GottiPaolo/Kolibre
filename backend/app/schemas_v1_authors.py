"""
Le forme delle risposte (e dei corpi) delle rotte v1 degli autori e delle
entita' del catalogo (tappa 3 del piano API, sezione 4.7):
api/authors_v1.py e api/entities_v1.py.

**Da zero.** Un autore, nel catalogo della 2.0, e' una riga della tabella
globale `authors` (una persona in tutte le biblioteche): nella v1 si indica
col suo id (`author_id`), e il nome viaggia nel corpo. La «scheda» di un
autore (biografie, foto, anagrafica Wikidata) e' una riga a parte, che puo'
mancare: qui la scheda ha **sempre la stessa forma**, con i campi vuoti per
un autore di cui non si sa niente (la rotta vecchia toglieva sei chiavi).

Le «entita'» sono i quattro tipi di valori che si curano a mano — autori,
serie, tag, editori — per trovarne le grafie doppie e unirle. Nella v1 i
tipi e le chiavi sono in inglese (`authors`, `series`, `tags`,
`publishers`; `never_searched`, `not_found`, `partial`, `complete`).

Convenzioni di v1: chiavi `snake_case`, istanti UTC con la Z (`*_at`),
collezioni nella busta `{items, pagination}`, `extra="forbid"`.
"""

from typing import Literal, Optional

from .schemas_v1 import Pagination, _Base


# ── Autori ───────────────────────────────────────────────────────────────

class AuthorFacts(_Base):
    """L'anagrafica di Wikidata, nella stessa forma per l'elenco e la
    scheda. Le date possono essere solo l'anno (`"1821"`); `death_date`
    nullo non vuol dire «vivo»."""
    gender: Optional[str]
    nationality: list[str]
    birth_date: Optional[str]
    death_date: Optional[str]
    occupations: list[str]
    wikidata_qid: Optional[str]


class AuthorSummary(AuthorFacts):
    """Un autore nell'elenco: quanti libri e quante pagine nelle
    biblioteche che chi chiede puo' leggere (o in quella del filtro)."""
    author_id: int
    name: str
    book_count: int
    total_pages: int
    #: `/api/v1/authors/{author_id}/photo`, solo se la foto c'e'.
    photo_url: Optional[str]


class AuthorPage(_Base):
    items: list[AuthorSummary]
    pagination: Pagination


class AuthorBio(_Base):
    """Una biografia in una lingua di Wikipedia (`lang` e' il codice del
    dominio, <lang>.wikipedia.org)."""
    lang: str
    bio: Optional[str]
    wikipedia_url: Optional[str]


class AuthorDetail(AuthorFacts):
    """
    La scheda di un autore. `bio_it`/`bio_en` e i loro indirizzi sono i due
    scomparti storici (quelli che si correggono a mano con PATCH); `bios`
    le ha tutte, una per lingua, solo quelle con un testo.
    """
    author_id: int
    name: str
    bio_it: Optional[str]
    bio_en: Optional[str]
    wikipedia_url_it: Optional[str]
    wikipedia_url_en: Optional[str]
    bios: list[AuthorBio]
    photo_url: Optional[str]
    #: Quando si e' provato a cercarlo, non quando ci si e' riusciti.
    last_scraped_at: Optional[str]


class AuthorPatch(_Base):
    """
    La correzione a mano della scheda. Un campo assente non si tocca; un
    campo presente e vuoto (o null) si azzera, ed e' il modo per far
    riprendere quel campo a Wikidata. `nationality` e `occupations` sono
    liste.

    `name` rinomina l'autore tenendo il suo id (vedi
    api/authors_v1._rinomina per i 409).
    """
    name: Optional[str] = None
    bio_it: Optional[str] = None
    bio_en: Optional[str] = None
    gender: Optional[str] = None
    birth_date: Optional[str] = None
    death_date: Optional[str] = None
    wikidata_qid: Optional[str] = None
    nationality: Optional[list[str]] = None
    occupations: Optional[list[str]] = None


class AuthorBook(_Base):
    """Un libro dell'autore, da una biblioteca che chi chiede puo' leggere.
    L'elenco arriva raggruppato per biblioteca (nell'ordine scelto nelle
    Impostazioni) e dentro per titolo."""
    book_id: int
    title: str
    cover_url: str
    library_slug: str
    library_name: str


class AuthorBookPage(_Base):
    items: list[AuthorBook]
    pagination: Pagination


class AuthorReadingStats(_Base):
    """Quanto chi chiede ha letto di questo autore (le sue sessioni, le sue
    evidenziazioni, le sue spunte «letto»)."""
    books_owned: int
    books_read: int
    books_marked_read: int
    total_time_seconds: int
    chars_read: int
    sessions_count: int
    first_read_at: Optional[str]
    last_read_at: Optional[str]
    highlights_count: int


class ImageCandidate(_Base):
    """Una foto candidata da Wikimedia Commons: `thumb_url` per la griglia,
    `url` quella che `photo-from-url` scarica."""
    title: str
    thumb_url: Optional[str]
    url: Optional[str]


class ImageCandidatePage(_Base):
    items: list[ImageCandidate]
    pagination: Pagination


class ScrapeMissingRequest(_Base):
    """`force` rifa' tutti gli autori ignorando le attese fra un tentativo e
    l'altro."""
    force: bool = False


class NothingToScrape(_Base):
    """Il 200 di `scrape-missing` quando non c'e' nessun autore da provare
    (e nessuna anagrafica da prendere): nessun lavoro in coda."""
    status: Literal["nothing_to_do"]
    skipped_count: int


class UrlRequest(_Base):
    url: str


class AuthorMetadataReset(_Base):
    """La scheda azzerata: `had_metadata` dice se ce n'era una."""
    author_id: int
    had_metadata: bool


# ── Entita' ──────────────────────────────────────────────────────────────

class EntityType(_Base):
    entity_type: Literal["authors", "series", "tags", "publishers"]


class EntityTypePage(_Base):
    items: list[EntityType]
    pagination: Pagination


class AuthorDataStatus(_Base):
    """Per gli autori: che cosa c'e' nella scheda e se e' mai stata cercata.
    `has_bio`, `has_image`, `has_facts` e `scrape_status` sono nulli per un
    autore mai cercato (nessuna scheda)."""
    status: Literal["never_searched", "not_found", "partial", "complete"]
    has_bio: Optional[bool]
    has_image: Optional[bool]
    has_facts: Optional[bool]
    #: L'esito grezzo dell'ultimo tentativo (`ok`, `no_image`, `no_page`,
    #: `blocked`, `error`).
    scrape_status: Optional[str]
    last_scraped_at: Optional[str]


class EntityValue(_Base):
    """Un valore con quanti libri lo portano e in quali biblioteche."""
    value: str
    book_count: int
    library_slugs: list[str]
    #: Se il server ha dei dati trovati online per questo valore (per gli
    #: autori: una scheda con una voce o una biografia).
    known: bool
    #: Solo per gli autori, nullo per gli altri tipi.
    data: Optional[AuthorDataStatus]


class AuthorDataSummary(_Base):
    never_searched: int
    not_found: int
    partial: int
    complete: int


class EntityValuePage(_Base):
    entity_type: str
    items: list[EntityValue]
    pagination: Pagination
    #: Solo per gli autori (sull'elenco intero, non sulla pagina); nullo per
    #: gli altri tipi.
    data_summary: Optional[AuthorDataSummary]


class SimilarGroup(_Base):
    """Valori che si somigliano. `suggested_target` e' un suggerimento (chi
    ha una voce, poi chi ha piu' libri), non una decisione."""
    suggested_target: str
    values: list[EntityValue]
    book_count: int


class SimilarGroupPage(_Base):
    entity_type: str
    items: list[SimilarGroup]
    pagination: Pagination


class DistinctEntityPair(_Base):
    """«Questi due non sono la stessa cosa», detto una volta e ricordato."""
    values: list[str]
    decided_by: Optional[str]
    decided_at: Optional[str]


class DistinctEntityPairPage(_Base):
    entity_type: str
    items: list[DistinctEntityPair]
    pagination: Pagination


class DistinctRequest(_Base):
    #: Almeno due valori: si registrano tutte le coppie fra loro.
    values: list[str]


class DistinctRecorded(_Base):
    recorded_count: int


class DistinctRemoved(_Base):
    removed_count: int


class EntityMergeRequest(_Base):
    """Le grafie da assorbire (`sources`) e quella da tenere (`target`).
    Con una sola sorgente e' una rinomina."""
    sources: list[str]
    target: str


class EntityMergeResult(_Base):
    books_touched: int
    #: Le scritture nella tabella del tipo (rinomine e unioni di righe).
    rows_fixed: int
    #: Le grafie assorbite (senza `target`).
    merged: list[str]
    target: str


class PruneResult(_Base):
    removed_count: int
    #: I primi cinquanta nomi tolti.
    removed_names: list[str]


class DissolveSeriesRequest(_Base):
    series_names: list[str]
    #: Il nome della serie diventa un tag dei suoi libri invece di sparire.
    to_tag: bool = False


class SeriesDissolved(_Base):
    books_touched: int
    to_tag: bool
