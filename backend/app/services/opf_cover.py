"""
La copertina di Kolibre dentro l'EPUB (piano dei metadati, tappa M7b,
23/12/2026).

**Da zero.** Kolibre tiene la copertina di un libro accanto al file
(`cover.jpg`, come Calibre). Su richiesta la scrive anche dentro l'EPUB,
perche' i lettori mostrano quella del file: la casella «Scrivi la copertina
anche nel file EPUB», che vale per la copertina che si sta applicando e per
quella volta sola (correzione del 23/12/2026; la porta
`cover_in_file` di apply-metadata, come campo `cover` del lavoro di
allineamento). Kolibre non se la ricorda: le riscritture dopo, per altri
metadati, lasciano nel file la copertina che ha.

**Come, senza rompere niente.** Si guarda la copertina che il file dichiara
gia' (EPUB3: l'item del manifest con `properties="cover-image"`; EPUB2:
quello indicato da `<meta name="cover" content="id">`):

  * se c'e', si SOSTITUISCONO i byte di quella voce dello zip, con lo stesso
    nome e lo stesso item: la pagina di copertina dello spine, se punta a
    quell'immagine, mostra la nuova senza essere toccata. Se il formato e'
    diverso (in Kolibre un JPEG, nel file un PNG) l'immagine si converte nel
    formato del file;
  * se non c'e', se ne AGGIUNGE una: una voce nuova accanto all'OPF, un item
    nel manifest (`cover-image` in EPUB3) e `<meta name="cover">`. Niente
    pagina di copertina nuova nello spine: cambierebbe l'impronta dei
    capitoli, e con lei posizioni e note dei lettori;
  * una copertina dichiarata ma rotta (l'item non c'e', la voce non c'e'),
    o in SVG, non si tocca: si salta, col motivo.

Le pagine dello spine non si toccano mai: l'impronta dei capitoli resta la
stessa. Quella del file cambia, come per i metadati.

Questo modulo decide soltanto (`piano`): la scrittura, la verifica e la
sostituzione del file sono di services/opf_writer.py.
"""

import io
import posixpath
import re
import xml.etree.ElementTree as ET
from typing import Optional
from urllib.parse import unquote

from .opf_xml import manifest_items, opf_elements

# Il formato di Pillow per ogni tipo di immagine che si sa scrivere.
_FORMATO = {"image/jpeg": "JPEG", "image/jpg": "JPEG", "image/png": "PNG", "image/gif": "GIF",
            "image/webp": "WEBP"}
_TIPO_DEL_FORMATO = {"JPEG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif", "WEBP": "image/webp"}
_ESTENSIONE = {"JPEG": "jpg", "PNG": "png", "GIF": "gif", "WEBP": "webp"}


def _apri(dati: bytes):
    from PIL import Image
    immagine = Image.open(io.BytesIO(dati))
    immagine.load()
    return immagine


def converti(sorgente: bytes, tipo: str) -> tuple:
    """
    I byte di `sorgente` nel formato del tipo `tipo` (`image/png`...), e una
    nota se la conversione perde qualcosa di visibile (None se no). Se il
    formato e' gia' quello, i byte restano gli stessi. La conversione e'
    deterministica: gli stessi byte di partenza danno gli stessi byte, cosi'
    la seconda scrittura risulta «uguale».
    """
    formato = _FORMATO.get((tipo or "").lower())
    if formato is None:
        raise ValueError(f"cannot write a cover of type {tipo!r}")
    immagine = _apri(sorgente)
    if immagine.format == formato:
        return sorgente, None
    nota = None
    if formato == "JPEG":
        if immagine.mode in ("RGBA", "LA") or (immagine.mode == "P" and "transparency" in immagine.info):
            from PIL import Image
            sfondo = Image.new("RGB", immagine.size, (255, 255, 255))
            sfondo.paste(immagine.convert("RGBA"), mask=immagine.convert("RGBA").split()[-1])
            immagine = sfondo
            nota = "transparency flattened on white (the file's cover is a JPEG)"
        else:
            immagine = immagine.convert("RGB")
    elif formato == "GIF":
        immagine = immagine.convert("P", palette=1, colors=256)  # 1 = Image.ADAPTIVE
        nota = "reduced to 256 colours (the file's cover is a GIF)"
    uscita = io.BytesIO()
    if formato == "JPEG":
        immagine.save(uscita, "JPEG", quality=92)
    else:
        immagine.save(uscita, formato)
    return uscita.getvalue(), nota


def _cartella(opf_name: str) -> str:
    return posixpath.dirname(opf_name)


def _voce_di(opf_name: str, href: str) -> str:
    """Il nome nello zip di un href del manifest (relativo all'OPF)."""
    href = unquote(href.split("#", 1)[0])
    return posixpath.normpath(posixpath.join(_cartella(opf_name), href)).lstrip("/")


def trova(opf_text: str, opf_name: str) -> dict:
    """
    La copertina che l'OPF dichiara: `{"state": "present", "id", "entry", "media_type"}`,
    `{"state": "missing"}`, o `{"state": "broken", "reason"}`.
    """
    root = ET.fromstring(opf_text.encode("utf-8"))
    items = {}
    scelto = None
    for item in manifest_items(root):
        items[item.attrib.get("id")] = item
        if scelto is None and "cover-image" in (item.attrib.get("properties") or "").split():
            scelto = item
    meta = next((m for m in opf_elements(root, "metadata", "meta") if m.attrib.get("name") == "cover"), None)
    if scelto is None and meta is not None:
        scelto = items.get(meta.attrib.get("content"))
        if scelto is None:
            return {"state": "broken", "reason": "the cover meta points to an item that is not in the manifest"}
    if scelto is None:
        return {"state": "missing", "has_meta": meta is not None, "ids": set(items)}
    return {"state": "present", "id": scelto.attrib.get("id"), "entry": _voce_di(opf_name, scelto.attrib.get("href", "")),
            "media_type": (scelto.attrib.get("media-type") or "").lower()}


def piano(opf_text: str, opf_name: str, nomi: set, leggi, sorgente: bytes, epub3: bool,
          prefisso_metadata: str) -> dict:
    """
    Che cosa fare della copertina, senza scrivere niente.

    `nomi`: le voci dello zip; `leggi(nome)`: i byte di una voce; `sorgente`:
    la copertina di Kolibre. Torna `{"action", ...}` con `action`:
      * "same": il file ha gia' questa copertina;
      * "replace": `voce`, `dati` (e `nota` se la conversione perde
        qualcosa);
      * "add": `voce`, `dati`, `item` (da mettere nel manifest), `meta`
        (da mettere nei metadati, o None se il file ha gia' il meta);
      * "skip": `reason`.
    """
    try:
        c = trova(opf_text, opf_name)
    except ET.ParseError as e:
        return {"action": "skip", "reason": f"the OPF cannot be read: {e}"}
    if c["state"] == "broken":
        return {"action": "skip", "reason": c["reason"]}
    if c["state"] == "present":
        if c["entry"] not in nomi:
            return {"action": "skip", "reason": f"the cover entry {c['entry']} is not in the file"}
        if c["media_type"] not in _FORMATO:
            return {"action": "skip", "reason": f"the file's cover is {c['media_type'] or 'of an unknown type'}"}
        try:
            dati, nota = converti(sorgente, c["media_type"])
        except Exception as e:
            return {"action": "skip", "reason": f"the cover cannot be converted: {type(e).__name__}"}
        if leggi(c["entry"]) == dati:
            return {"action": "same"}
        return {"action": "replace", "entry": c["entry"], "data": dati, "note": nota}
    if c["has_meta"]:
        return {"action": "skip", "reason": "the file has a cover meta without a cover item"}
    try:
        formato = _apri(sorgente).format
    except Exception as e:
        return {"action": "skip", "reason": f"Kolibre's cover cannot be read: {type(e).__name__}"}
    if formato not in _TIPO_DEL_FORMATO:
        formato = "JPEG"
    dati, _nota = converti(sorgente, _TIPO_DEL_FORMATO[formato])
    base = f"kolibre-cover.{_ESTENSIONE[formato]}"
    voce = posixpath.join(_cartella(opf_name), base) if _cartella(opf_name) else base
    n = 2
    while voce in nomi:
        base = f"kolibre-cover-{n}.{_ESTENSIONE[formato]}"
        voce = posixpath.join(_cartella(opf_name), base) if _cartella(opf_name) else base
        n += 1
    item_id = "kolibre-cover"
    n = 2
    while item_id in c["ids"]:
        item_id = f"kolibre-cover-{n}"
        n += 1
    prefisso = _prefisso_del_manifest(opf_text)
    proprieta = ' properties="cover-image"' if epub3 else ""
    item = f'<{prefisso}item id="{item_id}" href="{base}" media-type="{_TIPO_DEL_FORMATO[formato]}"{proprieta}/>'
    meta = f'<{prefisso_metadata}meta name="cover" content="{item_id}"/>'
    return {"action": "add", "entry": voce, "data": dati, "item": item, "meta": meta}


_MANIFEST_RE = re.compile(r"<((?:[\w.\-]+:)?)manifest\b")


def _prefisso_del_manifest(opf_text: str) -> str:
    m = _MANIFEST_RE.search(opf_text)
    return m.group(1) if m else ""


def chiusura_del_manifest(opf_text: str) -> Optional[re.Match]:
    """Dove si chiude il manifest (per metterci l'item nuovo), o None."""
    prefisso = _prefisso_del_manifest(opf_text)
    return re.search(r"</" + re.escape(prefisso) + r"manifest\s*>", opf_text)

