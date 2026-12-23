"""
Unire e scegliere i candidati dei metadati (piano dei metadati, tappa M4,
22/12/2026).

**Da zero.** Una ricerca chiede lo stesso libro a piu' fonti (SBN, BnF,
Open Library, Google Books, Wikidata...), e ognuna risponde a modo suo: la
stessa edizione arriva tre volte, con l'autore scritto in tre modi
(«Chekhov», «Čechov», «Anton Pavlovič Čechov»), il titolo con e senza
sottotitolo, l'editore da una fonte e il traduttore da un'altra. Qui:

  * **si riconosce la stessa edizione**: stesso ISBN (10 e 13 uguali); o,
    quando l'ISBN manca a una delle due, titolo e autore simili (un
    confronto approssimato che regge gli accenti, le traslitterazioni e i
    sottotitoli) e, se tutte e due li hanno, lo stesso anno e un editore
    simile. Due ISBN diversi sono sempre due edizioni;
  * **si uniscono i campi** con un ordine di fiducia per campo (FIDUCIA):
    editore, anno, collana e traduttori dai cataloghi delle biblioteche,
    la descrizione da Google Books, la copertina da Open Library. Ogni
    campo dice da quale fonte viene (`field_sources`): quando si applica,
    la provenienza del libro lo registra (M1, D9);
  * **i campi dell'opera** (titolo e lingua originali, prima pubblicazione)
    che Wikidata da' per l'opera vanno sulle edizioni di quell'opera, se ne
    mancano;
  * **il grado di sicurezza** (decisione D15 (b)): «sure» quando c'e' una
    sola edizione candidata e il suo ISBN e' quello del libro; «doubtful»
    in tutti gli altri casi. Decide quando chiedere alla persona (M5, M6).

Il punteggio che ordina i candidati usa lo stesso confronto.
"""

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Optional


def _scraper():
    from . import metadata_scraper
    return metadata_scraper


# ── Il confronto approssimato ────────────────────────────────────────────

def piega(testo: Optional[str]) -> str:
    """Minuscole, senza accenti e punteggiatura, spazi semplici."""
    t = unicodedata.normalize("NFKD", testo or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[^\w\s]|_", " ", t)
    return " ".join(t.split())


_ARTICOLI = {"il", "lo", "la", "i", "gli", "le", "l", "un", "uno", "una", "the", "a", "an", "der", "die",
             "das", "ein", "eine", "les", "el", "los", "las", "o", "os", "as"}


def titolo_base(titolo: Optional[str]) -> str:
    """Il titolo senza sottotitolo (dopo «:», « - » o « / »), senza le
    parentesi e senza l'articolo iniziale: «Il nome della rosa: romanzo» e
    «Nome della rosa» sono lo stesso titolo."""
    t = re.split(r"\s*[:/]\s*|\s+[-–—]\s+", titolo or "", maxsplit=1)[0]
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)
    parole = piega(t).split()
    while parole and parole[0] in _ARTICOLI and len(parole) > 1:
        parole = parole[1:]
    return " ".join(parole)


def simile_titolo(a: Optional[str], b: Optional[str]) -> Optional[bool]:
    """None se uno dei due manca."""
    x, y = titolo_base(a), titolo_base(b)
    if not x or not y:
        return None
    if x == y:
        return True
    corto, lungo = sorted((x, y), key=len)
    if len(corto) >= 4 and lungo.startswith(corto + " "):
        return True
    return SequenceMatcher(None, x, y).ratio() >= 0.85


#: Le varianti di traslitterazione piu' comuni (dal cirillico, dal tedesco):
#: «Chekhov» e «Čechov», «Tchaikovsky» e «Ciaikovskij», «Dostoevskij» e
#: «Dostoyevsky» si piegano nella stessa forma.
_TRASLITTERAZIONI = (
    ("tsch", "c"), ("tch", "c"), ("sch", "s"), ("ch", "c"), ("ts", "c"), ("tz", "c"), ("cz", "c"),
    ("zh", "z"), ("kh", "h"), ("sh", "s"), ("ij", "i"), ("yj", "i"), ("iy", "i"), ("yi", "i"),
    ("ky", "ki"), ("w", "v"), ("y", "i"), ("j", "i"), ("z", "c"), ("x", "ks"), ("ph", "f"),
)


def _piega_nome(parola: str) -> str:
    p = piega(parola)
    for da, a in _TRASLITTERAZIONI:
        p = p.replace(da, a)
    # L'iniziale «h»/«g» del russo (Г si scrive H in tedesco e inglese).
    p = re.sub(r"^h", "g", p)
    return re.sub(r"(.)\1+", r"\1", p)


def _cognomi(autori: Optional[str]) -> list:
    """I cognomi di una lista di autori («Anna Bianchi, Marco Neri»,
    «Bianchi, Anna»): l'ultima parola di ognuno, piegata."""
    fuori = []
    for autore in re.split(r"\s*(?:;|&|\band\b|\be\b)\s*|,\s*(?=[^,]*\s)", autori or ""):
        parole = [p for p in piega(autore).split() if len(p) > 1]
        if parole:
            fuori.append(_piega_nome(parole[-1]))
    return fuori


def simile_autore(a: Optional[str], b: Optional[str]) -> Optional[bool]:
    """Se due elenchi di autori hanno un cognome in comune, a meno della
    traslitterazione. None se uno dei due manca."""
    x, y = _cognomi(a), _cognomi(b)
    if not x or not y:
        return None
    return any(p == q or SequenceMatcher(None, p, q).ratio() >= 0.8 for p in x for q in y)


def _simile_editore(a, b) -> Optional[bool]:
    x, y = piega(a), piega(b)
    if not x or not y:
        return None
    return x == y or x in y or y in x or SequenceMatcher(None, x, y).ratio() >= 0.8


def stessa_edizione(c1: dict, c2: dict) -> bool:
    k = _scraper().isbn_match_key
    i1, i2 = k(c1.get("isbn")), k(c2.get("isbn"))
    if i1 and i2:
        return i1 == i2
    if not simile_titolo(c1.get("title"), c2.get("title")):
        return False
    if simile_autore(c1.get("author"), c2.get("author")) is False:
        return False
    a1, a2 = c1.get("pubdate_year"), c2.get("pubdate_year")
    if a1 and a2 and a1 != a2:
        return False
    return _simile_editore(c1.get("publisher"), c2.get("publisher")) is not False


# ── L'ordine di fiducia per campo ────────────────────────────────────────

_BIBLIOTECHE = ["SBN", "BnF", "DNB", "Library of Congress"]

#: Per ogni campo, le fonti dalla piu' affidabile; le fonti non elencate
#: vengono dopo, nell'ordine in cui hanno risposto. Il punto di partenza
#: sono le regole di Calibre, corrette dove una fonte e' piu' forte (i
#: cataloghi sull'edizione, Google sulla descrizione, Wikidata sull'opera).
FIDUCIA = {
    "title": _BIBLIOTECHE + ["ISBN", "Open Library", "Google Books"],
    "subtitle": _BIBLIOTECHE + ["Open Library", "Google Books"],
    "author": _BIBLIOTECHE + ["ISBN", "Open Library", "Google Books"],
    "contributors": _BIBLIOTECHE,
    "isbn": _BIBLIOTECHE + ["ISBN", "Open Library", "Google Books"],
    "publisher": _BIBLIOTECHE + ["ISBN", "Open Library", "Google Books"],
    "pubdate": _BIBLIOTECHE + ["ISBN", "Open Library", "Google Books"],
    "language": _BIBLIOTECHE + ["Google Books", "Open Library"],
    "collection": _BIBLIOTECHE + ["Open Library"],
    "collection_number": _BIBLIOTECHE + ["Open Library"],
    "original_title": ["Wikidata", "BnF", "DNB", "SBN", "Library of Congress"],
    "original_language": ["Wikidata", "BnF", "DNB", "SBN", "Library of Congress"],
    "first_published": ["Wikidata", "BnF", "DNB", "SBN", "Library of Congress"],
    "description": ["Google Books", "ISBN", "Library of Congress", "Open Library"],
    "tags": ["Library of Congress", "Google Books", "BnF", "Open Library", "Wikidata"],
    "cover_url": ["Open Library", "ISBN", "Google Books"],
}

#: I campi che si uniscono scegliendo il valore della fonte piu' fidata.
CAMPI_SCELTI = tuple(FIDUCIA)


def _rango(fonte: str, campo: str, posizione: int) -> tuple:
    ordine = FIDUCIA.get(campo, [])
    return (ordine.index(fonte) if fonte in ordine else len(ordine), posizione)


def _fonti_del(c: dict) -> list:
    return [s.strip() for s in (c.get("source") or "").split("+") if s.strip()]


def unisci_gruppo(gruppo: list) -> dict:
    """Un candidato da piu' candidati della stessa edizione: ogni campo
    dalla fonte piu' fidata che ce l'ha, con `field_sources`."""
    fonti = []
    for c in gruppo:
        for f in _fonti_del(c):
            if f not in fonti:
                fonti.append(f)
    unito = {"source": " + ".join(fonti), "field_sources": {}, "_merged_from": len(fonti)}
    for campo in CAMPI_SCELTI:
        pieni = [(i, c) for i, c in enumerate(gruppo) if c.get(campo)]
        if not pieni:
            unito[campo] = [] if campo in ("tags", "contributors") else None
            continue
        i, scelto = min(pieni, key=lambda p: _rango(_fonti_del(p[1])[0] if _fonti_del(p[1]) else "", campo, p[0]))
        unito[campo] = scelto[campo]
        provenienza = (scelto.get("field_sources") or {}).get(campo) or (_fonti_del(scelto) or [""])[0]
        unito["field_sources"][campo] = provenienza
    # Gli identificatori si sommano, e le etichette anche (nell'ordine di
    # fiducia, senza doppioni, al massimo otto).
    unito["identifiers"] = {}
    for c in sorted(gruppo, key=lambda c: _rango((_fonti_del(c) or [""])[0], "isbn", 0), reverse=True):
        unito["identifiers"].update(c.get("identifiers") or {})
    etichette = []
    for c in sorted(gruppo, key=lambda c: _rango((_fonti_del(c) or [""])[0], "tags", 0)):
        for t in c.get("tags") or []:
            if t not in etichette:
                etichette.append(t)
    unito["tags"] = etichette[:8]
    unito["pubdate_year"] = int(unito["pubdate"][:4]) if unito.get("pubdate") else None
    unito["livello"] = "opera" if all(c.get("livello") == "opera" for c in gruppo) else None
    return unito


_CAMPI_DELL_OPERA = ("original_title", "original_language", "first_published")


def _applica_l_opera(edizioni: list, opere: list) -> list:
    """I campi dell'opera sulle edizioni della stessa opera, se ne mancano.
    Torna le opere rimaste senza edizione."""
    rimaste = []
    for opera in opere:
        usata = False
        for ed in edizioni:
            titolo_ok = (simile_titolo(ed.get("title"), opera.get("title"))
                         or simile_titolo(ed.get("original_title"), opera.get("original_title")))
            if titolo_ok and simile_autore(ed.get("author"), opera.get("author")) is not False:
                usata = True
                for campo in _CAMPI_DELL_OPERA:
                    if not ed.get(campo) and opera.get(campo):
                        ed[campo] = opera[campo]
                        ed.setdefault("field_sources", {})[campo] = (_fonti_del(opera) or ["Wikidata"])[0]
                if "Wikidata" not in _fonti_del(ed) and opera.get("identifiers", {}).get("wikidata"):
                    ed.setdefault("identifiers", {})["wikidata"] = opera["identifiers"]["wikidata"]
        if not usata:
            rimaste.append(opera)
    return rimaste


def punteggio(c: dict, titolo: str, autore: str, isbn: str = "") -> int:
    """Chi viene prima: l'ISBN del libro (S6), poi la somiglianza di titolo
    e autore, i campi pieni, le fonti d'accordo."""
    k = _scraper().isbn_match_key
    p = 0
    if isbn and k(c.get("isbn")) == k(isbn):
        p += 100
    if simile_titolo(c.get("title"), titolo):
        p += 3 + (titolo_base(c.get("title")) == titolo_base(titolo))
    if simile_autore(c.get("author"), autore):
        p += 3
    p += sum(1 for f in ("isbn", "publisher", "language", "pubdate", "cover_url", "description",
                         "contributors", "collection") if c.get(f))
    if c.get("tags"):
        p += 1
    if c.get("livello") == "opera":
        p -= 2
    return p + 3 * (c.get("_merged_from", 1) - 1)


def unisci(candidati: list, titolo: str, autore: str, isbn: str = "") -> list:
    """I candidati di tutte le fonti, uniti per edizione e in ordine."""
    edizioni = [c for c in candidati if c.get("livello") != "opera"]
    opere = [c for c in candidati if c.get("livello") == "opera"]
    gruppi: list = []
    for c in edizioni:
        for g in gruppi:
            if all(stessa_edizione(c, altro) for altro in g):
                g.append(c)
                break
        else:
            gruppi.append([c])
    unite = [unisci_gruppo(g) for g in gruppi]
    # Le opere si uniscono fra loro come edizioni (stessa opera da due
    # ricerche), poi danno i loro campi alle edizioni.
    gruppi_opere: list = []
    for o in opere:
        for g in gruppi_opere:
            if simile_titolo(o.get("title"), g[0].get("title")) and simile_autore(o.get("author"), g[0].get("author")) is not False:
                g.append(o)
                break
        else:
            gruppi_opere.append([o])
    rimaste = _applica_l_opera(unite, [unisci_gruppo(g) for g in gruppi_opere])
    for o in rimaste:
        o["livello"] = "opera"
    tutte = unite + rimaste
    tutte.sort(key=lambda c: punteggio(c, titolo, autore, isbn), reverse=True)
    for c in tutte:
        c.pop("_merged_from", None)
    return tutte


def sicurezza(candidati: list, isbn: str = "") -> str:
    """«sure» quando c'e' una sola edizione candidata e il suo ISBN e'
    quello del libro (D15 (b)); «doubtful» altrimenti."""
    k = _scraper().isbn_match_key
    edizioni = [c for c in candidati if c.get("livello") != "opera"]
    if isbn and len(edizioni) == 1 and k(edizioni[0].get("isbn")) == k(isbn):
        return "sure"
    return "doubtful"
