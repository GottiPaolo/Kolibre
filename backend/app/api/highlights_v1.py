"""
Le note (evidenziazioni) nella nuova API (tappa 3 del piano API, gruppo 3,
parte 3b; sezione 4.8, righe 172-179).

    GET    /api/v1/highlights                              l'elenco, a pagine, coi filtri
    GET    /api/v1/highlights/export                       json, markdown o csv
    POST   /api/v1/highlights                              una nota nuova (201)
    POST   /api/v1/highlights/recompute-positions          ritenta le posizioni fallite (202)
    GET    /api/v1/highlights/{highlight_id}               una nota
    PATCH  /api/v1/highlights/{highlight_id}               modificarla
    DELETE /api/v1/highlights/{highlight_id}               nel cestino delle note (o per sempre)
    POST   /api/v1/highlights/{highlight_id}/restore       fuori dal cestino

**Da zero.** Una nota e' un brano che una persona ha evidenziato in un libro,
col suo commento facoltativo. Arriva dal lettore web di Kolibre, da un
lettore KOReader (sincronizzazione) o da Calibre Desktop. Le rotte vecchie
(`/api/kolibre/annotations`) sono state tolte con lo stacco della 7a. Qui ci sono
le stesse operazioni coi nomi della nuova API (schemas_v1_highlights.py): il
commento si chiama `note`, la biblioteca `library_slug`, gli stati della
posizione sono in inglese, gli istanti hanno la Z.

**La logica non sta qui.** Crea, modifica, cestino e ripristino chiamano le
funzioni di services/operations/annotations.py; la forma di una nota parte da
`annotations._serialize`, l'esportazione da `annotations.esportazione`.
L'elenco invece filtra e pagina nel database: la rotta vecchia, fino alla
7a, mandava tutte le note in una volta e lasciava filtrare il sito.

**Chi vede che cosa.** Una nota e' di chi l'ha scritta: un'altra persona
non la vede e non la tocca (404 `highlight_not_found`, come una che non
c'e'). Le note restano di chi le ha scritte (deciso da Paolo il
12/12/2026): chi ha perso l'accesso a una biblioteca vede, cambia e cestina
ancora le sue note su quei libri, col titolo del libro, come faceva la
rotta vecchia. Una nota nuova invece chiede un libro che si legge. Le note
dei libri nel cestino dei libri non si vedono, e tornano col libro.

**Le posizioni.** Una nota arrivata da KOReader ha un indirizzo suo, che il
server traduce nel punto del lettore web (services/highlight_position.py).
Una traduzione fallita non si ritenta da sola; `recompute-positions` la
rimette in coda e la ritenta subito, col lavoro
`annotations.recompute_positions` della coda unica (services/system_jobs.py):
risponde 202 col lavoro, e 409 `job_already_running` se un lavoro uguale di
chi chiede c'e' gia'.
"""

import csv
import io
from contextlib import contextmanager
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import auth, database, models, schemas
from ..catalog.models import Author, BookAuthor, LiveBook
from ..istanti import istante_z
from ..schemas_v1_actions import JobAccepted
from ..schemas_v1_highlights import (
    Highlight, HighlightCreate, HighlightDeleted, HighlightExport, HighlightPage, HighlightPatch,
    RecomputePositionsRequest,
)
from ..services import capitoli_delle_note, jobs, permessi, system_jobs
from ..services.operations import annotations as annotations_v0
from .v1_common import V1_ERROR_RESPONSES, ApiError

router = APIRouter(prefix="/api/v1/highlights", tags=["highlights"], responses=V1_ERROR_RESPONSES)

#: Gli stati della posizione: il valore nel database (in parte italiano) e
#: quello di v1. Sono nomi interni, non frasi: per questo una lista di
#: coppie, che la prova della lingua non legge come una risposta.
POSITION_STATUS = dict([("exact", "exact"), ("repaired", "repaired"), ("failed", "failed"),
                        ("libro_assente", "book_missing"), ("manuale", "manual"),
                        ("ritrovata_dal_testo", "found_from_text"), ("importata", "imported")])


# ── Chi vede che cosa ────────────────────────────────────────────────────

def _visible_books(db: Session, utente: models.User):
    """La sottointerrogazione degli id dei libri vivi che chi chiede puo'
    leggere."""
    biblioteche = [b.id for b in permessi.biblioteche_visibili(db, utente)]
    return select(LiveBook.id).where(LiveBook.library_id.in_(biblioteche))


# Le note restano di chi le ha scritte (deciso da Paolo il 12/12/2026): le
# sue note si vedono anche sui libri di una biblioteca che non legge piu',
# col titolo del libro. Restano fuori solo le note dei libri nel cestino.
# Creare una nota nuova chiede ancora un libro
# che si legge.
_DI_LIBRI_VIVI = models.Highlight.book_id.in_(select(LiveBook.id))


def _mine(db: Session, utente: models.User):
    """Le note di chi chiede, sui libri vivi, visibili o no."""
    return db.query(models.Highlight).filter(models.Highlight.user_id == utente.id, _DI_LIBRI_VIVI)


def _own(db: Session, utente: models.User, highlight_id: int) -> models.Highlight:
    """La nota, se e' di chi chiede; 404 `highlight_not_found` altrimenti
    (i casi non si distinguono)."""
    h = _mine(db, utente).filter(models.Highlight.id == highlight_id).first()
    if h is None:
        raise ApiError(404, "highlight_not_found", "Highlight not found", {"highlight_id": highlight_id})
    return h


def _readable_library(db: Session, utente: models.User, library_slug: str) -> models.LiveLibrary:
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library_slug).first()
    if riga is None or not permessi.puo_leggere(db, utente, riga):
        raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                       {"library_slug": library_slug})
    return riga


def _readable_book(db: Session, utente: models.User, book_id: int) -> None:
    visibile = db.execute(select(LiveBook.id).where(LiveBook.id == book_id,
                                                    LiveBook.id.in_(_visible_books(db, utente)))).first()
    if visibile is None:
        raise ApiError(404, "book_not_found", f"Book {book_id} not found", {"book_id": book_id})


def _library_of_my_notes(db: Session, utente: models.User, library_slug: str) -> models.LiveLibrary:
    """Il filtro per biblioteca dell'elenco: una che si legge, o una dove
    chi chiede ha delle note; 404 `library_not_found` altrimenti."""
    riga = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library_slug).first()
    if riga is not None and not permessi.puo_leggere(db, utente, riga):
        sue = _mine(db, utente).filter(
            models.Highlight.book_id.in_(select(LiveBook.id).where(LiveBook.library_id == riga.id))).first()
        if sue is None:
            riga = None
    if riga is None:
        raise ApiError(404, "library_not_found", f"Library '{library_slug}' not found",
                       {"library_slug": library_slug})
    return riga


def _book_of_my_notes(db: Session, utente: models.User, book_id: int) -> None:
    """Il filtro per libro dell'elenco: uno che si legge, o uno dove chi
    chiede ha delle note; 404 `book_not_found` altrimenti."""
    if _mine(db, utente).filter(models.Highlight.book_id == book_id).first() is None:
        _readable_book(db, utente, book_id)


@contextmanager
def _v1_errors(highlight_id: Optional[int] = None):
    """Un `HTTPException` delle funzioni vecchie diventa la busta. I
    permessi si controllano prima, quindi qui arriva solo l'imprevisto (una
    nota cancellata da un'altra richiesta nel frattempo)."""
    try:
        yield
    except HTTPException as e:
        if e.status_code == 404:
            raise ApiError(404, "highlight_not_found", "Highlight not found",
                           {"highlight_id": highlight_id}) from None
        raise


# ── La forma di una nota ─────────────────────────────────────────────────

def _caratteri(h) -> tuple:
    """`(char_start, char_end, book_chars)` della nota, solo se valgono per il
    suo punto di adesso (statistiche A2): calcolati per il CFI che ha, e
    riusciti. Altrimenti tre nulli."""
    if h.stato_caratteri == "exact" and h.cfi_start and h.caratteri_dal_cfi == h.cfi_start:
        return h.carattere_inizio, h.carattere_fine, h.caratteri_del_libro
    return None, None, None


def _items(db: Session, righe: list) -> list:
    """Le note nella forma di v1, coi dati dei libri e dei lettori letti in
    poche query per tutte (le funzioni di services/operations/annotations.py)."""
    meta = annotations_v0._build_book_meta(righe, db)
    lettori = annotations_v0._build_device_names([h.device_id for h in righe], db)
    voci = capitoli_delle_note.voci_delle_note(db, righe)
    risultato = []
    for h in righe:
        v = annotations_v0._serialize(h, meta, lettori, voci)
        risultato.append({
            "id": v["id"], "durable_id": h.id_durevole, "book_id": v["book_id"],
            "library_slug": v["library"], "book_title": v["book_title"], "book_author": v["book_author"],
            "book_formats": v["book_formats"], "text": v["text"], "note": v["notes"],
            "chapter": v["chapter"], "page": v["page"], "cfi_start": v["cfi_start"], "cfi_end": v["cfi_end"],
            "position_status": POSITION_STATUS.get(v["position_status"], v["position_status"]),
            "source": v["source"], "device_id": v["device_id"], "device_name": v["device_name"],
            "color": v["color"], "trashed": v["trashed"], "trashed_at": istante_z(h.deleted_at),
            "created_at": istante_z(h.created_at), "updated_at": istante_z(h.updated_at),
            **dict(zip(("char_start", "char_end", "book_chars"), _caratteri(h))),
        })
    return risultato


def _one(db: Session, highlight_id: int) -> dict:
    db.expire_all()
    return _items(db, [db.get(models.Highlight, highlight_id)])[0]


# ── L'elenco ─────────────────────────────────────────────────────────────

@router.get("", responses={200: {"model": HighlightPage}})
def list_highlights(
    book_id: Optional[int] = None,
    library_slug: Optional[str] = None,
    color: Optional[str] = None,
    q: Optional[str] = None,
    trashed: bool = False,
    source: Optional[Literal["web", "device", "calibre"]] = None,
    device_id: Optional[int] = None,
    has_note: Optional[bool] = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user),
):
    """
    Le note di chi chiede, dalla piu' recente, a pagine: tutte le sue,
    anche quelle sui libri di una biblioteca che non legge piu'.

    I filtri, tutti facoltativi e da combinare: `book_id` (404
    `book_not_found` se il libro non si vede e chi chiede non ci ha note),
    `library_slug` (404 `library_not_found`, alla stessa condizione), `color`, `trashed` (falso: le note attive; vero:
    quelle nel cestino delle note), `source` (`web`, `device`, `calibre`),
    `device_id` (il lettore da cui sono arrivate), `has_note` (con o senza
    commento), `q` (un testo cercato, senza badare alle maiuscole, nel
    brano, nel commento, nell'etichetta del capitolo, nel titolo e negli
    autori del libro e nel nome del lettore: le stesse cose che cerca la
    pagina Note del sito).
    """
    query = _mine(db, utente).filter(
        models.Highlight.deleted_at.isnot(None) if trashed else models.Highlight.deleted_at.is_(None),
    )
    if book_id is not None:
        _book_of_my_notes(db, utente, book_id)
        query = query.filter(models.Highlight.book_id == book_id)
    if library_slug is not None:
        riga = _library_of_my_notes(db, utente, library_slug)
        query = query.filter(models.Highlight.book_id.in_(select(LiveBook.id).where(LiveBook.library_id == riga.id)))
    if color is not None:
        query = query.filter(models.Highlight.color == color)
    if source is not None:
        query = query.filter(models.Highlight.source == source)
    if device_id is not None:
        query = query.filter(models.Highlight.device_id == device_id)
    if has_note is True:
        query = query.filter(models.Highlight.comment.isnot(None), models.Highlight.comment != "")
    elif has_note is False:
        query = query.filter(or_(models.Highlight.comment.is_(None), models.Highlight.comment == ""))
    testo = (q or "").strip()
    if testo:
        simile = f"%{testo}%"
        query = query.filter(or_(
            models.Highlight.text.ilike(simile),
            models.Highlight.comment.ilike(simile),
            models.Highlight.chapter.ilike(simile),
            models.Highlight.book_id.in_(select(LiveBook.id).where(LiveBook.title.ilike(simile))),
            models.Highlight.book_id.in_(select(BookAuthor.book_id).join(Author, Author.id == BookAuthor.author_id)
                                         .where(Author.name.ilike(simile))),
            models.Highlight.device_id.in_(select(models.Device.id).where(models.Device.name.ilike(simile))),
        ))
    totale = query.count()
    righe = (query.order_by(models.Highlight.created_at.desc(), models.Highlight.id.desc())
             .offset(offset).limit(limit).all())
    return {"items": _items(db, righe),
            "pagination": {"total": totale, "limit": limit, "offset": offset,
                           "has_more": offset + len(righe) < totale}}


# ── L'esportazione ───────────────────────────────────────────────────────

def _export_data(db: Session, utente: models.User, base: Optional[str]) -> dict:
    """
    L'esportazione di `annotations.esportazione`, con le chiavi di v1: **tutte** le
    note di chi chiede, anche quelle dei libri di una biblioteca che non
    vede piu'. Le note restano di chi le ha scritte (deciso da Paolo il
    12/12/2026), come nelle altre rotte v1 delle note.
    """
    tutto = annotations_v0.esportazione(db, utente, base)
    note = tutto["note"]
    libri = tutto["libri"]
    return {
        "books": {k: {"toc": [{"order": e["ordine"], "title": e["titolo"], "level": e["livello"]}
                              for e in v["indice"]]} for k, v in libri.items()},
        "highlights": [{
            "id": n["id"], "durable_id": n["id_durevole"], "book_id": n["book_id"],
            "library_slug": n["library"], "book_title": n["book_title"], "book_author": n["book_author"],
            "chapter": n["chapter"], "toc_order": n["voce"], "page": n["page"], "text": n["text"],
            "note": n["note"], "color": n["color"], "created_at": _z(n["created_at"]), "source": n["source"],
            "device_name": n["device_name"], "link": n["link"],
        } for n in note],
    }


def _z(testo: Optional[str]) -> Optional[str]:
    """Un istante scritto da `istanti.quando` (`+00:00`) nella forma di v1."""
    if not testo:
        return None
    from datetime import datetime
    return istante_z(datetime.fromisoformat(testo))


def _chapter_title(dati: dict, n: dict) -> Optional[str]:
    """Il titolo della voce dell'indice della nota, o l'etichetta del
    lettore."""
    if n["toc_order"] is not None:
        for voce in dati["books"].get(str(n["book_id"]), {}).get("toc", []):
            if voce["order"] == n["toc_order"]:
                return voce["title"]
    return n["chapter"]


def _markdown(dati: dict) -> str:
    """Un file Markdown: un titolo per libro, poi le note in ordine, ognuna
    col capitolo, il brano citato, il commento e il link."""
    righe = ["# Highlights", ""]
    libro = None
    for n in dati["highlights"]:
        if n["book_id"] != libro:
            libro = n["book_id"]
            righe += [f"## {n['book_title']} — {n['book_author']}", ""]
        capitolo = _chapter_title(dati, n)
        if capitolo:
            righe += [f"### {capitolo}", ""]
        righe += ["> " + riga for riga in (n["text"] or "").splitlines() or [""]]
        righe.append("")
        if n["note"]:
            righe += [n["note"], ""]
        if n["link"]:
            righe += [f"[{n['link']}]({n['link']})", ""]
    return "\n".join(righe)


_CSV_COLUMNS = ("id", "durable_id", "book_id", "library_slug", "book_title", "book_author", "chapter",
                "page", "color", "text", "note", "created_at", "source", "device_name", "link")


def _csv(dati: dict) -> str:
    """Un file CSV, una riga per nota. Il capitolo e' il titolo della voce
    dell'indice."""
    uscita = io.StringIO()
    scrittore = csv.writer(uscita)
    scrittore.writerow(_CSV_COLUMNS)
    for n in dati["highlights"]:
        riga = dict(n, chapter=_chapter_title(dati, n))
        scrittore.writerow(["" if riga[c] is None else riga[c] for c in _CSV_COLUMNS])
    return uscita.getvalue()


@router.get("/export", responses={200: {
    "model": HighlightExport,
    "content": {"text/markdown": {"schema": {"type": "string"}}, "text/csv": {"schema": {"type": "string"}}},
}})
def export_highlights(
    request: Request,
    format: Literal["json", "markdown", "csv"] = "json",
    db: Session = Depends(database.get_db),
    utente: models.User = Depends(auth.get_current_user_flexible),
):
    """
    Tutte le note attive di chi chiede, per portarle fuori da Kolibre.

    `json` (di serie): gli indici dei libri, una volta per libro, e le note,
    ognuna con la voce dell'indice in cui cade (`toc_order`) e il link che la
    riapre. `markdown` e `csv`: un file da scaricare, col capitolo gia'
    scritto per esteso. Si puo' chiamare anche da un indirizzo aperto nel
    browser, con `?token=` (un download non manda le intestazioni).
    """
    dati = _export_data(db, utente, annotations_v0._indirizzo_base(request))
    if format == "markdown":
        return Response(_markdown(dati), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="kolibre-highlights.md"'})
    if format == "csv":
        return Response(_csv(dati), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="kolibre-highlights.csv"'})
    return dati


# ── Creare ───────────────────────────────────────────────────────────────

@router.post("", status_code=201, responses={201: {"model": Highlight}})
def create_highlight(body: HighlightCreate, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """Una nota nuova, di chi chiede, su un libro che puo' leggere (404
    `book_not_found` altrimenti). `source` e' `web`."""
    _readable_book(db, utente, body.book_id)
    vecchio = schemas.HighlightCreate(book_id=body.book_id, text=body.text, comment=body.note,
                                      chapter=body.chapter, page=body.page, cfi_position=body.cfi_start,
                                      color=body.color)
    with _v1_errors():
        creata = annotations_v0.create_annotation(vecchio, db=db, current_user=utente)
    return _one(db, creata["id"])


# ── Le posizioni ─────────────────────────────────────────────────────────

@router.post("/recompute-positions", status_code=202, responses={202: {"model": JobAccepted}})
def recompute_positions(body: Optional[RecomputePositionsRequest] = Body(None),
                        db: Session = Depends(database.get_db),
                        utente: models.User = Depends(auth.get_current_user)):
    """
    Ritenta le posizioni fallite delle note di chi chiede (di una
    biblioteca sola con `library_slug`, 404 `library_not_found` se non la
    vede): il lavoro `annotations.recompute_positions` (corsia `fast`), 202.
    Il risultato del lavoro dice quante ne ha rimesse in coda (`reset`) e
    quante ne ha tentate (`attempted`). 409 `job_already_running` se un
    lavoro di chi chiede c'e' gia'.
    """
    slug = body.library_slug if body is not None else None
    library_id = _readable_library(db, utente, slug).id if slug else None
    gia = system_jobs.active_recompute(utente.id)
    if gia is not None:
        from .jobs import job_already_running
        errore = job_already_running(db, utente, gia,
                                     "A position recompute job is already queued or running for you")
        errore.details.update(kind=system_jobs.RECOMPUTE_POSITIONS)
        raise errore
    # Due richieste nello stesso istante: la seconda trova il lavoro in
    # attesa della prima per la sua chiave (`dedupe_key`) e torna quello.
    job_id = system_jobs.recompute_positions(utente.id, slug, library_id)
    return {"job": jobs.serialize(db.get(models.Job, job_id))}


# ── Una nota ─────────────────────────────────────────────────────────────

@router.get("/{highlight_id:int}", responses={200: {"model": Highlight}})
def get_highlight(highlight_id: int, db: Session = Depends(database.get_db),
                  utente: models.User = Depends(auth.get_current_user)):
    """Una nota di chi chiede, anche se e' nel cestino delle note."""
    _own(db, utente, highlight_id)
    return _one(db, highlight_id)


@router.patch("/{highlight_id:int}", responses={200: {"model": Highlight}})
def update_highlight(highlight_id: int, body: HighlightPatch, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """
    Cambia il commento (`note`), il colore, o il punto nel libro. I campi
    che non si mandano non si toccano; `note: null` toglie il commento.
    `text` solo con `manual_reposition` (422 `text_requires_manual_reposition`):
    il brano cambia solo quando chi legge sposta a mano i confini della
    nota. Le regole su chi vince fra i punti sono quelle di
    `HighlightPatch`.
    """
    _own(db, utente, highlight_id)
    mandati = body.model_fields_set
    if "text" in mandati and body.text is not None and not body.manual_reposition:
        raise ApiError(422, "text_requires_manual_reposition",
                       "The text of a highlight changes only with manual_reposition",
                       {"highlight_id": highlight_id})
    vecchio = {}
    if "note" in mandati:
        vecchio["notes"] = body.note
    if "color" in mandati and body.color is not None:
        vecchio["color"] = body.color
    for campo in ("cfi_start", "cfi_end", "text"):
        if campo in mandati:
            vecchio[campo] = getattr(body, campo)
    if body.manual_reposition:
        vecchio["riposizionamento_manuale"] = True
    with _v1_errors(highlight_id):
        annotations_v0.update_annotation(highlight_id, vecchio, db=db, current_user=utente)
    return _one(db, highlight_id)


@router.delete("/{highlight_id:int}", responses={200: {"model": HighlightDeleted}})
def delete_highlight(highlight_id: int, permanent: bool = False, db: Session = Depends(database.get_db),
                     utente: models.User = Depends(auth.get_current_user)):
    """La nota va nel cestino delle note (si ripristina con `restore`); con
    `permanent=true` si cancella per sempre."""
    _own(db, utente, highlight_id)
    with _v1_errors(highlight_id):
        annotations_v0.delete_annotation(highlight_id, permanent, db=db, current_user=utente)
    quando = None
    if not permanent:
        db.expire_all()
        quando = istante_z(db.get(models.Highlight, highlight_id).deleted_at)
    return {"highlight_id": highlight_id, "permanent": permanent, "trashed_at": quando}


@router.post("/{highlight_id:int}/restore", responses={200: {"model": Highlight}})
def restore_highlight(highlight_id: int, db: Session = Depends(database.get_db),
                      utente: models.User = Depends(auth.get_current_user)):
    """La nota esce dal cestino delle note. 404 `highlight_not_in_trash` se
    non ci era."""
    h = _own(db, utente, highlight_id)
    if h.deleted_at is None:
        raise ApiError(404, "highlight_not_in_trash", "This highlight is not in the trash",
                       {"highlight_id": highlight_id})
    with _v1_errors(highlight_id):
        annotations_v0.restore_annotation(highlight_id, db=db, current_user=utente)
    return _one(db, highlight_id)
