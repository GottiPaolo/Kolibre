"""
Le impostazioni del server nella nuova API (tappa 3 del piano API, gruppo
3, parte 3a): `GET` e `PATCH /api/v1/settings`.

**Da zero.** Le impostazioni globali erano dieci, ciascuna con la sua coppia
di rotte `GET`/`PUT` sotto `/api/kolibre/settings/...`: la pagina
Impostazioni ne faceva dieci letture all'apertura. Qui sono un oggetto solo,
in quattro sezioni (deciso nella sezione 0 del piano, domanda 5; la quinta,
`opds`, e' stata tolta con lo stacco della 7a, Q75):

    reading     come si stimano le pagine, se il lettore web conta come
                lettura, sotto quanti secondi una sessione non conta
    pagination  da quanti elementi in su si impagina: biblioteca, ingest, autori
    wikipedia   se si cercano gli autori nuovi, e in quali lingue
    fulltext    il tetto dell'indice della ricerca nel testo, in GB

`Settings` e' la lettura, tutta. `SettingsPatch` e' la modifica: ogni campo
e' facoltativo, anche dentro le sezioni, e cambia solo quello che si manda.
"""

from typing import List, Literal, Optional

from pydantic import Field

from .schemas_v1 import _Base


# ── La lettura ─────────────────────────────────────────────────────────────

class PageCountSettings(_Base):
    #: `words` o `chars`: su quale misura si stima una pagina (un PDF le
    #: pagine le ha, e si contano).
    mode: Literal["words", "chars"]
    words_per_page: int
    chars_per_page: int


class ReadingSettings(_Base):
    page_count: PageCountSettings
    #: Se leggere nel browser conta come lettura (spento di preimpostazione).
    web_reader_tracking: bool
    #: Sotto questa durata una sessione non entra nelle statistiche (0-3600).
    stats_session_threshold_seconds: int


class PaginationSettings(_Base):
    #: `auto` impagina oltre la soglia, `always` sempre, `never` mai.
    mode: Literal["auto", "always", "never"]
    threshold: int
    page_size: int


class PaginationSection(_Base):
    library: PaginationSettings
    ingest: PaginationSettings
    authors: PaginationSettings


class WikipediaSettings(_Base):
    #: Se all'importazione si cercano su Wikipedia gli autori nuovi.
    auto_scrape: bool
    #: I codici delle lingue, nell'ordine scritto.
    languages: List[str]


class FulltextSettings(_Base):
    #: Il tetto dell'indice in GB; 0 vuol dire nessun tetto.
    limit_gb: float


class MetadataSourceSetting(_Base):
    #: La fonte (services/metadata_sources.py, FONTI).
    key: str
    enabled: bool


class MetadataSettings(_Base):
    #: Le fonti dei metadati nell'ordine in cui si interrogano (dopo quelle
    #: forti nella lingua del libro), accese o spente (tappa M2).
    sources: List[MetadataSourceSetting]




class Settings(_Base):
    reading: ReadingSettings
    pagination: PaginationSection
    wikipedia: WikipediaSettings
    fulltext: FulltextSettings
    metadata: MetadataSettings


# ── La modifica ────────────────────────────────────────────────────────────
#
# I tipi sono stretti: un numero di parole per pagina che e' una parola
# («trecento») qui e' un 422, e non arriva al servizio. I limiti invece
# restano quelli dei setter (services/app_settings.py): un valore fuori
# viene riportato nei limiti, e la risposta dice il valore salvato.

class PageCountPatch(_Base):
    mode: Optional[Literal["words", "chars"]] = None
    words_per_page: Optional[int] = Field(None, ge=1)
    chars_per_page: Optional[int] = Field(None, ge=1)


class ReadingPatch(_Base):
    page_count: Optional[PageCountPatch] = None
    web_reader_tracking: Optional[bool] = None
    stats_session_threshold_seconds: Optional[int] = None


class PaginationPatch(_Base):
    mode: Optional[Literal["auto", "always", "never"]] = None
    threshold: Optional[int] = None
    page_size: Optional[int] = None


class PaginationSectionPatch(_Base):
    library: Optional[PaginationPatch] = None
    ingest: Optional[PaginationPatch] = None
    authors: Optional[PaginationPatch] = None


class WikipediaPatch(_Base):
    auto_scrape: Optional[bool] = None
    languages: Optional[List[str]] = None


class FulltextPatch(_Base):
    limit_gb: Optional[float] = None


class MetadataSourcePatch(_Base):
    key: str
    enabled: Optional[bool] = None


class MetadataPatch(_Base):
    #: Il nuovo ordine (le fonti non nominate restano dopo, come erano), e
    #: per ognuna se e' accesa.
    sources: Optional[List[MetadataSourcePatch]] = None




class SettingsPatch(_Base):
    reading: Optional[ReadingPatch] = None
    pagination: Optional[PaginationSectionPatch] = None
    wikipedia: Optional[WikipediaPatch] = None
    fulltext: Optional[FulltextPatch] = None
    metadata: Optional[MetadataPatch] = None
