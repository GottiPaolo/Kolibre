"""
Scrivere i metadati di Kolibre dentro l'OPF di un EPUB, come li scrive
Calibre, senza toccare nient'altro del file.

**Perche' esiste** (30/11/2026, piano «metadati nel file EPUB», fase 2).
Quando in Kolibre si cambiano titolo, autori, serie, ... di un libro, il
file EPUB deve portare i metadati nuovi: un file scaricato dev'essere
«pulito», e Calibre o un lettore che lo aprono devono vedere quello che
vede Kolibre. Il formato e' quello di Calibre (ebooks/metadata/opf2.py per
EPUB2, opf3.py per EPUB3), controllato scrivendo gli stessi campi con
`ebook-meta` e guardando cosa esce.

Le regole sono decisioni prese:
  * si tocca SOLO il blocco `<metadata>` dell'OPF, e con una modifica sul
    testo, non rileggendo e riscrivendo tutto con ElementTree (che rinomina
    i prefissi, `dc:` diventa `ns0:`). Manifest, spine, guide e il resto
    del file restano byte per byte;
  * vale per le tre forme dell'OPF: namespace di base, elementi con il
    prefisso `opf:`, e prefisso dichiarato ma non usato (il libro 1302,
    vedi services/opf_xml.py);
  * non si toccano mai: l'identificatore del pacchetto (`unique-identifier`),
    gli identificatori uuid o calibre (e non se ne aggiunge nessuno: un file
    modificato deve sembrare un libro diverso, decisione M2), la copertina,
    `dc:rights`, la valutazione e le colonne personalizzate
    (`calibre:rating`, `calibre:user_metadata:*`, decisione M1);
  * degli autori si sostituiscono solo i `dc:creator` con ruolo `aut` (o
    senza ruolo): traduttori, curatori, illustratori restano;
  * un campo vuoto non cancella quello che c'e' nel file (M6): si scrivono
    solo i campi con un valore;
  * se il file dice gia' quello che si chiede (confrontando i valori letti,
    non i byte) il file non si riscrive;
  * gli EPUB firmati (`META-INF/signatures.xml`) o cifrati con qualcosa che
    non sia l'offuscamento dei font si saltano.

La riscrittura dello zip e' prudente: si scrive un file temporaneo nella
stessa cartella, lo si verifica (stessi elementi nello stesso ordine, tutti
identici tranne l'OPF, `mimetype` primo e non compresso, OPF leggibile,
identificatore intatto, impronta dei capitoli identica), si chiama
`before_replace` perche' il chiamante registri vecchie e nuove impronte, e
solo allora si mette al posto dell'originale con `os.replace`.
"""

import html
import os
import re
import tempfile
import threading
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from typing import Callable, Dict, List, Optional, Tuple

from ..istanti import giorno
from ..calibre.functions import author_to_author_sort, string_to_authors, title_sort as calibre_title_sort
from ..logging_utils import log_message
from . import isbn, koreader_hash
from .chapter_fingerprint import chapter_fingerprint
from . import opf_cover
from .opf_xml import OPF_URI, local_name, opf_element

DC_URI = "http://purl.org/dc/elements/1.1/"
_CONTAINER_NS = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}

# Gli algoritmi di «cifratura» che non sono DRM: l'offuscamento dei font
# dell'IDPF e quello di Adobe. Un EPUB che cifra solo i font si puo'
# riscrivere; qualunque altro algoritmo vuol dire contenuto protetto.
FONT_OBFUSCATION = {
    "http://www.idpf.org/2008/embedding",
    "http://ns.adobe.com/pdf/enc#RC",
}

# I campi che Kolibre gestisce, nell'ordine in cui si scrivono. Dalla tappa
# M7 del piano dei metadati (23/12/2026) anche quelli dell'edizione:
#   * `contributors`: traduttori, curatori... come `dc:contributor` col
#     ruolo MARC (in EPUB3 un <meta property="role" scheme="marc:relators">,
#     in EPUB2 `opf:role`). Mai `dc:creator`: per Calibre e per i lettori
#     `dc:creator` e' un autore;
#   * `subtitle`: in EPUB3 un secondo `dc:title` con `title-type` subtitle
#     (EPUB2 non ha un modo: non si scrive);
#   * nel file solo i campi che hanno un posto nei metadati nativi
#     dell'EPUB e si leggono giusti (decisioni 4 e 4 bis,
#     23/12/2026): titolo e lingua originali e prima pubblicazione restano
#     solo in Kolibre, niente meta `kolibre:`; e anche la collana, perche'
#     KOReader legge ogni `belongs-to-collection` come una serie (crengine,
#     epubfmt.cpp: il controllo di collection-type e' commentato). Un
#     `belongs-to-collection` che il file ha gia' resta com'e';
#   * `source_ids`: gli identificatori delle fonti dei metadati (sbn, bnf,
#     dnb, lccn, oclc, openlibrary, google, wikidata), come Calibre scrive i
#     suoi (`dc:identifier` col tipo). Si aggiungono e non si tolgono mai
#     (decisione 2b del 23/12/2026); quali sono lo decide chi chiama
#     (catalog/door_reads.py: solo quelli trovati dalle fonti di Kolibre).
FIELDS = ("title", "title_sort", "subtitle", "authors", "author_sort", "contributors", "tags", "series",
          "series_index", "publisher", "pubdate", "languages", "isbn",
          "source_ids", "description")

#: I ruoli dei contributori che Kolibre scrive e riconosce (services/book_edition.py, RUOLI).
CONTRIBUTOR_ROLES = ("trl", "edt", "wpr", "aui", "aft", "ann", "ill")
#: Gli identificatori delle fonti che si scrivono nel file.
SOURCE_ID_TYPES = ("sbn", "bnf", "dnb", "lccn", "oclc", "openlibrary", "google", "wikidata")
#: I campi che solo EPUB3 sa dire.
EPUB3_ONLY = frozenset({"subtitle"})

# I campi che si scrivono insieme: chi cambia uno riscrive il gruppo.
_GROUPS = (
    ("title", "title_sort"),
    ("authors", "author_sort"),
    ("tags",),
    ("series", "series_index"),
    ("publisher",),
    ("pubdate",),
    ("languages",),
    ("isbn",),
    ("description",),
    ("subtitle",),
    ("contributors",),
    ("source_ids",),
)

# Da ISO 639-2 (quello che Calibre tiene in metadata.db) a ISO 639-1
# (quello che Calibre scrive nell'OPF), per le lingue piu' comuni. Un codice
# che non sta qui si scrive cosi' com'e', come fa Calibre.
_ISO639_1 = {
    "afr": "af", "alb": "sq", "ara": "ar", "baq": "eu", "bul": "bg", "cat": "ca", "ces": "cs",
    "chi": "zh", "cym": "cy", "cze": "cs", "dan": "da", "deu": "de", "dut": "nl", "ell": "el",
    "eng": "en", "epo": "eo", "est": "et", "eus": "eu", "fas": "fa", "fin": "fi", "fra": "fr",
    "fre": "fr", "ger": "de", "gle": "ga", "glg": "gl", "gre": "el", "heb": "he", "hin": "hi",
    "hrv": "hr", "hun": "hu", "ice": "is", "ind": "id", "isl": "is", "ita": "it", "jpn": "ja",
    "kor": "ko", "lat": "la", "lav": "lv", "lit": "lt", "may": "ms", "msa": "ms", "nld": "nl",
    "nno": "nn", "nob": "nb", "nor": "no", "per": "fa", "pol": "pl", "por": "pt", "ron": "ro",
    "rum": "ro", "rus": "ru", "slk": "sk", "slo": "sk", "slv": "sl", "spa": "es", "sqi": "sq",
    "srp": "sr", "swe": "sv", "tha": "th", "tur": "tr", "ukr": "uk", "vie": "vi", "wel": "cy",
    "zho": "zh",
}

# ── Un lucchetto per file ────────────────────────────────────────────────
# Due scritture sullo stesso EPUB nello stesso momento leggerebbero lo
# stesso originale e l'ultima cancellerebbe la prima.
_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: str) -> threading.Lock:
    key = os.path.realpath(path)
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = _LOCKS[key] = threading.Lock()
        return lock


# ── Normalizzare i valori ────────────────────────────────────────────────
# Gli stessi passaggi valgono per il valore chiesto e per quello letto dal
# file: e' cosi' che «gia' uguale» si decide sui valori e non sui byte.

def _norm_text(value) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _norm_authors(value) -> Optional[Tuple[str, ...]]:
    if value is None:
        return None
    names = string_to_authors(value) if isinstance(value, str) else [str(a).strip() for a in value]
    names = tuple(n for n in names if n)
    return names or None


def _norm_tags(value) -> Optional[Tuple[str, ...]]:
    """I tag in Calibre sono un insieme: l'ordine non e' un cambiamento."""
    if value is None:
        return None
    items = [t.strip() for t in value.split(",")] if isinstance(value, str) else [str(t).strip() for t in value]
    seen = []
    for t in items:
        if t and t not in seen:
            seen.append(t)
    return tuple(sorted(seen)) or None


def _tags_in_order(value) -> List[str]:
    items = [t.strip() for t in value.split(",")] if isinstance(value, str) else [str(t).strip() for t in value]
    out = []
    for t in items:
        if t and t not in out:
            out.append(t)
    return out


def _norm_index(value) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _norm_language(code) -> Optional[str]:
    code = (_norm_text(code) or "").lower()
    if not code or code == "und":
        return None
    return _ISO639_1.get(code, code)


def _norm_languages(value) -> Optional[Tuple[str, ...]]:
    if value is None:
        return None
    items = [value] if isinstance(value, str) else list(value)
    out = []
    for item in items:
        code = _norm_language(item)
        if code and code not in out:
            out.append(code)
    return tuple(out) or None


def _norm_isbn(value) -> Optional[str]:
    text = _norm_text(value)
    if not text:
        return None
    text = re.sub(r"(?i)^(urn:)?isbn:", "", text)
    text = re.sub(r"[\s-]", "", text).upper()
    return text or None


def isbn_is_valid(value) -> bool:
    """
    Un ISBN-10 o ISBN-13 con la cifra di controllo giusta (A1-c,
    30/11/2026). Nelle schede ci sono ISBN di 14 cifre, o con la cifra di
    controllo sbagliata: scriverli nel file vorrebbe dire sostituire un ISBN
    forse buono con uno sicuramente rotto.
    """
    text = _norm_isbn(value)
    if not text:
        return False
    if re.fullmatch(r"\d{13}", text):
        if not text.startswith(("978", "979")):
            return False
        total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(text[:12]))
        return (10 - total % 10) % 10 == int(text[12])
    if re.fullmatch(r"\d{9}[\dX]", text):
        total = sum(int(c) * (10 - i) for i, c in enumerate(text[:9]))
        total += 10 if text[9] == "X" else int(text[9])
        return total % 11 == 0
    return False


#: Il fuso in cui Calibre ha scritto le date delle schede (A1-b). Calibre
#: salva un giorno come la mezzanotte LOCALE in UTC: il 1° gennaio 2008 in
#: Italia diventa «2007-12-31 23:00:00+00:00», e chi legge solo la data UTC
#: (KOReader, un altro programma) vede il 31 dicembre — l'anno sbagliato.
#: Sulle schede di una biblioteca vera (01/12/2026) le date vere stanno alle 22:00 e alle
#: 23:00 UTC: la mezzanotte di Roma d'estate e d'inverno.
LOCAL_TIMEZONE = os.environ.get("KOLIBRE_TIMEZONE", "Europe/Rome")


def _local_zone():
    try:
        return ZoneInfo(LOCAL_TIMEZONE)
    except Exception:
        return timezone.utc


def _norm_date(value):
    """
    Il GIORNO di una data (un `date`), o None (A1-b). Un istante col fuso si
    porta nel fuso locale (LOCAL_TIMEZONE) e se ne prende il giorno: cosi'
    «2007-12-31 23:00:00+00:00» della scheda e «2008-01-01» del file sono lo
    stesso giorno, e non si riscrive nessun file per un fuso. Un istante
    senza fuso vale UTC, come in metadata.db. Una data senza ora
    («2008», «2008-03», «2008-03-15») e' gia' un giorno e non si converte.
    La «data non definita» di Calibre (anno 101) vale None. Una stringa che
    non si capisce resta stringa, confrontata cosi' com'e'.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        return value if value.year > 101 else None
    else:
        text = str(value).strip()
        if not text:
            return None
        day = None
        if re.fullmatch(r"\d{4}", text):
            day = date(int(text), 1, 1)
        elif re.fullmatch(r"\d{4}-\d{2}", text):
            day = date(int(text[:4]), int(text[5:7]), 1)
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            try:
                day = date.fromisoformat(text)
            except ValueError:
                return text
        if day is not None:
            return day if day.year > 101 else None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00").replace(" ", "T", 1))
        except ValueError:
            return text
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if dt.year <= 101:
        return None
    try:
        return dt.astimezone(_local_zone()).date()
    except (OverflowError, ValueError):
        return dt.date()


#: A1-d (01/12/2026): un giorno di quest'anno che piu' di tante
#: schede della stessa biblioteca hanno come data di pubblicazione non e'
#: una data vera. Su una biblioteca vera: 110 libri della libreria il
#: 2026-07-12, 33 di un'altra biblioteca il 2026-09-28 — giorni di
#: un'importazione la cui data «Aggiunto» e' stata corretta dopo, quindi
#: la regola di A1-a non li riconosce.
FAKE_DATE_MIN_BOOKS = 20


def fake_pubdate_days(pubdates, now: Optional[datetime] = None) -> set:
    """I giorni finti di A1-d fra le date di pubblicazione di una
    biblioteca: di quest'anno (o dopo) e su piu' di FAKE_DATE_MIN_BOOKS
    schede."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    this_year = now.astimezone(_local_zone()).year
    counts: Dict[date, int] = {}
    for value in pubdates:
        day = _norm_date(value)
        if isinstance(day, date) and day.year >= this_year:
            counts[day] = counts.get(day, 0) + 1
    return {day for day, n in counts.items() if n > FAKE_DATE_MIN_BOOKS}


def catalog_pubdate(pubdate, timestamp, fake_days=()):
    """
    La data di pubblicazione della scheda se e' una data vera, altrimenti
    None (A1-a, 30/11/2026). Non e' vera quando e' lo stesso giorno
    dell'importazione (`books.timestamp`): Calibre, e chi importa come
    lui, mette la data d'importazione dove la data manca — sulle schede di
    una biblioteca vera succede a migliaia di libri, e nel file finirebbe un «pubblicato
    nel 2026» per un libro dell'Ottocento. Ne' quando e' la «data non
    definita» di Calibre (anno 101), che _norm_date gia' scarta. Ne' quando
    e' uno dei giorni finti della biblioteca (`fake_days`, A1-d). Con None
    il file tiene la data che ha (un campo vuoto non cancella mai, M6).
    """
    day = _norm_date(pubdate)
    if day is None:
        return None
    if isinstance(day, date) and (day == _norm_date(timestamp) or day in fake_days):
        return None
    return pubdate


def _isbn13(value) -> Optional[str]:
    """L'ISBN-13 di un ISBN valido (A1-f): un ISBN-10 diventa «978» + le
    sue prime nove cifre + la cifra di controllo nuova, come fa l'agenzia
    ISBN. Cosi' 8804620811 e 9788804620815 sono lo stesso libro."""
    if not isbn_is_valid(value):
        return None
    text = _norm_isbn(value)
    if len(text) == 13:
        return text
    return isbn.da_10_a_13(text)


def _language_base(code: str) -> str:
    """La lingua senza la regione (A1-e): «it-it» e «it_IT» valgono «it»."""
    return re.split(r"[-_]", code, maxsplit=1)[0]


def isbn_conflict(want_isbn, have_isbn) -> bool:
    """
    Vero se scheda e file hanno due ISBN validi e diversi (A1-g,
    01/12/2026): spesso la scheda ha l'edizione inglese, presa da un
    recupero di metadati, e il file quella italiana. In quel caso non si
    scrive niente e il libro finisce nella lista da guardare
    (align_libraries).
    """
    a, b = _isbn13(want_isbn), _isbn13(have_isbn)
    return bool(a and b and a != b)


#: I campi per cui le cautele del primo allineamento (A1-d seconda parte,
#: A1-g) non valgono quando a cambiarli e' stata una persona (A1-h,
#: 01/12/2026: «certo che anche se modifico a mano devo modificare l'EPUB»).
MANUAL_OVERRIDES = frozenset({"pubdate", "isbn"})


def _fields_to_write(want: dict, have: dict, now: datetime, forced=()) -> List[str]:
    """
    I campi da scrivere: quelli chiesti che il file dice in un altro modo.
    Oltre al confronto dei valori normalizzati valgono le regole
    del 01/12/2026 sull'allineamento:
      * A1-d: una data di quest'anno non si scrive sopra una data che il
        file ha gia' (le date di quest'anno nelle schede sono quasi sempre
        date d'importazione o di un recupero di metadati);
      * A1-e: le lingue non si scrivono se quelle chieste, senza regione,
        sono gia' tutte fra quelle del file;
      * A1-f: un ISBN-10 e il suo ISBN-13 sono lo stesso ISBN;
      * A1-g: due ISBN validi e diversi non si toccano (isbn_conflict);
      * A22: una data che non si sa leggere non si scrive, mai.
    Le cautele di A1-d e A1-g non valgono per i campi in `forced`: quelli
    che una persona ha appena cambiato (A1-h). A1-e e A1-f restano: dicono
    solo che due valori sono lo stesso valore.
    """
    out = []
    for f in FIELDS:
        if f not in want or want[f] == have.get(f):
            continue
        if f == "source_ids" and set(want[f]) <= set(have.get(f) or ()):
            # Gli identificatori delle fonti si aggiungono e non si tolgono
            # mai (decisione 2b, 23/12/2026): se il file li ha gia' tutti,
            # quelli in piu' che porta non lo rendono diverso.
            continue
        if f == "pubdate":
            # Una data che non si sa leggere (resta stringa in _norm_date)
            # non entra mai nel file, nemmeno a mano (A22, 01/12/2026): il
            # «999-12-31 23:10:04+00:00» di una scheda ha preso il posto del
            # «1000» giusto di un EPUB.
            if not isinstance(want[f], date):
                continue
            this_year = now.astimezone(_local_zone()).year
            if (f not in forced and isinstance(want[f], date) and want[f].year >= this_year
                    and have.get(f) is not None):
                continue
        elif f == "languages" and have.get(f):
            if {_language_base(c) for c in want[f]} <= {_language_base(c) for c in have[f]}:
                continue
        elif f == "isbn" and have.get(f):
            if _isbn13(want[f]) == _isbn13(have[f]):
                continue
            if f not in forced and isbn_conflict(want[f], have[f]):
                continue
        out.append(f)
    return out


def _format_date(day) -> str:
    """Il giorno si scrive senza ora (A1-b): «2008-01-01» non ha un fuso
    che lo possa spostare al giorno prima."""
    if isinstance(day, date):
        return giorno(day)
    return str(day)


def _normalise_request(metadata: dict) -> dict:
    """I campi chiesti, normalizzati; quelli vuoti non ci sono (M6)."""
    md = dict(metadata or {})
    languages = md.get("languages")
    if languages is None:
        languages = md.get("language")
    out = {
        "title": _norm_text(md.get("title")),
        "title_sort": _norm_text(md.get("title_sort")),
        "authors": _norm_authors(md.get("authors")),
        "author_sort": _norm_text(md.get("author_sort")),
        "tags": _norm_tags(md.get("tags")),
        "series": _norm_text(md.get("series")),
        "series_index": _norm_index(md.get("series_index")),
        "publisher": _norm_text(md.get("publisher")),
        "pubdate": _norm_date(md.get("pubdate")),
        "languages": _norm_languages(languages),
        # A1-c: un ISBN non valido non si scrive (il file tiene il suo).
        "isbn": _norm_isbn(md.get("isbn")) if isbn_is_valid(md.get("isbn")) else None,
        "description": _norm_text(md.get("description")),
    }
    # I campi dell'edizione (tappa M7).
    out["subtitle"] = _norm_text(md.get("subtitle"))
    contributori = tuple((" ".join(str(c.get("name") or "").split()), str(c.get("role") or "").lower())
                         for c in (md.get("contributors") or []) if isinstance(c, dict))
    out["contributors"] = tuple(c for c in contributori if c[0] and c[1] in CONTRIBUTOR_ROLES) or None
    ids = md.get("source_ids") or {}
    out["source_ids"] = tuple(sorted((t.lower(), " ".join(str(v).split())) for t, v in ids.items()
                                     if t and v and t.lower() in SOURCE_ID_TYPES)) or None
    if out["tags"] is not None:
        out["_tags_order"] = _tags_in_order(md.get("tags"))
    if out["series"] is None:
        # Un indice senza serie non ha senso da solo: si scrive con la serie.
        out["series_index"] = None
    return {k: v for k, v in out.items() if v is not None}


# ── Leggere il blocco <metadata> come testo ──────────────────────────────

_NAME = r"[A-Za-z_][\w.\-]*(?::[A-Za-z_][\w.\-]*)?"
_ATTR_RE = re.compile(r"""(""" + _NAME + r""")\s*=\s*("[^"]*"|'[^']*')""")
_START_TAG_RE = re.compile(r"<(" + _NAME + r")((?:\s+" + _NAME + r"""\s*=\s*(?:"[^"]*"|'[^']*'))*)\s*(/?)>""")
_XMLNS_RE = re.compile(r"""xmlns(?::([\w.\-]+))?\s*=\s*("[^"]*"|'[^']*')""")
_ID_RE = re.compile(r"""\bid\s*=\s*["']([^"']+)["']""")


class OpfLayoutError(Exception):
    """L'OPF ha una forma che il writer non sa toccare senza rischi."""


class _El:
    """Un figlio diretto di <metadata>, con dov'e' nel testo."""

    def __init__(self, qname, attrs, start, end, ws_start, inner):
        self.qname = qname
        self.attrs = attrs          # {nome qualificato: valore}
        self.start = start          # inizio del tag
        self.end = end              # fine dell'elemento
        self.ws_start = ws_start    # inizio degli spazi che lo precedono
        self.inner = inner          # il contenuto grezzo
        self.uri = None
        self.local = qname.split(":")[-1]
        self.attr_ns = {}           # {(uri, nome locale): valore}

    @property
    def text(self) -> str:
        raw = re.sub(r"<!\[CDATA\[(.*?)\]\]>", lambda m: html.escape(m.group(1), quote=False), self.inner, flags=re.S)
        raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
        raw = re.sub(r"<[^>]+>", "", raw)
        return html.unescape(raw).strip()

    def attr(self, name: str, uris=(None, OPF_URI)) -> Optional[str]:
        for uri in uris:
            if (uri, name) in self.attr_ns:
                return self.attr_ns[(uri, name)]
        return None

    @property
    def id(self) -> Optional[str]:
        return self.attr("id", (None,))


def _attrs(raw: str) -> Dict[str, str]:
    return {m.group(1): html.unescape(m.group(2)[1:-1]) for m in _ATTR_RE.finditer(raw or "")}


def _declarations(raw_attrs: str) -> Dict[str, str]:
    """Le dichiarazioni di namespace di un tag: {prefisso: uri}, '' per quello di base."""
    return {(m.group(1) or ""): html.unescape(m.group(2)[1:-1]) for m in _XMLNS_RE.finditer(raw_attrs or "")}


def _skip_special(text: str, pos: int) -> Optional[int]:
    """Se a `pos` comincia un commento, una CDATA o un'istruzione, dove finisce."""
    for opener, closer in (("<!--", "-->"), ("<![CDATA[", "]]>"), ("<?", "?>")):
        if text.startswith(opener, pos):
            end = text.find(closer, pos + len(opener))
            if end < 0:
                raise OpfLayoutError("unterminated comment, CDATA or processing instruction")
            return end + len(closer)
    return None


class _Block:
    """Il blocco <metadata> dell'OPF: dove sta, i suoi figli, i namespace."""

    def __init__(self, text: str):
        self.text = text
        pkg = _START_TAG_RE.match(text, self._first_tag(text, 0))
        if not pkg or pkg.group(1).split(":")[-1] != "package":
            raise OpfLayoutError("the OPF does not start with a package element")
        self.package_tag = pkg
        m = self._find_start(text, "metadata", pkg.end())
        if not m:
            raise OpfLayoutError("the OPF has no metadata element")
        if m.group(3):
            raise OpfLayoutError("the metadata element is empty (<metadata/>)")
        self.start_tag = m
        self.qname = m.group(1)
        self.prefix = self.qname[:-len("metadata")]  # 'opf:' o ''
        close = re.compile(r"</" + re.escape(self.qname) + r"\s*>")
        cm = close.search(text, m.end())
        if not cm:
            raise OpfLayoutError("the metadata element is not closed")
        self.inner_start, self.inner_end = m.end(), cm.start()
        self.close_start = cm.start()
        self.scope = {}
        self.scope.update(_declarations(pkg.group(2)))
        self.scope.update(_declarations(m.group(2)))
        self.children = self._children()

    @staticmethod
    def _first_tag(text: str, pos: int) -> int:
        while True:
            lt = text.find("<", pos)
            if lt < 0:
                raise OpfLayoutError("no element in the OPF")
            special = _skip_special(text, lt)
            if special is not None:
                pos = special
                continue
            if text.startswith("<!", lt):  # DOCTYPE
                pos = text.find(">", lt) + 1
                continue
            return lt

    @staticmethod
    def _find_start(text: str, local: str, pos: int):
        while True:
            lt = _Block._first_tag(text, pos)
            if text.startswith("</", lt):
                pos = lt + 2
                continue
            m = _START_TAG_RE.match(text, lt)
            if not m:
                raise OpfLayoutError(f"unreadable tag at offset {lt}")
            if m.group(1).split(":")[-1] == local:
                return m
            pos = m.end()

    def _resolve(self, qname: str, scope: Dict[str, str], is_attr: bool) -> Tuple[Optional[str], str]:
        if ":" in qname:
            prefix, local = qname.split(":", 1)
            return scope.get(prefix, "?" + prefix), local
        return (None if is_attr else scope.get("") or None), qname

    def _children(self) -> List[_El]:
        text, pos, end = self.text, self.inner_start, self.inner_end
        out = []
        while True:
            lt = text.find("<", pos, end)
            if lt < 0:
                break
            special = _skip_special(text, lt)
            if special is not None:
                pos = special
                continue
            if text.startswith("</", lt):
                raise OpfLayoutError(f"unexpected closing tag at offset {lt}")
            m = _START_TAG_RE.match(text, lt)
            if not m:
                raise OpfLayoutError(f"unreadable tag at offset {lt}")
            qname = m.group(1)
            if m.group(3):
                el_end, inner = m.end(), ""
            else:
                el_end, inner_end = self._matching_close(qname, m.end())
                inner = text[m.end():inner_end]
            ws = lt
            while ws > self.inner_start and text[ws - 1] in " \t\r\n":
                ws -= 1
            el = _El(qname, _attrs(m.group(2)), lt, el_end, ws, inner)
            scope = dict(self.scope)
            scope.update(_declarations(m.group(2)))
            el.uri, el.local = self._resolve(qname, scope, False)
            for name, value in el.attrs.items():
                if name == "xmlns" or name.startswith("xmlns:"):
                    continue
                el.attr_ns[self._resolve(name, scope, True)] = value
            out.append(el)
            pos = el_end
        return out

    def _matching_close(self, qname: str, pos: int) -> Tuple[int, int]:
        """Dove finisce l'elemento aperto `qname`: (fine, inizio del tag di chiusura)."""
        text, depth = self.text, 0
        open_re = re.compile(r"<" + re.escape(qname) + r"(?=[\s/>])")
        close_re = re.compile(r"</" + re.escape(qname) + r"\s*>")
        while True:
            lt = text.find("<", pos, self.inner_end)
            if lt < 0:
                raise OpfLayoutError(f"element {qname} is not closed")
            special = _skip_special(text, lt)
            if special is not None:
                pos = special
                continue
            cm = close_re.match(text, lt)
            if cm:
                if depth == 0:
                    return cm.end(), lt
                depth -= 1
                pos = cm.end()
                continue
            if open_re.match(text, lt):
                m = _START_TAG_RE.match(text, lt)
                if m and not m.group(3):
                    depth += 1
                pos = (m.end() if m else lt + 1)
                continue
            pos = lt + 1

    def prefix_for(self, uri: str) -> Optional[str]:
        for prefix, u in self.scope.items():
            if u == uri and prefix:
                return prefix
        return None


# ── Che cosa dice il file: i valori letti ────────────────────────────────

def _is_dc(el: _El, name: str) -> bool:
    return el.uri == DC_URI and el.local == name


def _is_meta(el: _El) -> bool:
    return el.local == "meta" and el.uri in (OPF_URI, None)


def _named_meta(el: _El, name: str) -> bool:
    return _is_meta(el) and el.attr("name", (None,)) == name


def _refines_map(children: List[_El]) -> Dict[str, List[_El]]:
    out: Dict[str, List[_El]] = {}
    for el in children:
        ref = el.attr("refines", (None,)) if _is_meta(el) else None
        if ref and ref.startswith("#"):
            out.setdefault(ref[1:], []).append(el)
    return out


def _refine(refines: Dict[str, List[_El]], el: _El, prop: str) -> Optional[str]:
    if not el.id:
        return None
    for meta in refines.get(el.id, []):
        if meta.attr("property", (None,)) == prop:
            return meta.text
    return None


class _Reading:
    """I valori che un lettore (Calibre) trova nel blocco, e quali elementi
    li portano: servono a confrontare e poi a sapere cosa togliere."""

    def __init__(self, block: _Block, epub3: bool, unique_id: Optional[str]):
        self.block = block
        self.epub3 = epub3
        self.unique_id = unique_id
        ch = block.children
        self.refines = _refines_map(ch)
        self.titles = [el for el in ch if _is_dc(el, "title")]
        self.main_title = None
        for el in self.titles:
            if _refine(self.refines, el, "title-type") == "main":
                self.main_title = el
                break
        if self.main_title is None and self.titles:
            self.main_title = self.titles[0]
        self.authors = [el for el in ch if _is_dc(el, "creator") and self._role(el) in (None, "aut")]
        self.subjects = [el for el in ch if _is_dc(el, "subject")]
        self.publishers = [el for el in ch if _is_dc(el, "publisher")]
        self.dates = [el for el in ch if _is_dc(el, "date") and (
            epub3 or (el.attr("event") or "publication").lower() == "publication")]
        self.languages = [el for el in ch if _is_dc(el, "language")]
        self.descriptions = [el for el in ch if _is_dc(el, "description")]
        self.isbns = [el for el in ch if _is_dc(el, "identifier") and self._is_isbn(el)
                      and not (unique_id and el.id == unique_id)]
        self.unique_isbn = [el for el in ch if _is_dc(el, "identifier") and self._is_isbn(el)
                            and unique_id and el.id == unique_id]
        self.title_sort_metas = [el for el in ch if _named_meta(el, "calibre:title_sort")]
        self.series_metas = [el for el in ch if _named_meta(el, "calibre:series")]
        self.series_index_metas = [el for el in ch if _named_meta(el, "calibre:series_index")]
        self.collections = [el for el in ch if _is_meta(el)
                            and el.attr("property", (None,)) == "belongs-to-collection"
                            and (_refine(self.refines, el, "collection-type") or "series") == "series"]
        self.modified = [el for el in ch if _is_meta(el) and el.attr("property", (None,)) == "dcterms:modified"
                         and not el.attr("refines", (None,))]
        # I campi dell'edizione (tappa M7).
        self.subtitles = [el for el in self.titles if el is not self.main_title
                          and _refine(self.refines, el, "title-type") == "subtitle"]
        self.contributors = [el for el in ch if (_is_dc(el, "contributor") or _is_dc(el, "creator"))
                             and self._role(el) in CONTRIBUTOR_ROLES]
        self.source_ids = [el for el in ch if _is_dc(el, "identifier") and self._source_id(el)
                           and not (unique_id and el.id == unique_id)]

    def _source_id(self, el: _El) -> Optional[Tuple[str, str]]:
        """(tipo, valore) di un identificatore di una fonte, o None."""
        scheme = (el.attr("scheme") or "").lower()
        testo = el.text.strip()
        if scheme in SOURCE_ID_TYPES:
            return scheme, testo
        m = re.match(r"^([A-Za-z]+):(.+)$", testo)
        if m and m.group(1).lower() in SOURCE_ID_TYPES:
            return m.group(1).lower(), m.group(2).strip()
        return None

    def _role(self, el: _El) -> Optional[str]:
        role = el.attr("role")
        if role is None:
            role = _refine(self.refines, el, "role")
        return role.strip().lower() if role else None

    @staticmethod
    def _is_isbn(el: _El) -> bool:
        scheme = (el.attr("scheme") or "").lower()
        return scheme == "isbn" or bool(re.match(r"(?i)^(urn:)?isbn:", el.text))

    def values(self) -> dict:
        v = {}
        v["title"] = _norm_text(self.main_title.text) if self.main_title is not None else None
        sort = _refine(self.refines, self.main_title, "file-as") if (self.epub3 and self.main_title is not None) else None
        if sort is None and self.title_sort_metas:
            sort = self.title_sort_metas[0].attr("content", (None,))
        v["title_sort"] = _norm_text(sort)
        v["authors"] = _norm_authors([el.text for el in self.authors]) if self.authors else None
        sorts = []
        for el in self.authors:
            fa = el.attr("file-as")
            if fa is None and self.epub3:
                fa = _refine(self.refines, el, "file-as")
            if fa:
                sorts.append(fa.strip())
        if sorts and " & " in sorts[0]:
            v["author_sort"] = sorts[0]
        else:
            v["author_sort"] = _norm_text(" & ".join(sorts))
        v["tags"] = _norm_tags([el.text for el in self.subjects]) if self.subjects else None
        series, index = None, None
        if self.epub3 and self.collections:
            series = self.collections[0].text
            index = _refine(self.refines, self.collections[0], "group-position")
        if series is None and self.series_metas:
            series = self.series_metas[0].attr("content", (None,))
            if self.series_index_metas:
                index = self.series_index_metas[0].attr("content", (None,))
        v["series"] = _norm_text(series)
        v["series_index"] = _norm_index(index) if v["series"] else None
        v["publisher"] = _norm_text(self.publishers[0].text) if self.publishers else None
        v["pubdate"] = _norm_date(self.dates[0].text) if self.dates else None
        v["languages"] = _norm_languages([el.text for el in self.languages]) if self.languages else None
        isbn_el = (self.isbns or self.unique_isbn or [None])[0]
        v["isbn"] = _norm_isbn(isbn_el.text) if isbn_el is not None else None
        v["description"] = _norm_text(self.descriptions[0].text) if self.descriptions else None
        # I campi dell'edizione (tappa M7).
        v["subtitle"] = _norm_text(self.subtitles[0].text) if self.subtitles else None
        v["contributors"] = tuple((_norm_text(el.text), self._role(el)) for el in self.contributors) or None
        v["source_ids"] = tuple(sorted(self._source_id(el) for el in self.source_ids)) or None
        return v


# ── Scrivere ─────────────────────────────────────────────────────────────

def _esc_text(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _esc_attr(s: str) -> str:
    return _esc_text(s).replace('"', "&quot;")


def _fmt_index(x: float) -> str:
    return str(float(x))


class _Editor:
    """Le sostituzioni da fare nel blocco, raccolte e poi applicate insieme."""

    def __init__(self, block: _Block, reading: _Reading, epub3: bool):
        self.block = block
        self.reading = reading
        self.epub3 = epub3
        self.removed: Dict[int, List[str]] = {}   # posizione del figlio -> nuovi elementi al suo posto
        self.appended: List[str] = []
        self.new_decls: Dict[str, str] = {}
        self.index_of = {id(el): i for i, el in enumerate(block.children)}
        self.taken_ids = set()
        self.meta = block.prefix + "meta"

    # I prefissi: si usano quelli che il file dichiara gia'; se manca, si
    # dichiara sul tag <metadata>, dentro il blocco.
    def ns_prefix(self, uri: str, wanted: str) -> str:
        p = self.block.prefix_for(uri)
        if p:
            return p
        for p, u in self.new_decls.items():
            if u == uri:
                return p
        p = wanted
        while p in self.block.scope or p in self.new_decls:
            p += "x"
        self.new_decls[p] = uri
        return p

    def dc(self, name: str, text: str, attrs: str = "") -> str:
        p = self.ns_prefix(DC_URI, "dc")
        return f"<{p}:{name}{attrs}>{_esc_text(text)}</{p}:{name}>"

    def opf_attr(self, name: str) -> str:
        return f"{self.ns_prefix(OPF_URI, 'opf')}:{name}"

    def name_meta(self, name: str, content: str) -> str:
        return f'<{self.meta} name="{_esc_attr(name)}" content="{_esc_attr(content)}"/>'

    def prop_meta(self, prop: str, text: str, refines: Optional[str] = None, extra: str = "") -> str:
        ref = f' refines="#{_esc_attr(refines)}"' if refines else ""
        return f'<{self.meta}{ref} property="{prop}"{extra}>{_esc_text(text)}</{self.meta}>'

    def new_id(self, base: str) -> str:
        n, candidate = 1, base
        while candidate in self.taken_ids:
            n += 1
            candidate = f"{base}-{n}"
        self.taken_ids.add(candidate)
        return candidate

    def replace(self, old: List[_El], new_dc: List[str], new_meta: List[str] = ()) -> None:
        """
        Toglie gli elementi `old` (e i <meta refines> che li descrivono) e
        mette i nuovi: gli elementi dc al posto del primo elemento dc tolto,
        i meta al posto del primo meta tolto; senza un posto, in fondo.
        """
        old = list(old)
        for el in list(old):
            if el.id:
                old.extend(m for m in self.reading.refines.get(el.id, []) if m not in old)
        dc_anchor = next((el for el in old if not _is_meta(el)), None)
        meta_anchor = next((el for el in old if _is_meta(el)), None)
        for el in old:
            self.removed.setdefault(self.index_of[id(el)], [])
        for anchor, items in ((dc_anchor, list(new_dc)), (meta_anchor, list(new_meta))):
            if not items:
                continue
            if anchor is None:
                self.appended.extend(items)
            else:
                self.removed[self.index_of[id(anchor)]].extend(items)

    def render(self) -> str:
        block, text = self.block, self.block.text
        children = block.children
        default_ws = text[children[0].ws_start:children[0].start] if children else ""
        out = [text[:block.start_tag.start()]]
        tag = block.start_tag.group(0)
        if self.new_decls:
            decls = "".join(f' xmlns:{p}="{_esc_attr(u)}"' for p, u in sorted(self.new_decls.items()))
            close = "/>" if tag.endswith("/>") else ">"
            tag = tag[:-len(close)].rstrip() + decls + close
        out.append(tag)
        pos = block.inner_start
        for i, el in enumerate(children):
            if i not in self.removed:
                continue
            out.append(text[pos:el.ws_start])
            ws = text[el.ws_start:el.start]
            out.extend(ws + item for item in self.removed[i])
            pos = el.end
        last_end = children[-1].end if children else block.inner_start
        if pos > last_end:
            last_end = pos
        out.append(text[pos:last_end])
        out.extend(default_ws + item for item in self.appended)
        out.append(text[last_end:])
        return "".join(out)


def _per_author_sorts(authors: Tuple[str, ...], author_sort: Optional[str]) -> List[Optional[str]]:
    """
    L'ordinamento di ogni autore, per i `file-as` dell'EPUB3. Se quello del
    libro non si divide in un pezzo per autore (in Calibre si puo' scrivere
    a mano qualunque cosa), va tutto sul primo autore, come in EPUB2: e' cio'
    che Calibre rilegge come ordinamento del libro.
    """
    if author_sort:
        parts = [p.strip() for p in author_sort.split(" & ")]
        if len(parts) == len(authors) and all(parts):
            return parts
        return [author_sort] + [None] * (len(authors) - 1)
    return [author_to_author_sort(a) for a in authors]


def _plan(block: _Block, reading: _Reading, epub3: bool, want: dict, now: datetime,
          forced=()) -> Tuple[str, List[str]]:
    """Il testo nuovo dell'OPF e i campi cambiati (vuoto: niente da fare)."""
    if not epub3:
        # Il sottotitolo EPUB2 non lo sa dire: chiederlo farebbe riscrivere
        # il file a ogni giro, senza cambiare niente.
        want = {k: v for k, v in want.items() if k not in EPUB3_ONLY}
    have = reading.values()
    changed = _fields_to_write(want, have, now, forced)
    if not changed:
        return block.text, []
    ed = _Editor(block, reading, epub3)
    # Gli id gia' presenti nel file restano occupati, tranne quelli degli
    # elementi che si tolgono: cosi' una seconda riscrittura riusa gli stessi.
    ed.taken_ids = set(_ID_RE.findall(block.text))
    group_of = {f: g for g in _GROUPS for f in g}
    groups = []
    for f in changed:
        if group_of[f] not in groups:
            groups.append(group_of[f])

    for g in groups:
        if g == ("title", "title_sort"):
            title = want.get("title") or have["title"]
            sort = want.get("title_sort")
            if sort is None:
                sort = have["title_sort"] if title == have["title"] else (calibre_title_sort(title) if title else None)
            old = [reading.main_title] if reading.main_title is not None else []
            old_ids = {el.id for el in old if el.id}
            ed.taken_ids -= old_ids
            old += reading.title_sort_metas
            if not title:
                continue
            if epub3:
                tid = ed.new_id("kolibre-title")
                dcs = [ed.dc("title", title, f' id="{tid}"')]
                metas = ([ed.prop_meta("file-as", sort, refines=tid), ed.name_meta("calibre:title_sort", sort)]
                         if sort else [])
            else:
                dcs = [ed.dc("title", title)]
                metas = [ed.name_meta("calibre:title_sort", sort)] if sort else []
            ed.replace(old, dcs, metas)
        elif g == ("authors", "author_sort"):
            authors = want.get("authors") or have["authors"]
            if not authors:
                continue
            sort = want.get("author_sort")
            if sort is None and authors == have["authors"]:
                sort = have["author_sort"]
            sorts = _per_author_sorts(authors, sort)
            book_sort = sort or " & ".join(s for s in sorts if s)
            ed.taken_ids -= {el.id for el in reading.authors if el.id}
            dcs, metas = [], []
            for i, name in enumerate(authors):
                if epub3:
                    aid = ed.new_id(f"kolibre-aut-{i + 1}")
                    dcs.append(ed.dc("creator", name, f' id="{aid}"'))
                    metas.append(ed.prop_meta("role", "aut", refines=aid, extra=' scheme="marc:relators"'))
                    if sorts[i]:
                        metas.append(ed.prop_meta("file-as", sorts[i], refines=aid))
                else:
                    attrs = f' {ed.opf_attr("role")}="aut"'
                    if i == 0:
                        # Come Calibre: l'ordinamento di tutto il libro sul primo autore.
                        attrs += f' {ed.opf_attr("file-as")}="{_esc_attr(book_sort)}"'
                    dcs.append(ed.dc("creator", name, attrs))
            # In EPUB3 i meta dei ruoli seguono i creator, come in Calibre.
            ed.replace(reading.authors, dcs + metas if epub3 else dcs)
        elif g == ("tags",):
            ed.replace(reading.subjects, [ed.dc("subject", t) for t in want["_tags_order"]])
        elif g == ("series", "series_index"):
            series = want.get("series")
            if not series:
                continue
            index = want.get("series_index")
            if index is None:
                index = have["series_index"] if (series == have["series"] and have["series_index"] is not None) else 1.0
            old = reading.series_metas + reading.series_index_metas
            metas = [ed.name_meta("calibre:series", series), ed.name_meta("calibre:series_index", _fmt_index(index))]
            if epub3:
                ed.taken_ids -= {el.id for el in reading.collections if el.id}
                old += reading.collections
                cid = ed.new_id("kolibre-series")
                metas += [
                    f'<{ed.meta} property="belongs-to-collection" id="{cid}">{_esc_text(series)}</{ed.meta}>',
                    ed.prop_meta("collection-type", "series", refines=cid),
                    ed.prop_meta("group-position", _fmt_index(index), refines=cid),
                ]
            ed.replace(old, [], metas)
        elif g == ("publisher",):
            ed.replace(reading.publishers, [ed.dc("publisher", want["publisher"])])
        elif g == ("pubdate",):
            ed.replace(reading.dates, [ed.dc("date", _format_date(want["pubdate"]))])
        elif g == ("languages",):
            ed.replace(reading.languages, [ed.dc("language", code) for code in want["languages"]])
        elif g == ("isbn",):
            value = want["isbn"]
            if epub3:
                new = ed.dc("identifier", f"urn:isbn:{value}")
            else:
                new = ed.dc("identifier", value, f' {ed.opf_attr("scheme")}="ISBN"')
            ed.replace(reading.isbns, [new])
        elif g == ("description",):
            ed.replace(reading.descriptions, [ed.dc("description", want["description"])])
        elif g == ("subtitle",):
            ed.taken_ids -= {el.id for el in reading.subtitles if el.id}
            sid = ed.new_id("kolibre-subtitle")
            ed.replace(reading.subtitles, [ed.dc("title", want["subtitle"], f' id="{sid}"')],
                       [ed.prop_meta("title-type", "subtitle", refines=sid)])
        elif g == ("contributors",):
            ed.taken_ids -= {el.id for el in reading.contributors if el.id}
            dcs, metas = [], []
            for i, (name, role) in enumerate(want["contributors"]):
                if epub3:
                    cid = ed.new_id(f"kolibre-{role}-{i + 1}")
                    dcs.append(ed.dc("contributor", name, f' id="{cid}"'))
                    metas.append(ed.prop_meta("role", role, refines=cid, extra=' scheme="marc:relators"'))
                else:
                    dcs.append(ed.dc("contributor", name, f' {ed.opf_attr("role")}="{role}"'))
            ed.replace(reading.contributors, dcs + metas if epub3 else dcs)
        elif g == ("source_ids",):
            # Solo quelli che mancano, in fondo: quelli che il file ha
            # restano dove sono (decisione 2b, 23/12/2026).
            gia = set(have.get("source_ids") or ())
            nuovi = []
            for tipo, valore in want["source_ids"]:
                if (tipo, valore) in gia:
                    continue
                if epub3:
                    nuovi.append(ed.dc("identifier", f"{tipo}:{valore}"))
                else:
                    nuovi.append(ed.dc("identifier", valore, f' {ed.opf_attr("scheme")}="{tipo.upper()}"'))
            ed.replace([], nuovi)

    if epub3:
        # dcterms:modified si aggiorna solo quando qualcosa cambia davvero.
        stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        new = ed.prop_meta("dcterms:modified", stamp)
        if reading.modified:
            el = reading.modified[0]
            ed.removed.setdefault(ed.index_of[id(el)], []).append(
                block.text[el.start:el.end].replace(el.inner, _esc_text(stamp), 1) if el.inner else new)
        else:
            ed.appended.append(new)
    return ed.render(), changed


# ── L'OPF dentro lo zip ──────────────────────────────────────────────────

def _opf_path(z: zipfile.ZipFile) -> str:
    root = ET.fromstring(z.read("META-INF/container.xml"))
    return root.find(".//c:rootfile", _CONTAINER_NS).attrib["full-path"]


def protection(z: zipfile.ZipFile) -> Optional[str]:
    """
    Perche' un EPUB non si puo' riscrivere, o None. Firmato: qualunque
    byte cambiato rompe la firma. Cifrato: il contenuto protetto non si
    tocca. L'offuscamento dei soli font non e' una protezione del testo.
    """
    names = set(z.namelist())
    if "META-INF/signatures.xml" in names:
        return "signed EPUB (META-INF/signatures.xml)"
    if "META-INF/encryption.xml" in names:
        try:
            root = ET.fromstring(z.read("META-INF/encryption.xml"))
        except ET.ParseError:
            return "unreadable META-INF/encryption.xml"
        algorithms = {el.attrib.get("Algorithm", "") for el in root.iter() if local_name(el.tag) == "EncryptionMethod"}
        other = algorithms - FONT_OBFUSCATION
        if other:
            return f"encrypted EPUB ({', '.join(sorted(other))})"
    return None


def _decode(raw: bytes) -> Tuple[str, bytes]:
    """Il testo dell'OPF e il BOM da rimettere. Solo UTF-8."""
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    m = re.match(rb"""<\?xml[^>]*encoding\s*=\s*["']([\w.\-]+)["']""", raw[len(bom):])
    if m and m.group(1).lower().replace(b"_", b"-") not in (b"utf-8", b"utf8"):
        raise OpfLayoutError(f"OPF encoding {m.group(1).decode('ascii', 'replace')} is not supported")
    return raw[len(bom):].decode("utf-8"), bom


def _package_info(text: str) -> Tuple[bool, Optional[str], Optional[str]]:
    """(e' EPUB3, id dell'identificatore del pacchetto, suo valore)."""
    root = ET.fromstring(text.encode("utf-8"))
    epub3 = (root.attrib.get("version") or "").strip().startswith("3")
    uid = root.attrib.get("unique-identifier")
    value = None
    if uid:
        meta = opf_element(root, "metadata")
        if meta is not None:
            for el in meta.iter():
                if el.attrib.get("id") == uid:
                    value = (el.text or "").strip()
                    break
    return epub3, uid, value


def _check_opf(old_text: str, new_text: str, block: _Block, want: dict, uid, uid_value,
               manifest_item: Optional[str] = None) -> Optional[str]:
    """Il nuovo OPF, prima di metterlo nello zip. None se va bene.
    `manifest_item`: l'item della copertina aggiunta (tappa M7b), l'unica
    cosa che puo' cambiare dopo <metadata>, alla fine del manifest."""
    if new_text[:block.start_tag.start()] != old_text[:block.start_tag.start()]:
        return "the OPF changed before <metadata>"
    coda = old_text[block.close_start:]
    if manifest_item is not None:
        chiusura = opf_cover.chiusura_del_manifest(coda)
        if chiusura is None:
            return "the OPF has no closed manifest"
        coda = coda[:chiusura.start()] + manifest_item + coda[chiusura.start():]
    if new_text[len(new_text) - len(coda):] != coda:
        return "the OPF changed after <metadata>"
    try:
        epub3, new_uid, new_value = _package_info(new_text)
    except ET.ParseError as e:
        return f"the new OPF is not well-formed XML: {e}"
    if (new_uid, new_value) != (uid, uid_value):
        return "the package unique-identifier changed"
    try:
        got = _Reading(_Block(new_text), epub3, new_uid).values()
    except OpfLayoutError as e:
        return f"the new OPF cannot be read back: {e}"
    # Gli identificatori delle fonti si aggiungono a quelli del file (2b):
    # riletti devono contenere quelli chiesti, non essere solo quelli.
    wrong = [f for f in FIELDS if f in want and got.get(f) != want[f]
             and not (f == "source_ids" and set(want[f]) <= set(got.get(f) or ()))]
    if wrong:
        return f"the new OPF does not read back as written ({', '.join(wrong)})"
    return None


# ── Lo zip ───────────────────────────────────────────────────────────────

def _expected_order(infos: List[zipfile.ZipInfo]) -> List[str]:
    names = [i.filename for i in infos]
    if "mimetype" in names:
        names.remove("mimetype")
        names.insert(0, "mimetype")
    return names


def _rewrite_zip(src: str, dst: str, replacements: Dict[str, bytes],
                 additions: Optional[Dict[str, bytes]] = None) -> None:
    """
    Copia `src` in `dst` entrata per entrata: `mimetype` per primo, non
    compresso e senza campo extra; tutte le altre nello stesso ordine, con lo
    stesso nome, la stessa data, la stessa compressione e lo stesso
    contenuto, tranne quelle in `replacements`. `additions` (la copertina
    aggiunta, tappa M7b) va in fondo, compressa, con la data dell'OPF.
    """
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w") as zout:
        infos = zin.infolist()
        by_name = {i.filename: i for i in infos}
        for name in _expected_order(infos):
            info = by_name[name]
            data = replacements.get(name)
            if data is None:
                data = zin.read(info)
            new = zipfile.ZipInfo(name, date_time=info.date_time)
            new.compress_type = zipfile.ZIP_STORED if name == "mimetype" else info.compress_type
            new.external_attr = info.external_attr
            new.internal_attr = info.internal_attr
            new.create_system = info.create_system
            new.comment = info.comment
            zout.writestr(new, data)
        data_di_riferimento = (infos[-1].date_time if infos else (1980, 1, 1, 0, 0, 0))
        for name, data in (additions or {}).items():
            new = zipfile.ZipInfo(name, date_time=data_di_riferimento)
            new.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(new, data)
        zout.comment = zin.comment


def _verify_zip(src: str, tmp: str, opf_name: str, old_fingerprint: str,
                cover: Optional[dict] = None) -> Optional[str]:
    """Il file temporaneo, prima di metterlo al posto dell'originale. None se va bene.

    `cover` (tappa M7b): la copertina del piano. Cambia SOLO la sua voce
    (`sostituisci`), o si aggiunge SOLO lei, in fondo (`aggiungi`); ogni
    altra voce resta identica, e i suoi byte devono essere quelli del piano.
    """
    sostituita = cover["entry"] if cover and cover["action"] == "replace" else None
    aggiunte = [cover["entry"]] if cover and cover["action"] == "add" else []
    try:
        with zipfile.ZipFile(src, "r") as a, zipfile.ZipFile(tmp, "r") as b:
            old_infos = a.infolist()
            new_infos = b.infolist()
            if [i.filename for i in new_infos] != _expected_order(old_infos) + aggiunte:
                return "entry names or order differ"
            if not new_infos or new_infos[0].filename != "mimetype":
                return "mimetype is not the first entry"
            first = new_infos[0]
            if first.compress_type != zipfile.ZIP_STORED or first.extra:
                return "mimetype is compressed or has an extra field"
            old_by_name = {i.filename: i for i in old_infos}
            for info in new_infos:
                if info.filename in (opf_name, sostituita) or info.filename in aggiunte:
                    continue
                old = old_by_name[info.filename]
                if (info.CRC, info.file_size) != (old.CRC, old.file_size):
                    return f"entry {info.filename} changed"
            bad = b.testzip()
            if bad:
                return f"entry {bad} fails its CRC check"
            ET.fromstring(b.read(opf_name))
            if cover and cover["action"] in ("replace", "add"):
                text, _bom = _decode(b.read(opf_name))
                trovata = opf_cover.trova(text, opf_name)
                if trovata.get("entry") != cover["entry"] or b.read(cover["entry"]) != cover["data"]:
                    return "the new cover does not read back as written"
    except Exception as e:
        return f"the new file cannot be read: {e}"
    if chapter_fingerprint(tmp) != old_fingerprint:
        return "the chapter fingerprint changed"
    return None


def file_info(path: str) -> dict:
    """Quello che il chiamante registra di un file: impronta parziale di
    KOReader, impronta dei capitoli, dimensione."""
    return {
        "partial_md5": koreader_hash.partial_md5(path),
        "chapter_fingerprint": chapter_fingerprint(path),
        "size": os.path.getsize(path),
    }


def _result(status: str, changed=(), reason=None, old=None, new=None) -> dict:
    return {"status": status, "changed": list(changed), "reason": reason, "old": old, "new": new}


def write_metadata(epub_path: str, metadata: dict, *,
                   before_replace: Optional[Callable[[dict, dict], None]] = None,
                   now: Optional[datetime] = None, forced=()) -> dict:
    """
    Scrive `metadata` nell'OPF di `epub_path`.

    `forced`: i campi che una persona ha appena cambiato; per loro non
    valgono le cautele del primo allineamento (A1-h, vedi _fields_to_write).

    `metadata` usa le chiavi di FIELDS (`languages` accetta anche
    `language`, una stringa sola; `authors` una lista o la stringa di
    Calibre «A & B»; `tags` una lista). Le chiavi assenti o vuote non si
    toccano. `cover_path` (tappa M7b, solo per i libri con la casella
    accesa): la copertina di Kolibre, da scrivere anche nel file (vedi
    services/opf_cover.py); fra i campi cambiati si chiama `cover`, e
    `cover_note` dice se la conversione di formato ha perso qualcosa o
    perche' la copertina si e' saltata.

    `before_replace(old_info, new_info)`, se c'e', si chiama quando il file
    nuovo e' pronto e verificato ma l'originale e' ancora al suo posto: e' il
    momento di registrare le due impronte. Se solleva un'eccezione il file
    non si sostituisce. `now` serve alle prove (dcterms:modified).

    Torna `{"status", "changed", "reason", "old", "new"}`, con `status`:
      * "written"   — riscritto; `changed` dice i campi, `old`/`new` le info
                      (partial_md5, chapter_fingerprint, size);
      * "unchanged" — il file diceva gia' tutto: nessuna scrittura;
      * "skipped"   — non si puo' riscrivere (firmato, cifrato, forma
                      dell'OPF non sicura); `reason` dice perche';
      * "failed"    — qualcosa e' andato storto; l'originale e' intatto.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    want = _normalise_request(metadata)
    sorgente = _cover_source(metadata.get("cover_path"))
    with _lock_for(epub_path):
        try:
            with zipfile.ZipFile(epub_path, "r") as z:
                why = protection(z)
                if why:
                    return _result("skipped", reason=why)
                opf_name = _opf_path(z)
                raw = z.read(opf_name)
        except Exception as e:
            return _result("failed", reason=f"not a readable EPUB: {e}")

        try:
            text, bom = _decode(raw)
            epub3, uid, uid_value = _package_info(text)
            block = _Block(text)
            if any(el.local in ("dc-metadata", "x-metadata") for el in block.children):
                raise OpfLayoutError("legacy OEB 1.x metadata layout (dc-metadata)")
            reading = _Reading(block, epub3, uid)
            new_text, changed = _plan(block, reading, epub3, want, now, forced)
        except (OpfLayoutError, UnicodeDecodeError, ET.ParseError) as e:
            return _result("skipped", reason=f"OPF not safe to edit: {e}")
        except Exception as e:
            log_message("warning", "metadata", f"Metadata not written to '{epub_path}': {e}")
            return _result("failed", reason=str(e))

        copertina, nota = _cover_plan(epub_path, text, opf_name, epub3, block, sorgente)
        if copertina is not None:
            changed = list(changed) + ["cover"]
            if copertina["action"] == "add":
                new_text = _with_new_cover(new_text, copertina)
        if not changed:
            return _with_note(_result("unchanged"), nota)

        problem = _check_opf(text, new_text, block, {f: want[f] for f in changed if f in want}, uid, uid_value,
                             manifest_item=copertina["item"] if copertina and copertina["action"] == "add"
                             else None)
        if problem:
            log_message("warning", "metadata", f"Metadata not written to '{epub_path}': {problem}")
            return _result("failed", changed, reason=problem)

        old_fingerprint = chapter_fingerprint(epub_path)
        if old_fingerprint is None:
            return _result("failed", changed, reason="the chapter fingerprint of the original cannot be computed")

        folder = os.path.dirname(os.path.abspath(epub_path))
        fd, tmp = tempfile.mkstemp(prefix=".kolibre-", suffix=".epub.tmp", dir=folder)
        os.close(fd)
        try:
            sostituzioni = {opf_name: bom + new_text.encode("utf-8")}
            aggiunte = {}
            if copertina is not None:
                (sostituzioni if copertina["action"] == "replace" else aggiunte)[copertina["entry"]] = copertina["data"]
            _rewrite_zip(epub_path, tmp, sostituzioni, aggiunte)
            problem = _verify_zip(epub_path, tmp, opf_name, old_fingerprint, cover=copertina)
            if problem:
                log_message("warning", "metadata", f"Metadata not written to '{epub_path}': {problem}")
                os.remove(tmp)
                return _result("failed", changed, reason=problem)
            old_info, new_info = file_info(epub_path), file_info(tmp)
            if before_replace is not None:
                before_replace(old_info, new_info)
            try:
                os.chmod(tmp, os.stat(epub_path).st_mode & 0o7777)
            except OSError:
                pass
            os.replace(tmp, epub_path)
        except Exception as e:
            if os.path.exists(tmp):
                os.remove(tmp)
            log_message("warning", "metadata", f"Metadata not written to '{epub_path}': {e}")
            return _result("failed", changed, reason=str(e))
        return _with_note(_result("written", changed, old=old_info, new=new_info), nota)


def _cover_source(path) -> Optional[bytes]:
    """I byte della copertina di Kolibre, o None (niente casella, o niente file)."""
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            return f.read() or None
    except OSError:
        return None


def _cover_plan(epub_path: str, text: str, opf_name: str, epub3: bool, block: "_Block",
                sorgente: Optional[bytes]) -> Tuple[Optional[dict], Optional[str]]:
    """(il piano della copertina da scrivere, o None; la nota per chi chiama)."""
    if sorgente is None:
        return None, None
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            nomi = set(z.namelist())
            piano = opf_cover.piano(text, opf_name, nomi, z.read, sorgente, epub3, block.prefix)
    except Exception as e:
        piano = {"action": "skip", "reason": f"the cover could not be planned ({type(e).__name__})"}
    if piano["action"] == "skip":
        # Niente nome del file nel registro (spesso porta il titolo): il numero
        # del libro lo scrive l'allineatore, con questa nota (cover_note).
        return None, piano["reason"]
    if piano["action"] == "same":
        return None, None
    return piano, piano.get("note")


def _with_new_cover(new_text: str, copertina: dict) -> str:
    """L'OPF con la copertina aggiunta: il meta in fondo ai metadati, l'item
    in fondo al manifest. Niente altro cambia."""
    blocco = _Block(new_text)
    rientro = _indent_before(new_text, blocco.close_start)
    new_text = new_text[:blocco.close_start] + "  " + copertina["meta"] + "\n" + rientro + new_text[blocco.close_start:]
    chiusura = opf_cover.chiusura_del_manifest(new_text[_Block(new_text).close_start:])
    punto = _Block(new_text).close_start + chiusura.start()
    return new_text[:punto] + copertina["item"] + new_text[punto:]


def _indent_before(text: str, pos: int) -> str:
    inizio = text.rfind("\n", 0, pos) + 1
    rientro = text[inizio:pos]
    return rientro if not rientro.strip() else ""


def _with_note(result: dict, nota: Optional[str]) -> dict:
    if nota:
        result["cover_note"] = nota
    return result


def read_metadata(epub_path: str) -> Optional[dict]:
    """
    I valori dei campi di FIELDS come li legge il writer (normalizzati), o
    None se il file non si legge. Serve alle prove e a chi vuole sapere cosa
    dice un file prima di scriverlo.
    """
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            text, _bom = _decode(z.read(_opf_path(z)))
        epub3, uid, _value = _package_info(text)
        return _Reading(_Block(text), epub3, uid).values()
    except Exception:
        return None


def alignment_check(epub_path: str, metadata: dict, now: Optional[datetime] = None) -> dict:
    """
    Dice, senza scrivere niente, se `write_metadata(epub_path, metadata)`
    avrebbe qualcosa da fare. Torna `{"status", "fields"}` con `status`:
      * "differs"    — il file dice altro; `fields` i campi diversi;
      * "aligned"    — il file dice gia' tutto (o non c'e' niente da dire);
      * "protected"  — firmato o cifrato: lo scrittore lo salterebbe;
      * "unreadable" — non e' un EPUB leggibile.

    Il confronto e' quello di `_plan` (valori normalizzati, campi vuoti
    esclusi): serve a services/epub_aligner.enqueue_library, che deve dire
    quanti libri si riscriverebbero prima di accodarli.
    """
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            if protection(z):
                return {"status": "protected", "fields": []}
    except Exception:
        return {"status": "unreadable", "fields": []}
    have = read_metadata(epub_path)
    if have is None:
        return {"status": "unreadable", "fields": []}
    want = _normalise_request(metadata)
    fields = _fields_to_write(want, have, now or datetime.now(timezone.utc))
    sorgente = _cover_source(metadata.get("cover_path"))
    if sorgente is not None:
        try:
            with zipfile.ZipFile(epub_path, "r") as z:
                opf_name = _opf_path(z)
                text, _bom = _decode(z.read(opf_name))
            epub3, _uid, _value = _package_info(text)
            copertina, _nota = _cover_plan(epub_path, text, opf_name, epub3, _Block(text), sorgente)
            if copertina is not None:
                fields = list(fields) + ["cover"]
        except Exception:
            pass
    result = {"status": "differs" if fields else "aligned", "fields": fields}
    if isbn_conflict(want.get("isbn"), have.get("isbn")):
        # A1-g: si dice, perche' finisca nella lista da guardare.
        result["isbn_conflict"] = {"catalog": want["isbn"], "file": have["isbn"]}
    return result
