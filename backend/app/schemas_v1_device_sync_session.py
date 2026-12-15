"""
La sessione di sincronizzazione del lettore in v1 (tappa 4 del piano API):
le risposte di `POST /api/v1/device-sync/handshake`, `/ack` e `/finish`
(api/device_sync_v1_session.py).

**Da zero.** Una sincronizzazione del plugin KOReader e' un giro in tre
tempi: l'handshake (il lettore dice che cosa ha, il server risponde con
quello che deve scaricare, togliere, rinominare), una o piu' conferme
(`ack`, l'esito di ogni file) e la chiusura (`finish`). La forma e' quella
che avevano le rotte vecchie (`/api/kolibre/devices/sync...`, fino alla
7a), con tre differenze:
gli indirizzi dei file e delle foto sono quelli di v1, `file_actions` non
c'e' piu' (le azioni sui «da rivedere», ritirati nella tappa 4; la loro
tabella `device_flagged_books` se n'e' andata con la migrazione 38), e le chiavi dei libri sono quelle nuove.

**Le chiavi** (strada A, api/device_sync_v1_keys.py): una copia sul
lettore si chiama `"<book_id>:<FORMATO>"`, coi campi `book_id` (l'id del
libro in Kolibre, `books.id`) e `format`; nelle mappe (`server_pages`,
`delivered_at`) la chiave e' quella stringa. La riga della copia sul server
(`device_books.id`), che torna negli esiti dell'`ack`, e' `copy_id`.
"""

from typing import Any, Dict, List, Optional

from pydantic import ConfigDict, Field

from .schemas_v1 import _Base


class BookToSend(_Base):
    """Un libro che il lettore deve scaricare."""
    #: La riga della copia (`device_books.id`): torna nell'esito.
    copy_id: int
    #: Il libro (`books.id`): la chiave della copia e' `"<book_id>:<format>"`.
    book_id: int
    format: str
    title: Optional[str]
    author: Optional[str]
    #: Il file, sulla rotta v1 (il token del lettore la apre).
    download_url: str
    #: La foto dell'autore per la cartella, sulla rotta v1 per id, o null.
    folder_cover_url: Optional[str]
    delivery_hash: Optional[str]
    server_pages: Optional[int]


class BookToRemove(_Base):
    """
    Una copia da togliere dal lettore. `book_id` e `format` sono la chiave
    che la copia ha nel manifesto del lettore (`"<book_id>:<format>"`),
    anche quando il libro non c'e' piu'. `forced`: il libro (o il formato)
    e' stato eliminato dalla biblioteca, e la rimozione vale qualunque sia
    la regola del lettore.
    """
    copy_id: int
    book_id: int
    format: str
    title: Optional[str]
    #: Il percorso che il server conosce; il plugin 1.1.0 lo usa solo per
    #: una voce che c'e' nel suo manifesto.
    expected_path: Optional[str]
    forced: bool


class BookToMove(_Base):
    """
    Una copia che resta sul lettore cambiando solo chiave (un trasloco o un
    accorpamento su un file uguale): da `from` a `to`, chiavi
    `"<book_id>:<FORMATO>"`. Titolo e autore sono quelli del libro di
    arrivo.
    """
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    copy_id: int
    from_: str = Field(alias="from")
    to: str
    title: Optional[str]
    author: Optional[str]
    local_path: Optional[str]


class SyncHandshake(_Base):
    session_id: str
    library_token: str
    ids_epoch: str
    sends: List[BookToSend]
    removes: List[BookToRemove]
    #: `"<book_id>:<FORMATO>"` -> le pagine stimate dal server.
    server_pages: Dict[str, int]
    #: `"<book_id>:<FORMATO>"` -> quando il server l'ha consegnato (epoch).
    delivered_at: Dict[str, int]
    moves: List[BookToMove]
    stats_purges: List[Dict[str, Any]]
    restore_request: Optional[Dict[str, Any]]
    #: Le lingue dei dizionari in coda per il lettore (`["it", "en"]`), come
    #: le manda `devices_shared._dizionari_in_coda` e come le legge il plugin.
    #: Fino al 14/12/2026 qui c'era un elenco di oggetti: con un dizionario in
    #: coda la risposta non passava la validazione, e l'handshake dava 500.
    dictionaries: List[str]
    settings: Dict[str, Any]


class BatchAcknowledged(_Base):
    """`ack`: quanti esiti il server ha applicato e quanti ha saltato."""
    applied: int
    skipped: int


class SessionClosed(_Base):
    """`finish`: l'esito del giro (`ok`, `partial`, `error`)."""
    outcome: str
