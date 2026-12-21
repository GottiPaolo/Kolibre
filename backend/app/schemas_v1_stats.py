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

from typing import Any, Literal, Optional

from pydantic import Field

from .schemas_v1 import Pagination, _Base


# ── Statistiche: il riassunto ────────────────────────────────────────────

class StatsThresholds(_Base):
    """Le soglie della pulizia delle statistiche (velocita' tipica, lenta,
    di sfoglio), ricalcolate da sole sui dati. Nulle finche' i dati non
    bastano a tararle. `window_days` nullo: tutta la storia."""
    typical_speed_cps: Optional[float]
    slow_speed_cps: Optional[float]
    skim_threshold_cps: Optional[float]
    rows_used: int
    window_days: Optional[int]
    computed_at: Optional[str]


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


class StatsSummary(_Base):
    """
    I numeri grandi della pagina Statistiche, di chi chiede, sull'ambito
    chiesto (una biblioteca o tutte). `total_books_completed` conta i libri
    spuntati come letti, non dedotti dalle sessioni. `note_time_seconds`,
    `chars_new` e `chars_reread` esistono solo dove c'e' la misura in
    caratteri. `longest_streak_start_day` e `..._end_day` sono giorni.
    """
    total_time_seconds: int
    total_books: int
    total_pages: int
    total_chars: int
    chars_time_seconds: int
    note_time_seconds: int
    chars_new: int
    chars_reread: int
    thresholds: Optional[StatsThresholds]
    total_books_completed: int
    year_time_seconds: int
    year_books: int
    year_pages: int
    best_day_seconds: int
    longest_session_seconds: int
    longest_book_title: Optional[str]
    longest_book_pages: int
    best_year: Optional[int]
    best_year_books: int
    longest_book_by_time_title: Optional[str]
    longest_book_by_time_seconds: int
    top_author_by_time_name: Optional[str]
    top_author_by_time_seconds: int
    longest_streak_days: int
    longest_streak_start_day: Optional[str]
    longest_streak_end_day: Optional[str]


# ── Statistiche: le sessioni e la linea del tempo ────────────────────────

class ReadingSession(_Base):
    """
    Una sessione di lettura di chi chiede, coi metadati del libro attaccati
    (sono quelli su cui la pagina costruisce ogni raggruppamento).
    `reading_day` e' il giorno, `started_at` l'istante. `chars_read` e' la
    misura vera dove c'e' (`exact` vero), la stima altrove; `char_start` e
    `char_end` ci sono solo sulle sessioni esatte. `clean_duration_seconds`,
    `note_time_seconds` e `chars_new` sono le colonne ripulite, nulle dove
    non si sono potute calcolare. `source`: `koreader` o `web`. `decade` e'
    una stringa (`"1860"`).
    """
    reading_day: str
    started_at: str
    book_id: Optional[int]
    book_title: str
    author: str
    format: str
    device_name: str
    source: str
    duration_seconds: int
    pages_read: int
    chars_read: int
    char_start: Optional[int]
    char_end: Optional[int]
    exact: bool
    chars_new: Optional[int]
    note_time_seconds: Optional[int]
    clean_duration_seconds: Optional[int]
    series: Optional[str]
    tags: list[str]
    language: Optional[str]
    publisher: Optional[str]
    rating: Optional[float]
    decade: Optional[str]


class ReadingSessionPage(_Base):
    items: list[ReadingSession]
    pagination: Pagination


class TimelineDay(_Base):
    """Quanto si e' letto in un giorno."""
    reading_day: str
    duration_seconds: int


class Timeline(_Base):
    """I giorni con almeno una lettura, dal piu' vecchio, negli ultimi
    `days` giorni."""
    items: list[TimelineDay]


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


class HighlightIntensityBook(_Base):
    """Un libro della classifica: le note di chi chiede ogni centomila
    caratteri letti."""
    title: str
    author: str
    highlight_count: int
    chars_read: int
    highlights_per_100k_chars: float


class HighlightIntensity(_Base):
    """
    Quali libri hanno fatto fermare di piu' chi chiede. `total_books`
    sono i libri in classifica (prima del taglio a `limit`);
    `books_without_chars_read` quelli esclusi perche' non si sa quanto se
    ne e' letto (senza denominatore la misura non si fa).
    """
    books: list[HighlightIntensityBook]
    total_books: int
    books_without_chars_read: int
    total_highlights: int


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


class RecomputeStatsRequest(_Base):
    """Il corpo di `POST /api/v1/stats/recompute`. `me` (di serie): i
    lettori e le statistiche di chi chiede. `all`: tutto il server, solo per
    un amministratore."""
    scope: Literal["me", "all"] = "me"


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
    """Le sessioni nate rileggendo i depositi dei lettori in `device_ids`."""
    file_hash: str
    book_id: int
    sessions_added: int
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


# ── Statistiche: i grafici salvati ───────────────────────────────────────

class Chart(_Base):
    """
    La **configurazione** di un grafico del costruttore (non i dati, che si
    ricalcolano dalle sessioni e dalla linea del tempo). Di chi l'ha
    salvato, e solo suo. `library_slug` e' l'ambito (`*`: tutte le
    biblioteche). Su un grafico salvato prima della seconda versione,
    `group_by_secondary` e' nullo, `chart_mode` `grouped` e `filters` `{}`.
    """
    id: int
    library_slug: str
    name: str
    chart_type: str
    data_source: str
    group_by: Optional[str]
    metric: Optional[str]
    group_by_secondary: Optional[str]
    chart_mode: str
    filters: dict[str, Any]
    sort_by: Optional[str]
    sort_order: Optional[str]
    created_at: Optional[str]


class Charts(_Base):
    """I grafici di chi chiede su un ambito, dal piu' recente."""
    items: list[Chart]


class ChartCreate(_Base):
    """Il corpo di `POST` e `PUT`: la configurazione intera. Senza
    `library_slug`, la prima biblioteca che chi chiede vede."""
    library_slug: Optional[str] = None
    name: str = Field(min_length=1)
    chart_type: str
    data_source: str
    group_by: str
    metric: Optional[str] = "duration_sum"
    group_by_secondary: Optional[str] = None
    chart_mode: Optional[str] = "grouped"
    filters: Optional[dict[str, Any]] = None
    sort_by: Optional[str] = None
    sort_order: Optional[str] = None


class ChartPatch(_Base):
    """Il corpo di `PATCH`: solo i campi da cambiare."""
    library_slug: Optional[str] = None
    name: Optional[str] = Field(None, min_length=1)
    chart_type: Optional[str] = None
    data_source: Optional[str] = None
    group_by: Optional[str] = None
    metric: Optional[str] = None
    group_by_secondary: Optional[str] = None
    chart_mode: Optional[str] = None
    filters: Optional[dict[str, Any]] = None
    sort_by: Optional[str] = None
    sort_order: Optional[str] = None


class ChartDeleted(_Base):
    chart_id: int
    deleted: bool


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
