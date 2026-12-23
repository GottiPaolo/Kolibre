"""
Le fonti dei metadati che sono cataloghi di biblioteche (piano dei metadati,
tappa M3, 22/12/2026): SBN (le biblioteche italiane), la BnF (Francia), la
DNB (Germania) e la Library of Congress (Stati Uniti).

**Da zero.** Un catalogo di biblioteca descrive l'EDIZIONE che una
biblioteca ha in mano: editore, anno, collana, traduttore, ISBN. E' la base
piu' solida per la decisione D2 (i dati dell'edizione che si ha), e per le
edizioni italiane SBN le ha trovate tutte nelle prove del 22/12, dove Open
Library ne trovava meta'.

Ogni catalogo si interroga in due modi: per ISBN (nelle due forme, 10 e 13
cifre: SBN non converte da se') e per titolo e autore. Le risposte:

  * **SBN**: un JSON (`opac.sbn.it/opacmobilegw`, l'interfaccia dell'app,
    non documentata: il caso di prova del registro dice subito se cambia).
    Il titolo porta dentro la «formula di responsabilita'» («Vita e destino
    / Vasilij Grossman ; traduzione di Claudia Zonghetti»): da li' si
    estraggono traduttori, curatori, prefatori. La scheda completa
    (`full.json`) ha la collana e la lingua: si chiede solo per il primo
    risultato, per non moltiplicare le richieste. La copertina che SBN
    indica e' un indirizzo di LibraryThing con la chiave dell'ICCU: non e'
    nostra, e non si usa;
  * **BnF**: SRU in UNIMARC;
  * **DNB** e **LoC**: SRU in MARC21.

Le funzioni di questo modulo restituiscono candidati nella forma dello
scraper (services/metadata_scraper.py), con in piu' i campi dell'edizione
della tappa M1: `subtitle`, `contributors`, `collection`,
`collection_number`, `original_title`, `original_language`,
`first_published`.
"""

import re
import unicodedata
import xml.etree.ElementTree as ET
from typing import Optional

from ..logging_utils import log_message


def _s():
    from . import metadata_scraper
    return metadata_scraper


# ── Pezzi comuni ─────────────────────────────────────────────────────────

def _pulito(testo) -> Optional[str]:
    """Spazi normali, niente punteggiatura di catalogo in fondo («Einaudi,»
    «Revolution:»), niente segni di non-ordinamento (i caratteri 0x98 e
    0x9c che la DNB mette intorno all'articolo)."""
    if not testo:
        return None
    testo = testo.replace("\x98", "").replace("\x9c", "")
    testo = unicodedata.normalize("NFC", " ".join(str(testo).split()))
    testo = re.sub(r"[\s/:;,.=]+$", "", testo).strip()
    testo = re.sub(r"^\[(.*)\]$", r"\1", testo)
    return testo or None


def _anno(testo) -> Optional[int]:
    trovato = re.findall(r"(1[4-9]\d\d|20\d\d)", testo or "")
    return int(trovato[0]) if trovato else None


def nome_diritto(nome: Optional[str]) -> Optional[str]:
    """«Grossman, Vasilij Semenovič» → «Vasilij Semenovič Grossman»; le date
    e i qualificatori fra parentesi via («Levi, Primo <1919-1987>»)."""
    nome = _pulito(re.sub(r"<[^>]*>|\([^)]*\d[^)]*\)", "", nome or ""))
    if not nome:
        return None
    if "," in nome:
        cognome, resto = nome.split(",", 1)
        resto = _con_l_iniziale(_pulito(resto))
        nome = f"{resto} {cognome.strip()}" if resto else cognome.strip()
    return _con_l_iniziale(nome)


def _con_l_iniziale(nome: Optional[str]) -> Optional[str]:
    """Il punto di un'iniziale in fondo resta («Stephen F.»): _pulito lo
    toglie come punteggiatura di catalogo."""
    if nome and re.search(r"(?:^|\s)[A-Z]$", nome):
        return nome + "."
    return nome


def _testo_lungo(testo) -> Optional[str]:
    """Una descrizione: solo gli spazi, la punteggiatura resta."""
    testo = " ".join(str(testo or "").split())
    return testo or None


def _candidato(fonte: str, **campi) -> dict:
    """Un candidato nella forma dello scraper, coi campi dell'edizione."""
    pubdate = f"{campi['anno']}-01-01" if campi.get("anno") else None
    isbn = campi.get("isbn")
    identificatori = dict(campi.get("identifiers") or {})
    if isbn:
        identificatori["isbn"] = isbn
    return {
        "source": fonte,
        "title": campi.get("title"),
        "subtitle": campi.get("subtitle"),
        "author": " & ".join(campi.get("authors") or []),
        "contributors": campi.get("contributors") or [],
        "isbn": isbn,
        "identifiers": identificatori,
        "description": campi.get("description"),
        "tags": (campi.get("tags") or [])[:8],
        "publisher": campi.get("publisher"),
        "language": campi.get("language"),
        "pubdate": pubdate,
        "pubdate_year": campi.get("anno"),
        "collection": campi.get("collection"),
        "collection_number": campi.get("collection_number"),
        "original_title": campi.get("original_title"),
        "original_language": campi.get("original_language"),
        "first_published": campi.get("first_published"),
        "cover_url": None,
    }


# ── I ruoli scritti a parole (la formula di responsabilita') ─────────────

#: Le parole del ruolo, in italiano, francese, tedesco e inglese, col codice
#: MARC (services/book_edition.py, RUOLI).
_RUOLI_A_PAROLE = (
    (r"tradu|trad\.|traduction|übersetz|übertrag|translat", "trl"),
    (r"a cura|curat|cura di|édit|edited|herausgeg|hrsg", "edt"),
    (r"prefaz|préface|preface|vorwort", "wpr"),
    (r"introdu|einleit|einführ", "aui"),
    (r"postfaz|postface|afterword|nachwort", "aft"),
    (r"\bnote\b|annot|commento|anmerk", "ann"),
    (r"illustr", "ill"),
)


def ruolo_a_parole(testo: str) -> Optional[str]:
    t = (testo or "").lower()
    for modello, ruolo in _RUOLI_A_PAROLE:
        if re.search(modello, t):
            return ruolo
    return None


def contributori_dalla_responsabilita(responsabilita: str) -> list:
    """Dalla formula di responsabilita' («Vasilij Grossman ; traduzione di
    Claudia Zonghetti ; con una introduzione di Giulio Giorello») i
    contributori con il ruolo. La prima parte e' l'autore: non conta."""
    fuori = []
    for parte in re.split(r"\s;\s", responsabilita or "")[1:]:
        ruolo = ruolo_a_parole(parte)
        if not ruolo:
            continue
        # I nomi dopo l'ultimo «di», «da», «by», «von»: «traduzione e note
        # di Anna Rossi e Marco Neri».
        m = re.search(r"\b(?:di|da|by|par|von|de)\s+(.+)$", parte)
        if not m:
            continue
        for nome in re.split(r"\s+(?:e|and|et|und)\s+|,\s*", m.group(1)):
            nome = _pulito(nome)
            if nome and not ruolo_a_parole(nome):
                fuori.append({"name": nome, "role": ruolo})
    return fuori


# ── SBN ──────────────────────────────────────────────────────────────────

SBN_URL = "https://opac.sbn.it/opacmobilegw"

#: Le lingue di SBN («ITALIANO»), coi codici del catalogo.
_LINGUE_SBN = {"ITALIANO": "ita", "INGLESE": "eng", "FRANCESE": "fra", "TEDESCO": "deu", "SPAGNOLO": "spa",
               "RUSSO": "rus", "LATINO": "lat", "PORTOGHESE": "por", "GRECO ANTICO": "grc", "GRECO MODERNO": "ell",
               "POLACCO": "pol", "OLANDESE": "nld", "SVEDESE": "swe", "CINESE": "zho", "GIAPPONESE": "jpn",
               "ARABO": "ara", "EBRAICO": "heb", "CECO": "ces", "UNGHERESE": "hun", "YIDDISH": "yid"}


def _lingua_sbn(testo: Optional[str]) -> Optional[str]:
    if not testo:
        return None
    return _LINGUE_SBN.get(testo.split(" - ")[0].strip().upper())


def leggi_sbn(breve: dict, completa: Optional[dict] = None) -> dict:
    """Un record di SBN (quello breve della ricerca, e se c'e' la scheda
    completa) come candidato."""
    r = {**breve, **(completa or {})}
    titolo_intero = r.get("titolo") or ""
    titolo, _, responsabilita = titolo_intero.partition(" / ")
    titolo, _, sottotitolo = titolo.partition(" : ")
    pubblicazione = r.get("pubblicazione") or ""
    editore = None
    m = re.search(r":\s*([^,]+?)\s*,", pubblicazione)
    if m:
        editore = _pulito(m.group(1))
    isbn = _s().valid_isbn(breve.get("isbn"))
    if not isbn:
        for numero in r.get("numeri") or []:
            if "ISBN" in numero:
                isbn = _s().valid_isbn(numero.replace("[ISBN]", ""))
                if isbn:
                    break
    collana, numero_collana = None, None
    if r.get("collezione"):
        collana, _, numero_collana = r["collezione"].partition(" ; ")
        collana, numero_collana = _pulito(collana), _pulito(numero_collana)
    titolo_originale, lingua_originale = None, None
    for nota in r.get("note") or []:
        m = re.search(r"tit(?:olo|\.)\s*orig(?:inale|\.)?\s*:?\s*(.+)", nota, re.I)
        if m:
            titolo_originale = _pulito(m.group(1))
        m = re.search(r"tradu\w*\s+(?:dall?'?|dal(?:lo)?\s+|dagli?\s+)(\w+)", nota, re.I)
        if m:
            lingua_originale = {"inglese": "eng", "francese": "fra", "tedesco": "deu", "russo": "rus",
                                "spagnolo": "spa", "latino": "lat", "greco": "grc", "polacco": "pol",
                                "portoghese": "por", "yiddish": "yid", "ebraico": "heb"}.get(m.group(1).lower())
    return _candidato(
        "SBN", title=_pulito(titolo), subtitle=_pulito(sottotitolo),
        authors=[n for n in [nome_diritto(r.get("autorePrincipale"))] if n],
        contributors=contributori_dalla_responsabilita(responsabilita),
        isbn=isbn, publisher=editore, anno=_anno(pubblicazione),
        language=_lingua_sbn(r.get("linguaPubblicazione")),
        collection=collana, collection_number=numero_collana,
        original_title=titolo_originale, original_language=lingua_originale,
        identifiers={"sbn": r.get("codiceIdentificativo")} if r.get("codiceIdentificativo") else {},
    )


def _sbn_get(percorso: str, params: dict):
    resp = _s()._get_with_retry(f"{SBN_URL}/{percorso}", params)
    if resp.status_code != 200:
        return resp.status_code, None
    return 200, resp.json()


def _sbn_cerca(params: dict, esito, completa_il_primo: bool = True) -> list:
    stato, dati = _sbn_get("search.json", {**params, "rows": 5})
    if stato != 200:
        _s()._stato_http(esito, "SBN", stato)
        return []
    brevi = [b for b in (dati or {}).get("briefRecords") or [] if isinstance(b, dict)][:5]
    fuori = []
    for i, breve in enumerate(brevi):
        completa = None
        if i == 0 and completa_il_primo and breve.get("codiceIdentificativo"):
            stato, completa = _sbn_get("full.json", {"bid": breve["codiceIdentificativo"]})
            if stato != 200:
                completa = None
        fuori.append(leggi_sbn(breve, completa))
    return fuori


def cerca_sbn(titolo: str, autore: str, esito=None) -> list:
    esito = _s()._esito_corrente(esito)
    try:
        params = {"title": titolo}
        if autore:
            params["author"] = autore
        return _sbn_cerca(params, esito)
    except Exception as exc:
        log_message("warning", "metadata", f"SBN search failed: {_s()._errore_breve(exc)}")
        esito.segna("SBN", "errore", "unreachable")
        return []


def cerca_sbn_isbn(isbn: str, esito=None) -> list:
    """Per ISBN nelle due forme: SBN cerca la stringa com'e'."""
    esito = _s()._esito_corrente(esito)
    try:
        for forma in _s()._le_due_forme(isbn):
            trovati = _sbn_cerca({"isbn": forma}, esito)
            if trovati:
                return trovati
        return []
    except Exception as exc:
        log_message("warning", "metadata", f"SBN ISBN search failed: {_s()._errore_breve(exc)}")
        esito.segna("SBN", "errore", "unreachable")
        return []


# ── MARC (MARC21 e UNIMARC) via SRU ──────────────────────────────────────

def _campi_marc(record) -> list:
    """[(tag, ind1, ind2, [(codice, testo)])] e i campi di controllo come
    (tag, None, None, testo)."""
    fuori = []
    for el in record.iter():
        nome = el.tag.rsplit("}", 1)[-1]
        if nome == "datafield":
            fuori.append((el.get("tag"), el.get("ind1"), el.get("ind2"),
                          [(s.get("code"), s.text or "") for s in el if s.tag.rsplit("}", 1)[-1] == "subfield"]))
        elif nome == "controlfield":
            fuori.append((el.get("tag"), None, None, el.text or ""))
    return fuori


def _records_sru(contenuto: bytes) -> list:
    radice = ET.fromstring(contenuto)
    return [el for el in radice.iter() if el.tag.rsplit("}", 1)[-1] == "record"
            and any(c.tag.rsplit("}", 1)[-1] in ("datafield", "controlfield") for c in el)]


def _sub(sotto, codice) -> Optional[str]:
    return next((t for c, t in sotto if c == codice and t), None)


def _subs(sotto, codice) -> list:
    return [t for c, t in sotto if c == codice and t]


def leggi_marc21(record, fonte: str) -> dict:
    """Un record MARC21 (LoC, DNB) come candidato."""
    campi = _campi_marc(record)
    per = lambda tag: [c for c in campi if c[0] == tag]  # noqa: E731
    isbn = _s()._isbn_preferito([(_sub(s, "a") or "").split(" ")[0] for _t, _a, _b, s in per("020")])
    titolo = sottotitolo = None
    for _t, _a, _b, sotto in per("245")[:1]:
        titolo, sottotitolo = _pulito(_sub(sotto, "a")), _pulito(_sub(sotto, "b"))
    autori = [nome_diritto(_sub(s, "a")) for _t, _a, _b, s in per("100")]
    contributori = []
    for _t, _a, _b, sotto in per("700"):
        codici = [c.strip().lower() for c in _subs(sotto, "4")]
        parole = " ".join(_subs(sotto, "e"))
        ruolo = next((c for c in codici if c in ("trl", "edt", "wpr", "aui", "aft", "ann", "ill")), None) \
            or ruolo_a_parole(parole)
        nome = nome_diritto(_sub(sotto, "a"))
        if nome and ruolo:
            contributori.append({"name": nome, "role": ruolo})
        elif nome and ("aut" in codici or not (codici or parole)):
            autori.append(nome)
    editore, anno = None, None
    for tag in ("264", "260"):
        for _t, _a, _b, sotto in per(tag):
            editore = editore or _pulito(_sub(sotto, "b"))
            anno = anno or _anno(_sub(sotto, "c"))
    collana = numero = None
    for _t, _a, _b, sotto in per("490")[:1]:
        collana, numero = _pulito(_sub(sotto, "a")), _pulito(_sub(sotto, "v"))
    lingua = lingua_originale = None
    for tag, _a, _b, testo in per("008"):
        if isinstance(testo, str) and len(testo) >= 38:
            lingua = testo[35:38].strip() or None
    for _t, _a, _b, sotto in per("041")[:1]:
        lingua = _sub(sotto, "a") or lingua
        lingua_originale = _sub(sotto, "h")
    titolo_originale = next((_pulito(_sub(s, "a")) for _t, _a, _b, s in per("240")), None)
    descrizione = next((_testo_lungo(_sub(s, "a")) for _t, _a, _b, s in per("520")), None)
    argomenti = [_pulito(_sub(s, "a")) for _t, _a, _b, s in per("650") if _sub(s, "a")]
    identificatori = {}
    if fonte == "Library of Congress":
        lccn = next((_pulito(_sub(s, "a")) for _t, _a, _b, s in per("010") if _sub(s, "a")), None)
        if lccn:
            identificatori["lccn"] = lccn.replace(" ", "")
    else:
        for tag, _a, _b, testo in per("001"):
            if isinstance(testo, str) and testo.strip():
                identificatori["dnb"] = testo.strip()
    return _candidato(fonte, title=titolo, subtitle=sottotitolo, authors=[a for a in autori if a],
                      contributors=contributori, isbn=isbn, publisher=editore, anno=anno,
                      language=_lingua_codice(lingua), collection=collana, collection_number=numero,
                      original_title=titolo_originale, original_language=_lingua_codice(lingua_originale),
                      description=descrizione, tags=[a for a in argomenti if a], identifiers=identificatori)


#: I ruoli di UNIMARC (codici numerici) nei codici MARC.
_RUOLI_UNIMARC = {"730": "trl", "340": "edt", "080": "aui", "075": "aft", "440": "ill", "210": "ann"}


def leggi_unimarc(record, fonte: str = "BnF") -> dict:
    """Un record UNIMARC (BnF) come candidato."""
    campi = _campi_marc(record)
    per = lambda tag: [c for c in campi if c[0] == tag]  # noqa: E731
    isbn = _s()._isbn_preferito([_sub(s, "a") for _t, _a, _b, s in per("010")])
    titolo = sottotitolo = None
    for _t, _a, _b, sotto in per("200")[:1]:
        titolo, sottotitolo = _pulito(_sub(sotto, "a")), _pulito(_sub(sotto, "e"))
    autori, contributori = [], []
    for tag in ("700", "701", "702"):
        for _t, _a, _b, sotto in per(tag):
            nome = _pulito(" ".join(x for x in (_sub(sotto, "b"), _sub(sotto, "a")) if x))
            codici = _subs(sotto, "4")
            ruolo = next((_RUOLI_UNIMARC[c] for c in codici if c in _RUOLI_UNIMARC), None)
            if not nome:
                continue
            if ruolo:
                contributori.append({"name": nome, "role": ruolo})
            elif tag in ("700", "701") and (not codici or "070" in codici):
                autori.append(nome)
    editore, anno = None, None
    for tag in ("214", "210"):
        for _t, _a, _b, sotto in per(tag):
            editore = editore or _pulito(_sub(sotto, "c"))
            anno = anno or _anno(_sub(sotto, "d"))
    collana = numero = None
    for _t, _a, _b, sotto in per("225")[:1]:
        collana, numero = _pulito(_sub(sotto, "a")), _pulito(_sub(sotto, "v"))
    lingua = lingua_originale = None
    for _t, _a, _b, sotto in per("101")[:1]:
        lingua, lingua_originale = _sub(sotto, "a"), _sub(sotto, "c")
    titolo_originale = next((_pulito(_sub(s, "a")) for _t, _a, _b, s in per("500")), None)
    if lingua_originale and lingua and lingua_originale == lingua:
        # Non e' una traduzione: il «titolo uniforme» e' il titolo stesso.
        lingua_originale = titolo_originale = None
    descrizione = next((_testo_lungo(_sub(s, "a")) for _t, _a, _b, s in per("330")), None)
    argomenti = [_pulito(_sub(s, "a")) for _t, _a, _b, s in per("606") if _sub(s, "a")]
    identificatori = {}
    for tag, _a, _b, testo in per("001"):
        if isinstance(testo, str) and testo.strip():
            identificatori["bnf"] = testo.strip()
    return _candidato(fonte, title=titolo, subtitle=sottotitolo, authors=autori, contributors=contributori,
                      isbn=isbn, publisher=editore, anno=anno, language=_lingua_codice(lingua),
                      collection=collana, collection_number=numero, original_title=titolo_originale,
                      original_language=_lingua_codice(lingua_originale), description=descrizione,
                      tags=[a for a in argomenti if a], identifiers=identificatori)


#: I codici bibliografici (ISO 639-2/B) che hanno una forma terminologica
#: diversa: Kolibre tiene quella dei libri (Calibre: «fra», «deu»).
_LINGUE_B_IN_T = {"fre": "fra", "ger": "deu", "chi": "zho", "cze": "ces", "dut": "nld", "gre": "ell",
                  "per": "fas", "rum": "ron", "slo": "slk", "wel": "cym", "arm": "hye", "baq": "eus",
                  "geo": "kat", "ice": "isl", "mac": "mkd", "may": "msa", "alb": "sqi", "bur": "mya",
                  "tib": "bod"}


def _lingua_codice(codice: Optional[str]) -> Optional[str]:
    codice = (codice or "").strip().lower()
    if not re.fullmatch(r"[a-z]{3}", codice) or codice in ("und", "mul", "zxx"):
        return None
    return _LINGUE_B_IN_T.get(codice, codice)


def _sru(fonte: str, url: str, query: str, schema: str, versione: str, leggi, esito) -> list:
    resp = _s()._get_with_retry(url, {"version": versione, "operation": "searchRetrieve", "query": query,
                                      "recordSchema": schema, "maximumRecords": 5})
    if resp.status_code != 200:
        _s()._stato_http(esito, fonte, resp.status_code)
        return []
    return [leggi(r, fonte) for r in _records_sru(resp.content)][:5]


def _virgolette(testo: str) -> str:
    """Un valore dentro una query CQL: senza virgolette ne' barre."""
    return '"' + re.sub(r'["\\]', " ", testo or "").strip()[:150] + '"'


_SRU = {
    "BnF": ("https://catalogue.bnf.fr/api/SRU", "unimarcxchange", "1.2", leggi_unimarc,
            lambda t, a: f"bib.title all {_virgolette(t)}" + (f" and bib.author all {_virgolette(a)}" if a else ""),
            lambda i: f"bib.isbn all {_virgolette(i)}"),
    "DNB": ("https://services.dnb.de/sru/dnb", "MARC21-xml", "1.1", leggi_marc21,
            lambda t, a: f"tit={_virgolette(t)}" + (f" and per={_virgolette(a)}" if a else ""),
            lambda i: f"dnb.num={_virgolette(i)}"),
    "Library of Congress": ("http://lx2.loc.gov:210/lcdb", "marcxml", "1.1", leggi_marc21,
                            lambda t, a: f"dc.title={_virgolette(t)}" + (f" and dc.creator={_virgolette(a)}" if a else ""),
                            lambda i: f"bath.isbn={_virgolette(i)}"),
}


def cerca_sru(fonte: str, titolo: str, autore: str, esito=None) -> list:
    esito = _s()._esito_corrente(esito)
    url, schema, versione, leggi, per_titolo, _per_isbn = _SRU[fonte]
    try:
        return _sru(fonte, url, per_titolo(titolo, autore), schema, versione, leggi, esito)
    except Exception as exc:
        log_message("warning", "metadata", f"{fonte} search failed: {_s()._errore_breve(exc)}")
        esito.segna(fonte, "errore", "unreachable")
        return []


def cerca_sru_isbn(fonte: str, isbn: str, esito=None) -> list:
    esito = _s()._esito_corrente(esito)
    url, schema, versione, leggi, _per_titolo, per_isbn = _SRU[fonte]
    try:
        for forma in _s()._le_due_forme(isbn):
            trovati = _sru(fonte, url, per_isbn(forma), schema, versione, leggi, esito)
            if trovati:
                return trovati
        return []
    except Exception as exc:
        log_message("warning", "metadata", f"{fonte} ISBN search failed: {_s()._errore_breve(exc)}")
        esito.segna(fonte, "errore", "unreachable")
        return []
