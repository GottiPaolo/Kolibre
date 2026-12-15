"""
La conversione delle chiavi del lettore (tappa 4 del piano API, parte 4.1,
strada A; deciso da pm il 12/12/2026):

    POST /api/v1/device-sync/key-conversion       la tabella (non scrive niente)
    POST /api/v1/device-sync/key-conversion/ack   il lettore ha riscritto il manifesto

**Da zero.** Il plugin KOReader tiene un manifesto dei libri che Kolibre gli
ha consegnato. Fino al plugin 1.0.14 una voce si chiama
`"<biblioteca>:<numero>:<FORMATO>"`: la cartella della biblioteca, un numero
e il formato. Il numero, per le copie arrivate prima della migrazione 30,
puo' non essere l'id del libro (era il numero di Calibre della 1.x): il
server lo traduce con il nome che la copia ha sul lettore
(`device_books.device_key_*`, `book_hash_service.resolve_by_identity`), e
la regola M3 ferma col 409 «sync first» chi chiede un libro con un numero
che per quel lettore vuol dire un altro libro. Nel protocollo v1 la chiave
diventa `"<book_id>:<FORMATO>"`: l'id del libro in Kolibre (`books.id`) e'
unico in tutte le biblioteche, e la biblioteca non serve piu'.

Il lettore cambia chiave UNA volta, in tre passi:
  1. `key-conversion`: manda le voci del manifesto vecchio, il server
     risponde per ognuna la chiave nuova (`converted`) o perche' non c'e'
     (`unresolved`). Sola lettura: chiamarla due volte da' la stessa
     risposta, e una conversione interrotta riparte da capo;
  2. il lettore scrive il manifesto nuovo, TENENDO il vecchio;
  3. `key-conversion/ack`: il lettore conferma le coppie applicate. Il
     server le ricontrolla una per una (non si fida del corpo) e porta il
     nome di ogni copia convertita al nome giusto del suo libro, cosi' M3
     non la segnala piu'; poi dimentica le chiavi del manifesto vecchio
     (`device_manifest_keys`): il primo handshake v1 manda quello nuovo.

**Le salvaguardie** (vincolanti, ciascuna con la sua prova in
`backend/prove/la_chiave_nuova_del_lettore.py`):
  1. una conversione non fa MAI cancellare un file sul lettore: niente qui
     cancella righe, e le voci `unresolved` non si toccano. Il lettore le
     tiene, e le scrive nel suo registro;
  2. senza ack non cambia niente sul server, e un ack ripetuto (o a meta',
     poi intero) arriva allo stesso stato di un ack solo;
  3. tutto questo sta in commit a se', sopra la v1 con le chiavi vecchie:
     togliendoli si torna alla strada B.

**Chi vede che cosa.** Una voce si converte solo se il libro sta in una
biblioteca che chi possiede il lettore legge (`permessi.puo_leggere`):
altrimenti `not_visible`, e la tabella non dice nemmeno a che libro
portava.

**Le copie non convertite.** Il plugin 1.1.0 manda nell'ack anche le voci
che ha lasciato com'erano (`unresolved`, facoltativo): il server ne rifa'
il motivo e le ricorda in `device_unconverted_copies`, che la scheda
Inventario del lettore mostra (`GET /api/v1/devices/{id}/inventory`,
`unconverted_copies`). Solo un elenco: nessuna decisione del protocollo lo
legge.

La credenziale e' il token del lettore (`kolibre_tok_...`), come per tutto
`/api/v1/device-sync`: un JWT o un token d'applicazione rispondono 401.
"""

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..logging_utils import log_message
from ..schemas_v1_device_sync_keys import (
    KeyConversion, KeyConversionAckRequest, KeyConversionAcknowledged, KeyConversionRequest, OldManifestEntry,
)
from ..services import book_hash_service, book_records, device_moves
from ..services.operations import devices_sync as sync_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/device-sync", tags=["device-sync"], responses=V1_ERROR_RESPONSES,
                   dependencies=[Depends(auth.get_current_device)])


# ── Le chiavi ────────────────────────────────────────────────────────────

def old_name_of_key(key: Optional[str], library=None, number=None, fmt=None) -> Optional[tuple]:
    """
    Il nome vecchio di una voce: (cartella, numero, FORMATO), coi campi
    della voce se ci sono, altrimenti letti dalla chiave
    `"<biblioteca>:<numero>:<FORMATO>"` (la cartella puo' contenere `:`, il
    numero e il formato no). None se il nome non c'e' (una voce
    `"hash:<impronta>"`, o una chiave che non si legge).
    """
    pezzi = key.rsplit(":", 2) if isinstance(key, str) else []
    if len(pezzi) == 3:
        library = library or pezzi[0]
        number = number if number is not None else pezzi[1]
        fmt = fmt or pezzi[2]
    if not library or number is None or isinstance(number, bool):
        return None
    try:
        number = int(number)
    except (TypeError, ValueError):
        return None
    return (str(library), number, (fmt or "").upper())


def new_key(book_id: int, fmt: str) -> str:
    """La chiave v1 di una copia: `"<book_id>:<FORMATO>"`."""
    return f"{int(book_id)}:{(fmt or '').upper()}"


def parse_new_key(key) -> Optional[tuple]:
    """`"<book_id>:<FORMATO>"` -> (book_id, FORMATO), o None."""
    if not isinstance(key, str):
        return None
    pezzi = key.split(":")
    if len(pezzi) != 2 or not pezzi[1]:
        return None
    try:
        return int(pezzi[0]), pezzi[1].upper()
    except ValueError:
        return None


# ── Chi vede il libro ────────────────────────────────────────────────────

class BookVisibility:
    """
    Il libro sta in una biblioteca che chi possiede il lettore legge?
    (`permessi.puo_leggere`; anche un libro nel cestino, come per le note e
    le posizioni che il lettore manda, Q12.) Un lettore senza proprietario
    non vede niente. Le risposte si ricordano per biblioteca: un manifesto
    vero ha trecento voci e una o due biblioteche.

    La regola e' quella di
    `services/operations/devices_shared.biblioteca_del_lettore` (main, 6361c15): qui solo
    la memoria per biblioteca.
    """

    def __init__(self, db: Session, device: models.Device):
        self.db = db
        self.device = device
        self.owner = db.get(models.User, device.user_id) if device.user_id else None
        self._per_cartella = {}

    def folder(self, book_id: int) -> Optional[str]:
        return book_records.library_of(self.db, book_id, anche_nel_cestino=True)

    def __call__(self, book_id: int) -> bool:
        if self.owner is None or book_id is None:
            return False
        cartella = self.folder(book_id)
        if cartella is None:
            return False
        if cartella not in self._per_cartella:
            from ..services.operations.devices_shared import biblioteca_del_lettore
            self._per_cartella[cartella] = biblioteca_del_lettore(self.db, self.device, cartella)
        return self._per_cartella[cartella]


# ── Dalla chiave nuova al nome vecchio, e ritorno (le altre rotte v1) ────

#: Il 409 di una richiesta v1 che parla con le chiavi vecchie.
KEY_CONVERSION_REQUIRED = (
    "This request names books with the old keys (library and calibre_book_id): convert the "
    "device's manifest first (POST /api/v1/device-sync/key-conversion), then use book_id and format.")

#: I campi delle chiavi vecchie: in v1 non si accettano piu'.
_CAMPI_VECCHI = ("library", "calibre_book_id")


def require_new_keys(item) -> None:
    """Una voce con `library` o `calibre_book_id` e' nel formato vecchio:
    409 `key_conversion_required` (il plugin deve convertire prima)."""
    if isinstance(item, dict) and any(item.get(c) is not None for c in _CAMPI_VECCHI):
        raise ApiError(409, "key_conversion_required", KEY_CONVERSION_REQUIRED,
                       {"fields": [c for c in _CAMPI_VECCHI if item.get(c) is not None]})


async def no_old_keys(request: Request) -> None:
    """
    La dipendenza delle rotte v1 del lettore (12/12/2026, deciso da pm):
    una richiesta che nomina un libro con le chiavi vecchie riceve SEMPRE
    409 `key_conversion_required`, un solo segnale per il plugin, «converti
    prima». Guarda il corpo JSON al primo livello (le liste interne, come
    `managed_books`, le controlla `require_new_keys` voce per voce) e
    `calibre_book_id` fra i parametri dell'indirizzo (`library` no: il
    catalogo lo usa per dire CHE COSA sfogliare). Gira prima della
    validazione del corpo: un corpo con le chiavi vecchie non diventa un
    422. Un corpo malformato per altri motivi resta 422.
    """
    if request.query_params.get("calibre_book_id") is not None:
        raise ApiError(409, "key_conversion_required", KEY_CONVERSION_REQUIRED, {"fields": ["calibre_book_id"]})
    if request.method in ("POST", "PUT", "PATCH") and \
            (request.headers.get("content-type") or "").split(";")[0].strip() == "application/json":
        try:
            corpo = await request.json()
        except ValueError:
            return
        require_new_keys(corpo)


class KeyTranslator:
    """
    Le rotte v1 del lettore parlano con `book_id` + `format`, le funzioni
    di services/operations (che le rotte v1 chiamano: la logica non si
    riscrive) con il nome `biblioteca:numero:FORMATO`. Questa classe
    traduce, per un lettore, nei due sensi.

    **Dalla chiave nuova al nome** (`old_name`): la cartella del libro e il
    suo id (`book_records.library_of`, anche nel cestino, come per le note
    e le posizioni). Se il libro non c'e' piu' (eliminato, o di partenza di
    un trasloco), il nome e' quello della copia di questo lettore con quel
    numero (`device_books.device_key_*`), se ce n'e' una sola biblioteca.
    Gli id dei libri non si riusano, quindi il numero di un libro eliminato
    non puo' voler dire un altro libro.

    **Dal nome alla chiave nuova** (`key_of_name`): solo se il ritorno da'
    lo stesso nome, e (per un libro che c'e') se la copia e' proprio di quel
    libro. Un nome che non torna e' un nome vecchio, che sul lettore ha
    un'altra chiave o non ne ha (una voce `unresolved` della conversione):
    la v1 non lo nomina, perche' con la chiave nuova indicherebbe un'altra
    copia.
    """

    def __init__(self, db: Session, device: models.Device):
        self.db = db
        self.device = device
        self._cartelle = {}
        self._copie = None

    def prefetch(self, book_ids) -> None:
        ids = {int(b) for b in book_ids if b is not None and int(b) not in self._cartelle}
        if ids:
            trovate = book_records.libraries_of(self.db, ids, anche_nel_cestino=True)
            for b in ids:
                self._cartelle[b] = trovate.get(b)

    def folder(self, book_id: int) -> Optional[str]:
        if book_id not in self._cartelle:
            self._cartelle[book_id] = book_records.library_of(self.db, book_id, anche_nel_cestino=True)
        return self._cartelle[book_id]

    def old_name(self, book_id: int, fmt: Optional[str]) -> Optional[tuple]:
        fmt = (fmt or "").upper() or None
        cartella = self.folder(book_id)
        if cartella is not None:
            return (cartella, book_id, fmt)
        q = self.db.query(models.DeviceBook.device_key_library).filter(
            models.DeviceBook.device_id == self.device.id,
            models.DeviceBook.device_key_number == book_id,
            models.DeviceBook.device_key_library.isnot(None))
        if fmt:
            q = q.filter(models.DeviceBook.device_key_format == fmt)
        biblioteche = {lib for (lib,) in q.all()}
        return (biblioteche.pop(), book_id, fmt) if len(biblioteche) == 1 else None

    def has_copy_of(self, book_id: int, fmt: str) -> bool:
        """Questo lettore ha una copia del libro in quel formato? (Le copie
        si leggono una volta: si chiede dopo la funzione vecchia, a righe
        gia' scritte.)"""
        if self._copie is None:
            self._copie = {(b, f) for b, f in self.db.query(models.DeviceBook.book_id, models.DeviceBook.format)
                           .filter(models.DeviceBook.device_id == self.device.id)}
        return (book_id, (fmt or "").upper()) in self._copie

    def key_of_name(self, name, copy_book_id, manifest_keys=None) -> Optional[str]:
        """
        La chiave v1 del nome `name` della copia del libro `copy_book_id`,
        o None se la v1 non deve nominarla.

        Un nome col numero di un libro che c'e' vale per la copia di QUEL
        libro. Per una copia di un altro libro vale solo nel tempo fra un
        trasloco e l'eliminazione del libro di partenza: il nome e' fra le
        chiavi dell'ultimo manifesto (`manifest_keys`, coppie (cartella,
        numero)) e il lettore non ha un'altra copia di quel libro. Fuori da
        li' e' un nome vecchio, che con la chiave nuova indicherebbe
        un'altra copia.
        """
        if not name or name[0] is None or name[1] is None:
            return None
        lib, numero, fmt = name[0], int(name[1]), (name[2] or "").upper()
        if not fmt or self.old_name(numero, fmt) != (lib, numero, fmt):
            return None
        if self.folder(numero) is not None and copy_book_id != numero:
            if manifest_keys is None or (lib, numero) not in manifest_keys or self.has_copy_of(numero, fmt):
                return None
        return new_key(numero, fmt)

    def item(self, item) -> dict:
        """
        Una voce v1 (`book_id`, `format`, `hash`, ...) nei campi della
        funzione vecchia: `library` (se il libro si trova) e
        `calibre_book_id` = `book_id`. Il resto passa com'e'. Una voce con le
        chiavi vecchie: 409 `key_conversion_required`.
        """
        if not isinstance(item, dict):
            return item
        require_new_keys(item)
        fuori = {k: v for k, v in item.items() if k != "book_id"}
        book_id = item.get("book_id")
        if book_id is None:
            return fuori
        if isinstance(book_id, bool) or not isinstance(book_id, int):
            raise ApiError(422, "validation_error", "book_id must be an integer", {"book_id": book_id})
        fuori["calibre_book_id"] = book_id
        nome = self.old_name(book_id, item.get("format"))
        if nome is not None:
            fuori["library"] = nome[0]
        return fuori


# ── La tabella ───────────────────────────────────────────────────────────

def _risolvi(db: Session, device: models.Device, name: Optional[tuple], file_hash: Optional[str]):
    """
    Il libro di una voce: prima il nome (la copia di questo lettore con quel
    nome, poi il numero come id di un libro di quella biblioteca), poi
    l'impronta (`book_hash_service.resolve_from_item`).

    **Quando nome e impronta non vanno d'accordo vince l'impronta**
    (12/12/2026). Il caso: il lettore manda l'ack della conversione, il
    server rinomina le copie al nome giusto, e il lettore si spegne prima di
    segnare la conversione fatta; alla Sync dopo rifa' la conversione col
    manifesto vecchio. Il nome vecchio di una copia rinominata non porta
    piu' alla copia, e il numero vecchio letto come id puo' essere un ALTRO
    libro della stessa biblioteca. L'impronta misurata del file (il plugin
    la manda sempre) dice quale libro e' davvero. Se l'impronta porta a piu'
    libri (lo stesso file in piu' biblioteche) e il nome e' fra quelli,
    vince il nome; se il nome non e' fra quelli e i libri dell'impronta
    sono piu' d'uno, non si sceglie a caso: si tiene il nome.
    """
    item = {"hash": file_hash}
    if name is not None:
        item.update({"library": name[0], "calibre_book_id": name[1], "format": name[2] or None})
    per_nome = book_hash_service.resolve_from_item(db, item, device_id=device.id)
    if not file_hash or name is None:
        return per_nome
    per_impronta = book_hash_service.resolve_book_matches(db, file_hash, device_id=device.id)
    if per_nome is not None and any(m.book_id == per_nome.book_id for m in per_impronta):
        return per_nome
    if len({m.book_id for m in per_impronta}) == 1:
        return per_impronta[0]
    return per_nome


def _tabella(db: Session, dev: models.Device, entries, taken=frozenset()):
    """
    La tabella di conversione di `entries` (voci con `key`, `library`,
    `calibre_book_id`, `format`, `hash`): `(convertite, non_convertite)`.
    Ogni chiave distinta sta in uno dei due elenchi, una volta sola. Le voci
    non convertite portano anche `_book_id`, il libro quando il server lo
    trova (`not_visible`, `duplicate_target`), per l'elenco che l'ack
    ricorda (`DeviceUnconvertedCopy`): chi risponde al lettore lo toglie.

    `taken`: chiavi nuove gia' prese da voci convertite che non sono fra
    `entries` (nell'ack, le coppie che il lettore ha gia' applicato): una
    voce che porterebbe li' e' `duplicate_target`.
    """
    visibile = BookVisibility(db, dev)
    viste, convertite, sconosciute = set(), [], []
    for voce in entries:
        if voce.key in viste:
            continue
        viste.add(voce.key)
        nome = old_name_of_key(voce.key, voce.library, voce.calibre_book_id, voce.format)
        match = _risolvi(db, dev, nome, voce.hash)
        fmt = ((nome[2] if nome else "") or (voce.format or "") or (match.format if match else "") or "").upper()
        if match is None or match.book_id is None or not fmt:
            sconosciute.append({"from": voce.key, "reason": "unknown_book", "_book_id": None})
        elif not visibile(match.book_id):
            sconosciute.append({"from": voce.key, "reason": "not_visible", "_book_id": match.book_id})
        else:
            convertite.append({"from": voce.key, "to": new_key(match.book_id, fmt),
                               "book_id": match.book_id, "format": fmt, "_nome": nome})

    # Due voci verso la stessa chiave nuova: una sola la prende (e nessuna,
    # se la prende gia' una coppia applicata).
    per_arrivo = {}
    for c in convertite:
        per_arrivo.setdefault(c["to"], []).append(c)
    tenute = []
    for c in convertite:
        gruppo = per_arrivo[c["to"]]
        if c["to"] in taken:
            sconosciute.append({"from": c["from"], "reason": "duplicate_target", "_book_id": c["book_id"]})
            continue
        if len(gruppo) > 1:
            giusto = (visibile.folder(c["book_id"]), c["book_id"], c["format"])
            vincitrice = next((g for g in gruppo if g["_nome"] == giusto), gruppo[0])
            if c is not vincitrice:
                sconosciute.append({"from": c["from"], "reason": "duplicate_target", "_book_id": c["book_id"]})
                continue
        tenute.append({k: v for k, v in c.items() if k != "_nome"})
    return tenute, sconosciute


@router.post("/key-conversion", response_model=KeyConversion)
def key_conversion(payload: KeyConversionRequest, db: Session = Depends(database.get_db),
                   dev: models.Device = Depends(auth.get_current_device)):
    """
    La tabella di conversione del manifesto vecchio del lettore nelle chiavi
    v1 (`"<book_id>:<FORMATO>"`). Non scrive niente: si puo' chiamare quante
    volte si vuole. Ogni voce mandata sta in `converted` o in `unresolved`,
    una volta sola; due voci che portano allo stesso libro nello stesso
    formato non prendono la stessa chiave nuova: la prende quella che ha
    gia' il nome giusto (o la prima), l'altra e' `duplicate_target`.
    """
    tenute, sconosciute = _tabella(db, dev, payload.entries)
    sconosciute = [{"from": x["from"], "reason": x["reason"]} for x in sconosciute]
    if sconosciute:
        log_message("info", "sync", f"'{dev.name}' asked for its key conversion: {len(tenute)} converted, "
                                    f"{len(sconosciute)} unresolved (kept on the device)")
    return {"converted": tenute, "unresolved": sconosciute}


# ── Le copie non convertite (l'elenco dell'Inventario) ───────────────────

def _ricorda_non_convertite(db: Session, dev: models.Device, payload: KeyConversionAckRequest) -> int:
    """
    Scrive in `device_unconverted_copies` le voci che il lettore dice di
    non aver convertito (`payload.unresolved`, che qui c'e'), e ne
    restituisce il numero. Va chiamata PRIMA di rinominare le copie delle
    coppie applicate: il motivo si rifa' sullo stato che il lettore ha
    visto nella tabella.

    **Il motivo e' del server.** Ogni voce ripassa dal risolutore della
    tabella (`_tabella`), con le chiavi nuove delle coppie applicate gia'
    prese: il `reason` del plugin si tiene solo accanto (`device_reason`).
    Una voce che per il server si converte non entra (si dice nel registro).

    **La fotografia intera.** Le righe del lettore la cui chiave non e' fra
    quelle scritte adesso se ne vanno; la stessa chiave aggiorna la sua
    riga (`last_seen_at`). Le righe degli altri lettori non si toccano.
    Percorso e impronta sono solo da mostrare: niente li legge per
    decidere qualcosa.
    """
    applicate = {p.from_ for p in payload.converted}
    prese = set()
    for p in payload.converted:
        arrivo = parse_new_key(p.to)
        if arrivo is not None:
            prese.add(new_key(*arrivo))
    racconto, scartate = {}, 0
    for v in payload.unresolved:
        if v.from_ in racconto:
            continue
        if v.from_ in applicate:
            scartate += 1
            continue
        racconto[v.from_] = v
    voci = [OldManifestEntry(key=k, hash=v.hash, path=v.path) for k, v in racconto.items()]
    convertibili, non_convertite = _tabella(db, dev, voci, frozenset(prese))
    scartate += len(convertibili)
    if scartate:
        log_message("warning", "sync", f"'{dev.name}' reported {scartate} unconverted keys that the server "
                                       f"would convert (or that it also applied): not recorded as unconverted")

    adesso = datetime.utcnow()
    esistenti = {r.old_key: r for r in db.query(models.DeviceUnconvertedCopy)
                 .filter(models.DeviceUnconvertedCopy.device_id == dev.id)}
    tenute = set()
    for x in non_convertite:
        v = racconto[x["from"]]
        nome = old_name_of_key(x["from"])
        riga = esistenti.get(x["from"])
        if riga is None:
            riga = models.DeviceUnconvertedCopy(device_id=dev.id, old_key=x["from"], first_seen_at=adesso)
            db.add(riga)
        riga.library, riga.number, riga.format = (nome[0], nome[1], nome[2] or None) if nome else (None, None, None)
        riga.reason = x["reason"]
        riga.device_reason = v.reason
        riga.path = v.path
        riga.file_hash = v.hash
        riga.book_id = x["_book_id"]
        riga.last_seen_at = adesso
        tenute.add(x["from"])
    for chiave, riga in esistenti.items():
        if chiave not in tenute:
            db.delete(riga)
    db.flush()
    return len(tenute)


@router.post("/key-conversion/ack", response_model=KeyConversionAcknowledged)
def key_conversion_ack(payload: KeyConversionAckRequest, db: Session = Depends(database.get_db),
                       dev: models.Device = Depends(auth.get_current_device)):
    """
    Il lettore ha riscritto il suo manifesto con queste coppie. Per ognuna
    il server rifa' la risoluzione della chiave vecchia: se porta ancora al
    libro della chiave nuova (e il libro si vede), le copie di questo
    lettore con quel nome prendono il nome giusto del libro (cartella, id,
    formato: `device_books.device_key_*`), e la coppia conta in `applied`;
    se no si salta. Poi le chiavi del manifesto vecchio
    (`device_manifest_keys`) se ne vanno: il primo handshake v1 manda il
    manifesto nuovo.

    Non cancella niente e non cambia lo stato di nessuna copia; le copie
    che il lettore non ha convertito non si toccano. Ripetuto, non cambia
    niente: le coppie gia' registrate non portano piu' al loro libro (la
    copia ha cambiato nome) e si saltano, le altre si riscrivono uguali.

    Se il corpo porta `unresolved` (facoltativo, plugin 1.1.0), l'elenco
    delle copie non convertite di questo lettore diventa quello
    (`_ricorda_non_convertite`, col motivo rifatto dal server); senza il
    campo l'elenco resta com'era. E' solo da mostrare (la scheda
    Inventario): non decide niente.
    """
    ricordate = None
    if payload.unresolved is not None:
        ricordate = _ricorda_non_convertite(db, dev, payload)
    visibile = BookVisibility(db, dev)
    applied, skipped, rinominate = 0, 0, 0
    for coppia in payload.converted:
        nome = old_name_of_key(coppia.from_)
        arrivo = parse_new_key(coppia.to)
        if nome is None or arrivo is None or (nome[2] and nome[2] != arrivo[1]):
            skipped += 1
            continue
        match = book_hash_service.resolve_by_identity(db, nome[0], nome[1], nome[2] or None, device_id=dev.id)
        if match is None or match.book_id != arrivo[0] or not visibile(arrivo[0]):
            skipped += 1
            continue
        for riga in sync_v0._rows_by_name(db, dev.id, (nome[0], nome[1], arrivo[1])):
            if riga.book_id != arrivo[0]:
                continue
            giusto = device_moves.canonical_name(db, riga)
            if giusto is not None and device_moves.stored_name(riga) != giusto:
                device_moves.set_device_name(riga, giusto)
                rinominate += 1
        applied += 1
    db.query(models.DeviceManifestKey).filter(
        models.DeviceManifestKey.device_id == dev.id).delete(synchronize_session=False)
    db.commit()
    log_message("info", "sync", f"'{dev.name}' converted its manifest to the v1 keys: {applied} pairs applied, "
                                f"{skipped} skipped, {rinominate} copies renamed"
                                + ("" if ricordate is None else f", {ricordate} unconverted copies recorded"))
    return {"applied": applied, "skipped": skipped}
