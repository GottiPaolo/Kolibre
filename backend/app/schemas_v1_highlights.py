"""
Le forme di `/api/v1` per le note (evidenziazioni), gli appunti di Obsidian
e i link condivisibili (tappa 3 del piano API, gruppo 3, parte 3b; sezione
4.8 del piano).

**Da zero.** Fino alla 7a le rotte vecchie (`/api/kolibre/annotations`,
`/api/kolibre/appunti`, `/api/kolibre/link`) rispondevano con chiavi in parte
italiane (`notes`, `riassunto`, `trovato`...). Qui ci sono le stesse
informazioni con i nomi della nuova API: chiavi in inglese e `snake_case`,
istanti con la Z (`*_at`), elenchi lunghi nella busta `{items, pagination}`.
Ogni modello eredita `_Base` (`extra="forbid"`): un campo che la rotta manda
e il modello non dichiara fa fallire la guardia della forma.

Il glossario (sezione 3.2): una nota e' un `highlight` (il brano), col suo
commento in `note`; gli appunti nel vault sono `vault_notes`; il nome che non
cambia mai di una nota e' `durable_id` (nel database `id_durevole`).
"""

from typing import Literal, Optional

from pydantic import Field

from .schemas_v1 import Pagination, _Base

#: Da dove viene una nota: il lettore di Kolibre, un lettore KOReader,
#: il visualizzatore di Calibre Desktop.
HighlightSource = Literal["web", "device", "calibre"]

#: Lo stato del punto della nota nel libro. Nullo: nessuna conversione
#: tentata (il CFI c'e' gia', o la nota aspetta il giro). `exact` e
#: `repaired`: convertito dall'indirizzo di KOReader. `failed`: non
#: riuscito, non si ritenta da se'. `book_missing`: il file del libro non si
#: e' letto. `manual`: messo a mano, vince su tutto. `found_from_text`:
#: ritrovato dal testo nel lettore. `imported`: calcolato da chi ha
#: importato la nota.
PositionStatus = Literal["exact", "repaired", "failed", "book_missing", "manual",
                         "found_from_text", "imported"]

#: I colori delle note.
HighlightColor = Literal["yellow", "green", "blue", "pink", "orange"]


# ── Le note ──────────────────────────────────────────────────────────────

class Highlight(_Base):
    """Una nota: un brano evidenziato in un libro, con un commento
    facoltativo. E' sempre di chi chiede."""
    id: int
    #: Il nome che non cambia mai: quello che il plugin di Obsidian scrive
    #: nel marcatore del file. Nullo solo su una riga mai migrata.
    durable_id: Optional[str]
    book_id: int
    #: La biblioteca del libro (la sua cartella).
    library_slug: Optional[str]
    book_title: Optional[str]
    book_author: Optional[str]
    #: I formati del libro, per aprire il lettore giusto (EPUB o PDF).
    book_formats: list[str]
    text: str
    #: Il commento di chi legge; stringa vuota se non c'e'.
    note: str
    #: Il capitolo: il titolo della voce dell'indice in cui cade la nota, o
    #: l'etichetta del lettore se la nota non ha una voce.
    chapter: Optional[str]
    #: Zero quando il lettore non l'ha detta.
    page: int
    #: Il punto nel libro per il lettore web (CFI di epub.js).
    cfi_start: Optional[str]
    cfi_end: Optional[str]
    position_status: Optional[PositionStatus]
    source: HighlightSource
    device_id: Optional[int]
    #: Il nome del lettore, se e' ancora registrato.
    device_name: Optional[str]
    color: Optional[str]
    #: Nel cestino delle note: non cancellata, si ripristina.
    trashed: bool
    trashed_at: Optional[str]
    created_at: Optional[str]
    updated_at: Optional[str]
    #: Dove sta la nota in caratteri dal principio del libro, nella misura
    #: delle righe di lettura (statistiche A2), e la lunghezza del libro.
    #: Nulli finche' il server non l'ha piazzata sul testo, o se il suo
    #: punto e' stato messo a mano o dal lettore web (quelli arrivano dopo).
    char_start: Optional[int]
    char_end: Optional[int]
    book_chars: Optional[int]


class HighlightPage(_Base):
    """Una pagina delle note, dalla piu' recente."""
    items: list[Highlight]
    pagination: Pagination


class HighlightCreate(_Base):
    """Una nota nuova, scritta dal lettore web o a mano. La biblioteca e'
    quella del libro."""
    book_id: int
    text: str = Field(min_length=1)
    note: Optional[str] = None
    #: L'etichetta del capitolo (il titolo della voce dell'indice).
    chapter: Optional[str] = None
    page: Optional[int] = None
    cfi_start: Optional[str] = None
    color: HighlightColor = "yellow"


class HighlightPatch(_Base):
    """
    Una modifica parziale: i campi che non si mandano non si toccano.

    `cfi_start` (con `cfi_end`) e' un punto ritrovato dal lettore. Senza
    `manual_reposition` vale solo se la nota non ha gia' un punto venuto
    dalla conversione (`exact`, `repaired`, `imported`): quello vince, e la
    richiesta non lo cambia. Con `manual_reposition` il punto e' scelto da
    chi legge e vince su tutto; con lui si puo' mandare anche `text`, il
    brano nuovo (estendere o restringere la nota).
    """
    note: Optional[str] = None
    color: Optional[HighlightColor] = None
    cfi_start: Optional[str] = None
    cfi_end: Optional[str] = None
    manual_reposition: bool = False
    text: Optional[str] = None


class HighlightDeleted(_Base):
    """Una nota tolta: nel cestino delle note, o per sempre con
    `permanent=true`."""
    highlight_id: int
    permanent: bool
    #: Quando e' finita nel cestino; nullo se e' cancellata per sempre.
    trashed_at: Optional[str]


class RecomputePositionsRequest(_Base):
    """Le note di quale biblioteca: senza, quelle di tutte."""
    library_slug: Optional[str] = None


# ── L'esportazione ───────────────────────────────────────────────────────

class ExportedTocEntry(_Base):
    """Una voce dell'indice dell'EPUB."""
    #: Il numero della voce nell'indice letto in ordine (da 0).
    order: int
    title: str
    #: 1 per il primo livello, 2 per il secondo...
    level: int


class ExportedBook(_Base):
    """Quello che l'esportazione dice di un libro, una volta sola."""
    #: L'indice completo dell'EPUB; vuoto senza EPUB o senza un indice
    #: leggibile.
    toc: list[ExportedTocEntry]


class ExportedHighlight(_Base):
    """Una nota nell'esportazione: titolo e autore hanno sempre un ripiego,
    e `link` e' l'indirizzo che la riapre nel lettore."""
    id: int
    durable_id: Optional[str]
    book_id: int
    library_slug: str
    book_title: str
    book_author: str
    #: L'etichetta del lettore (un pezzo solo).
    chapter: Optional[str]
    #: L'ordine, nell'indice del libro (`books`), della voce in cui cade la
    #: nota; nullo se non ne ha una.
    toc_order: Optional[int]
    page: Optional[int]
    text: str
    note: str
    color: Optional[str]
    created_at: Optional[str]
    source: HighlightSource
    device_name: Optional[str]
    link: Optional[str]


class HighlightExport(_Base):
    """`format=json`: gli indici dei libri, una volta per libro (la chiave
    e' l'id del libro), e le note."""
    books: dict[str, ExportedBook]
    highlights: list[ExportedHighlight]


# ── Gli appunti nel vault (Obsidian) ─────────────────────────────────────

#: Lo stato del file di un libro nel vault (vedi
#: services/appunti_nel_vault.ORDINE_DEGLI_STATI): `conflict` un brano
#: cambiato da tutte e due le parti; `not_created` il file non c'e' ancora;
#: `outdated` ci sono note da portare; `pending` una decisione aspetta il
#: plugin; `in_sync` in pari; `deleted_by_you` il file e' stato cancellato
#: nel vault e non si ricrea; `locked` il libro non si manda.
VaultBookStatus = Literal["conflict", "not_created", "outdated", "pending", "in_sync",
                          "deleted_by_you", "locked"]

#: Lo stato di una nota nel vault: `conflict`; `never_delivered` mai
#: arrivata, il plugin la scrivera'; `to_update` cambiata in Kolibre, il
#: plugin la riporta; `edited_by_you` ritoccata nel vault, si lascia stare;
#: `removed_by_you` tolta dal vault, non si rimette; `in_sync`.
VaultNoteStatus = Literal["conflict", "never_delivered", "to_update", "edited_by_you",
                          "removed_by_you", "in_sync"]

#: Chi vince in un conflitto: `server` (il testo di Kolibre) o `vault` (il
#: testo del vault resta, e si sposta solo la base).
ConflictChoice = Literal["server", "vault"]


class VaultConflict(_Base):
    """Un brano cambiato da tutte e due le parti, coi due testi."""
    durable_id: str
    #: L'id della nota: e' quello di `PUT /api/v1/vault-notes/conflicts/{highlight_id}`.
    highlight_id: Optional[int]
    vault_text: Optional[str]
    server_text: Optional[str]
    link: Optional[str]
    vault_hash: Optional[str]
    base_hash: Optional[str]
    #: La decisione gia' presa, se c'e'.
    choice: Optional[ConflictChoice]


class VaultBook(_Base):
    """Un libro e lo stato del suo file nel vault."""
    library_slug: Optional[str]
    title: Optional[str]
    author: Optional[str]
    book_id: Optional[int]
    #: Il file nel vault, se se ne conosce almeno un blocco.
    path: Optional[str]
    status: VaultBookStatus
    highlights_total: int
    in_vault: int
    never_delivered: int
    removed_by_you: int
    conflicts: list[VaultConflict]
    #: Quanti conflitti aspettano ancora una decisione.
    undecided: int
    to_update: int
    #: Chiesto di rifare il file da zero, e il plugin non e' ancora passato.
    rebuild_requested: bool
    edited_by_you: int


class VaultSummary(_Base):
    """I conti in testa alla pagina degli appunti."""
    books: int
    #: Quanti libri hanno bisogno di chi legge.
    needs_attention: int
    by_status: dict[str, int]
    highlights_total: int
    highlights_in_vault: int
    conflicts: int
    undecided: int
    never_delivered: int
    removed_by_you: int
    to_update: int
    edited_by_you: int
    #: Decisioni prese che il plugin non ha ancora eseguito.
    pending_instructions: int


class VaultClient(_Base):
    """Un vault che ha raccontato che cosa ha, e quando."""
    #: Il numero con cui chiederlo (`?client_id=`).
    id: int
    #: Il nome del token d'applicazione con cui parla; nullo per chi entra
    #: con nome e password.
    name: Optional[str]
    last_seen_at: Optional[str]
    files_seen: int
    highlights_seen: int


class VaultClients(_Base):
    """Se c'e' un vault, e quali. `client` nullo: nessuno ha mai raccontato
    niente."""
    client: Optional[VaultClient]
    clients: list[VaultClient]


class VaultStatus(_Base):
    """La pagina degli appunti: il vault guardato, tutti i vault, i conti, i
    libri."""
    client: Optional[VaultClient]
    clients: list[VaultClient]
    summary: VaultSummary
    books: list[VaultBook]


class VaultNote(_Base):
    """Una nota di un libro, e come sta nel vault."""
    durable_id: str
    highlight_id: Optional[int]
    status: VaultNoteStatus
    text: Optional[str]
    note: Optional[str]
    page: Optional[int]
    chapter: Optional[str]
    link: Optional[str]
    #: Il file del vault in cui sta, se ci sta.
    path: Optional[str]
    #: Il brano come sta nel vault, solo quando e' diverso.
    vault_text: Optional[str]
    choice: Optional[ConflictChoice]


class VaultBookDetail(_Base):
    """Un libro, e tutte le sue note una per una."""
    book: VaultBook
    highlights: list[VaultNote]


class VaultBlock(_Base):
    """Un blocco del file nel vault: una nota, riconosciuta dal suo nome
    durevole. `current_text` solo quando le due impronte non coincidono."""
    durable_id: Optional[str] = None
    base_hash: Optional[str] = None
    current_hash: Optional[str] = None
    current_text: Optional[str] = None


class VaultFile(_Base):
    """Un file del vault, coi suoi blocchi."""
    path: Optional[str] = None
    blocks: list[VaultBlock] = []


class RebuiltBook(_Base):
    """Un libro il cui file il plugin ha rifatto da zero."""
    book_id: Optional[int] = None


class VaultInventoryRequest(_Base):
    """
    Il racconto del plugin: che cosa c'e' nel vault adesso (sostituisce il
    racconto precedente), e quali istruzioni ha eseguito (`rebuilt`,
    `resolved_conflicts`).
    """
    files: list[VaultFile]
    rebuilt: list[RebuiltBook] = []
    #: I nomi durevoli dei conflitti che il plugin ha chiuso.
    resolved_conflicts: list[str] = []


class InstructionBook(_Base):
    """Un libro in un'istruzione: il plugin lo riconosce da `book_id`."""
    library_slug: Optional[str]
    book_id: int
    title: Optional[str]


class InstructionConflict(_Base):
    durable_id: str
    choice: ConflictChoice


class RecreateRequest(_Base):
    """«Ricrea da zero»: `book_id` nullo vuol dire tutti i libri. Il vault
    esegue le richieste con `number` piu' alto dell'ultimo eseguito."""
    number: int
    book_id: Optional[int]
    requested_at: Optional[str]


class VaultInstructions(_Base):
    """Che cosa il plugin deve fare al prossimo giro."""
    do_not_send: list[InstructionBook]
    rebuild: list[InstructionBook]
    conflicts: list[InstructionConflict]
    #: Le note da non riscrivere: consegnate una volta e tolte dal vault.
    do_not_restore: list[str]
    recreate: list[RecreateRequest]


class ExecutedInstructions(_Base):
    rebuilds_cleared: int
    conflicts_closed: int


class VaultInventoryResult(_Base):
    """La risposta al racconto: che cosa e' entrato, come sta il vault, e le
    istruzioni."""
    received: int
    #: Blocchi scartati (senza nome durevole, o ripetuti).
    discarded: int
    files: int
    newly_delivered: int
    executed: ExecutedInstructions
    summary: VaultSummary
    instructions: VaultInstructions


class VaultLockRequest(_Base):
    """«Questo libro non mandarlo» (`locked: true`) o il contrario."""
    locked: bool = True
    title: Optional[str] = None


class VaultRebuildRequest(_Base):
    """«Rimanda questo libro da zero», o `cancel: true` per ritirarlo."""
    cancel: bool = False
    title: Optional[str] = None


class VaultConflictRequest(_Base):
    """Chi vince nel conflitto di una nota, o `cancel: true` per ritirare
    la decisione."""
    choice: Optional[ConflictChoice] = None
    cancel: bool = False


class VaultBookDecision(_Base):
    """La decisione su un libro, dopo la modifica."""
    book_id: int
    locked: bool
    rebuild_requested: bool


class VaultConflictDecision(_Base):
    """La decisione su un conflitto, dopo la modifica: `choice` nullo se
    ritirata."""
    highlight_id: int
    durable_id: str
    choice: Optional[ConflictChoice]


# ── I link condivisibili ─────────────────────────────────────────────────

LinkKind = Literal["library", "book", "highlight", "author"]


class GeneratedLink(_Base):
    """Un indirizzo condivisibile: `path` non cambia da un impianto
    all'altro, `base_url` e' l'indirizzo di questa installazione, `url` i
    due attaccati (nullo se la base non si ricava)."""
    path: str
    base_url: Optional[str]
    url: Optional[str]


class ResolvedLink(_Base):
    """
    A che cosa corrisponde un indirizzo condivisibile, e che cosa aprire.
    Risponde anche quando la cosa non c'e' piu': `found` e' falso, `reason`
    dice perche', `fallback` che cosa si apre al suo posto.
    """
    kind: LinkKind
    found: bool
    #: L'indirizzo interno del sito da aprire, o nullo.
    target_path: Optional[str]
    fallback: Optional[Literal["library", "book"]]
    reason: Optional[Literal["highlight_missing", "book_missing", "library_missing", "author_missing"]]
    #: L'indirizzo giusto di quello che si e' trovato (puo' essere diverso
    #: da quello chiesto, se la biblioteca nell'indirizzo non e' quella del
    #: libro).
    path: Optional[str]
    library_slug: Optional[str]
    book_id: Optional[int]
    title: Optional[str]
    highlight_id: Optional[int]
    durable_id: Optional[str]
    author_name: Optional[str]
    author_id: Optional[int]
