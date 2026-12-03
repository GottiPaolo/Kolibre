"""
Il capitolo di una nota, come lo mostrano Kolibre e il vault Obsidian.

**Da zero** (Q22, modello (P), 03/12/2026). Sulla nota si salva solo la
posizione: il CFI verificato sul testo (`cfi_start`, con `position_status`).
Il capitolo non si salva: si calcola dal punto quando serve, con la voce
dell'indice dell'EPUB in cui il punto cade
(`position_converter/chapter_resolver.py`). La colonna `chapter` resta, ma
e' soltanto l'**etichetta del lettore**: il titolo che ha mandato chi ha
preso la nota (KOReader, il lettore web), un pezzo solo. Vale per le note
che una voce non ce l'hanno: niente EPUB (un PDF), niente CFI (una
conversione fallita, Calibre senza CFI), un punto non ritrovato, un libro
senza indice leggibile.

Questo modulo mette insieme le due cose per chi le mostra: l'esportazione
verso Obsidian (`api/annotations.righe_esportate`), la pagina delle note
(`GET /annotations`) e la pagina degli Appunti.

**Fino al 03/12/2026** qui si scioglieva la stringa «Parte ▸ Capitolo» in
`chapter_path`, con due regole sue: il titolo del libro tolto quando
l'indice lo mette come radice, e l'«eredita' degli antenati» per i percorsi
di un livello. Con (P) non servono piu': i livelli vengono dall'indice, e
nell'ordine dell'indice. Se l'indice ha il titolo del libro come radice,
la radice resta: il file e' un sottoinsieme fedele del libro.
"""

from collections import defaultdict
from typing import Dict, Iterable, Optional

from .. import config
from ..calibre.library import CalibreLibrary
from . import book_records
from .position_converter.chapter_resolver import VoceAlPunto, indice_del_libro, voci_ai_punti

#: Il separatore dei livelli che la colonna `chapter` ha avuto fino alla
#: migrazione 33 (e che manda la patch di KOReader della comunita',
#: github.com/koreader/koreader/issues/12480). Si usa solo per toglierlo.
SEPARATORE_VECCHIO = " ▸ "


def etichetta(capitolo: Optional[str]) -> Optional[str]:
    """
    L'etichetta del lettore, ripulita: dove c'e' « ▸ », solo l'ultimo pezzo.

    `"Parte ▸ Capitolo"` -> `"Capitolo"`; `None` o vuoto -> `None`.
    """
    if not capitolo:
        return None
    pezzi = [p.strip() for p in capitolo.split(SEPARATORE_VECCHIO)]
    pezzi = [p for p in pezzi if p]
    return pezzi[-1] if pezzi else None


def epub_dei_libri(db, book_ids: Iterable[int]) -> Dict[int, Optional[str]]:
    """{book_id: file EPUB sul disco, o None}. Una biblioteca si apre una
    volta per tutti i suoi libri. Non solleva mai."""
    fuori: Dict[int, Optional[str]] = {}
    cartelle = book_records.libraries_of(db, set(book_ids))
    per_cartella = defaultdict(list)
    for book_id in set(book_ids):
        per_cartella[cartelle.get(book_id)].append(book_id)
    for cartella, ids in per_cartella.items():
        lib = None
        if cartella:
            try:
                lib = CalibreLibrary(config.library_path(cartella))
            except Exception:
                lib = None
        for book_id in ids:
            percorso = None
            if lib is not None:
                try:
                    percorso = lib.get_format_file_path(book_id, "EPUB")
                except Exception:
                    percorso = None
            fuori[book_id] = percorso
    return fuori


def voci_delle_note(db, note: Iterable, indici: Optional[dict] = None) -> Dict[int, Optional[VoceAlPunto]]:
    """
    {id della nota: la sua voce dell'indice, o None}, per righe di
    `models.Highlight`.

    Con `indici` (un dizionario), ci scrive anche l'indice completo di ogni
    libro delle note che ha un EPUB sul disco: {book_id: [Voce, ...]}. Serve
    all'esportazione, che lo manda una volta per libro.

    Ha una voce una nota con un CFI in un libro con un EPUB sul disco, il cui
    punto cade dopo una voce dell'indice. Un file dello spine si analizza una
    volta per tutte le note che ci cadono, e quello che si trova resta in
    memoria per libro (vedi chapter_resolver).
    """
    note = list(note)
    fuori: Dict[int, Optional[VoceAlPunto]] = {h.id: None for h in note}
    per_libro = defaultdict(list)
    for h in note:
        if h.cfi_start or indici is not None:
            per_libro[h.book_id].append(h)
    if not per_libro:
        return fuori
    epub = epub_dei_libri(db, per_libro.keys())
    for book_id, del_libro in per_libro.items():
        percorso = epub.get(book_id)
        if not percorso:
            continue
        if indici is not None:
            indici[book_id] = indice_del_libro(percorso, book_id)
        del_libro = [h for h in del_libro if h.cfi_start]
        trovate = voci_ai_punti(percorso, [h.cfi_start for h in del_libro], book_id)
        for h in del_libro:
            fuori[h.id] = trovate.get(h.cfi_start)
    return fuori


def capitolo_da_mostrare(h, voce: Optional[VoceAlPunto]) -> Optional[str]:
    """Il titolo della voce, o l'etichetta del lettore se la voce non c'e'."""
    if voce is not None:
        return voce.voce.titolo
    return etichetta(h.chapter)
