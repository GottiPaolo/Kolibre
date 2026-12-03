"""
La voce dell'indice dell'EPUB in cui cade una nota, calcolata dal suo punto.

**Da zero.** Una nota sa dove sta nel libro: il CFI (`cfi_start`), il punto
che il convertitore (`services/highlight_position.py`) ha trovato e
verificato sul testo dell'EPUB del server, o che ha scritto chi l'ha presa
(il lettore web, Calibre). Il capitolo NON si salva sulla nota: si calcola
da quel punto quando serve — all'esportazione verso Obsidian, nella pagina
delle note, nella pagina degli Appunti. E' il modello (P) della Q22: il file
di un libro in Obsidian e' un sottoinsieme fedele del libro, con le voci
dell'indice ai loro livelli, e le voci vengono da qui.

**La voce del punto** e' l'ultima voce dell'indice (toc.ncx) che sta prima
del punto, o al punto:

  * una voce sta nel file a cui punta e, se ha un'ancora (`cap.xhtml#c3`),
    nel punto dell'elemento con quell'id: due voci nello stesso file si
    distinguono dall'ancora;
  * a pari posizione vince quella che viene dopo nell'indice (una voce e la
    sua prima figlia che puntano allo stesso file: la figlia e' piu'
    precisa);
  * un id ripetuto nel file (succede: un EPUB vero del banco di prova ha lo
    stesso id su un paragrafo vuoto in testa e sul titolo del capitolo) vale
    dove c'e' il titolo della voce, cioe' sull'elemento il cui testo e' il
    titolo; se nessuno lo e', il primo, come fa un browser;
  * prima della prima voce (copertina, frontespizio) o in un libro senza
    indice leggibile (un EPUB3 col solo nav.xhtml) non c'e' voce.

La voce porta il suo **ramo**: gli antenati nell'indice, dalla radice, e lei
in fondo. Il livello di una voce e' la sua posizione nel ramo (1 per una
voce di primo livello), e l'ordine e' il suo numero nell'indice letto in
ordine: sono quelli che il plugin Obsidian usa per i titoli (`#` per il
livello 1, `##` per il 2, ...) e per metterli nell'ordine del libro. La
voce si identifica con il file (`href`) e l'ancora; l'ordine la distingue
anche quando due voci puntano allo stesso posto.

**Partire dal CFI e non dall'xpointer di KOReader** e' il motivo per cui la
voce e' giusta anche quando la copia del lettore e quella del server non
hanno gli stessi file: sul primo libro del Capitale la copia del server ha
una copertina in piu' in testa allo spine, e ogni `DocFragment[N]`
dell'xpointer cadeva un file prima. Il CFI e' sulla copia del server.

**Fino al 03/12/2026** (prima della Q22) qui si componeva una STRINGA,
«Parte ▸ Capitolo ▸ Paragrafo», scritta nella colonna `chapter`: l'indice
per i livelli che ha e i titoli h1–h6 del testo per quelli piu' profondi,
con due regole dei libri veri («un titolo fratello fuori indice prende il
posto della voce», «due intestazioni di fila sono un titolo solo»). Sono
state tolte con la stringa: i titoli del file Obsidian sono le voci
dell'indice, e niente altro.

**La memoria.** Leggere l'indice e cercare le ancore nei file vuol dire
aprire lo zip e analizzare l'HTML; l'esportazione lo chiede per ogni nota a
ogni sincronizzazione del plugin. Si tiene in memoria, per libro, mentre il
server gira (`_MEMORIA`): l'indice gia' letto, le posizioni delle ancore
nei file, e le voci gia' trovate per ogni CFI. La chiave e' il libro piu'
l'impronta del file (dimensione, data e MD5 parziale, quello di KOReader):
se il file cambia, l'impronta cambia e la memoria di quel libro si rifa' da
sola alla prima domanda.

Non solleva mai: un EPUB che non si apre, un CFI che non si legge, un punto
che non si trova vogliono dire «nessuna voce».
"""

import os
import re
import threading
import zipfile
from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple
from urllib.parse import unquote

from .cfi_utils import index_child_nodes, unwrap_cfi
from .html_dom import get_document_element, is_element_node, is_text_node, parse_html_document
from ..koreader_hash import partial_md5
from ..toc_editor import _find_ncx_path, _find_opf_path, _spine_documents, get_epub_toc

_CFI_STEP_RE = re.compile(r"/(\d+)(?:\[(?:\^.|[^\]])*\])?(?::\d+)?")
_ONLY_LETTERS_AND_DIGITS = re.compile(r"[^\w]", re.UNICODE)


class Voce(NamedTuple):
    """Una voce dell'indice. `ordine` e' il suo numero nell'indice letto in
    ordine (da 0), `livello` la sua profondita' nel ramo (da 1)."""
    ordine: int
    titolo: str
    livello: int
    href: str
    ancora: Optional[str]

    def per_l_esportazione(self) -> dict:
        return {"ordine": self.ordine, "titolo": self.titolo, "livello": self.livello}


class VoceAlPunto(NamedTuple):
    voce: Voce
    #: Gli antenati dalla radice, e la voce in fondo.
    ramo: List[Voce]


def _bare(text: str) -> str:
    return _ONLY_LETTERS_AND_DIGITS.sub("", (text or "").lower()).replace("_", "")


def _same_title(a: str, b: str) -> bool:
    """Lo stesso titolo detto dall'indice e dal testo? Senza badare a spazi,
    punteggiatura e maiuscole; e uno dei due puo' essere troncato."""
    x, y = _bare(a), _bare(b)
    if not x or not y:
        return False
    if x == y:
        return True
    corto, lungo = (x, y) if len(x) <= len(y) else (y, x)
    return len(corto) >= 4 and lungo.startswith(corto)


def _events(element):
    """("enter", elemento), ("text", nodo), ("exit", elemento) in ordine di
    documento, senza ricorsione: un capitolo con migliaia di div annidati non
    deve far saltare lo stack (lezione di highlight_position: RecursionError
    su un EPUB vero)."""
    stack = [("enter", element)]
    while stack:
        kind, node = stack.pop()
        if kind == "exit":
            yield kind, node
            continue
        if is_text_node(node):
            yield "text", node
            continue
        if not is_element_node(node):
            continue
        yield "enter", node
        stack.append(("exit", node))
        for child in reversed(node.children or []):
            stack.append(("enter", child))


class _Segno(NamedTuple):
    """Dove una voce dell'indice tocca lo spine."""
    voce: Voce
    spine_index: int
    ancora: Optional[str]


class _Libro:
    """L'indice di un EPUB, le ancore gia' cercate, le voci gia' trovate."""

    def __init__(self, epub_path: str, impronta: tuple, zip_paths: List[Optional[str]],
                 segni: List[_Segno], ramo_di: Dict[int, List[Voce]]):
        self.epub_path = epub_path
        self.impronta = impronta
        self.zip_paths = zip_paths
        self.segni = segni
        self.ramo_di = ramo_di
        #: spine_index -> {id: ordine dell'elemento nel file}, solo per le
        #: ancore dell'indice.
        self.ancore: Dict[int, Dict[str, int]] = {}
        #: cfi -> VoceAlPunto o None.
        self.punti: Dict[str, Optional[VoceAlPunto]] = {}
        self.lock = threading.Lock()

    def leggi(self, spine_index: int) -> Optional[str]:
        if spine_index < 0 or spine_index >= len(self.zip_paths) or not self.zip_paths[spine_index]:
            return None
        try:
            with zipfile.ZipFile(self.epub_path, "r") as z:
                return z.read(self.zip_paths[spine_index]).decode("utf-8", errors="ignore")
        except Exception:
            return None


#: La memoria: libro -> _Libro (con la sua impronta). Un libro solo per
#: chiave, sostituito quando l'impronta cambia: la memoria cresce col numero
#: dei libri annotati, non col tempo.
_MEMORIA: Dict[object, Optional[_Libro]] = {}
_IMPRONTE: Dict[object, tuple] = {}
_MEMORIA_LOCK = threading.Lock()

#: Quante volte un libro e' stato letto dal file: serve alle prove, per
#: vedere che la memoria si usa e che si rinnova.
LETTURE = {"indici": 0, "file": 0}


def impronta_del_file(epub_path: str) -> Optional[tuple]:
    """(dimensione, data in nanosecondi, MD5 parziale di KOReader), o None
    se il file non c'e'."""
    try:
        st = os.stat(epub_path)
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns, partial_md5(epub_path))


def _leggi_il_libro(epub_path: str, impronta: tuple) -> Optional[_Libro]:
    LETTURE["indici"] += 1
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            opf_path = _find_opf_path(z)
            documents = _spine_documents(z, opf_path)
            ncx_path = _find_ncx_path(z, opf_path)
            ncx_dir = os.path.dirname(ncx_path) if ncx_path else os.path.dirname(opf_path)
        toc = get_epub_toc(epub_path)
    except Exception:
        return None
    hrefs = [d[1] for d in documents]
    href_to_index = {href: idx for idx, href in enumerate(hrefs)}

    # L'indice e' un elenco piatto [{title, dest, level}]: il ramo di ogni
    # voce si tiene con «l'ultima voce vista a ogni livello», che si svuota
    # sotto un livello quando quel livello ricompare. Una voce senza titolo
    # non entra nel ramo dei figli: il livello e' la posizione fra gli
    # antenati CON un titolo, cosi' un titolo non salta mai un livello.
    aperte: Dict[int, Voce] = {}
    segni: List[_Segno] = []
    ramo_di: Dict[int, List[Voce]] = {}
    for ordine, entry in enumerate(toc):
        livello_ncx = entry.get("level") or 0
        for lvl in [k for k in aperte if k >= livello_ncx]:
            del aperte[lvl]
        titolo = " ".join((entry.get("title") or "").split())
        if not titolo:
            continue
        dest = entry.get("dest") or ""
        file_part = dest.split("#")[0]
        href = (os.path.normpath(os.path.join(ncx_dir, file_part)).replace(os.sep, "/")
                if ncx_dir and file_part else file_part)
        ancora = (dest.split("#", 1)[1] or None) if "#" in dest else None
        antenati = [aperte[k] for k in sorted(aperte)]
        voce = Voce(ordine, titolo, len(antenati) + 1, href, ancora)
        aperte[livello_ncx] = voce
        ramo_di[ordine] = antenati + [voce]
        spine_index = href_to_index.get(href) if file_part else None
        if spine_index is not None:
            segni.append(_Segno(voce, spine_index, ancora))
    return _Libro(epub_path, impronta, [d[0] for d in documents], segni, ramo_di)


def _libro(epub_path: str, chiave=None) -> Optional[_Libro]:
    """Il libro dalla memoria, o letto adesso se manca o se il file e'
    cambiato. `chiave` e' il libro (books.id); senza, il percorso."""
    impronta = impronta_del_file(epub_path)
    if impronta is None:
        return None
    chiave = chiave if chiave is not None else epub_path
    with _MEMORIA_LOCK:
        if _IMPRONTE.get(chiave) == (epub_path, impronta):
            return _MEMORIA.get(chiave)
    libro = _leggi_il_libro(epub_path, impronta)
    with _MEMORIA_LOCK:
        _MEMORIA[chiave] = libro
        _IMPRONTE[chiave] = (epub_path, impronta)
    return libro


def dimentica_tutto() -> None:
    """Svuota la memoria (per le prove)."""
    with _MEMORIA_LOCK:
        _MEMORIA.clear()
        _IMPRONTE.clear()


# ── Un file dello spine ───────────────────────────────────────────────────

class _File:
    """Un file dello spine analizzato: l'ordine di ogni elemento (in ordine di
    documento: un elemento viene prima di tutto quello che contiene), e per
    gli id cercati gli elementi che li portano col loro testo."""

    def __init__(self, testo: str, ids: Iterable[str]):
        self.root = parse_html_document(testo)
        self.ordine_di: Dict[int, int] = {}
        cercati = set(ids)
        self.con_id: Dict[str, List[Tuple[int, str]]] = {}
        document_element = get_document_element(self.root)
        if document_element is None:
            return
        ordine = -1
        aperti: List[list] = []  # [elemento, id, ordine, pezzi di testo]
        for kind, node in _events(document_element):
            if kind == "enter":
                ordine += 1
                self.ordine_di[id(node)] = ordine
                element_id = (node.attribs or {}).get("id")
                if element_id and element_id in cercati:
                    aperti.append([node, element_id, ordine, []])
            elif kind == "text":
                for a in aperti:
                    a[3].append(node.data or "")
            elif kind == "exit" and aperti and aperti[-1][0] is node:
                _n, element_id, o, pezzi = aperti.pop()
                self.con_id.setdefault(element_id, []).append((o, " ".join("".join(pezzi).split())))
        for _n, element_id, o, pezzi in aperti:
            self.con_id.setdefault(element_id, []).append((o, " ".join("".join(pezzi).split())))
        for elenco in self.con_id.values():
            elenco.sort()

    def ordine_al_cfi(self, steps: List[int]) -> int:
        """L'ordine dell'elemento piu' profondo a cui arrivano i passi del CFI,
        con lo stesso modello di indici di chi l'ha scritto (pari gli
        elementi, dispari il testo). Ci si ferma al primo passo che non e' un
        elemento: e' il testo dentro l'ultimo elemento trovato."""
        current = get_document_element(self.root)
        if current is None:
            return -1
        for step in steps:
            indexed = index_child_nodes(current)
            if step < 0 or step >= len(indexed):
                break
            item = indexed[step]
            if not (item is not None and not isinstance(item, (list, str)) and is_element_node(item)):
                break
            current = item
        return self.ordine_di.get(id(current), -1)


def _ids_delle_ancore(libro: _Libro, spine_index: int) -> List[str]:
    ids = []
    for s in libro.segni:
        if s.spine_index == spine_index and s.ancora:
            ids.extend({s.ancora, unquote(s.ancora)})
    return ids


def _ancore(libro: _Libro, spine_index: int, file: Optional[_File]) -> Dict[str, int]:
    """Dove stanno nel file le ancore delle voci che puntano a quel file:
    {ancora: ordine}. Si cercano una volta e restano in memoria."""
    with libro.lock:
        if spine_index in libro.ancore:
            return libro.ancore[spine_index]
    if file is None:
        testo = libro.leggi(spine_index)
        LETTURE["file"] += 1
        file = _File(testo, _ids_delle_ancore(libro, spine_index)) if testo is not None else None
    posti: Dict[str, int] = {}
    if file is not None:
        for s in libro.segni:
            if s.spine_index != spine_index or not s.ancora:
                continue
            for candidato in (s.ancora, unquote(s.ancora)):
                elementi = file.con_id.get(candidato)
                if not elementi:
                    continue
                # Un id ripetuto vale dove c'e' il titolo della voce;
                # altrimenti il primo, come fa un browser.
                scelto = next((o for o, testo in elementi if _same_title(testo, s.voce.titolo)), elementi[0][0])
                posti[s.ancora] = scelto
                break
    with libro.lock:
        libro.ancore[spine_index] = posti
    return posti


# ── Il CFI ────────────────────────────────────────────────────────────────

def _cfi_position(cfi: str) -> Optional[Tuple[int, List[int]]]:
    """
    `epubcfi(/6/38!/4/30/9:10)` -> (18, [4, 30, 9]): il file dello spine
    (contato da zero) e i passi dentro il file. Un CFI di intervallo
    (`/6/38!/4/30,/9:10,/9:20`) vale per il suo inizio comune.
    """
    if not cfi:
        return None
    raw = unwrap_cfi(cfi.strip())
    if "!" not in raw:
        return None
    base, local = raw.split("!", 1)
    base_steps = [int(s) for s in _CFI_STEP_RE.findall(base)]
    if len(base_steps) < 2 or base_steps[1] < 2:
        return None
    spine_index = base_steps[1] // 2 - 1
    local = local.split(",", 1)[0]
    return spine_index, [int(s) for s in _CFI_STEP_RE.findall(local)]


def _scegli_la_voce(libro: _Libro, spine_index: int, ordine: int,
                    ancore_di) -> Optional[VoceAlPunto]:
    """L'ultima voce a quel punto o prima; a pari posizione quella che viene
    dopo nell'indice."""
    punto = (spine_index, ordine)
    scelta, dove_scelta = None, None
    for s in libro.segni:
        if s.spine_index > spine_index:
            continue
        dove = (s.spine_index, ancore_di(s.spine_index).get(s.ancora, -1) if s.ancora else -1)
        if dove > punto:
            continue
        if dove_scelta is None or dove >= dove_scelta:
            scelta, dove_scelta = s, dove
    if scelta is None:
        return None
    return VoceAlPunto(scelta.voce, libro.ramo_di[scelta.voce.ordine])


def voci_ai_punti(epub_path: str, cfis: Iterable[str], libro_id=None) -> Dict[str, Optional[VoceAlPunto]]:
    """
    La voce di ogni CFI di questo EPUB: {cfi: VoceAlPunto o None}. Un file
    dello spine si analizza una volta sola per tutti i CFI che ci cadono, e
    le voci trovate restano in memoria. `libro_id` e' la chiave della
    memoria (books.id). Non solleva mai.
    """
    cfis = [c for c in dict.fromkeys(cfis) if c]
    fuori: Dict[str, Optional[VoceAlPunto]] = {c: None for c in cfis}
    try:
        libro = _libro(epub_path, libro_id)
    except Exception:
        return fuori
    if libro is None:
        return fuori
    da_fare: Dict[int, List[Tuple[str, List[int]]]] = {}
    with libro.lock:
        for c in cfis:
            if c in libro.punti:
                fuori[c] = libro.punti[c]
                continue
            pos = _cfi_position(c)
            if pos is None or pos[0] < 0 or pos[0] >= len(libro.zip_paths):
                libro.punti[c] = None
                continue
            da_fare.setdefault(pos[0], []).append((c, pos[1]))
    for spine_index, punti in sorted(da_fare.items()):
        try:
            testo = libro.leggi(spine_index)
            LETTURE["file"] += 1
            file = _File(testo, _ids_delle_ancore(libro, spine_index)) if testo is not None else None
            _ancore(libro, spine_index, file)
            for c, steps in punti:
                if file is None:
                    trovata = None
                else:
                    ordine = file.ordine_al_cfi(steps)
                    trovata = _scegli_la_voce(libro, spine_index, ordine, lambda i: _ancore(libro, i, None))
                with libro.lock:
                    libro.punti[c] = trovata
                fuori[c] = trovata
        except Exception:
            continue
    return fuori


def voce_al_punto(epub_path: str, cfi: str, libro_id=None) -> Optional[VoceAlPunto]:
    """La voce dell'indice di un solo punto. Vedi `voci_ai_punti`."""
    return voci_ai_punti(epub_path, [cfi], libro_id).get(cfi)


def indice_del_libro(epub_path: str, libro_id=None) -> List[Voce]:
    """
    L'indice COMPLETO dell'EPUB, in ordine: ogni voce con un titolo, col suo
    livello nel ramo. Dalla stessa memoria delle voci (chiave: libro +
    impronta del file). Vuoto se il file non si apre o non ha un indice
    leggibile. Non solleva mai.
    """
    try:
        libro = _libro(epub_path, libro_id)
    except Exception:
        return []
    if libro is None:
        return []
    return [libro.ramo_di[o][-1] for o in sorted(libro.ramo_di)]
