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

**La valutazione per persona** (10.4, 13/12/2026, come «Letto»). Ognuno ha
la sua, sulla scala di Calibre (0-10, due punti per stella: le mezze stelle
restano). La colonna `books.rating`, una per libro, Kolibre non la legge e
non la scrive piu': la migrazione 39 ne ha dato i valori al proprietario
della biblioteca, e li' restano fermi. Le letture la prendono da qui con
`catalog.door_query.rating_of_viewer` (ordinamento, filtro, conteggi) e
`ratings_of` (i valori); un
percorso che se ne dimentica mostra un libro senza valutazione, non quella
di un altro. Le colonne personalizzate di tipo valutazione restano della
biblioteca, condivise. Un libro che entra con una valutazione (caricato da
Calibre, una biblioteca importata) la da' a chi lo carica, se non ne ha gia'
una (`give_rating_if_missing`).
"""

import math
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
            if value:
                # La storia dei «finito» (statistiche A2): acceso a mano e'
                # un «finito» al momento del clic. Spento non cancella niente.
                from . import storia_dei_finiti
                storia_dei_finiti.a_mano(db, user_id, book_id, adesso)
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
    """Il «Letto» e la valutazione di un libro che se ne va passano a quello
    che resta (accorpamento dei doppioni, trasloco: book_records.release_book).
    Chi aveva letto uno dei due ha letto il libro che resta; chi ha una riga
    su tutti e due tiene quella del libro che resta, accesa se una delle
    due lo era, e con la valutazione del libro che resta se ce l'ha. Torna quante righe ha passato. Non fa il commit."""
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
            # La valutazione (10.4): vince quella del libro che resta; se non
            # ne ha, prende quella del libro che se ne va.
            if la.rating is None and riga.rating is not None:
                la.rating = riga.rating
                la.rating_changed_at = riga.rating_changed_at
            db.delete(riga)
        passate += 1
    # E i «finito» della storia (statistiche A2), con le stesse regole.
    from . import storia_dei_finiti
    storia_dei_finiti.passa(db, book_id, migrate_to)
    db.flush()
    return passate



# ── La valutazione (10.4) ──────────────────────────────────────────────

#: Il valore grezzo piu' alto: cinque stelle, come in Calibre.
RATING_MAX = 10


def stars_to_raw(stars) -> Optional[int]:
    """Le stelle (0-5, anche mezze; un numero o un testo) sulla scala 0-10.
    None, 0 e "" vogliono dire «nessuna valutazione». Fuori scala alza
    ValueError: la rotta lo dice a chi ha chiesto."""
    if stars is None or stars == "":
        return None
    valore = float(stars)
    if math.isnan(valore):
        raise ValueError("rating is not a number")
    grezzo = round(valore * 2)
    if not 0 <= grezzo <= RATING_MAX:
        raise ValueError(f"rating out of range: {stars} stars")
    return grezzo or None


def ratings_of(db: Session, user_id: Optional[int], book_ids: Optional[Iterable[int]] = None) -> dict:
    """{id del libro: valutazione 0-10} di questa persona, fra `book_ids`
    (None vuol dire tutti). Senza persona, nessuna."""
    if user_id is None:
        return {}
    q = db.query(models.UserBook.book_id, models.UserBook.rating).filter(
        models.UserBook.user_id == user_id, models.UserBook.rating.isnot(None))
    if book_ids is None:
        return {r[0]: r[1] for r in q}
    ids = list(book_ids)
    fuori = {}
    for i in range(0, len(ids), 500):
        fuori.update({r[0]: r[1] for r in q.filter(models.UserBook.book_id.in_(ids[i:i + 500]))})
    return fuori


def overlay_rating(db: Session, user_id: Optional[int], books: list, *, to_stars) -> list:
    """I libri con `rating` di questa persona, convertito con `to_stars`
    (le letture ne hanno due: le stelle intere della porta, le mezze di v1).
    Copia i dizionari, come `overlay_read_flag`. Senza persona, nessuna."""
    if not books:
        return books
    voti = ratings_of(db, user_id, [b["id"] for b in books])
    fuori = []
    for b in books:
        b = dict(b)
        grezzo = voti.get(b["id"])
        b["rating"] = to_stars(grezzo) if grezzo else None
        fuori.append(b)
    return fuori


def whole_stars(raw: int) -> int:
    """Le stelle intere, come le dava la porta del catalogo (round(raw/2))."""
    return round(raw / 2)


def half_stars(raw: int) -> float:
    """Le stelle con le mezze, come le danno le rotte v1 (raw/2)."""
    return raw / 2


def take_rating(fields: dict):
    """Toglie `rating` dai campi di una modifica di metadati e torna
    (presente, valore in stelle)."""
    if "rating" not in fields:
        return False, None
    return True, fields.pop("rating")


def set_rating_by_hand(db: Session, user_id: int, book_ids: Iterable[int], stars) -> int:
    """La valutazione di questa persona su uno o piu' libri (None o 0 la
    toglie). Torna quanti libri hanno cambiato valore. ValueError per una
    valutazione fuori scala, prima di scrivere. Non fa il commit."""
    grezzo = stars_to_raw(stars)
    adesso = datetime.utcnow()
    cambiati = 0
    for book_id in dict.fromkeys(int(b) for b in book_ids):
        riga = _row(db, user_id, book_id)
        if riga is None:
            if grezzo is None:
                continue
            riga = models.UserBook(user_id=user_id, book_id=book_id, read=False)
            db.add(riga)
        if riga.rating != grezzo:
            cambiati += 1
            riga.rating = grezzo
            riga.rating_changed_at = adesso
    db.flush()
    return cambiati


def give_rating_if_missing(db: Session, user_id: Optional[int], book_id: int, stars) -> bool:
    """Un libro che entra con una valutazione (caricato da Calibre, una
    biblioteca importata) la da' a `user_id`, se questa persona non ne ha
    gia' una per quel libro. Una valutazione illeggibile o fuori scala non
    ferma l'arrivo del libro: si lascia perdere. Torna True se l'ha data.
    Non fa il commit."""
    if user_id is None:
        return False
    try:
        grezzo = stars_to_raw(stars)
    except (TypeError, ValueError):
        return False
    if grezzo is None:
        return False
    riga = _row(db, user_id, book_id)
    if riga is not None and riga.rating is not None:
        return False
    if riga is None:
        riga = models.UserBook(user_id=user_id, book_id=book_id, read=False)
        db.add(riga)
    riga.rating = grezzo
    riga.rating_changed_at = datetime.utcnow()
    db.flush()
    return True
