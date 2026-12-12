"""
«Letto» per persona (6.9, Q55 strada B, 11/12/2026): le letture e le
scritture della tabella `user_books` (vedi models.UserBook).

**Da zero.** Ogni persona ha il suo «Letto» per ogni libro. Lo accende il
lettore quando dichiara il libro finito, e la persona lo cambia a mano dal
sito. Fuori da qui nessuno legge piu' la colonna `letto` della biblioteca:
la webapp continua a ricevere il campo `#letto` nei libri, ma col valore di
chi guarda (`overlay_read_flag`), e cosi' filtro, ordinamento e Navigatore
restano quelli di una colonna qualunque.

**La regola fra lettore e mano** (`apply_device_status`):
  * il lettore accende e non spegne mai;
  * una scelta fatta a mano vince sulla stessa dichiarazione del lettore:
    se si toglie «Letto» a mano, il «finito» che il lettore continua a
    mandare non lo rimette. Lo rimette solo una dichiarazione di un giorno
    successivo a quello della scelta a mano (KOReader scrive solo il giorno,
    senza ora: una dichiarazione dello stesso giorno non si distingue da
    quella di prima, e la mano vince).
"""

from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from .. import models
from ..calibre.connection import READ_FLAG_COLUMN_LABEL

SOURCE_DEVICE = "device"
SOURCE_MANUAL = "manual"

#: Lo stato di KOReader che vuol dire «finito» (models.ReadingPosition).
DEVICE_STATUS_COMPLETE = "complete"

#: La chiave con cui il valore viaggia nei libri: `#letto`.
READ_FLAG_FIELD = f"#{READ_FLAG_COLUMN_LABEL}"

#: Il valore di «letto» nei libri, come lo scriveva la colonna della
#: biblioteca (una spunta in `v_int`): 1 per letto, None per non letto.
READ_VALUE = 1


def read_ids(db: Session, user_id: int, book_ids: Optional[Iterable[int]] = None) -> set:
    """Gli id dei libri che questa persona ha letto, fra `book_ids` (None
    vuol dire tutti)."""
    q = db.query(models.UserBook.book_id).filter(
        models.UserBook.user_id == user_id, models.UserBook.read.is_(True))
    if book_ids is not None:
        ids = list(book_ids)
        if not ids:
            return set()
        letti = set()
        # A pezzi: SQLite ha un tetto ai parametri di una query.
        for i in range(0, len(ids), 500):
            letti |= {r[0] for r in q.filter(models.UserBook.book_id.in_(ids[i:i + 500]))}
        return letti
    return {r[0] for r in q}


def _row(db: Session, user_id: int, book_id: int):
    return db.query(models.UserBook).filter(
        models.UserBook.user_id == user_id, models.UserBook.book_id == book_id).first()


def set_read_by_hand(db: Session, user_id: int, book_ids: Iterable[int], value: bool) -> int:
    """«Letto» a mano, acceso o spento, su uno o piu' libri. Torna quanti
    libri hanno cambiato valore. Non fa il commit: lo fa la rotta."""
    adesso = datetime.utcnow()
    cambiati = 0
    for book_id in dict.fromkeys(int(b) for b in book_ids):
        riga = _row(db, user_id, book_id)
        if riga is None:
            riga = models.UserBook(user_id=user_id, book_id=book_id, read=False)
            db.add(riga)
        if bool(riga.read) != bool(value):
            cambiati += 1
        riga.read = bool(value)
        riga.read_source = SOURCE_MANUAL
        riga.read_changed_at = adesso
        riga.read_declared_on = None
    db.flush()
    return cambiati


def apply_device_status(db: Session, user_id: int, book_id: int,
                        status: Optional[str], declared_on: Optional[datetime]) -> bool:
    """Lo stato dichiarato dal lettore: `complete` accende «Letto», gli altri
    non fanno niente. Torna True se l'ha acceso. Non fa il commit.

    La regola per esteso sta nel docstring del modulo."""
    if status != DEVICE_STATUS_COMPLETE:
        return False
    riga = _row(db, user_id, book_id)
    if riga is not None and riga.read:
        return False
    if riga is not None and riga.read_source == SOURCE_MANUAL and riga.read_changed_at is not None:
        # Spento a mano: vince, salvo una dichiarazione di un giorno dopo.
        if declared_on is None or declared_on.date() <= riga.read_changed_at.date():
            return False
    if riga is None:
        riga = models.UserBook(user_id=user_id, book_id=book_id)
        db.add(riga)
    riga.read = True
    riga.read_source = SOURCE_DEVICE
    riga.read_changed_at = datetime.utcnow()
    riga.read_declared_on = declared_on
    db.flush()
    return True


def overlay_read_flag(db: Session, user_id: Optional[int], books: list) -> list:
    """I libri con `#letto` di questa persona al posto di quello della
    biblioteca. Copia i dizionari (quelli dell'elenco possono venire dalla
    cache della porta, condivisa fra persone). Un libro senza il campo (una
    biblioteca senza la colonna) resta senza; senza persona il campo e'
    vuoto per tutti: non si mostra il «Letto» di nessuno."""
    if not books or not any(READ_FLAG_FIELD in b for b in books):
        return books
    letti = read_ids(db, user_id, [b["id"] for b in books]) if user_id is not None else set()
    fuori = []
    for b in books:
        if READ_FLAG_FIELD in b:
            b = dict(b)
            b[READ_FLAG_FIELD] = READ_VALUE if b["id"] in letti else None
        fuori.append(b)
    return fuori


def take_read_flag(fields: dict):
    """Toglie `#letto` dai campi di una modifica di metadati e torna
    (presente, valore). Il valore e' vero per 1, True, "1", "true"."""
    if READ_FLAG_FIELD not in fields:
        return False, None
    grezzo = fields.pop(READ_FLAG_FIELD)
    if isinstance(grezzo, str):
        return True, grezzo.strip().lower() in ("1", "true", "yes")
    return True, bool(grezzo)


def hand_over(db: Session, book_id: int, migrate_to: int) -> int:
    """Il «Letto» di un libro che se ne va passa a quello che resta
    (accorpamento dei doppioni, trasloco: book_records.release_book). Chi
    aveva letto uno dei due ha letto il libro che resta; chi ha una riga
    su tutti e due tiene quella del libro che resta, accesa se una delle
    due lo era. Torna quante righe ha passato. Non fa il commit."""
    passate = 0
    for riga in db.query(models.UserBook).filter(models.UserBook.book_id == book_id).all():
        la = _row(db, riga.user_id, migrate_to)
        if la is None:
            riga.book_id = migrate_to
        else:
            if riga.read and not la.read:
                la.read = True
                la.read_source = riga.read_source
                la.read_changed_at = riga.read_changed_at
                la.read_declared_on = riga.read_declared_on
            db.delete(riga)
        passate += 1
    db.flush()
    return passate

