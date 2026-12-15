"""
Il linguaggio di ricerca della libreria sulle tabelle del catalogo.

**Da zero.** calibre/query_sql.py traduce una ricerca («tags:"=filosofia"
and not marx») in un pezzo di WHERE. Le foglie di quella traduzione — un
campo, un testo libero — nominano le tabelle di Calibre
(`books_tags_link`, `custom_column_N`…); il resto (il tokenizzatore, la
precedenza `not` > `and` > `or`, le virgolette, gli accenti) non dipende
dallo schema.

**Perche' qui solo le foglie** e non una copia di query_sql: la ricerca
della porta del catalogo deve dare gli stessi libri della porta di Calibre
per la stessa query, e la fedelta' si tiene meglio con UNA grammatica sola.
query_sql accetta le foglie come argomento (`where_da_query(...,
termine=, testo_libero=)`), e senza argomento fa quello che ha sempre
fatto. Una copia intera avrebbe voluto dire due analizzatori da tenere
allineati a mano — esattamente il problema che ricerca_fedele.py ha trovato
fra browser e server.

`b` e' l'alias della tabella `books` del catalogo nella query chiamante, e
`b.id` e' il numero del catalogo: i numeri vecchi non servono qui dentro.
"""

from typing import Optional, Tuple

from ..calibre import query_sql
from ..calibre.query_sql import _ALIAS, _confronto, _senza_accenti, stelle_come_testo
from .native_columns import native_column

# Il valore di una colonna personalizzata come testo, come lo vede la
# ricerca di Calibre (`CAST(value AS TEXT)`): un intero «900», un reale
# «3.0», un testo cosi' com'e'. La data si scrive come la rende la porta
# (door_reads._custom_date): il giorno solo se e' una mezzanotte, se no
# l'istante con il fuso. Le due regole devono restare uguali.
CUSTOM_VALUE_AS_TEXT = (
    "COALESCE(x.v_text, CAST(x.v_int AS TEXT), CAST(x.v_real AS TEXT), "
    "CASE WHEN x.v_date IS NULL THEN NULL "
    "WHEN substr(x.v_date, 11) IN (' 00:00:00', ' 00:00:00.000000') THEN substr(x.v_date, 1, 10) "
    "WHEN substr(x.v_date, 20) = '.000000' THEN substr(x.v_date, 1, 19) || '+00:00' "
    "ELSE x.v_date || '+00:00' END)"
)


def _esiste(tabella_link: str, colonna_link: str, tabella: str, colonna: str,
            valore: str, esatto: bool) -> Tuple[str, list]:
    cond, par = _confronto(f"x.{colonna}", valore, esatto)
    return (
        f"EXISTS (SELECT 1 FROM {tabella_link} l JOIN {tabella} x ON x.id = l.{colonna_link} "
        f"WHERE l.book_id = b.id AND {cond})",
        par,
    )


def rating_of_viewer(user_id: Optional[int], book_alias: str = "b") -> str:
    """L'espressione SQL della valutazione (0-10, la scala di Calibre) di
    chi guarda per il libro `book_alias` (10.4): NULL se non ne ha, e per
    tutti senza persona. `books.rating`, la valutazione di una volta, una
    per libro, non si legge piu' (services/user_books.py)."""
    uid = int(user_id) if user_id is not None else -1
    return (f"(SELECT ub.rating FROM user_books ub WHERE ub.book_id = {book_alias}.id "
            f"AND ub.user_id = {uid})")


def termine(campo: str, valore: str, esatto: bool, colonne_custom: dict,
            user_id: Optional[int] = None) -> Tuple[str, list]:
    """La foglia «campo:valore». `colonne_custom`: {etichetta: {"id": n}},
    con l'id del catalogo; {"id": n, "user_id": u} per una colonna che vale
    per persona («Letto», vedi services/user_books.py). `user_id` e' chi
    cerca: la valutazione e' la sua (10.4)."""
    nome = _ALIAS.get(campo.lower(), campo.lower())

    if nome == "tags":
        return _esiste("book_tags", "tag_id", "tags", "name", valore, esatto)
    if nome == "authors":
        return _esiste("book_authors", "author_id", "authors", "name", valore, esatto)
    if nome == "series":
        return _esiste("book_series", "series_id", "series", "name", valore, esatto)
    if nome == "publisher":
        return _esiste("book_publishers", "publisher_id", "publishers", "name", valore, esatto)
    if nome == "language":
        return _esiste("book_languages", "language_id", "languages", "code", valore, esatto)
    if nome == "formats":
        cond, par = _confronto("d.format", valore, esatto)
        return f"EXISTS (SELECT 1 FROM book_files d WHERE d.book_id = b.id AND {cond})", par
    if nome == "title":
        return _confronto("b.title", valore, esatto)
    if nome == "rating":
        # Le stelle (0-5) contro lo 0-10 tenuto nel libro. In Calibre la
        # valutazione e' un legame che puo' mancare: qui e' NULL, e il
        # «IS NOT NULL» rende «not rating:3» vero per un libro senza
        # valutazione, come il NOT EXISTS di Calibre.
        # Le mezze stelle restano (7 -> «3.5»), le intere senza decimali
        # (6 -> «3»): la stessa resa dell'elenco v1 e del filtro del sito.
        voto = rating_of_viewer(user_id)
        cond, par = _confronto(stelle_come_testo(voto), valore, esatto)
        return f"({voto} IS NOT NULL AND {cond})", par

    if nome.startswith("#"):
        info = colonne_custom.get(nome[1:])
        if not info:
            # Un campo che non esiste non corrisponde a niente (come in
            # query_sql e nel browser).
            return "0", []
        campo = native_column(nome[1:])
        if campo:
            # Un campo vero del libro (le pagine, Q42): si confronta il suo
            # valore come testo, come quello di una colonna intera.
            cond, par = _confronto(f"CAST(b.{campo} AS TEXT)", valore, esatto)
            return f"(b.{campo} IS NOT NULL AND {cond})", par
        if info.get("user_id") is not None:
            # «Letto» per persona (6.9): il valore di chi cerca, da
            # `user_books`, scritto come la spunta della colonna («1»).
            cond, par = _confronto("'1'", valore, esatto)
            return (
                f"EXISTS (SELECT 1 FROM user_books x WHERE x.book_id = b.id "
                f"AND x.user_id = {int(info['user_id'])} AND x.read = 1 AND {cond})",
                par,
            )
        cond, par = _confronto(CUSTOM_VALUE_AS_TEXT, valore, esatto)
        return (
            f"EXISTS (SELECT 1 FROM custom_values x WHERE x.book_id = b.id "
            f"AND x.column_id = {int(info['id'])} AND {cond})",
            par,
        )

    return "0", []


def testo_libero(valore: str) -> Tuple[str, list]:
    """Come in query_sql: titolo, autore o tag."""
    if not valore:
        return "1", []
    ago = f"%{_senza_accenti(valore)}%"
    return (
        "(kolibre_senza_accenti(b.title) LIKE ? "
        " OR EXISTS (SELECT 1 FROM book_authors l JOIN authors x ON x.id = l.author_id "
        "            WHERE l.book_id = b.id AND kolibre_senza_accenti(x.name) LIKE ?) "
        " OR EXISTS (SELECT 1 FROM book_tags l JOIN tags x ON x.id = l.tag_id "
        "            WHERE l.book_id = b.id AND kolibre_senza_accenti(x.name) LIKE ?))",
        [ago, ago, ago],
    )


def where_da_query(query: str, colonne_custom: dict, user_id: Optional[int] = None) -> Tuple[str, list]:
    """Il WHERE di una ricerca sul catalogo, o ("", []) per nessun filtro.
    `user_id` e' chi cerca (la sua valutazione, 10.4)."""
    def foglia(campo, valore, esatto, colonne):
        return termine(campo, valore, esatto, colonne, user_id)
    return query_sql.where_da_query(query, colonne_custom, termine=foglia, testo_libero=testo_libero)
