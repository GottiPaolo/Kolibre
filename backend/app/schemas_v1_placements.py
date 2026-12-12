"""
La ricollocazione di note e letture in v1 (api/placements_v1.py): lo stato
di un libro e l'ultima verifica di `book.verify_placements`.
"""

from typing import List, Optional

from .schemas_v1 import _Base


class PlacementCheck(_Base):
    """Il rapporto dell'ultima verifica finita."""
    job_id: int
    verified_at: Optional[str]
    #: Note ritrovate nel file che resta.
    relocated: int
    #: Note che non hanno trovato posto: restano sul libro, segnate.
    without_place: int
    #: I loro id, di quelle che chi chiede puo' vedere.
    without_place_ids: List[int]
    #: Posizioni di lettura conservate invece che buttate.
    positions_kept: int
    #: I libri confluiti in questo.
    from_books: List[int]


class Placements(_Base):
    book_id: int
    #: Le note del libro che oggi non hanno un posto (conteggio del libro).
    without_place_now: int
    #: I loro id, di quelle che chi chiede puo' vedere.
    without_place_ids_now: List[int]
    last_verification: Optional[PlacementCheck]
    #: La verifica in corso, se c'e'.
    active_job_id: Optional[int]
