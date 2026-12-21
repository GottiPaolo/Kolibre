"""
Le forme di `GET /api/v1/readings`: le righe di lettura della persona, da
rileggere (statistiche T5, dicembre 2026).

**Da zero.** Le righe di lettura le scrivono i lettori KOReader e il lettore
web (docs/api/device-sync.md, «Reading rows»), e l'import dello storico di
KOReader. Qui si rileggono: ognuno le sue, l'amministratore compreso (Q96).

**I nomi.** Dove la riga viene dal lettore, gli stessi nomi del formato 2
(`n`, `session`, `type`, `at`, `start`, `chars`, ...); quello che aggiunge il
server ha nomi suoi (`origin`, `conversion_status`, `char_start`, ...).
Tutti i campi (B4 (a)): ci sono anche gli indirizzi grezzi, che servono a
riconvertire. Restano fuori solo le note di servizio della conversione
(`convertita_il`, `mancante_dal`) e la persona, che e' sempre chi chiede.
"""

from typing import Optional

from .schemas_v1 import _Base


class ReadingRow(_Base):
    """
    Una riga di lettura. `at` e' l'ora del lettore, mai corretta: quanto il
    suo orologio era lontano da quello del server lo dice `clock_offset`
    (secondi, lettore meno server). I caratteri dall'inizio del libro
    (`char_start`, `char_end`, su `book_chars`) li calcola il server: sono
    vuoti finche' la riga non e' convertita, e `conversion_status` dice
    perche' (`null`: in attesa, o niente da convertire, come un'apertura o
    una pagina di un PDF).
    """
    id: int
    source_id: int
    n: Optional[int]
    session: Optional[int]
    type: str
    at: str
    duration: int
    book_id: Optional[int]
    fingerprint: Optional[str]
    start: Optional[str]
    end: Optional[str]
    address_type: Optional[str]
    target: Optional[str]
    chars: Optional[int]
    page: Optional[int]
    pages: Optional[int]
    origin: str
    format: int
    char_start: Optional[int]
    char_end: Optional[int]
    book_chars: Optional[int]
    conversion_status: Optional[str]
    clock_offset: Optional[int]
    received_at: Optional[str]


class ReadingRowList(_Base):
    """Una pagina di righe, in ordine di `at` e poi di `id`. `next_cursor`
    e' `null` sull'ultima pagina (docs/api/conventions.md, «the cursor»)."""
    items: list[ReadingRow]
    next_cursor: Optional[str]


class ReadingSource(_Base):
    """
    Una fonte delle righe: un lettore (`device`), un browser col lettore
    web (`web`), o l'import dello storico di KOReader di un lettore
    (`koreader_import`). `name` e' il nome che il lettore o il browser
    aveva, e resta anche dopo: un lettore eliminato lascia la sua fonte, con
    `deleted_at`, e le sue righe. `last_sent_at` e' l'ultimo invio di righe
    (`null` se nessuno, come per l'import).
    """
    id: int
    type: str
    name: Optional[str]
    deleted_at: Optional[str]
    last_sent_at: Optional[str]


class ReadingSourceList(_Base):
    """Le fonti della persona, tutte, in ordine di `id`: sono poche."""
    items: list[ReadingSource]
