"""
Gli appunti nel vault di Obsidian nella nuova API (tappa 3 del piano API,
gruppo 3, parte 3b; sezione 4.8, righe 180-186).

    POST /api/v1/vault-notes/inventory                         il racconto del plugin
    GET  /api/v1/vault-notes/status                            la pagina degli appunti (?client_id=)
    GET  /api/v1/vault-notes/clients                           c'e' un vault, e quali
    GET  /api/v1/vault-notes/books/{book_id}                   un libro, nota per nota
    PUT  /api/v1/vault-notes/books/{book_id}/lock              «non mandarlo» (o il contrario)
    PUT  /api/v1/vault-notes/books/{book_id}/rebuild           «rifallo da zero» (o ritiralo)
    PUT  /api/v1/vault-notes/conflicts/{highlight_id}          chi vince in un conflitto

**Da zero.** Il plugin di Obsidian scrive un file per libro nel vault di chi
legge, con le sue note. Per aggiornarlo senza mai toccare quello che la
persona ci ha scritto attorno, il plugin **racconta** al server che cosa c'e'
nel vault (l'inventario), e il server risponde com'e' la situazione e che
cosa fare al prossimo giro (le istruzioni). Il server non scrive mai nel
vault: ogni decisione presa nella pagina e' un'istruzione che il plugin
esegue quando sincronizza.

**La logica non sta qui.** Le rotte vecchie (`/api/kolibre/appunti`,
api/appunti.py) restano montate e rispondono come prima: il plugin di
Obsidian usa `/appunti/inventario` col suo token d'applicazione, e ci
restera' finche' non passa a v1 con un suo aggiornamento. Queste rotte
chiamano quelle funzioni e traducono le chiavi e gli stati in inglese
(il glossario e' in schemas_v1_highlights.py). Il client che racconta si
riconosce dal token d'applicazione con cui parla, come nella rotta vecchia.

**Le differenze di v1.** Un libro si indica nell'indirizzo, e deve essere un
libro che chi chiede puo' leggere (404 `book_not_found`). Un conflitto si
indica con l'id della nota (`highlight_id`), che deve essere di chi chiede
(404 `highlight_not_found`); la rotta vecchia voleva il nome durevole nel
corpo. Le scelte di un conflitto sono `server` (vince il testo di Kolibre)
e `vault` (vince quello del vault); nella rotta vecchia `kolibre` e `mio`.
"""

from contextlib import contextmanager
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..catalog.models import LiveBook
from ..schemas_v1_highlights import (
    VaultBookDecision, VaultBookDetail, VaultClients, VaultConflictDecision, VaultConflictRequest,
    VaultInventoryRequest, VaultInventoryResult, VaultLockRequest, VaultRebuildRequest, VaultStatus,
)
from . import appunti as appunti_v0
from .highlights_v1 import _own, _readable_book, _z
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/vault-notes", tags=["vault-notes"], responses=V1_ERROR_RESPONSES)

# Gli stati e le scelte: il valore della rotta vecchia (services/
# appunti_nel_vault.py, models.SCELTE_DI_CONFLITTO) e quello di v1. Nomi
# interni, non frasi: liste di coppie, che la prova della lingua non legge
# come una risposta.
BOOK_STATUS = dict([("conflitto", "conflict"), ("non_creato", "not_created"),
                    ("non_aggiornato", "outdated"), ("in_attesa", "pending"), ("in_pari", "in_sync"),
                    ("cancellato_da_te", "deleted_by_you"), ("bloccato", "locked")])
NOTE_STATUS = dict([("conflitto", "conflict"), ("mai_consegnata", "never_delivered"),
                    ("da_portare", "to_update"), ("modificata_da_te", "edited_by_you"),
                    ("togliata_da_te", "removed_by_you"), ("in_pari", "in_sync")])
CHOICE = dict([("kolibre", "server"), ("mio", "vault")])
CHOICE_V0 = {v: k for k, v in CHOICE.items()}


@contextmanager
def _v1_errors():
    """I rifiuti delle funzioni vecchie, coi codici di v1. I permessi si
    controllano prima: qui arrivano i casi propri degli appunti."""
    try:
        yield
    except HTTPException as e:
        dettaglio = str(e.detail)
        if dettaglio == "No client with that number.":
            raise ApiError(404, "vault_client_not_found", "No vault client with that id") from None
        if dettaglio == "This book has no highlights in Kolibre.":
            raise ApiError(404, "book_has_no_highlights", "This book has no highlights in Kolibre") from None
        if e.status_code == 404:
            raise ApiError(404, "book_not_found", dettaglio) from None
        if e.status_code == 400:
            raise ApiError(422, "validation_error", dettaglio) from None
        raise


# ── Le traduzioni ────────────────────────────────────────────────────────

def _durable_ids(db: Session, utente: models.User) -> dict:
    """{nome durevole: id della nota} delle note di chi chiede: un conflitto
    in v1 si indica con l'id."""
    return dict(db.query(models.Highlight.id_durevole, models.Highlight.id)
                .filter(models.Highlight.user_id == utente.id, models.Highlight.id_durevole.isnot(None)).all())


def _client(c: Optional[dict]) -> Optional[dict]:
    if c is None:
        return None
    return {"id": c["id"], "name": c["nome"], "last_seen_at": _z(c["visto_il"]),
            "files_seen": c["file_visti"], "highlights_seen": c["note_viste"]}


def _summary(r: dict) -> dict:
    return {
        "books": r["libri"], "needs_attention": r["da_guardare"],
        "by_status": {BOOK_STATUS.get(k, k): v for k, v in r["per_stato"].items()},
        "highlights_total": r["note_totali"], "highlights_in_vault": r["note_nel_vault"],
        "conflicts": r["conflitti"], "undecided": r["da_decidere"], "never_delivered": r["mai_consegnate"],
        "removed_by_you": r["togliate_da_te"], "to_update": r["da_portare"],
        "edited_by_you": r["modificate_da_te"], "pending_instructions": r["istruzioni_in_attesa"],
    }


def _book(b: dict, ids: dict) -> dict:
    return {
        "library_slug": b["library"], "title": b["titolo"], "author": b["autore"], "book_id": b["book_id"],
        "path": b["percorso"], "status": BOOK_STATUS.get(b["stato"], b["stato"]),
        "highlights_total": b["note_totali"], "in_vault": b["nel_vault"],
        "never_delivered": b["mai_consegnate"], "removed_by_you": b["togliate_da_te"],
        "conflicts": [{
            "durable_id": c["id_durevole"], "highlight_id": ids.get(c["id_durevole"]),
            "vault_text": c["nel_vault"], "server_text": c["nel_server"], "link": c["link"],
            "vault_hash": c["impronta_nel_vault"], "base_hash": c["impronta_base"],
            "choice": CHOICE.get(c["scelta"]),
        } for c in b["conflitti"]],
        "undecided": b["da_decidere"], "to_update": b["da_portare"], "rebuild_requested": b["da_rifare"],
        "edited_by_you": b["modificate_da_te"],
    }


def _instruction_book(x: dict) -> dict:
    return {"library_slug": x["library"], "book_id": x["book_id"], "title": x["titolo"]}


# ── Il racconto del plugin ───────────────────────────────────────────────

@router.post("/inventory", responses={200: {"model": VaultInventoryResult}})
def inventory(body: VaultInventoryRequest, db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user)):
    """
    Il plugin racconta che cosa c'e' nel vault: il racconto **sostituisce**
    quello di prima (un file cancellato non resta nei conti). Con lo stesso
    racconto dice quali istruzioni ha eseguito: i libri rifatti da zero
    (`rebuilt`) e i conflitti chiusi (`resolved_conflicts`). La risposta:
    quanti blocchi sono entrati e quanti scartati, i conti, e le istruzioni
    per il giro che sta per fare.

    Il vault si riconosce dal token d'applicazione con cui il plugin parla;
    chi entra con nome e password ha un vault solo per account.
    """
    vecchio = {
        "file": [{"percorso": f.path, "blocchi": [
            {"id_durevole": b.durable_id, "impronta_base": b.base_hash, "impronta_attuale": b.current_hash,
             "testo_attuale": b.current_text} for b in f.blocks]} for f in body.files],
        "rifatti": [{"book_id": r.book_id} for r in body.rebuilt],
        "conflitti_risolti": list(body.resolved_conflicts),
    }
    with _v1_errors():
        esito = appunti_v0.ricevi_inventario(vecchio, db=db, current_user=utente)
    istruzioni = esito["istruzioni"]
    return {
        "received": esito["ricevuti"], "discarded": esito["scartati"], "files": esito["file"],
        "newly_delivered": esito["consegne_nuove"],
        "executed": {"rebuilds_cleared": esito["eseguite"]["rifacimenti_spenti"],
                     "conflicts_closed": esito["eseguite"]["conflitti_chiusi"]},
        "summary": _summary(esito["riassunto"]),
        "instructions": {
            "do_not_send": [_instruction_book(x) for x in istruzioni["non_mandare"]],
            "rebuild": [_instruction_book(x) for x in istruzioni["rifai"]],
            "conflicts": [{"durable_id": x["id_durevole"], "choice": CHOICE.get(x["scelta"], x["scelta"])}
                          for x in istruzioni["conflitti"]],
            "do_not_restore": list(istruzioni["non_rimettere"]),
            "recreate": [{"number": x["numero"], "book_id": x["book_id"], "requested_at": _z(x["chiesta_il"])}
                         for x in istruzioni["ricrea"]],
        },
    }


# ── Le letture della pagina ──────────────────────────────────────────────

@router.get("/status", responses={200: {"model": VaultStatus}})
def status(request: Request, client_id: Optional[int] = None, db: Session = Depends(database.get_db),
           utente: models.User = Depends(auth.get_current_user)):
    """
    La pagina degli appunti: il vault guardato (quello chiesto con
    `client_id`, o quello che ha raccontato piu' di recente), tutti i vault
    dell'account, i conti e un libro per riga. Senza nessun vault risponde
    lo stesso: `client` nullo e tutti i libri `not_created`. 404
    `vault_client_not_found` per un `client_id` che non e' di chi chiede.
    """
    with _v1_errors():
        esito = appunti_v0.stato_degli_appunti(request, cliente=client_id, db=db, current_user=utente)
    ids = _durable_ids(db, utente)
    return {"client": _client(esito["cliente"]), "clients": [_client(c) for c in esito["clienti"]],
            "summary": _summary(esito["riassunto"]), "books": [_book(b, ids) for b in esito["libri"]]}


@router.get("/clients", responses={200: {"model": VaultClients}})
def clients(db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """Solo se c'e' un vault, e quali: la rotta leggera della barra laterale,
    che non mostra la voce degli appunti se nessuno ha mai raccontato
    niente."""
    esito = appunti_v0.c_e_un_cliente(db=db, current_user=utente)
    return {"client": _client(esito["cliente"]), "clients": [_client(c) for c in esito["clienti"]]}


@router.get("/books/{book_id:int}", responses={200: {"model": VaultBookDetail}})
def book_detail(request: Request, book_id: int, client_id: Optional[int] = None,
                db: Session = Depends(database.get_db), utente: models.User = Depends(auth.get_current_user)):
    """Un libro e le sue note una per una, con lo stato di ognuna nel vault
    e, per i conflitti, i due testi. 404 `book_not_found` se il libro non
    si vede, `book_has_no_highlights` se chi chiede non ci ha note."""
    _readable_book(db, utente, book_id)
    with _v1_errors():
        esito = appunti_v0.un_libro_negli_appunti(request, book_id, cliente=client_id, db=db,
                                                  current_user=utente)
    ids = _durable_ids(db, utente)
    return {
        "book": _book(esito["libro"], ids),
        "highlights": [{
            "durable_id": n["id_durevole"], "highlight_id": ids.get(n["id_durevole"]),
            "status": NOTE_STATUS.get(n["stato"], n["stato"]), "text": n["testo"], "note": n["nota"],
            "page": n["page"], "chapter": n["capitolo"], "link": n["link"], "path": n["percorso"],
            "vault_text": n["nel_vault"], "choice": CHOICE.get(n["scelta"]),
        } for n in esito["note"]],
    }


# ── Le decisioni ─────────────────────────────────────────────────────────

def _decision(db: Session, utente: models.User, book_id: int) -> dict:
    db.expire_all()
    riga = db.query(models.DecisioneDiAppunti).filter(
        models.DecisioneDiAppunti.user_id == utente.id, models.DecisioneDiAppunti.book_id == book_id).first()
    return {"book_id": book_id, "locked": bool(riga and riga.bloccato),
            "rebuild_requested": bool(riga and riga.rifai_dal is not None)}


def _title(db: Session, book_id: int, title: Optional[str]) -> Optional[str]:
    """Il titolo che va nelle istruzioni come etichetta: quello mandato, o
    quello del catalogo."""
    if title:
        return title
    riga = db.query(LiveBook.title).filter(LiveBook.id == book_id).first()
    return riga[0] if riga else None


@router.put("/books/{book_id:int}/lock", responses={200: {"model": VaultBookDecision}})
def lock_book(book_id: int, body: VaultLockRequest, db: Session = Depends(database.get_db),
              utente: models.User = Depends(auth.get_current_user)):
    """«Questo libro non mandarlo» (`locked: true`), o il contrario. Non
    cancella niente dal vault: il plugin smette di aggiornare il file al
    prossimo giro."""
    _readable_book(db, utente, book_id)
    with _v1_errors():
        appunti_v0.cambia_il_blocco({"book_id": book_id, "bloccato": body.locked,
                                     "titolo": _title(db, book_id, body.title)}, db=db, current_user=utente)
    return _decision(db, utente, book_id)


@router.put("/books/{book_id:int}/rebuild", responses={200: {"model": VaultBookDecision}})
def rebuild_book(book_id: int, body: VaultRebuildRequest, db: Session = Depends(database.get_db),
                 utente: models.User = Depends(auth.get_current_user)):
    """«Rimanda questo libro da zero»: al prossimo giro il plugin riscrive il
    file dalle note del server, e quello che c'era scritto dentro i blocchi
    si perde. `cancel: true` ritira l'istruzione finche' il plugin non e'
    passato."""
    _readable_book(db, utente, book_id)
    with _v1_errors():
        appunti_v0.rimanda_da_zero({"book_id": book_id, "annulla": body.cancel,
                                    "titolo": _title(db, book_id, body.title)}, db=db, current_user=utente)
    return _decision(db, utente, book_id)


@router.put("/conflicts/{highlight_id:int}", responses={200: {"model": VaultConflictDecision}})
def resolve_conflict(highlight_id: int, body: VaultConflictRequest, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """
    Chi vince nel conflitto di una nota: `server` (il plugin riscrive il
    brano col testo di Kolibre) o `vault` (il testo resta, si sposta solo la
    base). Quello che la persona ha scritto sotto il marcatore non si tocca
    mai. `cancel: true` ritira la decisione. 422 `choice_required` senza
    `choice` e senza `cancel`.
    """
    h = _own(db, utente, highlight_id)
    if not h.id_durevole:
        raise ApiError(422, "highlight_without_durable_id", "This highlight has no durable id yet",
                       {"highlight_id": highlight_id})
    if not body.cancel and body.choice is None:
        raise ApiError(422, "choice_required", "Send a choice (server or vault), or cancel",
                       {"highlight_id": highlight_id})
    nome = h.id_durevole
    with _v1_errors():
        appunti_v0.risolvi_un_conflitto({"id_durevole": nome, "scelta": CHOICE_V0.get(body.choice or "", ""),
                                         "annulla": body.cancel}, db=db, current_user=utente)
    db.expire_all()
    riga = db.query(models.DecisioneDiNota).filter(models.DecisioneDiNota.user_id == utente.id,
                                                   models.DecisioneDiNota.id_durevole == nome).first()
    return {"highlight_id": highlight_id, "durable_id": nome, "choice": CHOICE.get(riga.scelta) if riga else None}
