"""
Le forme delle risposte di `/api/v1` scritte nella tappa 2 del piano API:
`Book` e `Pagination` (sezioni 3.3 e 3.5). Sono quelle che la sosta 2 porta
all'approvazione.

Le convenzioni: chiavi in `snake_case`; istanti in UTC con la Z
(`2026-12-09T07:30:15Z`, campi `*_at`); date di calendario `YYYY-MM-DD`
(`*_date`); dimensioni con l'unita' nel nome (`size_bytes`). Una collezione
risponde sempre con la busta `{items, pagination}`, mai con un elenco nudo.
"""

import typing
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, model_validator


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _e_un_elenco(tipo) -> bool:
    """`list[...]`, `List[...]` o `Optional[...]` di uno dei due."""
    if typing.get_origin(tipo) is list:
        return True
    return any(typing.get_origin(t) is list for t in typing.get_args(tipo))


class _FromKOReader(_Base):
    """
    Il corpo di una richiesta del plugin KOReader.

    **Un elenco vuoto arriva come `{}`.** La libreria JSON di KOReader
    (luajson) non distingue una tabella Lua vuota usata come elenco da una
    usata come dizionario, e la scrive `{}`. Le rotte vecchie leggevano
    `payload.get(...) or []` e non se ne accorgevano; un modello con un
    campo `list` lo rifiuterebbe (422), e un lettore senza note, o col
    manifesto vuoto, non sincronizzerebbe piu'. Qui, solo per i campi che
    sono elenchi, un `{}` vale `[]`. Un dizionario NON vuoto resta un errore.
    """

    @model_validator(mode="before")
    @classmethod
    def _elenchi_vuoti_di_lua(cls, dati):
        if isinstance(dati, dict):
            for nome, campo in cls.model_fields.items():
                chiave = campo.alias or nome
                if dati.get(chiave) == {} and _e_un_elenco(campo.annotation):
                    dati = {**dati, chiave: []}
        return dati


class Pagination(_Base):
    """La pagina di una collezione. `total` e' nullo se chi chiede ha detto
    `include_total=false` (lo scorrimento infinito, dopo la prima pagina)."""
    total: Optional[int]
    limit: int
    offset: int
    has_more: bool


class BookFile(_Base):
    """Un formato del libro: `EPUB`, `PDF`..."""
    format: str
    size_bytes: Optional[int]


class Book(_Base):
    """
    Un libro, nella forma dell'elenco (senza la descrizione, che sta nel
    dettaglio). `rating` in stelle, da 0 a 5, anche mezze. `read`,
    `reading_progress` (da 0 a 1) e `last_read_at` sono di chi chiede.
    `custom_fields` sono le colonne personalizzate della biblioteca, tranne
    quelle che hanno un campo loro (le pagine, «Letto»).
    """
    id: int
    #: L'identificativo stabile del libro (quello di Calibre e dell'OPF):
    #: non cambia quando il libro cambia biblioteca o id.
    uuid: Optional[str]
    library_slug: str
    library_name: str
    title: str
    title_sort: Optional[str]
    authors: list[str]
    author_sort: Optional[str]
    series: Optional[str]
    series_index: Optional[float]
    tags: list[str]
    publisher: Optional[str]
    languages: list[str]
    identifiers: dict[str, str]
    rating: Optional[float]
    pub_date: Optional[str]
    page_count: Optional[int]
    quality_score: Optional[int]
    formats: list[BookFile]
    has_cover: bool
    #: Nullo se il libro non ha una copertina.
    cover_thumbnail_url: Optional[str]
    read: bool
    reading_progress: Optional[float]
    last_read_at: Optional[str]
    custom_fields: dict[str, Any]
    created_at: Optional[str]
    updated_at: Optional[str]


class BookPage(_Base):
    """Una pagina dell'elenco dei libri."""
    items: list[Book]
    pagination: Pagination


class Contributor(_Base):
    """Un contributore che non e' un autore: `role` e' il codice MARC
    (`trl` traduttore, `edt` curatore, `wpr` prefatore, `aui` autore
    dell'introduzione, `aft` della postfazione, `ann` delle note, `ill`
    illustratore)."""
    name: str
    role: str


class FieldSource(_Base):
    """Da dove viene il valore di un campo: `hand` (scritto da una
    persona), `file` (letto dal file) o il nome di una fonte esterna;
    `by_hand` se l'ha scelto una persona."""
    source: str
    by_hand: bool
    set_at: Optional[str]


class BookDetail(Book):
    """Un libro col dettaglio: in piu' dell'elenco, la descrizione (HTML
    ripulito: si puo' mostrare cosi' com'e'), i dati dell'edizione
    (sottotitolo, contributori, collana, titolo e lingua originali, anno
    della prima pubblicazione) e la provenienza dei campi."""
    description: Optional[str]
    subtitle: Optional[str]
    contributors: list[Contributor]
    collection: Optional[str]
    collection_number: Optional[str]
    original_title: Optional[str]
    original_language: Optional[str]
    first_published: Optional[int]
    field_sources: dict[str, FieldSource]
    cover_in_file: bool = False


class FieldValue(_Base):
    """Un valore di un campo e quanti libri lo hanno."""
    value: str
    count: int


class FieldValues(_Base):
    """I valori distinti di ogni campo (il Navigatore), sui libri che
    corrispondono alla ricerca: `tags`, `author`, `series`, `formats`,
    `publisher`, `language`, `rating`, e `#etichetta` per le colonne."""
    fields: dict[str, list[FieldValue]]


class PaginationHint(_Base):
    """Se il sito deve chiedere i libri a pagine o tutti insieme, per QUESTA
    biblioteca (l'impostazione «library_pagination»)."""
    total: int
    paginated: bool
    page_size: int
    mode: str
    threshold: int


class BulkUpdateResult(_Base):
    """Quanti libri ha cambiato una modifica in blocco, su quanti chiesti."""
    updated: int
    requested: int


class TrashedBook(_Base):
    """Un libro nel cestino: `expires_at` e' quando parte la cancellazione
    vera, 30 giorni dopo `deleted_at`."""
    book_id: int
    library_slug: str
    library_name: Optional[str]
    title: str
    authors: list[str]
    deleted_at: Optional[str]
    expires_at: Optional[str]


class TrashPage(_Base):
    items: list[TrashedBook]
    pagination: Pagination


class TrashCount(_Base):
    count: int


class BookTrashed(_Base):
    """Il libro e' nel cestino; `device_copies` copie sui lettori sono in
    rimozione."""
    book_id: int
    library_slug: str
    device_copies: int
    expires_at: Optional[str]


class DeviceThatHadIt(_Base):
    device_id: int
    device_name: Optional[str]
    format: Optional[str]


class BookRestored(_Base):
    """Il libro e' uscito dal cestino. `devices_that_had_it`: i lettori che
    la copia l'avevano gia' tolta (non torna da sola)."""
    book_id: int
    library_slug: str
    copies_kept: int
    devices_that_had_it: list[DeviceThatHadIt]


class BookPurged(_Base):
    """La cancellazione vera: database e file."""
    book_id: int
    details: dict[str, Any]


class TrashEmptied(_Base):
    deleted: list[int]
    failed: list[dict[str, Any]]
