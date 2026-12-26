"""
La storia dei «finito» (statistiche, fase di analisi, tappa A2; D1 (b)).

**Da zero.** «Letto» (`user_books`) tiene l'ultimo valore. La pagina di un
libro e i libri dell'anno vogliono di piu': ogni volta che una persona ha
finito un libro, e quando. Qui si scrive una riga di `finiti_il` per ogni
«finito», e si sceglie il momento con quello che si sa.

**Il problema del momento.** KOReader, quando si segna un libro finito,
salva solo il giorno (`summary.modified = os.date("%Y-%m-%d")`), e non avvisa
nessun plugin (verificato su KOReader v2026.03). Il plugin lo vede alla
prima occasione: chiudendo il libro, alla pausa, alla coda delle posizioni.
Dal plugin 1.3.1 annota il momento in cui lo vede (`reading_status_seen_at`),
anche senza rete, ma solo se il giorno dichiarato e' quello di oggi: un
libro finito mesi fa, visto per la prima volta dopo l'aggiornamento, non
riceve un'ora inventata.

**Le regole, in ordine** (`momento`):
  1. `seen`: l'istante del plugin, se cade intorno al giorno dichiarato;
  2. `received`: l'arrivo al server, se cade intorno al giorno dichiarato
     (con la rete, pochi minuti dopo);
  3. `from_reading`: la fine (inizio + durata, regola del 23/12)
     dell'ultima riga di lettura di quel libro, intorno a quel giorno,
     arrivata oltre il 95% del libro;
  4. `day`: il giorno solo.
«Intorno al giorno»: dal giorno dichiarato alle 00:00 UTC meno 3 ore, al
giorno dopo alle 00:00 UTC piu' 3 ore. Il giorno e' quello del lettore, che
il server non sa in che fuso stia: tre ore coprono l'Europa.

**Quando nasce una riga.** Dal lettore: quando arriva `complete` con un
giorno diverso dall'ultimo `complete` gia' scritto per quel libro e quella
persona (da qualunque lettore: lo stesso «finito» mandato da due lettori
e' uno). Cosi' una rilettura finita un altro giorno e' un «finito» nuovo, e
lo stato rimandato a ogni sincronizzazione non lo ripete. Dal sito: quando
«Letto» passa da spento ad acceso.

**Cosa non si fa.** Togliere «Letto» non cancella la storia: quel libro era
finito. Lo stesso «Letto» che il lettore non riaccende (una scelta a mano
che vince, vedi user_books) non toglie il «finito» dalla storia: KOReader
l'ha dichiarato.
"""

from datetime import date, datetime, timedelta
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from .. import models
from ..istanti import giorno as giorno_iso, giorno_locale

FONTE_LETTORE = "device"
FONTE_MANO = "manual"

#: Le precisioni, dalla piu' alta.
PRECISIONI = ("manual", "seen", "received", "from_reading", "day")

#: Quanto prima e dopo il giorno dichiarato si accetta un istante (il fuso
#: del lettore non si sa).
MARGINE = timedelta(hours=3)

#: Oltre questa frazione del libro una lettura «arriva in fondo».
IN_FONDO = 0.95


def _giorno(valore) -> Optional[date]:
    if isinstance(valore, datetime):
        return valore.date()
    if isinstance(valore, date):
        return valore
    if isinstance(valore, str) and len(valore) >= 10:
        try:
            return datetime.strptime(valore[:10], "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def _finestra(giorno: date) -> Tuple[datetime, datetime]:
    inizio = datetime(giorno.year, giorno.month, giorno.day)
    return inizio - MARGINE, inizio + timedelta(days=1) + MARGINE


def _dentro(istante: Optional[datetime], giorno: date) -> bool:
    if istante is None:
        return False
    da, a = _finestra(giorno)
    return da <= istante < a


def _dalla_lettura(db: Session, user_id: int, book_id: int, giorno: date) -> Optional[datetime]:
    """La fine dell'ultima riga di lettura del libro intorno al giorno, che
    arriva oltre il 95% (in caratteri, o in pagine per un PDF)."""
    R = models.RigaDiLettura
    da, a = _finestra(giorno)
    fine = None
    for r in (db.query(R.istante, R.durata, R.carattere_fine, R.caratteri_del_libro, R.pagina, R.pagine)
              .filter(R.user_id == user_id, R.book_id == book_id, R.istante >= da, R.istante < a)):
        in_fondo = ((r.carattere_fine is not None and r.caratteri_del_libro
                     and r.carattere_fine >= IN_FONDO * r.caratteri_del_libro)
                    or (r.pagina is not None and r.pagine and r.pagina >= IN_FONDO * r.pagine))
        if not in_fondo:
            continue
        quando = r.istante + timedelta(seconds=r.durata or 0)
        if fine is None or quando > fine:
            fine = quando
    return fine


def momento(db: Session, user_id: int, book_id: int, giorno: date, visto_il: Optional[datetime],
            ricevuto_il: Optional[datetime]) -> Tuple[Optional[datetime], str]:
    """`(istante, precisione)` di un «finito» del lettore: vedi il docstring
    del modulo."""
    if _dentro(visto_il, giorno):
        return visto_il, "seen"
    if _dentro(ricevuto_il, giorno):
        return ricevuto_il, "received"
    dalla_lettura = _dalla_lettura(db, user_id, book_id, giorno)
    if dalla_lettura is not None:
        return dalla_lettura, "from_reading"
    return None, "day"


def _ultimo_dal_lettore(db: Session, user_id: int, book_id: int):
    F = models.FinitoIl
    return (db.query(F).filter(F.user_id == user_id, F.book_id == book_id, F.fonte == FONTE_LETTORE)
            .order_by(F.giorno.desc(), F.id.desc()).first())


def dal_lettore(db: Session, user_id: int, book_id: int, device_id: Optional[int], stato: Optional[str],
                dichiarato_il, visto_il: Optional[datetime] = None,
                ricevuto_il: Optional[datetime] = None) -> Optional[models.FinitoIl]:
    """
    Lo stato dichiarato da un lettore: `complete` con un giorno nuovo scrive
    un «finito». Torna la riga scritta, o None. Non conferma.

    Un `complete` senza giorno (un plugin che non lo manda) non scrive
    niente: senza il giorno non si sa se e' lo stesso «finito» di prima.
    """
    if stato != "complete":
        return None
    giorno = _giorno(dichiarato_il)
    if giorno is None:
        return None
    ultimo = _ultimo_dal_lettore(db, user_id, book_id)
    if ultimo is not None and ultimo.giorno == giorno_iso(giorno):
        return None
    ricevuto_il = ricevuto_il or datetime.utcnow()
    istante, precisione = momento(db, user_id, book_id, giorno, visto_il, ricevuto_il)
    riga = models.FinitoIl(user_id=user_id, book_id=book_id, giorno=giorno_iso(giorno), istante=istante,
                           precisione=precisione, fonte=FONTE_LETTORE, device_id=device_id)
    db.add(riga)
    db.flush()
    return riga


def a_mano(db: Session, user_id: int, book_id: int, istante: Optional[datetime] = None) -> models.FinitoIl:
    """«Letto» acceso dal sito: un «finito» al momento del clic. Non conferma.

    Il giorno e' quello del clic nel fuso locale (istanti.giorno_locale,
    26/12/2026), non quello di UTC: alle 00:30 di Roma del 5 marzo e' il 5,
    non il 4. L'istante resta UTC."""
    istante = istante or datetime.utcnow()
    riga = models.FinitoIl(user_id=user_id, book_id=book_id, giorno=giorno_locale(istante), istante=istante,
                           precisione="manual", fonte=FONTE_MANO)
    db.add(riga)
    db.flush()
    return riga


def passa(db: Session, book_id: int, migrate_to: int) -> int:
    """I «finito» di un libro che se ne va passano a quello che resta
    (accorpamento dei doppioni, trasloco: come «Letto» in user_books.hand_over).
    Uno dello stesso giorno, della stessa persona e fonte, che il libro che
    resta ha gia', non si ripete. Torna quanti ne ha passati. Non conferma."""
    F = models.FinitoIl
    passati = 0
    for riga in db.query(F).filter(F.book_id == book_id).all():
        gia = db.query(F.id).filter(F.book_id == migrate_to, F.user_id == riga.user_id,
                                    F.giorno == riga.giorno, F.fonte == riga.fonte).first()
        if gia:
            db.delete(riga)
        else:
            riga.book_id = migrate_to
            passati += 1
    db.flush()
    return passati


def ricostruisci(db: Session) -> dict:
    """
    I «finito» che c'erano prima della storia (migrazione 51): uno per ogni
    «Letto» acceso, dall'ultimo valore di `user_books`. Dal lettore il giorno
    e' quello dichiarato e l'arrivo e' `read_changed_at`; a mano, il clic.
    `ricostruita` vero. Non tocca chi ha gia' una riga. Non conferma.
    """
    U, F = models.UserBook, models.FinitoIl
    rapporto = {"device": 0, "manual": 0, "skipped": 0}
    for ub in db.query(U).filter(U.read.is_(True)).all():
        if db.query(F.id).filter(F.user_id == ub.user_id, F.book_id == ub.book_id).first():
            rapporto["skipped"] += 1
            continue
        if ub.read_source == FONTE_MANO and ub.read_changed_at is not None:
            db.add(F(user_id=ub.user_id, book_id=ub.book_id, giorno=giorno_iso(ub.read_changed_at),
                     istante=ub.read_changed_at, precisione="manual", fonte=FONTE_MANO, ricostruita=True))
            rapporto["manual"] += 1
            continue
        giorno = _giorno(ub.read_declared_on) or _giorno(ub.read_changed_at)
        if giorno is None:
            rapporto["skipped"] += 1
            continue
        istante, precisione = momento(db, ub.user_id, ub.book_id, giorno, None, ub.read_changed_at)
        db.add(F(user_id=ub.user_id, book_id=ub.book_id, giorno=giorno_iso(giorno), istante=istante,
                 precisione=precisione, fonte=FONTE_LETTORE, ricostruita=True))
        rapporto["device"] += 1
    db.flush()
    return rapporto
