"""
Le forme delle rotte `/api/v1` della tappa 3 (gruppo 2) che lavorano su una
biblioteca intera: qualita' degli EPUB, ricerca nel testo, manutenzione e
importazione (api/libraries_v1_jobs.py).

Le convenzioni sono quelle di schemas_v1.py: chiavi in `snake_case`,
istanti in UTC con la Z nei campi `*_at`, dimensioni con l'unita' nel nome.
Una collezione risponde con la busta `{items, pagination}`. Una rotta che
mette in coda un lavoro risponde 202 con `{"job": <Lavoro>}`, la forma di
`/api/v1/jobs` (`JobAccepted`, schemas_v1_actions.py).

Qui stanno sia le risposte sia i corpi delle richieste: tutti rifiutano i
campi che non conoscono (`extra="forbid"`).
"""

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .schemas_risposte import Job
from .schemas_v1 import Pagination


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ── Qualita' ─────────────────────────────────────────────────────────────

class QualityProgress(_Base):
    """L'avanzamento del lavoro della qualita' di questa biblioteca."""
    done: int
    total: int
    errors: int


class QualityStatus(_Base):
    """
    I conti della qualita' degli EPUB di una biblioteca. `measure_version` e'
    la versione della misura in uso; `outdated_count` quanti libri sono stati
    misurati con una versione piu' vecchia (si rifanno da soli, in fondo alla
    coda). `active_job_id` e `progress` ci sono mentre un lavoro
    `library.analyze_quality` di questa biblioteca e' in coda o in corso.
    """
    library_slug: str
    enabled: bool
    measure_version: str
    analyzed_count: int
    total_epubs: int
    not_ready_count: int
    error_count: int
    outdated_count: int
    active_job_id: Optional[int]
    progress: Optional[QualityProgress]


class QualityBook(_Base):
    """
    Una riga della tabella della qualita'. `status` e' `ok` o
    `analysis_error` (allora `score` e' nullo ed `error` dice perche').
    `dimensions` sono i punteggi da 0 a 100 delle dimensioni della misura,
    coi nomi che la misura da' loro (possono aggiungersene).
    """
    book_id: int
    title: str
    author: Optional[str]
    status: Literal["ok", "analysis_error"]
    score: Optional[int]
    is_ready: Optional[bool]
    dimensions: dict[str, Any]
    defects_count: int
    error: Optional[str]


class QualityBookPage(_Base):
    items: list[QualityBook]
    pagination: Pagination


class BookQuality(_Base):
    """
    La qualita' dell'EPUB di un libro. `result` e' il documento intero della
    misura, cosi' come la misura lo scrive (services/qualita_epub.py: le sue
    chiavi sono quelle della misura, non si rimodellano); nullo se l'analisi
    non e' riuscita.
    """
    book_id: int
    status: Literal["ok", "analysis_error"]
    score: Optional[int]
    is_ready: Optional[bool]
    measure_version: str
    analyzed_at: Optional[str]
    error: Optional[str]
    result: Optional[dict[str, Any]]


class AnalyzeQualityRequest(_Base):
    """Il corpo (facoltativo) di `POST .../quality/analyze`. `force` rifa'
    anche i libri che hanno gia' un punteggio."""
    force: bool = False


# ── Ricerca nel testo ────────────────────────────────────────────────────

class FulltextProgress(_Base):
    """L'ultima indicizzazione della biblioteca: `running` finche' e' in
    coda o in corso; `stopped_by_limit` a lavoro finito, se si e' fermata
    perche' l'indice ha raggiunto il tetto."""
    done: int
    total: int
    running: bool
    stopped_by_limit: Optional[bool] = None


class FulltextStatus(_Base):
    """
    La ricerca nel testo di una biblioteca. `size_bytes` e' quanto pesa
    l'indice, `limit_gb` il tetto (0 = nessuno), `limit_reached` se l'ha
    raggiunto: allora non si indicizza altro, ma quello che c'e' resta
    cercabile.
    """
    library_slug: str
    enabled: bool
    indexed_books_count: int
    total_books: int
    active_job_id: Optional[int]
    progress: Optional[FulltextProgress]
    size_bytes: int
    limit_gb: float
    limit_reached: bool


class IndexFulltextRequest(_Base):
    """Il corpo (facoltativo) di `POST .../fulltext/index`: `incremental`
    salta i libri gia' indicizzati e non piu' modificati, `rebuild` li rifa'
    tutti."""
    mode: Literal["incremental", "rebuild"] = "incremental"


class FulltextHit(_Base):
    """Un libro trovato. `snippet_html` e' il brano, in HTML sicuro, con
    `<b>` attorno alle parole cercate."""
    book_id: int
    library_slug: str
    title: str
    authors: list[str]
    format: str
    cover_url: str
    snippet_html: str


class FulltextSearchPage(_Base):
    """I libri trovati, i piu' pertinenti per primi. `pagination.total` e'
    nullo: l'indice non conta tutti i risultati."""
    items: list[FulltextHit]
    pagination: Pagination


# ── Manutenzione ─────────────────────────────────────────────────────────

class RecomputePagesRequest(_Base):
    """Il corpo (facoltativo) di `POST .../recompute-pages`: `only_missing`
    solo i libri senza pagine, `book_ids` solo quei libri (della
    biblioteca). Senza, tutti."""
    only_missing: bool = False
    book_ids: Optional[list[int]] = None


class AlignOpfRequest(_Base):
    """Il corpo (facoltativo) di `POST .../align-opf`. Con `dry_run` (vero se
    non lo si dice, come nella rotta vecchia fino alla 7a) il lavoro
    confronta e basta:
    il risultato dice quanti e quali libri si riscriverebbero."""
    dry_run: bool = True


class RepairPathsRequest(_Base):
    """Il corpo (facoltativo) di `POST .../repair-paths`: `book_ids` solo
    quei libri, `limit` al massimo tanti (0 = tutti)."""
    book_ids: Optional[list[int]] = None
    limit: int = Field(0, ge=0)


class PathIssue(_Base):
    """Un libro che non sta dove Calibre lo metterebbe. `missing`: la sua
    cartella non c'e', e non si puo' sistemare."""
    book_id: int
    title: str
    author: str
    path: str
    new_path: str
    rename_files: bool
    reason: str
    missing: bool


class PathIssues(_Base):
    """Quanti libri sono fuori posto (i conti veri) e alcuni esempi
    (`sample` quelli spostabili, `missing_sample` quelli senza cartella,
    al massimo `limit` ciascuno)."""
    library_slug: str
    total: int
    movable: int
    missing: int
    sample: list[PathIssue]
    missing_sample: list[PathIssue]


# ── Importazione ─────────────────────────────────────────────────────────

class LibraryImportRequest(_Base):
    """Il corpo di `POST /api/v1/libraries/import`: il nome della biblioteca
    e la cartella sul server dove sta la biblioteca di Calibre."""
    name: str = Field(min_length=1)
    path: str = Field(min_length=1)


class LibraryImportAccepted(_Base):
    """
    La risposta 202 dell'importazione: la biblioteca e' nata, e `job` e' il
    ricalcolo di pagine e impronte dei suoi libri
    (`library.recompute_after_import`). `follow_up_jobs` sono gli altri
    lavori messi in coda: la qualita' e la ricerca nel testo, se accese per
    la biblioteca.
    """
    job: Job
    library_slug: str
    follow_up_jobs: list[Job]
