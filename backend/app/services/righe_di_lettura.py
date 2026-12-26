"""
Le righe di lettura del formato 2: riceverle e confermarle per numero
(statistiche T1, dicembre 2026).

**Da zero.** Il lettore scrive una riga per ogni cosa che fa leggendo
(un'apertura, una pagina, una nota, una sospensione, una chiusura) e la
manda dopo. Ogni riga ha il suo **numero** `n`, dato dal lettore: cresce
sempre e non si riusa. Il server conferma **per numero**: «ho tutto fino a
N». Il lettore cancella solo cio' che e' confermato. Nel formato 1 il
lettore cancellava per tempo, e una riga che il server aveva rifiutato
andava persa (vedi docs/api/device-sync.md, «Reading rows»).

**La conferma.** `confirmed_up_to` e' il piu' grande N tale che ogni riga
da 1 a N e' stata presa, o rifiutata **e conservata** in `righe_rifiutate`
col suo motivo. Una riga che manca ferma la conferma li', e il lettore la
rimanda. Una riga con un `n` gia' confermato e' un **doppione** e si scarta,
anche se il contenuto e' diverso (D3, pm 16/12/2026: un plugin
reinstallato che riparte da un numero gia' usato non deve sovrascrivere
niente, e il lettore dopo riprende da `last_n + 1`).

**L'orologio** del lettore non si corregge: lo scarto (ora del lettore
meno ora del server) si scrive sulla fonte e su ogni riga dell'invio. Se
`n` cresce mentre l'ora torna indietro, il registro lo dice
(`clock_went_back`), e le righe restano come sono.

**Il libro** si accetta solo se e' sul lettore (`device_books`) o se
l'impronta della riga porta a lui: senza questo controllo il token di un
lettore potrebbe scrivere righe su qualunque libro (`unknown_book`).
"""

import json
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from .. import models
from ..logging_utils import log_message
from . import fingerprints
from .letture_service import fonte_del_lettore

#: Il formato piu' nuovo, quello che `stato` dichiara.
FORMATO = 3

#: I formati che si accettano, con lo stesso trattamento: lo stesso schema,
#: la stessa conversione. Cambia solo che cosa vuol dire la durata di una
#: riga `page`. Nel 2 comprende il tempo delle note aperte sopra la pagina
#: (il plugin non la chiudeva aprendo un popup); dal 3 (plugin 1.3.2) la
#: pagina si ferma finche' una nota e' aperta, e le note si sommano. Il
#: formato resta scritto su ogni riga (`formato`), e il frontend conta di
#: conseguenza (lib/statisticheDelLibro.ts, secondiDellaRiga).
FORMATI = (2, 3)

#: Quante righe al massimo in un invio. Un invio piu' grande si rifiuta
#: tutto (`too_many_rows`), senza confermare niente: troncare in silenzio
#: vorrebbe dire confermare righe mai lette. Il plugin manda 2.000 righe
#: per pacco, e pacchi finche' ce n'e'.
MAX_RIGHE = 2000

#: I campi di una riga del formato 2. Un campo che non c'e' in questo
#: elenco rifiuta la riga (`unknown_field`): meglio saperlo subito che
#: perdere in silenzio un dato che il lettore crede di mandare.
CAMPI = ("n", "session", "type", "at", "duration", "book_id", "fingerprint", "start", "end",
         "address_type", "chars", "page", "pages", "target")

R = models.RigaDiLettura


def _adesso_epoch(adesso: datetime) -> int:
    import calendar
    return calendar.timegm(adesso.utctimetuple())


def _intero(v) -> Optional[int]:
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def stato(db: Session, device: models.Device) -> dict:
    """Da quale numero ripartire: `last_n`, l'ultimo confermato (0 se la
    fonte non ha ancora righe del formato 2). Non scrive niente."""
    fonte = (db.query(models.FonteDiLettura)
             .filter(models.FonteDiLettura.device_id == device.id).first())
    return {"format": FORMATO, "last_n": fonte.ultimo_n if fonte else 0,
            "server_time": _adesso_epoch(datetime.utcnow())}


def _libro_del_lettore(db: Session, device_id: int, book_id: int, impronta: Optional[str],
                       cache: dict) -> bool:
    """Il libro e' di questo lettore: e' nei suoi `device_books`, o
    l'impronta della riga porta a lui (un'impronta viva o una storica)."""
    chiave = (book_id, impronta)
    if chiave not in cache:
        sul_lettore = db.query(models.DeviceBook.id).filter(
            models.DeviceBook.device_id == device_id, models.DeviceBook.book_id == book_id).first()
        ok = sul_lettore is not None
        if not ok and impronta:
            ok = any(f.book_id == book_id for f in fingerprints.resolve(db, impronta))
        cache[chiave] = ok
    return cache[chiave]


def _valuta(db: Session, libro_ok, riga, cache: dict):
    """`(colonne, None)` per una riga da prendere, `(None, motivo)` per una
    da rifiutare. Il motivo e' un codice inglese."""
    if not isinstance(riga, dict):
        return None, "not_an_object"
    estranei = [k for k in riga if k not in CAMPI]
    if estranei:
        return None, "unknown_field"
    tipo = riga.get("type")
    if tipo not in R.TIPI:
        return None, "unknown_type"
    sessione = _intero(riga.get("session"))
    if sessione is None:
        return None, "missing_session"
    istante = _intero(riga.get("at"))
    if istante is None or istante <= 0:
        return None, "invalid_time"
    durata = _intero(riga.get("duration"))
    if durata is None:
        return None, "invalid_duration"
    if durata < 0:
        return None, "negative_duration"
    if tipo in R.TIPI_ISTANTANEI and durata != 0:
        return None, "invalid_duration"
    book_id = _intero(riga.get("book_id"))
    if book_id is None:
        return None, "missing_book"
    impronta = riga.get("fingerprint") or None
    if impronta is not None and not isinstance(impronta, str):
        return None, "invalid_fingerprint"
    if not libro_ok(book_id, impronta, cache):
        return None, "unknown_book"
    inizio, fine, tipo_indirizzo = riga.get("start") or None, riga.get("end") or None, riga.get("address_type")
    if any(v is not None and not isinstance(v, str) for v in (inizio, fine, tipo_indirizzo)):
        return None, "invalid_address"
    if inizio and not tipo_indirizzo:
        return None, "missing_address_type"
    # `target` dice quale nota: solo sulle righe note.
    bersaglio = riga.get("target") or None
    if bersaglio is not None and (tipo != R.NOTA or not isinstance(bersaglio, str)):
        return None, "unknown_field"
    numeri = {}
    for campo in ("chars", "page", "pages"):
        v = riga.get(campo)
        if v is not None and _intero(v) is None:
            return None, "invalid_number"
        numeri[campo] = _intero(v)
    return {
        "sessione": sessione, "tipo": tipo, "istante": datetime.utcfromtimestamp(istante),
        "durata": durata, "book_id": book_id, "impronta": impronta,
        "inizio": inizio, "fine": fine, "tipo_indirizzo": tipo_indirizzo if inizio else None,
        "bersaglio": bersaglio,
        "caratteri_dal_lettore": numeri["chars"], "pagina": numeri["page"], "pagine": numeri["pages"],
    }, None


def _numeri_presenti(db: Session, fonte_id: int, sopra: int) -> set:
    """I numeri sopra `sopra` che il server ha gia', presi o rifiutati."""
    presi = db.query(R.n).filter(R.fonte_id == fonte_id, R.n > sopra)
    rifiutati = db.query(models.RigaRifiutata.n).filter(
        models.RigaRifiutata.fonte_id == fonte_id, models.RigaRifiutata.n > sopra)
    return {n for (n,) in presi} | {n for (n,) in rifiutati}


def ricevi(db: Session, device: models.Device, payload: dict) -> dict:
    """Le righe del formato 2 di un lettore (vedi ricevi_nella_fonte)."""
    return ricevi_nella_fonte(
        db, fonte_del_lettore(db, device), device.user_id, payload, R.DAL_PLUGIN,
        lambda book_id, impronta, cache: _libro_del_lettore(db, device.id, book_id, impronta, cache))


def ricevi_nella_fonte(db: Session, fonte, user_id: int, payload: dict, origine: str, libro_ok) -> dict:
    """
    Le righe del formato 2 che il server non ha ancora. Non fa commit.

    Torna `confirmed_up_to`, `added`, `duplicates`, `rejected` (le righe
    rifiutate in questo invio, `{n, reason}`), `server_time`, e `reason`
    quando l'invio intero e' rifiutato (`unknown_format: ...`,
    `rows_not_a_list`, `too_many_rows`): allora non si prende niente e la
    conferma resta quella di prima.
    """
    adesso = datetime.utcnow()
    esito = {"confirmed_up_to": fonte.ultimo_n or 0, "added": 0, "duplicates": 0, "rejected": [],
             "server_time": _adesso_epoch(adesso), "reason": None}

    formato = payload.get("format")
    if _intero(formato) not in FORMATI:
        esito["reason"] = f"unknown_format: {formato!r}"
        return esito
    righe = payload.get("rows")
    if not isinstance(righe, list):
        esito["reason"] = "rows_not_a_list"
        return esito
    if len(righe) > MAX_RIGHE:
        esito["reason"] = "too_many_rows"
        return esito

    ora_del_lettore = _intero(payload.get("device_time"))
    scarto = ora_del_lettore - esito["server_time"] if ora_del_lettore is not None else None
    if scarto is not None:
        fonte.ultimo_scarto_orologio = scarto

    ultimo = fonte.ultimo_n or 0
    presenti = _numeri_presenti(db, fonte.id, ultimo)
    cache: dict = {}
    nuove, rifiutate = [], []
    for riga in righe:
        n = _intero(riga.get("n")) if isinstance(riga, dict) else None
        if n is not None and n > 0 and (n <= ultimo or n in presenti):
            esito["duplicates"] += 1
            continue
        if n is None or n <= 0:
            # Senza un numero la riga non si puo' confermare: si conserva,
            # e il lettore la rimandera' finche' non la corregge.
            colonne, motivo = None, "missing_n"
        else:
            colonne, motivo = _valuta(db, libro_ok, riga, cache)
            presenti.add(n)
        if motivo:
            rifiutate.append(models.RigaRifiutata(
                fonte_id=fonte.id, user_id=user_id, n=n if n and n > 0 else None,
                ricevuta_il=adesso, motivo=motivo, formato=formato,
                riga=json.dumps(riga, ensure_ascii=False, default=str)[:20000]))
            esito["rejected"].append({"n": n if n and n > 0 else None, "reason": motivo})
            continue
        # Un indirizzo che il server non sa convertire (il CFI del lettore
        # web, T4) si tiene grezzo, con uno stato suo: si convertira' quando
        # ci sara' il convertitore.
        if colonne["inizio"] and colonne["tipo_indirizzo"] != "xpointer":
            colonne["stato_conversione"] = R.NON_CONVERTIBILE
        nuove.append(R(fonte_id=fonte.id, user_id=user_id, n=n, origine=origine,
                       formato=formato, scarto_orologio=scarto, ricevuta_il=adesso, **colonne))

    if nuove:
        db.add_all(nuove)
        esito["added"] = len(nuove)
        fonte.ultimo_invio_il = adesso
        # Il primo giorno del plugin: l'import dello storico di KOReader
        # (T3) si ferma li'. Lo scriveva solo il formato 1; un lettore che
        # parte direttamente col formato 2 restava senza.
        primo = min(r.istante for r in nuove)
        if fonte.primo_giorno_plugin is None or primo < fonte.primo_giorno_plugin:
            fonte.primo_giorno_plugin = primo
        _orologio_indietro(db, fonte, nuove)
    if rifiutate:
        db.add_all(rifiutate)
    db.flush()

    # La conferma: dal numero confermato in su, finche' la sequenza e'
    # continua.
    confermato = ultimo
    while confermato + 1 in presenti:
        confermato += 1
    fonte.ultimo_n = confermato
    esito["confirmed_up_to"] = confermato
    return esito


def _orologio_indietro(db: Session, fonte, nuove: list) -> None:
    """Scrive nel registro ogni punto in cui `n` cresce e l'ora torna
    indietro (`clock_went_back`). Le righe non si toccano."""
    ordinate = sorted(nuove, key=lambda r: r.n)
    precedente = (db.query(R.n, R.istante)
                  .filter(R.fonte_id == fonte.id, R.n < ordinate[0].n, R.n.isnot(None))
                  .order_by(R.n.desc()).first())
    prima = (precedente[0], precedente[1]) if precedente else None
    for riga in ordinate:
        if prima is not None and riga.istante < prima[1]:
            salto = int((prima[1] - riga.istante).total_seconds())
            log_message("warning", "stats",
                        f"clock_went_back: source {fonte.id}, n {prima[0]} -> {riga.n}, back {salto} s")
        prima = (riga.n, riga.istante)


# ── Il lettore web (statistiche T4) ─────────────────────────────────────

def fonte_del_browser(db: Session, utente: models.User, token) -> models.FonteDiLettura:
    """La fonte del browser: una per token web (migrazione 48). Nasce alla
    prima richiesta; il nome e' quello del token (il browser)."""
    fonte = (db.query(models.FonteDiLettura)
             .filter(models.FonteDiLettura.token_id == token.id).first())
    if fonte is None:
        fonte = models.FonteDiLettura(user_id=utente.id, token_id=token.id, tipo=models.FonteDiLettura.TIPO_WEB,
                                      nome=token.nome, ultimo_n=0)
        db.add(fonte)
        db.flush()
    return fonte


def stato_del_browser(db: Session, token) -> dict:
    fonte = (db.query(models.FonteDiLettura)
             .filter(models.FonteDiLettura.token_id == token.id).first())
    return {"format": FORMATO, "last_n": fonte.ultimo_n if fonte else 0,
            "server_time": _adesso_epoch(datetime.utcnow())}


def ricevi_dal_browser(db: Session, utente: models.User, token, payload: dict) -> dict:
    """Le righe del lettore web. Il libro si accetta se la persona lo puo'
    leggere (i permessi della sua biblioteca), non per `device_books`."""
    from .operations.libraries import esigi_libro_leggibile

    def libro_ok(book_id, _impronta, cache):
        if book_id not in cache:
            try:
                esigi_libro_leggibile(db, utente, book_id)
                cache[book_id] = True
            except Exception:  # noqa: BLE001 — 404: non e' un libro suo
                cache[book_id] = False
        return cache[book_id]

    return ricevi_nella_fonte(db, fonte_del_browser(db, utente, token), utente.id, payload, R.DAL_WEB, libro_ok)
