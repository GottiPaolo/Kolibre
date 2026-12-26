"""
I modelli di `/api/v1` per l'accesso, le persone, i token d'applicazione e
gli inviti di accoppiamento (tappa 3 del piano API, parte 3a; sezioni 4.1,
righe 2-6, e 4.2, righe 23-36).

**Da zero.** Una persona entra con nome e password (`POST
/api/v1/auth/token`) e riceve un token di sessione (un JWT). Con quello
legge e cambia il suo profilo, le sue preferenze e la sua foto, vede chi
altro c'e' sull'installazione e, se ha il permesso, crea persone e ne
cambia i permessi. Un programma (il plugin di Obsidian, uno script, il
client nativo) invece non dovrebbe conoscere la password: per lui ci sono
i **token d'applicazione** (`kolibre_app_...`), che la persona crea dal
sito, e gli **inviti**, un codice usa e getta che il programma scambia da
se' col suo token.

Le convenzioni sono quelle di schemas_v1.py: nomi inglesi in snake_case,
istanti con la Z, la busta di paginazione per gli elenchi, nessun campo in
piu' (`extra="forbid"`). **Nessun modello qui ha un campo per l'hash della
password o per l'impronta di un token**: non e' un filtro applicato a
valle, e' che la forma non ha dove metterli, e `extra="forbid"` fa cadere
la prova se una rotta provasse a mandarli.
"""

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt

from .schemas_v1 import Pagination


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ── L'accesso ────────────────────────────────────────────────────────────

class LoginRequest(_Base):
    """Il corpo JSON di `POST /api/v1/auth/token`. La stessa rotta accetta
    anche il form OAuth2 (`username`, `password`), come la vecchia `/token`."""
    username: str
    password: str


class AccessToken(_Base):
    """Il token di sessione: si manda come `Authorization: Bearer <token>`.
    Le chiavi sono quelle di OAuth2, le stesse della vecchia `/token`."""
    access_token: str
    token_type: str


class WebSession(_Base):
    """Il token del browser (S6): si manda come `Authorization: Bearer
    <access_token>`. Scade dopo `idle_days` giorni senza uso; `name` e' il
    nome con cui compare nella pagina dei token. Le chiavi `access_token` e
    `token_type` sono quelle del login, cosi' il frontend lo tiene come prima."""
    access_token: str
    token_type: str
    name: str
    idle_days: int


class WebSessionClosed(_Base):
    """Il logout: `revoked` vero se il token web di questa richiesta e' stato
    spento (falso se la richiesta non veniva da un token web)."""
    revoked: bool


class MediaToken(_Base):
    """Il token per i link (S5): si mette in `?token=` sui soli download
    aperti come link, mai nell'intestazione. Scade a `expires_at` (5 minuti)."""
    media_token: str
    expires_at: str


# ── Le persone ───────────────────────────────────────────────────────────

class User(_Base):
    """
    Una persona dell'installazione, coi permessi del suo account.

    `photo_url` e' nullo se la persona non ha una foto; altrimenti e'
    l'indirizzo v1 della foto. `is_founder`: il fondatore sta fuori da ogni
    limitazione, e i suoi `can_*` valgono per lui comunque.
    """
    id: int
    username: str
    full_name: Optional[str]
    photo_url: Optional[str]
    is_admin: bool
    is_founder: bool
    can_create_libraries: bool
    can_create_users: bool
    can_manage_permissions: bool
    can_register_devices: bool
    can_edit_authors: bool
    created_at: Optional[str]


class UserPage(_Base):
    items: list[User]
    pagination: Pagination


class ProfileUpdate(_Base):
    """
    `PATCH /api/v1/users/me`: un campo omesso non si tocca. `full_name` a
    `null` (o vuoto) lo toglie; `username` e `password`, se mandati, non
    possono essere vuoti. Per cambiare `password` serve `current_password`,
    quella di adesso, e una sessione (non un token d'applicazione).
    """
    username: Optional[str] = None
    full_name: Optional[str] = None
    password: Optional[str] = None
    current_password: Optional[str] = None


class UserCreate(_Base):
    """`POST /api/v1/users`. Senza permessi, una persona nuova puo' soltanto
    registrare i suoi lettori (`can_register_devices`, vero se omesso)."""
    username: str
    password: str
    full_name: Optional[str] = None
    is_admin: bool = False
    can_create_libraries: bool = False
    can_create_users: bool = False
    can_manage_permissions: bool = False
    can_register_devices: bool = True
    can_edit_authors: bool = False


class UserPermissionsUpdate(_Base):
    """`PUT /api/v1/users/{user_id}/permissions`: i permessi dell'account.
    Un campo omesso resta com'e'. `is_founder` non
    c'e': non si diventa fondatori per delibera."""
    is_admin: Optional[bool] = None
    can_create_libraries: Optional[bool] = None
    can_create_users: Optional[bool] = None
    can_manage_permissions: Optional[bool] = None
    can_register_devices: Optional[bool] = None
    can_edit_authors: Optional[bool] = None


class LibraryChoice(_Base):
    """Che cosa fare di una biblioteca della persona tolta: nel cestino, o a
    un'altra persona (`to_user_id`)."""
    action: Literal["trash", "transfer"]
    to_user_id: Optional[int] = None


class UserDeletionRequest(_Base):
    """Le scelte, per cartella della biblioteca. Una biblioteca non nominata
    va nel cestino."""
    libraries: dict[str, LibraryChoice] = {}


class DeletionLibrary(_Base):
    """Una biblioteca della persona da togliere. `shared_with` conta le
    persone con cui e' condivisa, senza il fondatore e senza lei."""
    library_id: int
    library_slug: str
    name: str
    in_trash: bool
    books: int
    shared_with: int


class UserDeletionImpact(_Base):
    """Che cosa togliere la persona porta via, e che cosa chiede di decidere
    (le biblioteche vive)."""
    user_id: int
    username: str
    libraries: list[DeletionLibrary]
    ingest_entries: int
    ingest_files: int
    devices: int
    highlights: int


class TransferredLibrary(_Base):
    library_slug: str
    to_user_id: int


class UserDeleted(_Base):
    id: int
    username: str
    trashed_libraries: list[str]
    transferred_libraries: list[TransferredLibrary]
    trashed_libraries_kept: list[str]
    ingest_entries_removed: int
    ingest_files_removed: int


class StatisticsPreferences(_Base):
    """
    Le impostazioni «Statistiche» (fase di analisi, tappa A1): che cosa le
    pagine delle statistiche contano. Non cambiano i dati raccolti: una riga
    fuori soglia, o di un lettore che non conta, resta e si salta nei conti.

    `min_speed` e `max_speed` sono caratteri all'ora; `excluded_sources` gli
    id delle fonti di tipo `device` (GET /api/v1/readings/sources) che non
    contano; `web_reader_counts` vale per tutti i browser insieme;
    `book_page` e' `finished` (la pagina di un libro solo per i libri letti)
    o `all`.
    """
    min_speed: int
    max_speed: int
    excluded_sources: list[int]
    web_reader_counts: bool
    book_page: Literal["finished", "all"]


class StatisticsPreferencesUpdate(_Base):
    """Ogni campo e' facoltativo: si cambia solo quello che si manda.
    `min_speed` deve restare sotto `max_speed`, contando anche quella non
    mandata."""
    # Tipi stretti: in modo lasco pydantic farebbe di `true` un 1 e di
    # "9000" un 9000, e una soglia sbagliata passerebbe per buona.
    min_speed: Optional[StrictInt] = None
    max_speed: Optional[StrictInt] = None
    excluded_sources: Optional[list[StrictInt]] = None
    web_reader_counts: Optional[StrictBool] = None
    book_page: Optional[Literal["finished", "all"]] = None


class Preferences(_Base):
    """
    Le preferenze della persona. `ui_language` e' la lingua
    dell'interfaccia (`it` o `en`); `null` vuol dire **non ha scelto**, e il
    client segue la lingua del sistema. `web_reading_rows`: il lettore web
    scrive righe di lettura (spento all'inizio; vale solo se e' acceso anche
    l'interruttore del server per il lettore web). `statistics`: le
    impostazioni delle pagine delle statistiche.
    """
    ui_language: Optional[str]
    web_reading_rows: bool
    statistics: StatisticsPreferences


class PreferencesUpdate(_Base):
    """`PATCH /api/v1/users/me/preferences`: un campo omesso non si tocca,
    `null` torna a «non ha scelto». Una chiave che non esiste e' un 422."""
    ui_language: Optional[str] = None
    web_reading_rows: Optional[bool] = None
    statistics: Optional[StatisticsPreferencesUpdate] = None


# ── I token d'applicazione ───────────────────────────────────────────────

class AppTokenCreate(_Base):
    """
    `POST /api/v1/users/me/tokens`. `scopes` e' facoltativo: oggi l'unico
    valore ammesso e' `full` (il token fa tutto quello che puo' fare la
    persona). Gli ambiti piu' stretti arriveranno col server MCP.
    """
    name: str
    scopes: Optional[list[str]] = None


class AppTokenCreated(_Base):
    """Il token appena nato, **e questa e' l'unica volta che lo si vede**: il
    server ne conserva solo l'impronta. Comincia per `kolibre_app_`."""
    id: int
    name: str
    token: str
    scopes: list[str]
    created_at: Optional[str]


class AppToken(_Base):
    """Un token vivo. Non porta il token: il server non lo ha piu'.
    `last_used_at` e' nullo se non e' mai stato usato (si aggiorna al piu'
    ogni 10 minuti). `type`: `app` (un plugin, un programma; senza
    scadenza) o `web` (un browser col frontend, S6; scade dopo 30 giorni
    senza uso). `current`: e' il token di questa richiesta («questo
    browser»)."""
    id: int
    name: str
    scopes: list[str]
    created_at: Optional[str]
    last_used_at: Optional[str]
    type: Literal["app", "web"] = "app"
    current: bool = False


class AppTokenPage(_Base):
    items: list[AppToken]
    pagination: Pagination


class AppTokenRevoked(_Base):
    id: int
    name: str
    revoked_at: str


# ── Gli inviti di accoppiamento ──────────────────────────────────────────

class PairingRedeem(_Base):
    """
    `POST /api/v1/pairing/redeem`: il codice (dieci caratteri; trattini e
    spazi non contano) e, facoltativi, come il programma si presenta.
    """
    code: str
    name: Optional[str] = None
    platform: Optional[str] = None


class PairingRedeemed(_Base):
    """Il token del programma, una volta sola. `token_name` e' il nome con
    cui compare nell'elenco dei token di `username`."""
    token: str
    username: str
    token_name: str


class InviteCreate(_Base):
    """`POST /api/v1/pairing/invites`: il nome diventa il nome del token."""
    name: Optional[str] = None


class InviteCreated(_Base):
    """Il codice appena nato, **una volta sola**: in database c'e' solo la
    sua impronta. Mostrato a gruppi di cinque (`ABCDE-FGHJK`)."""
    id: int
    code: str
    name: Optional[str]
    expires_at: str
    expires_in_seconds: int


class Invite(_Base):
    """
    Un invito nell'elenco di chi l'ha creato. Il codice non c'e'. `status`:
    `pending`, `redeemed`, `revoked`, `expired`. `origin`: `site` o
    `terminal`. Per un invito riscattato, `client_name`, `platform` e
    `redeemed_from_ip` dicono chi e da dove.
    """
    id: int
    name: Optional[str]
    origin: Optional[str]
    status: str
    created_at: Optional[str]
    expires_at: Optional[str]
    redeemed_at: Optional[str]
    client_name: Optional[str]
    platform: Optional[str]
    redeemed_from_ip: Optional[str]


class InvitePage(_Base):
    items: list[Invite]
    pagination: Pagination


class InviteRevoked(_Base):
    id: int
    status: str
