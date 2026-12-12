"""
Le forme della conversione delle chiavi del lettore (tappa 4 del piano API,
parte 4.1, strada A): `POST /api/v1/device-sync/key-conversion` e
`POST /api/v1/device-sync/key-conversion/ack` (api/device_sync_v1_keys.py).

**Da zero.** Il plugin KOReader tiene un manifesto dei libri che Kolibre gli
ha consegnato. Fino al plugin 1.0.14 ogni voce ha la chiave
`"<biblioteca>:<numero>:<FORMATO>"` (campi `library`, `calibre_book_id`,
`format`); nel protocollo v1 la chiave diventa `"<book_id>:<FORMATO>"`,
dove `book_id` e' l'id del libro in Kolibre (`books.id`, unico in tutte le
biblioteche). Il lettore converte il suo manifesto UNA volta, chiedendo al
server la tabella di conversione (`key-conversion`, che non scrive niente),
riscrivendo il manifesto (tenendo il vecchio) e confermando (`ack`).

`from` e' una parola riservata di Python: nei modelli il campo si chiama
`from_`, ma nel JSON (in entrata e in uscita) e' `from`.
"""

from typing import List, Literal, Optional

from pydantic import ConfigDict, Field

from .schemas_v1 import _Base, _FromKOReader


class _ConFrom(_Base):
    """La base dei modelli col campo `from` (alias di `from_`)."""
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# ── Le richieste ─────────────────────────────────────────────────────────

class OldManifestEntry(_Base):
    """
    Una voce del manifesto VECCHIO del lettore, come la tiene il plugin
    fino alla 1.0.14. `key` e' la chiave della voce nel manifesto (di norma
    `"<biblioteca>:<numero>:<FORMATO>"`; le voci adottate dalla vecchia
    migrazione per impronta hanno `"hash:<impronta>"` e nessun nome).
    `library`, `calibre_book_id` e `format` sono i campi della voce: se
    mancano si leggono dalla chiave. `hash` e' l'impronta parziale (MD5 di
    KOReader) misurata sul file, `path` il percorso sul lettore (solo per il
    registro: il server non lo usa).
    """
    key: str = Field(min_length=1, max_length=512)
    library: Optional[str] = None
    calibre_book_id: Optional[int] = None
    format: Optional[str] = None
    hash: Optional[str] = None
    path: Optional[str] = None


class KeyConversionRequest(_FromKOReader):
    """Le voci del manifesto vecchio (tutte, in una chiamata)."""
    entries: List[OldManifestEntry] = Field(default_factory=list, max_length=20000)


class KeyPair(_ConFrom):
    """Una coppia della tabella che il lettore ha applicato."""
    from_: str = Field(alias="from", min_length=1, max_length=512)
    to: str = Field(min_length=1, max_length=512)


class UnconvertedReport(_ConFrom):
    """
    Una voce che il lettore NON ha convertito, come la racconta il plugin
    nell'ack: la chiave vecchia com'era nel manifesto (`from`), il motivo
    che la tabella gli aveva dato (`reason`), il percorso e l'impronta del
    file dal manifesto vecchio. Il server il motivo lo rifa' da se' (quello
    del plugin lo tiene solo accanto), e percorso e impronta sono solo da
    mostrare: non decidono niente.
    """
    from_: str = Field(alias="from", min_length=1, max_length=512)
    reason: Optional[str] = Field(default=None, max_length=64)
    path: Optional[str] = Field(default=None, max_length=4096)
    hash: Optional[str] = Field(default=None, max_length=128)


class KeyConversionAckRequest(_FromKOReader):
    """
    Le coppie che il lettore ha applicato al suo manifesto (`converted`) e,
    facoltative, le voci che ha lasciato com'erano (`unresolved`). Se c'e',
    `unresolved` e' l'elenco INTERO delle voci non convertite di quel
    lettore (anche vuoto): sostituisce quello che il server ricordava. Se
    manca, il server non tocca il suo elenco.
    """
    converted: List[KeyPair] = Field(default_factory=list, max_length=20000)
    unresolved: Optional[List[UnconvertedReport]] = Field(default=None, max_length=20000)


# ── Le risposte ──────────────────────────────────────────────────────────

class ConvertedKey(_ConFrom):
    """Una voce convertita: la chiave vecchia (`from`), la nuova (`to`,
    `"<book_id>:<FORMATO>"`) e i suoi due campi."""
    from_: str = Field(alias="from")
    to: str
    book_id: int
    format: str


class UnresolvedKey(_ConFrom):
    """
    Una voce che non si converte, e perche':
      * `unknown_book`: il server non sa a che libro porta (ne' per nome ne'
        per impronta), o il suo libro e' stato eliminato;
      * `not_visible`: il libro c'e', ma in una biblioteca che chi possiede
        il lettore non legge;
      * `duplicate_target`: un'altra voce dello stesso manifesto porta allo
        stesso libro nello stesso formato, e la chiave nuova la prende lei.
    La copia sul lettore NON si tocca: resta dov'e' (salvaguardia 1).
    """
    from_: str = Field(alias="from")
    reason: Literal["unknown_book", "not_visible", "duplicate_target"]


class KeyConversion(_Base):
    """La tabella di conversione: ogni voce mandata sta in uno dei due
    elenchi, una volta sola (le voci con la stessa `key` contano una)."""
    converted: List[ConvertedKey]
    unresolved: List[UnresolvedKey]


class KeyConversionAcknowledged(_Base):
    """
    `applied`: le coppie che il server ha ritrovato uguali (la chiave
    vecchia porta ancora a quel libro) e ha registrato; `skipped`: quelle
    che non tornano (o non si leggono), saltate senza toccare niente.
    """
    applied: int
    skipped: int
