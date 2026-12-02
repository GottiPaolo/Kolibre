"""
Da un href dell'OPF (o dell'NCX) al nome vero del file dentro lo zip.

**Il difetto (26/11/2026, «Intelligenza e pregiudizio» di 1 pagina).**
Gli href di un EPUB sono URL: un file che nello zip si chiama
`Capitolo_(1).html` compare nell'OPF come `Capitolo_%281%29.html`. Chi usava
l'href cosi' com'era come nome nello zip non trovava il file e saltava il
capitolo in silenzio: su quel libro 18 voci dello spine su 20, cioe' 2
parole e una pagina. Fra i libri di una biblioteca vera con 3 pagine o meno, 188 EPUB
avevano un `%` negli href. Corretto prima nel conteggio delle pagine
(`page_counter`, commit 42b6404), poi qui per tutti: l'editor dell'indice
(`toc_editor`), la copertina presa dall'EPUB (`metadata_parser`) e i
capitoli letti per la conversione delle posizioni.

La regola e' una sola: prima l'href decodificato, che e' quello giusto; poi
quello cosi' com'e', per i file costruiti male che nello zip si chiamano
davvero `%28`. Il frammento (`#...`) non fa parte del nome del file.

**Leggere decodificato non vuol dire scrivere decodificato.** Chi rimette un
href dentro il libro (l'indice NCX) deve scriverlo codificato come nell'OPF:
il nome decodificato serve solo per aprire il file nello zip.
"""

import posixpath
import zipfile
from typing import List, Optional
from urllib.parse import unquote


def zip_path_candidates(base_dir: str, href: str) -> List[str]:
    """
    Dove cercare nello zip il file a cui punta `href`, in ordine: prima
    l'href decodificato, poi quello grezzo, tutti e due senza frammento e
    risolti contro `base_dir` (la cartella dell'OPF o dell'NCX). Senza
    doppioni: un href senza `%` da' un candidato solo.
    """
    without_fragment = (href or "").split("#", 1)[0]
    out = []
    for h in (unquote(without_fragment), without_fragment):
        path = posixpath.normpath(posixpath.join(base_dir, h)) if base_dir else posixpath.normpath(h)
        if path not in out:
            out.append(path)
    return out


def find_in_zip(z: zipfile.ZipFile, base_dir: str, href: str) -> Optional[str]:
    """Il primo candidato che nello zip esiste davvero, o None."""
    for path in zip_path_candidates(base_dir, href):
        try:
            z.getinfo(path)
            return path
        except KeyError:
            continue
    return None


def join_href(base_dir: str, href: str) -> str:
    """
    L'href risolto contro `base_dir` ma lasciato **codificato com'era**, senza
    frammento: e' la forma da cui si ricava un src da riscrivere nell'NCX, non
    un nome da aprire nello zip.
    """
    without_fragment = (href or "").split("#", 1)[0]
    return posixpath.normpath(posixpath.join(base_dir, without_fragment)) if base_dir else posixpath.normpath(without_fragment)
