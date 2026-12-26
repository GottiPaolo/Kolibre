"""
Le forme delle rotte `/api/v1` delle statistiche di lettura, dei dizionari e
del vocabolario (tappa 3 del piano API, gruppo 3, parte 3c; sezione 4.9):
api/stats_v1.py, api/dictionaries_v1.py, api/vocabulary_v1.py.

Le convenzioni sono quelle di schemas_v1.py: chiavi in inglese e
`snake_case`; istanti in UTC con la Z nei campi `*_at`; giorni `YYYY-MM-DD`
nei campi `*_day`; durate con l'unita' nel nome (`duration_seconds`). Una
collezione lunga risponde con la busta `{items, pagination}`; una corta
(i grafici di una persona, i giorni della linea del tempo, i dizionari che
il server sa installare) con `{items}`, mai con un elenco nudo.

**Le rotte vecchie parlavano in parte italiano** (`libri`, `totale`,
`senza_anagrafica`, `dispositivi`, `parole`, `in_comune`) **e in parte
camelCase** (`bytesLabel`), come le funzioni dei servizi che queste rotte
chiamano ancora: qui tutte le chiavi sono in inglese. Le rotte vecchie sono
state tolte con lo stacco della 7a.

Qui stanno sia le risposte sia i corpi delle richieste: i corpi rifiutano i
campi che non conoscono (`extra="forbid"`), cosi' un nome sbagliato in una
richiesta e' un 422 e non un campo ignorato in silenzio.
"""

from typing import Literal, Optional

from pydantic import Field

from .schemas_v1 import Pagination, _Base


# ── Statistiche: le righe di lettura ─────────────────────────────────────

class ReadingRowsStatus(_Base):
    """
    Le righe di lettura di tutte le persone per stato della conversione in
    caratteri (`exact`, `no_text`, `book_missing`, `not_epub`, `failed`,
    `pending` per quelle in coda), e quelle `book_missing` divise per
    ritento: ogni giorno (i primi 30 giorni), ogni settimana (fino a 180),
    ferme (oltre). `books_stopped` e' quanti libri hanno righe ferme: e' il
    numero che fa vedere un libro sparito per sempre.
    """
    by_state: dict[str, int]
    book_missing_daily: int
    book_missing_weekly: int
    book_missing_stopped: int
    books_stopped: int


# ── Statistiche: la biblioteca ───────────────────────────────────────────

class RankedValue(_Base):
    """Una riga di una classifica: `percent` e' sul massimo della
    classifica (la barra piu' lunga fa cento)."""
    label: str
    count: int
    percent: int


class FormatShare(_Base):
    """Un formato: `percent` e' sul totale (una torta)."""
    format: str
    count: int
    percent: int


class FormatStorage(_Base):
    """Lo spazio di un formato: `size_bytes` e `percent` sul totale."""
    format: str
    size_bytes: int
    percent: int


class AuthorPages(_Base):
    name: str
    pages: int
    percent: int


class AuthorStorage(_Base):
    name: str
    size_bytes: int
    percent: int


class LibraryOverview(_Base):
    """
    Le statistiche di catalogo di una biblioteca, contate sul server.
    `metadata_percent`: quanto sono completi i metadati (descrizione,
    etichette, serie, ISBN), da 0 a 100. `page_buckets` ha le etichette
    `short` (meno di 150 pagine), `medium` (150-400) e `long`; `ratings`
    da `5` a `1` e `unrated`; `languages` usa `unknown` per i libri senza
    lingua.
    """
    library_slug: str
    total_books: int
    unique_authors: int
    unique_series: int
    metadata_percent: int
    formats: list[FormatShare]
    format_storage: list[FormatStorage]
    top_authors: list[RankedValue]
    top_series: list[RankedValue]
    page_buckets: list[RankedValue]
    author_pages: list[AuthorPages]
    author_storage: list[AuthorStorage]
    ratings: list[RankedValue]
    languages: list[RankedValue]
    tags: list[RankedValue]


class CompletedBook(_Base):
    """Un libro che chi chiede ha spuntato come letto, con l'anagrafica del
    primo autore (nulla se non si conosce)."""
    library_slug: str
    book_id: int
    title: str
    author: str
    authors: list[str]
    pages: int
    decade: Optional[str]
    language: Optional[str]
    rating: Optional[float]
    author_birth_year: Optional[int]
    author_death_year: Optional[int]
    author_gender: Optional[str]
    author_nationality: Optional[str]
    author_occupations: list[str]


class CompletedBooks(_Base):
    """I libri letti di chi chiede, in tutte le biblioteche che legge.
    `authors_without_profile`: i primi autori di cui non si ha l'anagrafica,
    cioe' quelli che le statistiche sugli autori non contano."""
    items: list[CompletedBook]
    total: int
    authors_without_profile: list[str]


# ── Statistiche: le letture fuori biblioteca ─────────────────────────────

class ForeignReadingDevice(_Base):
    """Un lettore di chi chiede che ha letto il libro, con le sue misure."""
    device_id: int
    device_name: str
    duration_seconds: int
    pages: int
    last_opened_at: Optional[str]


class ForeignReading(_Base):
    """
    Un libro letto sui lettori di chi chiede che Kolibre non riconosce: la
    chiave e' l'impronta del file (`file_hash`, quella parziale di
    KOReader), mai il titolo. Titolo e autori sono quelli del lettore che
    l'ha aperto per ultimo. `hidden`: nascosto da chi chiede.
    """
    file_hash: str
    title: Optional[str]
    authors: Optional[str]
    last_opened_at: Optional[str]
    hidden: bool
    devices: list[ForeignReadingDevice]


class ForeignReadings(_Base):
    """`visible_count` conta le letture non nascoste."""
    visible_count: int
    items: list[ForeignReading]


class ForeignReadingAssign(_Base):
    """«Questo e' il libro X»: l'impronta diventa un'impronta storica del
    libro `book_id`."""
    file_hash: str = Field(min_length=1)
    book_id: int


class ForeignReadingAssigned(_Base):
    """Le righe di lettura che hanno preso il libro (A7i): quelle arrivate
    senza libro piu' lo storico di KOReader di quel file, di tutti.
    `device_ids`: i lettori di chi chiede che hanno letto quel file."""
    file_hash: str
    book_id: int
    rows_added: int
    pages_added: int
    device_ids: list[int]


class ForeignReadingRef(_Base):
    """Il corpo di `hide` e `unhide`."""
    file_hash: str = Field(min_length=1)


class ForeignReadingVisibility(_Base):
    """Com'e' adesso la lettura per chi chiede. `changed` falso: era gia'
    cosi'."""
    file_hash: str
    hidden: bool
    changed: bool


# ── Dizionari ────────────────────────────────────────────────────────────

class DictionaryDefinition(_Base):
    """Una definizione trovata, senza salvare niente. `source` dice da dove
    viene: il dizionario installato sul server o Wiktionary."""
    word: str
    definition: str
    source: str


class Dictionary(_Base):
    """Un dizionario che il server sa installare, col suo stato su questo
    server. `book_name` e `word_count` vengono dal dizionario installato e
    sono nulli se non lo e'. `attribution`: la licenza e la fonte."""
    language: str
    display_name: str
    attribution: str
    installed: bool
    book_name: Optional[str]
    word_count: Optional[int]


class Dictionaries(_Base):
    items: list[Dictionary]


class DictionaryRemoved(_Base):
    language: str
    removed: bool


# ── Vocabolario ──────────────────────────────────────────────────────────

class VocabularyEntry(_Base):
    """
    Una parola cercata da chi chiede, da un suo lettore KOReader o dal
    lettore web. **`id` non e' un numero**: e' `device:<n>` o `web:<n>`,
    perche' l'elenco mescola due tabelle. `source_label` e' il nome del
    lettore per le parole dei lettori, vuoto per quelle del lettore web.
    `library_slug` e `book_id` sono nulli per una parola di un lettore
    (KOReader sa il titolo, non quale libro sia).
    """
    id: str
    source: Literal["device", "web"]
    source_label: str
    word: str
    highlight: Optional[str]
    book_title: Optional[str]
    library_slug: Optional[str]
    book_id: Optional[int]
    context_before: Optional[str]
    context_after: Optional[str]
    created_at: Optional[str]
    definition: Optional[str]
    definition_source: Optional[str]
    definition_fetched_at: Optional[str]


class VocabularyPage(_Base):
    """Le parole di chi chiede, dalla piu' recente."""
    items: list[VocabularyEntry]
    pagination: Pagination


class VocabularyEntryCreate(_Base):
    """«Aggiungi al vocabolario» dal lettore web. La stessa parola cercata
    di nuovo aggiorna il suo contesto, non fa una riga nuova. `definition`
    e `definition_source` se il lettore l'ha gia' cercata."""
    book_id: int
    word: str = Field(min_length=1)
    highlight: Optional[str] = None
    context_before: Optional[str] = None
    context_after: Optional[str] = None
    definition: Optional[str] = None
    definition_source: Optional[str] = None


class VocabularyOverlapPeer(_Base):
    device_id: int
    device_name: str
    #: Quante parole identiche questi due lettori hanno in comune.
    shared_word_count: int


class VocabularyOverlapDevice(_Base):
    """Quante parole ha un lettore di chi chiede, e con quali altri suoi
    lettori ne ha in comune (solo quelli con qualcosa in comune)."""
    device_id: int
    device_name: str
    word_count: int
    shared_with: list[VocabularyOverlapPeer]


class VocabularyOverlaps(_Base):
    devices: list[VocabularyOverlapDevice]
