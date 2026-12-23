"""
I dati dell'edizione di un libro: sottotitolo, contributori, collana, dati
dell'opera, e da dove viene ogni campo (piano dei metadati, tappa M1,
22/12/2026).

**Da zero.** I campi che vengono da Calibre (titolo, autori, editore,
serie, data, lingue, identificatori, descrizione, etichette) restano dove
sono e si cambiano come prima (services/operations/books.update_book). Qui ci
sono i campi nuovi, nelle tabelle di catalog/models.py (`book_editions`,
`book_contributors`, `book_field_sources`), e la provenienza di tutti.

**I nomi nell'API** sono questi e non cambiano:

  * `subtitle`, `collection`, `collection_number`, `original_title`,
    `original_language`, `first_published` (un anno);
  * `contributors`: `[{"name": ..., "role": ...}]`, con il ruolo in codice
    MARC (RUOLI qui sotto). Sono nomi sul libro, non persone del catalogo
    (S2 (a)): un traduttore non diventa un autore, non ha una pagina ne' una
    biografia;
  * `field_sources`: `{campo: {"source", "by_hand", "set_at"}}`.

I campi nuovi non si scrivono ancora nel file EPUB: lo fa la tappa M7, che
li mette nell'OPF (`dc:contributor` col ruolo, la collana come
`belongs-to-collection` di tipo `set`).
"""

import re
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from ..catalog.models import BookContributor, BookCoverInFile, BookEdition, BookFieldSource

#: I campi dell'edizione, con il tipo del valore.
CAMPI_EDIZIONE = ("subtitle", "collection", "collection_number", "original_title",
                  "original_language", "first_published")

#: I ruoli dei contributori: il codice MARC (lo standard dei ruoli nei
#: cataloghi delle biblioteche e nell'OPF) e il suo nome. Gli autori non ci
#: sono: stanno negli autori.
RUOLI = {
    "trl": "translator",
    "edt": "editor",
    "wpr": "writer of preface",
    "aui": "author of introduction",
    "aft": "author of afterword",
    "ann": "annotator",
    "ill": "illustrator",
}

#: Le fonti di un valore che non sono una fonte esterna.
FONTE_A_MANO = "hand"
FONTE_DAL_FILE = "file"

_LINGUA = re.compile(r"^[a-z]{2,3}$")


class ErroreDiCampo(ValueError):
    """Un valore che non va: il campo e il motivo, per il 422."""

    def __init__(self, campo: str, motivo: str):
        super().__init__(f"{campo}: {motivo}")
        self.campo, self.motivo = campo, motivo


def _testo(campo: str, valore) -> Optional[str]:
    if valore is None:
        return None
    if not isinstance(valore, str):
        raise ErroreDiCampo(campo, "must be a string or null")
    valore = " ".join(valore.split())
    return valore or None


def normalizza_edizione(campi: dict) -> dict:
    """I campi dell'edizione mandati, ripuliti e controllati. Un campo a
    null (o vuoto) si svuota."""
    fuori = {}
    for campo in CAMPI_EDIZIONE:
        if campo not in campi:
            continue
        valore = campi[campo]
        if campo == "first_published":
            if valore is not None and (isinstance(valore, bool) or not isinstance(valore, int)
                                       or not -3000 <= valore <= 2200):
                raise ErroreDiCampo(campo, "must be a year (an integer) or null")
            fuori[campo] = valore
        elif campo == "original_language":
            valore = _testo(campo, valore)
            if valore is not None:
                valore = valore.lower()
                if not _LINGUA.match(valore):
                    raise ErroreDiCampo(campo, "must be a language code like 'eng' or 'rus'")
            fuori[campo] = valore
        else:
            fuori[campo] = _testo(campo, valore)
    return fuori


def normalizza_contributori(valore) -> list:
    """`[{"name", "role"}]` ripulito: niente nomi vuoti, niente doppioni
    dello stesso nome con lo stesso ruolo, ruoli fra quelli di RUOLI."""
    if valore is None:
        return []
    if not isinstance(valore, list):
        raise ErroreDiCampo("contributors", "must be a list of {name, role}")
    fuori, visti = [], set()
    for voce in valore:
        if not isinstance(voce, dict):
            raise ErroreDiCampo("contributors", "each contributor must be {name, role}")
        nome = _testo("contributors", voce.get("name"))
        ruolo = (voce.get("role") or "").strip().lower() if isinstance(voce.get("role"), str) else None
        if not nome:
            raise ErroreDiCampo("contributors", "a contributor needs a name")
        if ruolo not in RUOLI:
            raise ErroreDiCampo("contributors", f"role must be one of: {', '.join(RUOLI)}")
        chiave = (nome.lower(), ruolo)
        if chiave in visti:
            continue
        visti.add(chiave)
        fuori.append({"name": nome, "role": ruolo})
    return fuori


def leggi(db: Session, book_id: int) -> dict:
    """I campi nuovi di un libro, nella forma dell'API (sempre tutti, a
    null o vuoti se non ci sono)."""
    riga = db.get(BookEdition, book_id)
    dati = {c: (getattr(riga, c) if riga is not None else None) for c in CAMPI_EDIZIONE}
    dati["contributors"] = [
        {"name": c.name, "role": c.role}
        for c in db.query(BookContributor).filter(BookContributor.book_id == book_id)
        .order_by(BookContributor.position, BookContributor.id)
    ]
    dati["field_sources"] = {
        f.field: {"source": f.source, "by_hand": bool(f.by_hand), "set_at": f.set_at}
        for f in db.query(BookFieldSource).filter(BookFieldSource.book_id == book_id)
        .order_by(BookFieldSource.field)
    }
    return dati


def scrivi(db: Session, book_id: int, edizione: dict, contributori: Optional[list] = None) -> list:
    """Scrive i campi dell'edizione mandati (gia' normalizzati) e, se non
    e' None, l'elenco intero dei contributori. Torna i nomi dei campi
    cambiati. Non conferma: conferma chi chiama."""
    cambiati = []
    if edizione:
        riga = db.get(BookEdition, book_id)
        if riga is None:
            riga = BookEdition(book_id=book_id)
            db.add(riga)
        for campo, valore in edizione.items():
            if getattr(riga, campo) != valore:
                setattr(riga, campo, valore)
                cambiati.append(campo)
        # Una riga tutta vuota non serve a niente: via.
        if all(getattr(riga, c) is None for c in CAMPI_EDIZIONE):
            db.delete(riga)
    if contributori is not None:
        prima = [(c.name, c.role) for c in db.query(BookContributor)
                 .filter(BookContributor.book_id == book_id)
                 .order_by(BookContributor.position, BookContributor.id)]
        dopo = [(c["name"], c["role"]) for c in contributori]
        if prima != dopo:
            db.query(BookContributor).filter(BookContributor.book_id == book_id).delete()
            for i, (nome, ruolo) in enumerate(dopo):
                db.add(BookContributor(book_id=book_id, position=i, name=nome, role=ruolo))
            cambiati.append("contributors")
    db.flush()
    return cambiati


def segna_provenienza(db: Session, book_id: int, campi, fonte: str, by_hand: bool,
                      adesso: Optional[datetime] = None) -> None:
    """Da dove vengono i valori di questi campi, da adesso. Non conferma."""
    adesso = adesso or datetime.utcnow()
    for campo in dict.fromkeys(campi):
        riga = db.get(BookFieldSource, (book_id, campo))
        if riga is None:
            db.add(BookFieldSource(book_id=book_id, field=campo, source=fonte, by_hand=by_hand, set_at=adesso))
        else:
            riga.source, riga.by_hand, riga.set_at = fonte, by_hand, adesso
    db.flush()


#: Il prefisso della provenienza di un identificatore, per tipo
#: («identifiers:sbn»). Serve al file EPUB (tappa M7, decisione 2 del
#: 23/12/2026): ci vanno solo gli identificatori che le fonti di Kolibre
#: hanno trovato, non quelli venuti da Calibre o scritti a mano.
PROVENIENZA_IDENTIFICATORE = "identifiers:"


def segna_identificatori(db: Session, book_id: int, tipi, fonte: str, by_hand: bool) -> None:
    """La provenienza di ogni tipo di identificatore scritto. Non conferma."""
    campi = [PROVENIENZA_IDENTIFICATORE + str(t).lower() for t in tipi if t and str(t).lower() != "isbn"]
    if campi:
        segna_provenienza(db, book_id, campi, fonte, by_hand)


def copertina_nel_file(db: Session, book_id: int) -> bool:
    """La casella «Scrivi la copertina anche nel file EPUB» (tappa M7b)."""
    return db.get(BookCoverInFile, book_id) is not None


def imposta_copertina_nel_file(db: Session, book_id: int, accesa: bool) -> bool:
    """Accende o spegne la casella; True se e' cambiata. Non conferma."""
    riga = db.get(BookCoverInFile, book_id)
    if accesa and riga is None:
        db.add(BookCoverInFile(book_id=book_id, set_at=datetime.utcnow()))
        db.flush()
        return True
    if not accesa and riga is not None:
        db.delete(riga)
        db.flush()
        return True
    return False


def copia(db: Session, da: int, a: int, solo_i_vuoti: bool = False) -> None:
    """I campi nuovi di un libro su un altro: la copia e lo spostamento in
    un'altra biblioteca (tutto), l'accorpamento su un libro che c'e' gia'
    (`solo_i_vuoti`: quello che il libro che resta ha gia' non si tocca).
    Non conferma."""
    sorgente = leggi(db, da)
    arrivo = leggi(db, a)
    edizione = {c: sorgente[c] for c in CAMPI_EDIZIONE
                if sorgente[c] is not None and not (solo_i_vuoti and arrivo[c] is not None)}
    contributori = None
    if sorgente["contributors"] and not (solo_i_vuoti and arrivo["contributors"]):
        contributori = sorgente["contributors"]
    scrivi(db, a, edizione, contributori)
    # La provenienza va con il valore: nella copia tutti i campi sono quelli
    # della sorgente; nell'accorpamento solo quelli appena copiati (il
    # titolo del libro che resta, per esempio, non viene dalla sorgente).
    copiati = set(edizione) | ({"contributors"} if contributori is not None else set())
    for campo, prov in sorgente["field_sources"].items():
        if solo_i_vuoti and campo not in copiati:
            continue
        segna_provenienza(db, a, [campo], prov["source"], prov["by_hand"], prov["set_at"])
