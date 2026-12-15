"""
Chi vuole sapere che il file di un libro e' stato riscritto dal server.

**Perche' esiste** (30/11/2026, piano «metadati nel file EPUB», fase 3).
Il server riscrive i file dei libri in due posti: l'allineamento dei
metadati (services/epub_aligner.py) e il salvataggio dell'indice
(services/operations/books.py, editor dell'indice). Dopo una riscrittura i lettori che
hanno la copia vecchia hanno un file diverso da quello del server, e
qualcuno deve accorgersene (il registro dei conflitti dei dispositivi,
fase 4). Questo modulo e' il punto d'incontro: chi riscrive chiama
`on_file_rewritten`, chi deve saperlo si registra con
`register_rewrite_listener`. Sta da solo, senza dipendenze, perche' chi si
registra non debba importare il lavoratore dell'allineamento.

Si chiama SOLO quando il file e' davvero cambiato sul disco (non per un
«gia' uguale») e DOPO che le impronte nuove sono registrate (BookHash):
un ascoltatore puo' quindi leggere hash e impronta dei capitoli correnti e
quelli di prima nello storico.

Un ascoltatore che solleva non ferma gli altri ne' chi ha riscritto: si
annota e si va avanti.

Il libro e' il suo id (`books.id`, dal cambio dell'id): un ascoltatore
riceve `(book_id, fmt)`.
"""

from typing import Callable, List

from ..logging_utils import log_message

_LISTENERS: List[Callable[[int, str], None]] = []


def register_rewrite_listener(fn: Callable[[int, str], None]) -> None:
    """`fn(book_id, fmt)`. Idempotente."""
    if fn not in _LISTENERS:
        _LISTENERS.append(fn)


def unregister_rewrite_listener(fn: Callable[[int, str], None]) -> None:
    if fn in _LISTENERS:
        _LISTENERS.remove(fn)


def on_file_rewritten(book_id: int, fmt: str) -> None:
    """Il file `fmt` del libro e' stato riscritto: lo si dice a tutti."""
    for fn in list(_LISTENERS):
        try:
            fn(int(book_id), (fmt or "").upper())
        except Exception as e:
            log_message("warning", "metadata",
                        f"Rewrite listener {getattr(fn, '__name__', fn)} failed for book "
                        f"{book_id} ({fmt}): {e}")
