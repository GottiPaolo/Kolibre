"""
Le impronte dei file dei libri: l'unico modulo che legge e scrive la
tabella `book_fingerprints` (piano della 2.0, sezione 7; fase F3, blocco C1).

**Da zero.** Un lettore KOReader indica un libro con l'«impronta» del file
che ha in mano: l'MD5 parziale che KOReader calcola (services/koreader_hash.py).
Il server calcola la stessa impronta sul suo file e la tiene in una tabella,
per rispondere a «quale libro ha questa impronta?» quando arrivano
statistiche, note, posizioni e inventari. Un file riscritto cambia impronta,
ma un lettore puo' avere ancora la copia di prima: l'impronta vecchia resta,
come storica (`valid_until` valorizzato). La tabella sta nel catalogo
(app/catalog/models.py, `BookFingerprint`) e punta al libro con una chiave
vera: eliminato il libro, le sue impronte se ne vanno con lui.

**Perche' un modulo a parte, e non dentro book_hash_service.** Quello e'
il servizio che CALCOLA le impronte e decide che cosa farne (leggere il
file, l'impronta dei capitoli e del testo, il ripiego sui libri morti, gli
scarti delle statistiche); questo e' solo il magazzino. Separati, il
magazzino non importa niente di pesante (zip, EPUB, indice full-text) e lo
possono usare tutti — i servizi, le rotte, le prove — senza giri di import;
e la regola «nessuna query sulle impronte fuori da qui» si controlla con un
grep sul nome della tabella.

**La regola D1.** Dentro, un libro e' `books.id`; fuori, tutte le funzioni
ricevono e restituiscono (cartella della biblioteca, numero vecchio), come
il resto del server fino alla fine di F3. La traduzione passa da
`old_book_addresses` e `libraries`, con una join. **E' un debito**, lo
stesso della porta del catalogo: costa una join in ogni lettura, e sparisce
quando i chiamanti parleranno con l'id del libro (F3-F4).

**Il risolutore** (`resolve`) e' uno solo: prima le impronte vive, e solo
se nessuna risponde le storiche. Gli accoppiamenti e gli scarti delle
statistiche (`stats_hash_pairings`, `stats_hash_discards`) non ci sono piu'
(blocco C6, N2): gli accoppiamenti sono diventati impronte storiche
(migrazione 27), e «questo e' il libro X» della pagina «Letture fuori
biblioteca» ne scrive una con `add_historical`.

Nessuna funzione fa commit: committa chi chiama, come prima.
"""

import os
import sqlite3
from datetime import datetime
from typing import Iterable, NamedTuple, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import models
from ..catalog.models import BookFingerprint, OldBookAddress
from ..logging_utils import log_message
from . import deposits


class Fingerprint(NamedTuple):
    """
    Una riga di `book_fingerprints` detta con l'indirizzo vecchio del libro.
    I nomi `library`, `calibre_book_id`, `format`, `file_hash`, `verified`,
    `chapter_fingerprint`, `content_fingerprint` sono quelli delle righe di
    `book_hashes` di prima: chi teneva in mano una di quelle (device_conflicts,
    device_moves, sync) legge questa allo stesso modo.
    """
    library: str
    calibre_book_id: int
    format: str
    file_hash: str
    verified: bool
    chapter_fingerprint: Optional[str]
    content_fingerprint: Optional[str]
    valid_from: Optional[datetime]
    valid_until: Optional[datetime]

    @property
    def live(self) -> bool:
        return self.valid_until is None


class Resolution(NamedTuple):
    """La risposta del risolutore: il libro (indirizzo vecchio), il formato,
    e se l'impronta e' quella viva o una storica."""
    library: str
    calibre_book_id: int
    format: str
    live: bool


_FP = BookFingerprint
_COLS = (_FP.format, _FP.file_hash, _FP.verified, _FP.chapter_fingerprint,
         _FP.content_fingerprint, _FP.valid_from, _FP.valid_until)


def _addressed(db: Session, *cols):
    """La tabella con accanto l'indirizzo vecchio del libro (cartella,
    numero). Un libro senza indirizzo vecchio non c'e' (D1: ogni libro ne
    ha uno finche' la traduzione esiste)."""
    return (db.query(models.Library.folder_name, OldBookAddress.old_book_id, *cols)
            .select_from(_FP)
            .join(OldBookAddress, OldBookAddress.book_id == _FP.book_id)
            .join(models.Library, models.Library.id == OldBookAddress.library_id))


def _of(row) -> Fingerprint:
    return Fingerprint(row[0], row[1], row[2], row[3], bool(row[4]), row[5], row[6], row[7], row[8])


def _full(db: Session):
    return _addressed(db, *_COLS)


def _book_id(db: Session, library: str, calibre_book_id) -> Optional[int]:
    """(cartella, numero vecchio) → books.id, o None se il libro non c'e'."""
    if not library or calibre_book_id is None:
        return None
    try:
        calibre_book_id = int(calibre_book_id)
    except (TypeError, ValueError):
        return None
    return (db.query(OldBookAddress.book_id)
            .join(models.Library, models.Library.id == OldBookAddress.library_id)
            .filter(models.Library.folder_name == library,
                    OldBookAddress.old_book_id == calibre_book_id)
            .scalar())


def _of_book_query(db: Session, book_id: int, fmt: Optional[str] = None):
    q = db.query(_FP).filter(_FP.book_id == book_id)
    if fmt is not None:
        q = q.filter(_FP.format == fmt)
    return q


_gia_segnalati: set = set()


def _senza_libro(library: str, calibre_book_id, cosa: str) -> None:
    """Un'impronta per un libro che il catalogo non ha: non si scrive (non
    avrebbe a chi appartenere), e si dice una volta per libro."""
    chiave = (library, calibre_book_id)
    if chiave in _gia_segnalati:
        return
    _gia_segnalati.add(chiave)
    log_message("warning", "devices",
                f"Fingerprint not stored ({cosa}): book {library}/{calibre_book_id} is not in the catalog")


#: Le impronte con l'indirizzo vecchio del libro, in SQL puro, per chi legge
#: app.db con sqlite3 in sola lettura (scripts/verifica_impronte.py): le
#: colonne `library`, `calibre_book_id`, `format`, `file_hash`, `verified`,
#: `chapter_fingerprint`, `live` (1/0). Sta qui perche' la forma della
#: tabella la conosca un modulo solo.
ADDRESSED_SQL = (
    "SELECT l.folder_name AS library, o.old_book_id AS calibre_book_id, f.format AS format, "
    "f.file_hash AS file_hash, f.verified AS verified, "
    "f.chapter_fingerprint AS chapter_fingerprint, (f.valid_until IS NULL) AS live "
    "FROM book_fingerprints f "
    "JOIN old_book_addresses o ON o.book_id = f.book_id "
    "JOIN libraries l ON l.id = o.library_id"
)


# ── Il risolutore ─────────────────────────────────────────────────────────


def resolve(db: Session, file_hash: str) -> list:
    """
    Quale libro ha questa impronta? Le `Resolution` (biblioteca, numero
    vecchio, formato, viva/storica), in ordine di biblioteca e numero.

    Prima le vive; le storiche solo se nessuna viva risponde. Di norma la
    risposta e' una sola, ma lo STESSO file in due biblioteche ha la
    stessa impronta, e vale per tutte e due.
    """
    if not file_hash:
        return []
    rows = (_addressed(db, _FP.format, _FP.valid_until)
            .filter(_FP.file_hash == file_hash)
            .order_by(models.Library.folder_name, OldBookAddress.old_book_id, _FP.format)
            .all())
    vive = [r for r in rows if r[3] is None]
    scelte = vive or rows
    out, visti = [], set()
    for lib, old, fmt, until in scelte:
        if (lib, old, fmt) in visti:
            continue
        visti.add((lib, old, fmt))
        out.append(Resolution(lib, old, fmt, until is None))
    return out


def is_known(db: Session, file_hash: str) -> bool:
    """L'impronta descrive un libro del catalogo (viva o storica)?"""
    return bool(file_hash) and bool(resolve(db, file_hash))


def known_among(db: Session, file_hashes: Iterable[str]) -> set:
    """
    Quali di queste impronte sono di un libro del catalogo (vive o
    storiche): `is_known` per tante impronte in una query sola. Serve alla
    pagina «Letture fuori biblioteca», che guarda tutte le impronte di un
    deposito (centinaia) a ogni apertura.
    """
    file_hashes = {h for h in file_hashes if h}
    if not file_hashes:
        return set()
    # Le stesse join di `resolve`: un'impronta di un libro senza indirizzo
    # vecchio non risponde a `resolve`, e non deve contare nemmeno qui.
    return {r[2] for r in _addressed(db, _FP.file_hash).filter(_FP.file_hash.in_(file_hashes)).all()}


def live_by_hash(db: Session, file_hash: str) -> list:
    """Le righe VIVE con questa impronta, le verificate per prime."""
    if not file_hash:
        return []
    return [_of(r) for r in _full(db).filter(
        _FP.file_hash == file_hash, _FP.valid_until.is_(None),
    ).order_by(_FP.verified.desc(), models.Library.folder_name, OldBookAddress.old_book_id).all()]


def describes_another_book(db: Session, file_hash: str, library: str, calibre_book_id: int) -> bool:
    """L'impronta (viva o storica) descrive anche un libro diverso da questo?"""
    if not file_hash:
        return False
    return any((r[0], r[1]) != (library, calibre_book_id)
               for r in _addressed(db).filter(_FP.file_hash == file_hash).all())


# ── Le letture per libro ──────────────────────────────────────────────────


def live(db: Session, library: str, calibre_book_id: int, fmt: str) -> Optional[Fingerprint]:
    """L'impronta viva di un formato di un libro."""
    r = _full(db).filter(
        models.Library.folder_name == library, OldBookAddress.old_book_id == calibre_book_id,
        _FP.format == fmt, _FP.valid_until.is_(None),
    ).first()
    return _of(r) if r else None


def of_book(db: Session, library: str, calibre_book_id: int, fmt: Optional[str] = None,
            only_live: bool = False) -> list:
    """Tutte le impronte di un libro (o di un suo formato): le vive prima,
    poi le storiche dalla piu' recente."""
    q = _full(db).filter(models.Library.folder_name == library,
                         OldBookAddress.old_book_id == calibre_book_id)
    if fmt is not None:
        q = q.filter(_FP.format == fmt)
    if only_live:
        q = q.filter(_FP.valid_until.is_(None))
    return [_of(r) for r in q.order_by(_FP.valid_until.isnot(None), _FP.valid_until.desc(),
                                       _FP.id.desc()).all()]


def hashes_of(db: Session, library: str, calibre_book_id: int, fmt: Optional[str] = None) -> set:
    """Le impronte di file (vive e storiche) di un libro o di un suo formato."""
    return {f.file_hash for f in of_book(db, library, calibre_book_id, fmt) if f.file_hash}


def latest_historical_hash(db: Session, library: str, calibre_book_id: int) -> Optional[str]:
    """L'impronta storica piu' recente di un libro (quella con cui un
    lettore l'aveva in mano per ultima), o None."""
    for f in of_book(db, library, calibre_book_id):
        if not f.live:
            return f.file_hash
    return None


def live_of_library(db: Session, library: str) -> list:
    """Le impronte vive di una biblioteca."""
    return [_of(r) for r in _full(db).filter(
        models.Library.folder_name == library, _FP.valid_until.is_(None),
    ).order_by(OldBookAddress.old_book_id, _FP.format).all()]


def verified_map(db: Session, libraries: Iterable[str]) -> dict:
    """(biblioteca, numero vecchio, formato) → `verified`, delle righe vive."""
    libraries = list(set(libraries))
    if not libraries:
        return {}
    return {(r[0], r[1], r[2]): bool(r[3]) for r in _addressed(db, _FP.format, _FP.verified).filter(
        models.Library.folder_name.in_(libraries), _FP.valid_until.is_(None)).all()}


def books_in_library_with(db: Session, library: str, fmt: str, file_hash: Optional[str] = None,
                          chapter_fingerprint: Optional[str] = None) -> set:
    """I numeri vecchi dei libri di una biblioteca il cui formato ha, VIVA,
    questa impronta di file (o questa impronta dei capitoli)."""
    if not file_hash and not chapter_fingerprint:
        return set()
    q = _addressed(db).filter(models.Library.folder_name == library, _FP.format == fmt,
                              _FP.valid_until.is_(None))
    if file_hash:
        q = q.filter(_FP.file_hash == file_hash)
    if chapter_fingerprint:
        q = q.filter(_FP.chapter_fingerprint == chapter_fingerprint)
    return {r[1] for r in q.all()}


def chapter_fingerprint_of(db: Session, library: str, calibre_book_id: int, fmt: str,
                           file_hash: str) -> Optional[str]:
    """
    L'impronta dei capitoli del file che ha questa impronta di file. Prima
    lo stesso libro, poi qualunque riga con quell'impronta (la viva prima,
    poi le storiche dalla piu' recente): due file con la stessa impronta
    sono lo stesso file, e hanno gli stessi capitoli.
    """
    if not file_hash:
        return None
    book_id = _book_id(db, library, calibre_book_id)
    if book_id is not None:
        row = db.query(_FP.chapter_fingerprint).filter(
            _FP.book_id == book_id, _FP.format == fmt, _FP.file_hash == file_hash,
            _FP.chapter_fingerprint.isnot(None),
        ).first()
        if row:
            return row[0]
    row = db.query(_FP.chapter_fingerprint).filter(
        _FP.file_hash == file_hash, _FP.chapter_fingerprint.isnot(None),
    ).order_by(_FP.valid_until.isnot(None), _FP.valid_until.desc(), _FP.id.desc()).first()
    return row[0] if row else None


# ── L'impronta del testo ──────────────────────────────────────────────────


def first_live_by_content(db: Session, content_fingerprint: str) -> Optional[Fingerprint]:
    """Il primo libro la cui impronta viva ha questa impronta del testo: il
    piu' vecchio del catalogo (books.id piu' basso), come nella 1.x vinceva
    la prima riga scritta."""
    if not content_fingerprint:
        return None
    r = _full(db).filter(_FP.content_fingerprint == content_fingerprint,
                         _FP.valid_until.is_(None)).order_by(_FP.book_id, _FP.id).first()
    return _of(r) if r else None


def content_fingerprints_of(db: Session, books: Iterable[tuple]) -> set:
    """Le impronte del testo (delle righe vive) di questi (biblioteca, numero)."""
    books = set(books)
    if not books:
        return set()
    rows = _addressed(db, _FP.content_fingerprint).filter(
        _FP.content_fingerprint.isnot(None), _FP.valid_until.is_(None),
        models.Library.folder_name.in_({b[0] for b in books}),
    ).all()
    return {r[2] for r in rows if (r[0], r[1]) in books}


def live_with_content(db: Session, content_fingerprints: Iterable[str]) -> list:
    """(biblioteca, numero, formato) delle righe vive con queste impronte del testo."""
    content_fingerprints = set(content_fingerprints)
    if not content_fingerprints:
        return []
    out, visti = [], set()
    for r in _addressed(db, _FP.format).filter(
        _FP.content_fingerprint.in_(content_fingerprints), _FP.valid_until.is_(None),
    ).order_by(models.Library.folder_name, OldBookAddress.old_book_id).all():
        if tuple(r) not in visti:
            visti.add(tuple(r))
            out.append((r[0], r[1], r[2]))
    return out


def token(db: Session) -> str:
    """Un segno che cambia quando cambia qualcosa nella tabella (per il
    gettone di cambiamento dell'handshake dei lettori)."""
    n, last_id, last_from, last_until = db.query(
        func.count(_FP.id), func.max(_FP.id), func.max(_FP.valid_from), func.max(_FP.valid_until),
    ).one()
    return f"{n}|{last_id}|{last_from}|{last_until}"


# ── Le scritture ──────────────────────────────────────────────────────────


def record_live(db: Session, library: str, calibre_book_id: int, fmt: str, file_hash: str,
                verified: bool = True, content_fingerprint: Optional[str] = None,
                chapter_fingerprint: Optional[str] = None) -> bool:
    """
    «Il file di questo formato ha adesso questa impronta.»

    Se la viva era un'altra, quella diventa storica (`valid_until` = ora)
    con la SUA impronta dei capitoli: e' cosi' che un lettore con la copia
    vecchia si riconosce ancora. Se la nuova era gia' fra le storiche (un
    file tornato uguale a una sua versione di prima), si riprende quella
    riga invece di farne una seconda: la stessa impronta compare una volta
    sola per (libro, formato).

    L'impronta dei capitoli descrive il file dell'impronta viva: se
    l'impronta cambia e non ne arriva una nuova (un'impronta che viene dal
    lettore), la vecchia non vale per il file nuovo e resta vuota — tranne
    quando la riga ripresa la conosceva gia', perche' e' lo stesso file.
    L'impronta del testo invece passa alla riga nuova se non ne arriva una:
    una riscrittura dei metadati non cambia il testo.

    Torna False (e non scrive) se il libro non e' nel catalogo.
    """
    book_id = _book_id(db, library, calibre_book_id)
    if book_id is None:
        _senza_libro(library, calibre_book_id, "live")
        return False
    attuale = db.query(_FP).filter(_FP.book_id == book_id, _FP.format == fmt,
                                   _FP.valid_until.is_(None)).first()
    if attuale is not None and attuale.file_hash == file_hash:
        if chapter_fingerprint is not None:
            attuale.chapter_fingerprint = chapter_fingerprint
        if content_fingerprint is not None:
            attuale.content_fingerprint = content_fingerprint
        attuale.verified = verified
        return True
    now = datetime.utcnow()
    testo = content_fingerprint
    if attuale is not None:
        if testo is None:
            testo = attuale.content_fingerprint
        attuale.valid_until = now
        # Prima si chiude la viva, poi ne nasce un'altra: l'indice parziale
        # vuole una sola viva per formato in ogni momento, e l'ordine delle
        # scritture di un unico flush non e' garantito.
        db.flush()
    ripresa = db.query(_FP).filter(_FP.book_id == book_id, _FP.format == fmt,
                                   _FP.file_hash == file_hash).first()
    if ripresa is not None:
        ripresa.valid_until = None
        ripresa.valid_from = now
        ripresa.verified = verified
        ripresa.content_fingerprint = testo
        if chapter_fingerprint is not None:
            ripresa.chapter_fingerprint = chapter_fingerprint
    else:
        db.add(_FP(book_id=book_id, format=fmt, file_hash=file_hash, verified=verified,
                   chapter_fingerprint=chapter_fingerprint, content_fingerprint=testo,
                   valid_from=now))
    db.flush()
    return True


def add_historical(db: Session, library: str, calibre_book_id: int, fmt: str, file_hash: str,
                   chapter_fingerprint: Optional[str] = None, verified: bool = True,
                   when: Optional[datetime] = None) -> bool:
    """
    Un'impronta storica in piu' per questo formato: un file che il libro ha
    avuto (e che un lettore puo' avere ancora). Se il libro la conosce gia'
    (viva o storica) non nasce niente; al massimo si completa l'impronta dei
    capitoli, se mancava. Torna True se il libro ora la conosce.
    """
    if not file_hash:
        return False
    book_id = _book_id(db, library, calibre_book_id)
    if book_id is None:
        _senza_libro(library, calibre_book_id, "historical")
        return False
    gia = db.query(_FP).filter(_FP.book_id == book_id, _FP.format == fmt,
                               _FP.file_hash == file_hash).first()
    if gia is not None:
        if chapter_fingerprint is not None and gia.chapter_fingerprint is None:
            gia.chapter_fingerprint = chapter_fingerprint
        return True
    when = when or datetime.utcnow()
    db.add(_FP(book_id=book_id, format=fmt, file_hash=file_hash, verified=verified,
               chapter_fingerprint=chapter_fingerprint, valid_from=when, valid_until=when))
    db.flush()
    return True


def set_chapter_fingerprint(db: Session, library: str, calibre_book_id: int, fmt: str,
                            file_hash: str, chapter_fingerprint: str) -> None:
    """
    L'impronta dei capitoli di un file che il server non ha (mandato da un
    lettore): va sulla riga di quel libro con quell'impronta di file, viva o
    storica; se non c'e', nasce come storica.
    """
    book_id = _book_id(db, library, calibre_book_id)
    if book_id is None:
        _senza_libro(library, calibre_book_id, "chapters")
        return
    righe = db.query(_FP).filter(_FP.book_id == book_id, _FP.format == fmt,
                                 _FP.file_hash == file_hash).all()
    for r in righe:
        r.chapter_fingerprint = chapter_fingerprint
    if not righe:
        add_historical(db, library, calibre_book_id, fmt, file_hash, chapter_fingerprint)
    db.flush()


def drop_live(db: Session, library: str, calibre_book_id: int, fmt: str) -> bool:
    """Toglie l'impronta viva di un formato (il file non c'e' piu'); le
    storiche restano. Torna True se c'era."""
    book_id = _book_id(db, library, calibre_book_id)
    if book_id is None:
        return False
    n = db.query(_FP).filter(_FP.book_id == book_id, _FP.format == fmt,
                             _FP.valid_until.is_(None)).delete(synchronize_session=False)
    return bool(n)


def drop(db: Session, library: str, calibre_book_id: int, fmt: Optional[str] = None,
         only_live: bool = False) -> int:
    """Toglie le impronte di un libro (o di un suo formato). Torna quante."""
    book_id = _book_id(db, library, calibre_book_id)
    if book_id is None:
        return 0
    q = _of_book_query(db, book_id, fmt)
    if only_live:
        q = q.filter(_FP.valid_until.is_(None))
    return q.delete(synchronize_session=False)


def hand_over(db: Session, library: str, calibre_book_id: int, target: tuple) -> int:
    """
    Le impronte di un libro che se ne va (trasloco, accorpamento) diventano
    STORICHE del libro che resta (`target` = (biblioteca, numero)), e il
    libro di partenza non ne ha piu'. Un lettore che ha la copia di
    partenza continua a mandare statistiche, posizioni e note con quella
    impronta: senza questo non risolverebbe piu' a niente, e il conflitto
    «capitoli uguali» non saprebbe di che capitoli e' la copia. Un'impronta
    che il libro che resta conosce gia' non si duplica. Torna quante ne ha
    passate.
    """
    da = _book_id(db, library, calibre_book_id)
    if da is None:
        return 0
    a = _book_id(db, *target)
    passate = 0
    if a is not None and a != da:
        now = datetime.utcnow()
        for r in _of_book_query(db, da).all():
            if db.query(_FP.id).filter(_FP.book_id == a, _FP.format == r.format,
                                       _FP.file_hash == r.file_hash).first():
                continue
            db.add(_FP(book_id=a, format=r.format, file_hash=r.file_hash, verified=r.verified,
                       chapter_fingerprint=r.chapter_fingerprint, valid_from=r.valid_from or now,
                       valid_until=r.valid_until or now))
            passate += 1
        db.flush()
    _of_book_query(db, da).delete(synchronize_session=False)
    return passate


def forget_library(db: Session, library: str) -> int:
    """Toglie tutte le impronte dei libri di una biblioteca. Torna quante."""
    ids = [r[0] for r in db.query(OldBookAddress.book_id)
           .join(models.Library, models.Library.id == OldBookAddress.library_id)
           .filter(models.Library.folder_name == library).all()]
    if not ids:
        return 0
    return db.query(_FP).filter(_FP.book_id.in_(ids)).delete(synchronize_session=False)


# ── La potatura dello storico ─────────────────────────────────────────────
#
# **Da zero.** Un'impronta storica esiste per una ragione sola: un lettore
# puo' avere ancora in mano la copia di prima di un file riscritto, e
# mandare statistiche, note e posizioni con quell'impronta. Quando nessuno
# la usa piu' e' una riga morta, e lo storico ne accumula migliaia: ogni
# allineamento dei metadati dentro gli EPUB riscrive il file e lascia la
# vecchia impronta (sulla copia vera del 02/12, 6.950 righe di storico, di
# cui circa 300 servono; piano della 2.0, sezione 7, verifica c).
#
# **La regola (di Paolo).** Un'impronta STORICA si cancella quando non la
# usa piu':
#   - nessuna copia su un lettore: le consegne (`device_books`, con
#     l'impronta misurata alla consegna) e l'inventario che i lettori
#     mandano (`file_sul_dispositivo`, `device_flagged_books`);
#   - nessuna riga di lettura nel deposito di un lettore (la copia del suo
#     `statistics.sqlite3`, tabella `book`, colonna `md5`): il server
#     ricalcola le sessioni dal deposito, e una riga di lettura senza
#     l'impronta che la risolve tornerebbe «sessione senza libro»;
#   - nessun conflitto aperto con un lettore (`device_conflicts`).
# Le impronte VIVE non si potano mai. La regola guarda l'impronta, non la
# riga: se la stessa impronta e' storica di due libri (un trasloco, un
# accorpamento) e un lettore la usa, restano tutte e due.
#
# **Il deposito si legge ogni volta.** Il piano immaginava un indice delle
# impronte per lettore, aggiornato a ogni cucitura, per non rileggere i
# depositi ogni notte. Misurato sulla copia vera (02/12/2026): i quattro
# depositi danno 165 impronte in 3,4 millisecondi, con un SELECT DISTINCT
# in sola lettura. Un indice costerebbe una tabella, una scrittura a ogni
# cucitura e il rischio che si disallinei; resta un'idea per il
# manutentore giornaliero (F6) se un giorno i depositi diventassero grandi.
#
# **Nel dubbio si tiene.** Se un deposito c'e' ma non si legge, la potatura
# non tocca niente e lo dice: un'impronta tolta per sbaglio fa tornare
# orfane le letture di quel lettore, una riga in piu' non costa niente.


def _deposit_md5s(device_id: int) -> Optional[set]:
    """Le impronte delle righe di lettura nel deposito di un lettore: un
    insieme (vuoto se il deposito non c'e'), o None se c'e' ma non si legge."""
    percorso = deposits.deposit_path(device_id)
    if not os.path.exists(percorso) or os.path.getsize(percorso) == 0:
        return set()
    try:
        conn = deposits.open_read_only(percorso)
        try:
            return {m for (m,) in conn.execute("SELECT DISTINCT md5 FROM book") if m}
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log_message("warning", "devices",
                    f"Fingerprint pruning: the statistics copy of device {device_id} could not be read ({exc})")
        return None


def hashes_in_use(db: Session) -> Optional[dict]:
    """
    Le impronte che qualcuno usa, per motivo: {"delivery", "inventory",
    "flagged", "deposit", "conflict"} → insieme di impronte. None se un
    deposito non si legge (allora non si sa, e non si pota).
    """
    def colonna(col, *filtri):
        return {h for (h,) in db.query(col).filter(col.isnot(None), *filtri).all() if h}

    uso = {
        "delivery": colonna(models.DeviceBook.delivery_hash),
        "inventory": colonna(models.FileSulDispositivo.file_hash),
        "flagged": colonna(models.DeviceFlaggedBook.file_hash),
        "conflict": (colonna(models.DeviceConflict.delivered_hash, models.DeviceConflict.closed_at.is_(None))
                     | colonna(models.DeviceConflict.server_hash, models.DeviceConflict.closed_at.is_(None))),
        "deposit": set(),
    }
    for (device_id,) in db.query(models.Device.id).order_by(models.Device.id).all():
        nel_deposito = _deposit_md5s(device_id)
        if nel_deposito is None:
            return None
        uso["deposit"] |= nel_deposito
    return uso


def prune_history(db: Session) -> dict:
    """
    Toglie le impronte storiche che nessuno usa piu' (la regola e' qui
    sopra). Pensata per il manutentore giornaliero (F6); il primo giro e'
    la migrazione 27. Non fa commit.

    Restituisce i conteggi: `historical_before` (righe storiche prima),
    `pruned` (righe tolte), `kept` (righe storiche rimaste), `kept_hashes`
    (le loro impronte diverse), `kept_by` (per ogni motivo, quante impronte
    storiche tiene: un'impronta puo' averne piu' d'uno), `live` (le vive,
    mai toccate), `devices` (i lettori guardati), `aborted` (il motivo, se
    non si e' potato niente).
    """
    storiche = db.query(_FP.id, _FP.file_hash).filter(_FP.valid_until.isnot(None)).all()
    esito = {"historical_before": len(storiche), "pruned": 0, "kept": len(storiche),
             "kept_hashes": len({h for _, h in storiche}), "kept_by": {},
             "live": db.query(func.count(_FP.id)).filter(_FP.valid_until.is_(None)).scalar(),
             "devices": db.query(func.count(models.Device.id)).scalar(), "aborted": None}
    if not storiche:
        return esito
    uso = hashes_in_use(db)
    if uso is None:
        esito["aborted"] = "a statistics copy could not be read"
        return esito
    usate = set().union(*uso.values())
    via = [i for i, h in storiche if h not in usate]
    for i in range(0, len(via), 500):
        db.query(_FP).filter(_FP.id.in_(via[i:i + 500])).delete(synchronize_session=False)
    restano = {h for _, h in storiche if h in usate}
    esito.update(pruned=len(via), kept=len(storiche) - len(via), kept_hashes=len(restano),
                 kept_by={motivo: len(restano & hs) for motivo, hs in uso.items()})
    if via:
        log_message("info", "devices",
                    f"Fingerprint history pruned: {len(via)} rows removed, {esito['kept']} kept")
    return esito


__all__ = [
    "ADDRESSED_SQL", "Fingerprint", "Resolution", "resolve", "is_known", "known_among", "live_by_hash", "describes_another_book",
    "live", "of_book", "hashes_of", "latest_historical_hash", "live_of_library", "verified_map",
    "books_in_library_with", "chapter_fingerprint_of", "first_live_by_content",
    "content_fingerprints_of", "live_with_content", "token", "record_live", "add_historical",
    "set_chapter_fingerprint", "drop_live", "drop", "hand_over", "forget_library",
    "hashes_in_use", "prune_history",
]
