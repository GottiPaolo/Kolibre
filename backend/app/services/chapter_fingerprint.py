"""
L'impronta dei capitoli di un EPUB: dice se due copie dello stesso libro
hanno gli stessi capitoli, nello stesso ordine, con lo stesso testo.

**Perche' esiste** (30/11/2026, piano «metadati nel file EPUB», fase 2).
Quando Kolibre riscrive i metadati dentro un EPUB (titolo, autori, ...), il
file cambia e la copia che sta su un lettore non e' piu' uguale a quella del
server. Prima di sovrascriverla il server deve sapere se le note prese sul
lettore restano al loro posto. KOReader ancora una nota cosi':

    /body/DocFragment[n]/body/div[2]/p[7]/text().k

cioe' la posizione del capitolo nello spine (n), il percorso dell'elemento
dentro il capitolo, e il carattere. La prova su un KOReader vero
(plugins/koreader/prove/le_note_dopo_una_riscrittura.lua) ha mostrato che:
  * cambiare i metadati dell'OPF non sposta le note;
  * gli attributi `id="kolibre-anchor-..."` che l'editor dell'indice
    inserisce nei capitoli non spostano le note;
  * cambiare il nav.xhtml di un EPUB3, quando sta nello spine, sposta solo
    le note prese dentro il nav;
  * aggiungere una voce allo spine sposta le note.

Quindi l'impronta guarda, in ordine, ogni documento dello spine: il suo nome
nello zip e il suo contenuto, tolti gli `id="kolibre-anchor-..."`. Del nav
conta solo il posto (chi ha una nota nel nav lo controlla a parte, con
`nav_spine_index`). Fogli di stile, font e immagini non contano (decisione
di Paolo M3), e nemmeno l'OPF: e' proprio il file che la riscrittura cambia.
"""

import hashlib
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import List, Optional, Tuple

from .epub_paths import find_in_zip, zip_path_candidates
from .opf_xml import manifest_items, spine_itemrefs

_CONTAINER_NS = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}

# L'attributo che toc_editor inserisce: ` id="kolibre-anchor-<hex>"`, sempre
# preceduto da uno spazio subito dopo il nome dell'elemento. Si toglie con lo
# spazio, cosi' il tag torna esattamente com'era prima dell'inserimento.
_ANCHOR_RE = re.compile(rb"""\sid\s*=\s*(["'])kolibre-anchor-[0-9A-Za-z_-]+\1""")

_NAV_MARKER = "nav"
_MISSING_MARKER = "missing"


def _opf_path(z: zipfile.ZipFile) -> str:
    root = ET.fromstring(z.read("META-INF/container.xml"))
    rootfile = root.find(".//c:rootfile", _CONTAINER_NS)
    return rootfile.attrib["full-path"]


def _spine(z: zipfile.ZipFile) -> List[Tuple[str, Optional[str], bool]]:
    """
    Lo spine in ordine di lettura, come terne `(nome nello zip, nome
    trovato o None, e' il nav)`. Le voci dello spine che non rimandano a
    nessun elemento del manifest si saltano, come fa toc_editor: per il
    lettore non sono capitoli.
    """
    opf_path = _opf_path(z)
    opf_dir = os.path.dirname(opf_path)
    root = ET.fromstring(z.read(opf_path))
    manifest = {}
    for item in manifest_items(root):
        props = (item.attrib.get("properties") or "").split()
        manifest[item.attrib.get("id")] = (item.attrib.get("href"), "nav" in props)
    out = []
    for itemref in spine_itemrefs(root):
        entry = manifest.get(itemref.attrib.get("idref"))
        if not entry or not entry[0]:
            continue
        href, is_nav = entry
        found = find_in_zip(z, opf_dir, href)
        out.append((found or zip_path_candidates(opf_dir, href)[0], found, is_nav))
    return out


def normalise_chapter(data: bytes) -> bytes:
    """Il contenuto di un capitolo senza gli id inseriti da toc_editor."""
    return _ANCHOR_RE.sub(b"", data)


def chapter_fingerprint(epub_path: str) -> Optional[str]:
    """
    SHA-256 (esadecimale) dei documenti dello spine in ordine. None se il
    file non e' un EPUB leggibile.
    """
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            h = hashlib.sha256()
            for index, (name, found, is_nav) in enumerate(_spine(z), start=1):
                if not found:
                    part = _MISSING_MARKER
                elif is_nav:
                    part = _NAV_MARKER
                else:
                    part = hashlib.sha256(normalise_chapter(z.read(found))).hexdigest()
                h.update(f"{index}\t{name}\t{part}\n".encode("utf-8"))
            return h.hexdigest()
    except Exception:
        return None


def nav_spine_index(epub_path: str) -> Optional[int]:
    """
    Il numero (da 1, come `DocFragment[n]` di KOReader) del nav dell'EPUB3
    nello spine, o None se il nav non sta nello spine o il file non si legge.
    """
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            for index, (_name, _found, is_nav) in enumerate(_spine(z), start=1):
                if is_nav:
                    return index
    except Exception:
        return None
    return None
