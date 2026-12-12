"""
I modelli delle risposte di `/api/v1/libraries` (tappa 3 del piano API,
gruppo 2, sezione 4.3): l'elenco, la modifica, il cestino, i permessi, il
proprietario, le colonne personalizzate e le rotte del plugin di Calibre.

Le convenzioni sono quelle di schemas_v1.py: nomi inglesi in snake_case,
istanti con la Z, la busta di paginazione per gli elenchi, nessun campo in
piu' (`extra="forbid"`). La biblioteca si chiama per il suo `slug` (la
cartella): e' cio' che compare negli indirizzi del sito e nelle altre rotte
(`library_slug`). Il percorso sul disco del server non esce piu'.
"""

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict

from .schemas_v1 import Pagination


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LibraryUser(_Base):
    id: int
    username: str


class Library(_Base):
    """
    Una biblioteca, come la vede chi chiede. `position` e' il suo posto
    nell'ordine dell'installazione; la prima (`is_default`) e' quella che il
    sito apre se non se ne sceglie una. `can_*` dicono che cosa chi chiede
    ci puo' fare: il sito nasconde i comandi invece di offrirli e
    rispondere 403.
    """
    id: int
    slug: str
    name: str
    owner: Optional[LibraryUser]
    shared_with: list[str]
    position: int
    is_default: bool
    can_edit: bool
    can_share: bool
    can_delete: bool
    quality_enabled: bool
    fulltext_enabled: bool
    books_count: int
    authors_count: int
    size_bytes: int


class LibraryPage(_Base):
    items: list[Library]
    pagination: Pagination


class LibraryOrder(_Base):
    """L'ordine delle biblioteche, per id: la prima e' la predefinita."""
    order: list[int]


class LibraryTrashed(_Base):
    """La biblioteca e' nel cestino: quanti libri, e quante copie sui
    lettori si tolgono al prossimo Sync."""
    library_id: int
    library_slug: str
    books: int
    device_copies: int
    devices_remembered: int


class TrashedLibrary(_Base):
    id: int
    slug: str
    name: str
    owner: Optional[str]
    deleted_at: Optional[str]
    deleted_by: Optional[str]
    books_count: int
    size_bytes: int
    can_restore: bool
    can_delete_forever: bool


class TrashedLibraryPage(_Base):
    items: list[TrashedLibrary]
    pagination: Pagination


class LibraryDeletionImpact(_Base):
    """Che cosa sparisce cancellando per sempre una biblioteca nel cestino."""
    library_id: int
    library_slug: str
    name: str
    books: int
    notes: int
    sessions: int
    positions: int
    coverage: int
    page_reads: int
    devices: int
    shared_with: list[str]
    explanation: str


class LibraryRestored(_Base):
    library_id: int
    library_slug: str
    name: str
    copies_kept: int
    devices_that_had_it: list[dict[str, Any]]
    books_expiring: Any = None


class LibraryPurged(_Base):
    """La cancellazione per sempre: i conti di cio' che e' sparito. Le note
    dei suoi libri sono state salvate prima in un file sul server
    (`notes_file_name`)."""
    library_id: int
    library_slug: str
    name: str
    books: int
    notes: int
    sessions: int
    notes_saved: int
    notes_file_name: Optional[str]
    folder_left: bool


class LibraryShare(_Base):
    """L'accesso di una persona alla biblioteca. I tre gradini sono
    cumulativi: chi gestisce condivide, chi condivide (di solito) modifica."""
    user_id: int
    username: str
    can_edit: bool
    can_share: bool
    can_manage: bool


class LibraryPermissions(_Base):
    library_slug: str
    owner: Optional[LibraryUser]
    #: Se chi chiede puo' togliere accessi e abbassare permessi.
    can_manage: bool
    shares: list[LibraryShare]


class PermissionGrant(_Base):
    """Il corpo di `PUT .../permissions/{user_id}`: i permessi voluti, tutti e
    tre (un campo omesso vale falso, come nel sito)."""
    can_edit: bool = False
    can_share: bool = False
    can_manage: bool = False


class PermissionRevoked(_Base):
    library_slug: str
    user_id: int
    #: Falso se la persona non aveva accesso: niente da togliere.
    revoked: bool


class OwnerChange(_Base):
    user_id: int


class OwnerChanged(_Base):
    library_slug: str
    owner: LibraryUser


class CustomColumn(_Base):
    """Una colonna personalizzata della biblioteca. `label` e' il nome
    tecnico (senza `#`), `name` quello che si legge."""
    id: int
    label: str
    name: str
    datatype: str
    display: dict[str, Any]


class CustomColumnPage(_Base):
    items: list[CustomColumn]
    pagination: Pagination


class CustomColumnCreate(_Base):
    label: str
    name: str
    datatype: str
    display: Optional[dict[str, Any]] = None


class CustomColumnCreated(_Base):
    id: int
    label: str


class CustomColumnDeleted(_Base):
    label: str


class LibraryCreate(_Base):
    name: str


class LibraryUpdate(_Base):
    """I campi di `PATCH /{library_slug}`: un campo omesso non si tocca."""
    quality_enabled: Optional[bool] = None
    fulltext_enabled: Optional[bool] = None


class FulltextFile(_Base):
    available: bool
    size_bytes: int


class SyncManifest(_Base):
    """
    Il piano del plugin di Calibre per scaricare una biblioteca: le colonne
    personalizzate, l'indice della ricerca nel testo e quanti libri. **Leggero
    per scelta:** i libri si chiedono poi a pagine con `GET /api/v1/books`,
    i file con `/download` e le copertine con `/cover`.
    """
    library_slug: str
    name: str
    custom_columns: list[CustomColumn]
    fulltext: FulltextFile
    total_books: int


class BookUploaded(_Base):
    book_id: int
    library_slug: str
    formats: list[str]
