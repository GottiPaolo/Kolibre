"""
Le righe di lettura del lettore web (statistiche T4, dicembre 2026).

    GET  /api/v1/readings/state     da quale numero ripartire (questo browser)
    POST /api/v1/readings           le righe del formato 2 di questo browser
    GET  /api/v1/readings           le righe della persona, da rileggere (T5)
    GET  /api/v1/readings/sources   le fonti delle sue righe (T5)
    GET  /api/v1/readings/finished  la storia dei «finito» (statistiche A2)
    GET  /api/v1/readings/compact   le righe coi soli campi dei conti (A6)

**Da zero.** I lettori KOReader mandano le loro righe di lettura a
`/api/v1/device-sync/readings`, col token del lettore. Il lettore EPUB del
frontend fa lo stesso qui, col token del browser (`kolibre_web_…`): ogni
browser e' una fonte sua (`fonti_di_lettura.token_id`, migrazione 48), col
suo numero di riga. Le regole della conferma sono le stesse
(services/righe_di_lettura.py); il libro si accetta se la persona lo puo'
leggere.

**Quando il server prende le righe** (decisione P1 (a) del 21/12/2026): solo se
sono accesi tutti e due, l'interruttore del server per il lettore web
(`web_reader_tracking`, che governa anche la posizione dal browser) e
l'opzione della persona (`web_reading_rows` nelle preferenze, spenta
all'inizio). Altrimenti si risponde col motivo e non si prende niente.

Le sessioni web e la copertura di oggi non cambiano (P2 (a)): queste righe
si aggiungono, per la fase di analisi.

**I libri nel cestino** (26/12/2026, dopo A7j). `GET /readings`,
`/readings/compact` e `/readings/finished` non danno le righe (e i
«finito») di un libro nel cestino, ne' quelli dei libri di una biblioteca
nel cestino: e' quello che faceva la cache delle
statistiche, tolta con A7j, e le statistiche del frontend si calcolano da
queste righe. Le righe non si cancellano: quando il libro (o la biblioteca)
esce dal cestino, tornano. Le righe senza libro (le letture fuori
biblioteca) restano come sono.
"""

import base64
import binascii
import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, or_
from sqlalchemy import select as db_select
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..catalog.models import LiveBook
from ..istanti import istante_z
from ..schemas_v1_device_sync import ReadingsPush, ReadingsReceived, ReadingsState
from ..schemas_v1_readings import FinishedList, ReadingRowCompactList, ReadingRowList, ReadingSourceList
from ..services import app_settings, preferenze_utente, righe_di_lettura
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/readings", tags=["readings"], responses=V1_ERROR_RESPONSES)


def _token_del_browser(db: Session, utente: models.User):
    """La riga del token web con cui il browser e' entrato. Le righe web si
    legano al browser: con un altro modo di entrare (un token
    d'applicazione, un JWT vecchio) non c'e' un browser da riconoscere."""
    token_id = getattr(utente, "_token_web_id", None)
    riga = db.get(models.TokenApplicazione, token_id) if token_id else None
    if riga is None:
        raise ApiError(409, "web_session_required",
                       "Reading rows from the web reader need a browser session (a web token)")
    return riga


def _motivo_per_non_prenderle(db: Session, utente: models.User):
    if not app_settings.is_web_reader_tracking_enabled(db):
        return "web_reader_tracking_disabled"
    if not preferenze_utente.leggi(db, utente.id).get("righe_dal_lettore_web"):
        return "web_reading_rows_disabled"
    return None


@router.get("/state", responses={200: {"model": ReadingsState}})
def readings_state(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """Da quale numero mandare le righe di lettura di questo browser."""
    return righe_di_lettura.stato_del_browser(db, _token_del_browser(db, utente))


@router.post("", responses={200: {"model": ReadingsReceived}})
def readings(payload: ReadingsPush, db: Session = Depends(database.get_db),
             utente: models.User = Depends(auth.get_current_user)):
    """Le righe di lettura del lettore web, confermate per numero. Se il
    lettore web non scrive righe (l'interruttore del server o l'opzione
    della persona spenti) l'invio si rifiuta tutto, col motivo."""
    token = _token_del_browser(db, utente)
    motivo = _motivo_per_non_prenderle(db, utente)
    if motivo:
        stato = righe_di_lettura.stato_del_browser(db, token)
        return {"confirmed_up_to": stato["last_n"], "added": 0, "duplicates": 0, "rejected": [],
                "server_time": stato["server_time"], "reason": motivo}
    esito = righe_di_lettura.ricevi_dal_browser(db, utente, token, payload.model_dump())
    if esito["reason"]:
        db.rollback()
        return esito
    db.commit()
    return esito


# ── Rileggere le righe (statistiche T5) ──
#
# **Ognuno le sue** (Q96): il filtro sulla persona c'e' sempre, anche per
# l'amministratore; le letture sono private. Ci sono tutte le righe della
# persona, da ogni fonte (B1 (a)), anche quelle non ancora convertite, col
# loro stato (B3 (a)); le righe rifiutate no (B2 (a)), non sono letture.
#
# **Il cursore** (A3 (a), pm 21/12/2026). Mentre si sfoglia, un lettore che si
# sincronizza aggiunge righe con un `at` vecchio: con un offset le righe dopo
# slitterebbero, e arriverebbero due volte o mai. Il cursore e' l'ultima
# coppia (istante, id) della pagina: la pagina dopo comincia dopo di lei.
# L'id serve per le righe dello stesso istante.

#: Le righe per pagina e il tetto (decisione B6 del 21/12/2026); oltre, 422.
RIGHE_PER_PAGINA = 500
MASSIMO_PER_PAGINA = 2000


# Nel cursore l'istante va in microsecondi dall'epoca: e' esatto (l'import
# di KOReader puo' avere frazioni di secondo) e non e' una data da leggere.
_EPOCA = datetime(1970, 1, 1)
_MICRO = timedelta(microseconds=1)


def _cursore(riga: models.RigaDiLettura) -> str:
    return _cursore_da(riga.istante, riga.id)


def _dal_cursore(testo: str) -> tuple[datetime, int]:
    try:
        dati = json.loads(base64.urlsafe_b64decode(testo + "=" * (-len(testo) % 4)))
        micro, id_ = dati["at"], dati["id"]
        if type(micro) is not int or type(id_) is not int:
            raise ValueError
        return _EPOCA + micro * _MICRO, id_
    except (ValueError, TypeError, KeyError, OverflowError, binascii.Error, UnicodeDecodeError):
        raise ApiError(422, "validation_error", "The cursor is not valid: send back next_cursor as it came",
                       {"errors": [{"loc": ["query", "cursor"], "msg": "invalid cursor",
                                    "type": "invalid_cursor"}]}) from None


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Il database tiene gli istanti in UTC senza fuso; uno senza fuso in
    ingresso si intende gia' UTC."""
    if dt is None or dt.tzinfo is None:
        return dt
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _libri_vivi():
    """Gli id dei libri vivi in una biblioteca viva, come sottoquery: una
    biblioteca nel cestino non segna i suoi libri, li nasconde la sua vista."""
    return (db_select(LiveBook.id)
            .join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id))


def _solo_libri_vivi(q, R):
    """Le righe senza libro, o di un libro vivo in una biblioteca viva."""
    return q.filter(or_(R.book_id.is_(None), R.book_id.in_(_libri_vivi())))


def _riga(r: models.RigaDiLettura) -> dict:
    return {
        "id": r.id, "source_id": r.fonte_id, "n": r.n, "session": r.sessione, "type": r.tipo,
        "at": istante_z(r.istante), "duration": r.durata, "book_id": r.book_id,
        "fingerprint": r.impronta, "start": r.inizio, "end": r.fine,
        "address_type": r.tipo_indirizzo, "target": r.bersaglio, "chars": r.caratteri_dal_lettore,
        "page": r.pagina, "pages": r.pagine, "origin": r.origine, "format": r.formato,
        "char_start": r.carattere_inizio, "char_end": r.carattere_fine,
        "book_chars": r.caratteri_del_libro, "conversion_status": r.stato_conversione,
        "clock_offset": r.scarto_orologio, "received_at": istante_z(r.ricevuta_il),
    }


#: La lettura leggera (A6): pagine piu' grandi, perche' la pagina principale
#: delle statistiche legge tutte le righe della persona (14.000 il 23/12/2026,
#: e crescono). Oltre il tetto, 422 come per la lettura piena.
RIGHE_LEGGERE_PER_PAGINA = 10000
MASSIMO_LEGGERE_PER_PAGINA = 20000


@router.get("/compact", responses={200: {"model": ReadingRowCompactList}})
def list_readings_compact(
    book_id: Optional[int] = Query(None, ge=1),
    source: Optional[int] = Query(None, ge=1),
    da: Optional[datetime] = Query(None, alias="from"),
    a: Optional[datetime] = Query(None, alias="to"),
    limit: int = Query(RIGHE_LEGGERE_PER_PAGINA, ge=1, le=MASSIMO_LEGGERE_PER_PAGINA),
    cursor: Optional[str] = Query(None),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    """
    Le stesse righe di `GET /api/v1/readings`, con gli stessi filtri e lo
    stesso cursore, ma coi soli campi che servono ai conti delle statistiche
    (fase di analisi, A6; i conti restano nel frontend). Si leggono le sole
    colonne, senza costruire le righe dell'ORM: e' li' che andava il tempo.
    """
    R = models.RigaDiLettura
    colonne = (R.id, R.fonte_id, R.sessione, R.tipo, R.istante, R.durata, R.book_id, R.caratteri_dal_lettore,
               R.pagina, R.pagine, R.origine, R.formato, R.carattere_inizio, R.carattere_fine,
               R.caratteri_del_libro, R.stato_conversione)
    q = _solo_libri_vivi(db.query(*colonne).filter(R.user_id == utente.id), R)
    if book_id is not None:
        q = q.filter(R.book_id == book_id)
    if source is not None:
        fonte = db.get(models.FonteDiLettura, source)
        if fonte is None or fonte.user_id != utente.id:
            raise ApiError(404, "reading_source_not_found", "No such reading source", {"source": source})
        q = q.filter(R.fonte_id == source)
    if da is not None:
        q = q.filter(R.istante >= _utc(da))
    if a is not None:
        q = q.filter(R.istante < _utc(a))
    if cursor:
        istante, id_ = _dal_cursore(cursor)
        q = q.filter(or_(R.istante > istante, and_(R.istante == istante, R.id > id_)))
    righe = q.order_by(R.istante, R.id).limit(limit + 1).all()
    altre = len(righe) > limit
    righe = righe[:limit]
    items = [{"id": r[0], "source_id": r[1], "session": r[2], "type": r[3], "at": istante_z(r[4]), "duration": r[5],
              "book_id": r[6], "chars": r[7], "page": r[8], "pages": r[9], "origin": r[10], "format": r[11],
              "char_start": r[12], "char_end": r[13], "book_chars": r[14], "conversion_status": r[15]}
             for r in righe]
    ultima = righe[-1] if altre else None
    return {"items": items, "next_cursor": _cursore_da(ultima[4], ultima[0]) if ultima else None}


def _cursore_da(istante: datetime, id_: int) -> str:
    dati = json.dumps({"at": (istante - _EPOCA) // _MICRO, "id": id_}, separators=(",", ":"))
    return base64.urlsafe_b64encode(dati.encode()).decode().rstrip("=")


@router.get("/finished", responses={200: {"model": FinishedList}})
def list_finished(book_id: Optional[int] = Query(None), db: Session = Depends(database.get_db),
                  utente: models.User = Depends(auth.get_current_user)):
    """La storia dei «finito» della persona (statistiche A2,
    services/storia_dei_finiti.py), di un libro con `book_id`. Solo i suoi,
    anche per l'amministratore: sono letture. Dal piu' vecchio. Senza i
    libri nel cestino, e quelli delle biblioteche nel cestino: tornano col
    ripristino, come le righe."""
    F = models.FinitoIl
    q = db.query(F).filter(F.user_id == utente.id, F.book_id.in_(_libri_vivi()))
    if book_id is not None:
        q = q.filter(F.book_id == book_id)
    righe = q.order_by(F.giorno, F.istante, F.id).all()
    return {"items": [{"book_id": f.book_id, "day": f.giorno, "at": istante_z(f.istante), "precision": f.precisione,
                       "source": f.fonte, "device_id": f.device_id, "reconstructed": bool(f.ricostruita)}
                      for f in righe]}


@router.get("/sources", responses={200: {"model": ReadingSourceList}})
def list_reading_sources(db: Session = Depends(database.get_db),
                         utente: models.User = Depends(auth.get_current_user)):
    """Le fonti delle righe della persona (B5 (a)): servono a sapere che
    cosa mettere in `source`. Solo le sue, anche per l'amministratore."""
    F = models.FonteDiLettura
    fonti = db.query(F).filter(F.user_id == utente.id).order_by(F.id).all()
    return {"items": [{"id": f.id, "type": f.tipo, "name": f.nome, "deleted_at": istante_z(f.eliminata_il),
                       "last_sent_at": istante_z(f.ultimo_invio_il)} for f in fonti]}


@router.get("", responses={200: {"model": ReadingRowList}})
def list_readings(
    book_id: Optional[int] = Query(None, ge=1),
    source: Optional[int] = Query(None, ge=1),
    da: Optional[datetime] = Query(None, alias="from"),
    a: Optional[datetime] = Query(None, alias="to"),
    limit: int = Query(RIGHE_PER_PAGINA, ge=1, le=MASSIMO_PER_PAGINA),
    cursor: Optional[str] = Query(None),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    """Le righe di lettura della persona, in ordine di `at` e poi di `id`,
    a pagine col cursore."""
    R = models.RigaDiLettura
    q = _solo_libri_vivi(db.query(R).filter(R.user_id == utente.id), R)
    if book_id is not None:
        q = q.filter(R.book_id == book_id)
    if source is not None:
        # Una fonte di un'altra persona e' come una che non c'e': 404, senza
        # dire che esiste.
        fonte = db.get(models.FonteDiLettura, source)
        if fonte is None or fonte.user_id != utente.id:
            raise ApiError(404, "reading_source_not_found", "No such reading source", {"source": source})
        q = q.filter(R.fonte_id == source)
    if da is not None:
        q = q.filter(R.istante >= _utc(da))
    if a is not None:
        q = q.filter(R.istante < _utc(a))
    if cursor:
        istante, id_ = _dal_cursore(cursor)
        q = q.filter(or_(R.istante > istante, and_(R.istante == istante, R.id > id_)))
    righe = q.order_by(R.istante, R.id).limit(limit + 1).all()
    altre = len(righe) > limit
    righe = righe[:limit]
    return {"items": [_riga(r) for r in righe],
            "next_cursor": _cursore(righe[-1]) if altre else None}
