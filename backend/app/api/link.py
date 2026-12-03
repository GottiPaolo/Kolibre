"""
Indirizzi condivisibili: comporli, e risolverli.

**Da zero.** Un link incollato in un appunto deve aprirsi fra un anno. La
forma (`/<biblioteca>/<id del libro>/n/<id della nota>`, `/autori/<id>`) e
come si scrive stanno in `services/link_condivisibile.py`, che e' solo
stringhe. Qui c'e' la parte che ha bisogno del database: **a chi** corrisponde
un indirizzo, e cosa si apre quando quello che indica non c'e' piu'.

**Il principio: un link si risolve nel server, non nel browser.** Ogni
ripiego — nota sparita, libro spostato — e' una regola sui dati, e scritta qui
vale per il browser, per il plugin di Obsidian e per qualunque client futuro.

**L'id decide** (Q7, 03/12/2026). Il libro e' `books.id`, unico in tutto
Kolibre: la biblioteca nell'indirizzo non serve a trovarlo. Se non coincide
con quella del libro, la risposta porta in `percorso` l'indirizzo giusto, e il
sito lo mette al posto di quello vecchio (`history.replaceState`), senza
rimandi. Il permesso si controlla sul libro: un libro che chi chiede non puo'
vedere e' «sparito», come un id che non c'e', e non si rivela niente.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from .. import auth, config, database, models
from ..catalog.models import Author, LiveBook, BookAuthor
from ..schemas_risposte import LinkGenerato, LinkRisolto
from ..services import link_condivisibile as L, permessi

router = APIRouter(prefix="/api/kolibre/link", tags=["link"])


def _biblioteca_visibile(db: Session, utente: models.User, cartella: Optional[str]):
    """La biblioteca con quella cartella, se questa persona la vede; None
    altrimenti. Il nome della cartella e' esatto: `libreria` e `Libreria` sono
    due cartelle diverse."""
    if not cartella:
        return None
    for b in permessi.biblioteche_visibili(db, utente):
        if b.folder_name == cartella:
            return b
    return None


def _libro_visibile(db: Session, utente: models.User, book_id: Optional[int]):
    """`(libro, cartella)` se il libro c'e' e chi chiede puo' leggerne la
    biblioteca; `(None, None)` altrimenti — i due casi non si distinguono."""
    if book_id is None:
        return None, None
    riga = (db.query(LiveBook, models.LiveLibrary)
            .join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
            .filter(LiveBook.id == int(book_id)).first())
    if riga is None:
        return None, None
    libro, biblioteca = riga
    if not permessi.puo_leggere(db, utente, biblioteca):
        return None, None
    return libro, biblioteca.folder_name


def _autore_visibile(db: Session, utente: models.User, author_id: Optional[int]):
    """L'autore, se ha almeno un libro in una biblioteca che chi chiede vede:
    un autore che vive solo nelle biblioteche degli altri non esiste, per lui."""
    if author_id is None:
        return None
    autore = db.get(Author, int(author_id))
    if autore is None:
        return None
    visibili = [b.id for b in permessi.biblioteche_visibili(db, utente)]
    if not visibili:
        return None
    ha_un_libro = (db.query(BookAuthor.book_id)
                   .join(LiveBook, LiveBook.id == BookAuthor.book_id)
                   .filter(BookAuthor.author_id == autore.id, LiveBook.library_id.in_(visibili))
                   .first())
    return autore if ha_un_libro else None


def _con_la_base(richiesta: Request, percorso: str) -> dict:
    """La risposta di un link: il percorso, la base di questa installazione, e
    i due attaccati. La base la ricava il server — vedi
    `link_condivisibile.indirizzo_base` per i tre modi, in ordine."""
    base = L.indirizzo_base(
        host=richiesta.headers.get("host"),
        schema=richiesta.url.scheme,
        porta_del_frontend=config.PUBLIC_FRONTEND_PORT,
        host_inoltrato=richiesta.headers.get("x-forwarded-host"),
        schema_inoltrato=richiesta.headers.get("x-forwarded-proto"),
        scritto_a_mano=config.PUBLIC_BASE_URL,
    )
    return {"percorso": percorso, "base": base,
            "indirizzo": f"{base}{percorso}" if base else None}


@router.get("/risolvi", responses={200: {"model": LinkRisolto}})
def risolvi_un_link(
    percorso: str = Query(..., description="The shareable address, e.g. /library/1033"),
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    A cosa corrisponde un indirizzo condivisibile, e cosa aprire.

    Risponde sempre 200 con `trovato` e `motivo`, anche quando la cosa non
    c'e' piu': un link in un appunto merita una spiegazione e un ripiego, non
    un 404. L'unico 400 e' per un indirizzo che non e' di questa forma, che
    non e' un link rotto ma una richiesta sbagliata.

    `percorso` nella risposta e' l'indirizzo GIUSTO di quello che si e'
    trovato: diverso da quello chiesto quando la biblioteca nell'indirizzo
    non e' quella del libro (o della nota), e allora il sito lo sostituisce.
    """
    letto = L.leggi(percorso)
    if not letto:
        raise HTTPException(status_code=400, detail="This is not a Kolibre shareable address.")

    risposta = {
        "tipo": letto["tipo"], "trovato": False, "apri": None, "ripiego": None,
        "motivo": None, "percorso": None, "biblioteca": None, "book_id": None,
        "titolo": None, "nota_id": None, "id_durevole": None, "autore": None,
        "author_id": None,
    }

    if letto["tipo"] == "autore":
        autore = _autore_visibile(db, current_user, letto["autore"])
        if autore is None:
            risposta["motivo"] = "autore_sparito"
            return risposta
        canonico = L.percorso_dell_autore(autore.id)
        risposta.update({"trovato": True, "autore": autore.name, "author_id": autore.id,
                         "percorso": canonico, "apri": canonico})
        return risposta

    biblioteca = _biblioteca_visibile(db, current_user, letto["biblioteca"])
    ripiego_biblioteca = ({"ripiego": "biblioteca",
                           "apri": L.percorso_della_biblioteca(biblioteca.folder_name)}
                          if biblioteca else {})

    if letto["tipo"] == "biblioteca":
        if not biblioteca:
            risposta["motivo"] = "biblioteca_sparita"
            return risposta
        canonico = L.percorso_della_biblioteca(biblioteca.folder_name)
        risposta.update({"trovato": True, "biblioteca": biblioteca.folder_name,
                         "percorso": canonico, "apri": canonico})
        return risposta

    # Da qui e' un libro o una nota: l'id del libro decide, e la biblioteca
    # dell'indirizzo serve solo al ripiego.
    libro, cartella = _libro_visibile(db, current_user, letto["libro"])
    if libro is not None:
        risposta.update({"biblioteca": cartella, "book_id": libro.id, "titolo": libro.title})

    if letto["tipo"] == "libro":
        if libro is None:
            # Il libro non c'e' (o non si vede) ma la biblioteca si': meglio
            # aprire quella che niente.
            risposta.update({"motivo": "libro_sparito", **ripiego_biblioteca})
            return risposta
        canonico = L.percorso_del_libro(cartella, libro.id)
        risposta.update({"trovato": True, "percorso": canonico, "apri": canonico})
        return risposta

    # Una nota: l'id della nota decide anche sul libro dell'indirizzo (una
    # nota passata a un altro libro con un accorpamento si ritrova).
    nota = db.get(models.Highlight, letto["nota"])
    if nota is not None and nota.user_id != current_user.id:
        # Le note di un'altra persona non esistono, per chi guarda.
        nota = None
    nota_libro, nota_cartella = (_libro_visibile(db, current_user, nota.book_id)
                                 if nota is not None else (None, None))
    if nota is None or nota.deleted_at is not None or nota_libro is None:
        risposta["motivo"] = "nota_sparita"
        if libro is not None:
            risposta.update({"ripiego": "libro", "apri": L.percorso_del_libro(cartella, libro.id)})
        else:
            risposta.update(ripiego_biblioteca)
        return risposta

    risposta.update({
        "trovato": True, "nota_id": nota.id, "id_durevole": nota.id_durevole,
        "biblioteca": nota_cartella, "book_id": nota_libro.id, "titolo": nota_libro.title,
        "percorso": L.percorso_della_nota(nota_cartella, nota_libro.id, nota.id),
        # `?nota=<id>` e' quello che il lettore sa gia' aprire: risolve la
        # nota, apre il libro giusto e ci va sopra.
        "apri": f"/reader.html?nota={nota.id}",
    })
    return risposta


@router.get("/di-un-libro", responses={200: {"model": LinkGenerato}})
def link_di_un_libro(
    richiesta: Request,
    id: int,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """L'indirizzo condivisibile di un libro (`id` = `books.id`). 404 se il
    libro non c'e' o chi chiede non lo vede. Un `library` nella query, come
    lo mandavano i client della 1.x, si ignora."""
    libro, cartella = _libro_visibile(db, current_user, id)
    if libro is None:
        raise HTTPException(status_code=404, detail="Book not found.")
    return _con_la_base(richiesta, L.percorso_del_libro(cartella, libro.id))


@router.get("/di-un-autore", responses={200: {"model": LinkGenerato}})
def link_di_un_autore(
    richiesta: Request,
    id: Optional[int] = None,
    nome: Optional[str] = None,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    L'indirizzo condivisibile di un autore: `/autori/<id>`.

    L'autore si indica con il suo `id` (`authors.id`) o con il suo `nome`,
    che nel catalogo e' unico: le schede autore del sito si aprono ancora per
    nome. 400 senza nessuno dei due, 404 se l'autore non c'e' o non ha libri
    in una biblioteca che chi chiede vede.
    """
    if id is None and not (nome or "").strip():
        raise HTTPException(status_code=400, detail="An author id or name is required.")
    if id is None:
        trovato = db.query(Author.id).filter(Author.name == nome.strip()).first()
        id = trovato[0] if trovato else None
    autore = _autore_visibile(db, current_user, id)
    if autore is None:
        raise HTTPException(status_code=404, detail="Author not found.")
    return _con_la_base(richiesta, L.percorso_dell_autore(autore.id))


@router.get("/di-una-biblioteca", responses={200: {"model": LinkGenerato}})
def link_di_una_biblioteca(
    richiesta: Request,
    library: str,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """L'indirizzo condivisibile di una biblioteca, se questa persona la
    vede. 404 altrimenti: una biblioteca che non si puo' guardare non ha un
    link, e dire «non trovata» e' il modo giusto di dirlo — non si rivela
    nemmeno che esiste."""
    biblioteca = _biblioteca_visibile(db, current_user, library)
    if not biblioteca:
        raise HTTPException(status_code=404, detail="Library not found.")
    return _con_la_base(richiesta, L.percorso_della_biblioteca(biblioteca.folder_name))


@router.get("/di-una-nota", responses={200: {"model": LinkGenerato}})
def link_di_una_nota(
    richiesta: Request,
    id: int,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """L'indirizzo condivisibile di una nota: quello del suo libro piu'
    `/n/<id della nota>`. 404 se la nota non c'e', non e' di chi chiede, o il
    suo libro non si vede."""
    nota = db.query(models.Highlight).filter(
        models.Highlight.id == id, models.Highlight.user_id == current_user.id
    ).first()
    libro, cartella = _libro_visibile(db, current_user, nota.book_id) if nota else (None, None)
    if not nota or libro is None:
        raise HTTPException(status_code=404, detail="Annotation not found.")
    return _con_la_base(richiesta, L.percorso_della_nota(cartella, libro.id, nota.id))
