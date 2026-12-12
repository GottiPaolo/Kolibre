"""
Note e letture al posto giusto, dopo che due libri sono diventati uno
(tappa 1b del piano API; voce «ricollocare note e letture» dell'8/12).

**Da zero.** Un libro puo' confluire in un altro: l'accorpamento dei
doppioni (services/duplicates.accorpa) o lo spostamento verso una biblioteca
che il libro lo ha gia'. Note, sessioni e posizioni passano al libro che
resta (book_records.release_book). Le note pero' portano un punto nel testo
(un CFI) che valeva nel file di prima: l'accorpamento lo cancella, e la nota
va ricollocata nel file che resta. Fino alla 1b lo faceva, prima o poi, il
giro periodico delle posizioni; e nessuno diceva quante note erano tornate
al loro posto e quante no. E la posizione di lettura che perdeva lo scontro
si buttava.

Qui c'e' il lavoro `book.verify_placements` (corsia fast, lucchetto del
libro), che release_book mette in coda nella stessa transazione:
  * ricolloca subito le note del libro che non hanno ancora un posto
    (highlight_position.try_resolve_device_highlight_position);
  * scrive il rapporto: `relocated` (ritrovate nel file), `without_place`
    (non ritrovate: restano sul libro, segnate `failed`, coi loro id in
    `without_place_ids` — non si perdono, si raccolgono qui), e
    `positions_kept` (le posizioni di lettura conservate invece che
    buttate: models.SupersededReadingPosition).

La rotta arriva con la tappa 3, il comando con la 5, lo strumento MCP per
sistemare le note senza posto con la 6.
"""

from .. import database, models
from ..logging_utils import log_message
from . import jobs

VERIFY = "book.verify_placements"


def _merge(vecchio: dict, nuovo: dict) -> dict:
    """Due accorpamenti sullo stesso libro prima che la verifica parta: si
    sommano le posizioni conservate e si tengono tutti i libri d'origine."""
    origini = sorted(set(vecchio.get("from_books") or []) | set(nuovo.get("from_books") or []))
    return {"from_books": origini,
            "positions_kept": int(vecchio.get("positions_kept") or 0) + int(nuovo.get("positions_kept") or 0)}


def verify_later(db, book_id: int, *, from_book_id=None, positions_kept: int = 0) -> int:
    """Mette in coda la verifica sul libro che resta, nella transazione di
    chi chiama (`db`): parte quando l'accorpamento e' confermato."""
    return jobs.enqueue(
        VERIFY, {"from_books": [from_book_id] if from_book_id else [], "positions_kept": int(positions_kept)},
        book_id=book_id, resource_lock=f"book:{book_id}", dedupe_key=f"book:{book_id}:verify_placements",
        db=db, merge=_merge)


def verify(book_id: int, positions_kept: int = 0) -> dict:
    """La verifica, subito: ricolloca le note senza posto e torna il rapporto."""
    from . import highlight_position
    db = database.SessionLocal()
    try:
        note = db.query(models.Highlight).filter(
            models.Highlight.book_id == book_id,
            models.Highlight.deleted_at.is_(None),
            models.Highlight.cfi_start.is_(None),
            models.Highlight.position_status.is_(None),
        ).all()
        for h in note:
            try:
                highlight_position.try_resolve_device_highlight_position(h)
            except Exception as e:
                h.position_status = "failed"
                log_message("warning", "highlights",
                            f"Position conversion failed for note {h.id} (book {book_id}): "
                            f"{type(e).__name__}: {e}")
        db.commit()
        ritrovate = [h.id for h in note if h.position_status not in ("failed", "libro_assente", None)]
        senza = sorted(h.id for h in note if h.id not in set(ritrovate))
        rapporto = {"book_id": book_id, "relocated": len(ritrovate), "without_place": len(senza),
                    "without_place_ids": senza, "positions_kept": int(positions_kept)}
    finally:
        db.close()
    log_message("info", "highlights",
                f"Placements verified for book {book_id}: {rapporto['relocated']} relocated, "
                f"{rapporto['without_place']} without a place, {rapporto['positions_kept']} "
                f"reading positions kept")
    return rapporto


def _verify_job(ctx) -> dict:
    rapporto = verify(ctx.book_id, ctx.payload.get("positions_kept") or 0)
    rapporto["from_books"] = ctx.payload.get("from_books") or []
    return rapporto


jobs.register(VERIFY, "fast", _verify_job)
