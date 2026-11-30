"""
Leggere l'OPF senza dipendere da come e' scritto il suo namespace.

**Perche' esiste** (30/11/2026, libro 1302 di «libreria», «La struttura
della teoria dell'evoluzione»). L'OPF e' il file dentro l'EPUB che elenca i
capitoli (manifest), il loro ordine di lettura (spine) e i metadati. La
norma vuole i suoi elementi nel namespace `http://www.idpf.org/2007/opf`, e
quasi tutti gli EPUB lo dichiarano come namespace di base:

    <package xmlns="http://www.idpf.org/2007/opf" ...>

Alcuni no. Quello del 1302 dichiara soltanto il prefisso:

    <package xmlns:opf="http://www.idpf.org/2007/opf" ...>
      <manifest> <item .../> ... </manifest>

e poi scrive `<manifest>` e `<item>` SENZA prefisso: per l'XML quegli
elementi non stanno in nessun namespace. KOReader li legge lo stesso; le
ricerche di Kolibre (`.//opf:manifest/opf:item`) no, e il libro risultava
di 1 pagina, senza testo, senza copertina e senza capitoli per le note. Sul
server, il 30/11, erano 36 EPUB su 7622.

Qui le ricerche guardano solo il NOME locale dell'elemento (come fa gia'
qualita_epub con `_ns`), e accettano il namespace OPF oppure nessuno: un
elemento che sta in un namespace diverso (per esempio `dc:`) non e' un
elemento dell'OPF e resta fuori.

`unusual_opf_form` dice invece SE un OPF e' scritto cosi': Kolibre lo legge,
ma Paolo vuole vederlo segnalato nel controllo della qualita' (decisione del
30/11), per poter un giorno correggere i file.
"""

import re
from typing import Iterator, List, Optional

OPF_URI = "http://www.idpf.org/2007/opf"

# Gli elementi strutturali dell'OPF: se uno di questi non sta nel namespace
# OPF, l'OPF e' «in forma insolita».
_STRUCTURAL = ("package", "metadata", "manifest", "spine")


def local_name(tag) -> str:
    """Il nome senza namespace. I commenti e le istruzioni di elaborazione
    hanno un `tag` che non e' una stringa: per loro torna ''."""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _namespace(tag) -> Optional[str]:
    if isinstance(tag, str) and tag.startswith("{"):
        return tag[1:].split("}", 1)[0]
    return None


def _is_opf(el, name: str) -> bool:
    return local_name(el.tag) == name and _namespace(el.tag) in (OPF_URI, None)


def opf_elements(root, *path: str) -> List:
    """
    Come `root.findall('.//opf:a/opf:b', ...)`, ma senza badare al
    namespace: ogni elemento `a` dentro l'albero, poi i suoi figli diretti
    `b`, e cosi' via. `opf_elements(root, "manifest", "item")`.
    """
    if not path:
        return []
    found = [el for el in root.iter() if _is_opf(el, path[0])]
    for name in path[1:]:
        found = [child for el in found for child in el if _is_opf(child, name)]
    return found


def opf_element(root, *path: str):
    """Il primo di `opf_elements`, o None."""
    found = opf_elements(root, *path)
    return found[0] if found else None


def manifest_items(root) -> Iterator:
    return iter(opf_elements(root, "manifest", "item"))


def spine_itemrefs(root) -> List:
    return opf_elements(root, "spine", "itemref")


_PREFIX_RE = re.compile(rb"""xmlns:(\w+)\s*=\s*["']http://www\.idpf\.org/2007/opf["']""")


def unusual_opf_form(root, raw: Optional[bytes] = None) -> Optional[dict]:
    """
    None se gli elementi strutturali dell'OPF (package, metadata, manifest,
    spine) stanno tutti nel namespace OPF, come vuole la norma. Altrimenti
    `{"outside": [nomi degli elementi fuori dal namespace],
      "prefix": il prefisso dichiarato per il namespace OPF, o None}`.

    `raw`, i byte dell'OPF, serve solo per `prefix`: ElementTree le
    dichiarazioni dei namespace non le conserva. Le parole per chi legge le
    mette il chiamante (qualita_epub), come per gli altri difetti.
    """
    outside = [name for name in _STRUCTURAL
               if any(local_name(el.tag) == name and _namespace(el.tag) is None for el in root.iter())]
    if not outside:
        return None
    m = _PREFIX_RE.search(raw or b"")
    return {"outside": outside, "prefix": m.group(1).decode("ascii", "replace") if m else None}
