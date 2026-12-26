"""
L'indice di un EPUB in caratteri (statistiche, fase di analisi, tappa A2).

**Da zero.** Le righe di lettura dicono dove si e' letto in caratteri dal
principio del libro (`carattere_inizio`, `carattere_fine`), contati sul
testo dell'EPUB del server nella vista collassata del convertitore
(position_converter). La Book Map e il «tempo per capitolo» vogliono anche
dove comincia e finisce ogni voce dell'indice nella STESSA misura: qui si
calcola.

**Come.** La mappa dei caratteri (`mappe_dei_caratteri`, per impronta del
file) dice dove comincia ogni file dello spine. Una voce dell'indice punta
a un file e, spesso, a un'ancora dentro il file (`cap.xhtml#c3`): l'inizio
della voce e' l'inizio del file piu' il primo carattere di testo
dell'elemento con quell'id, o del primo testo dopo, se l'elemento e' vuoto
(un `<a id>` senza testo davanti al titolo). Un id ripetuto vale dove c'e'
il titolo della voce, come in chapter_resolver.py; altrimenti il primo.
Una voce senza ancora comincia all'inizio del file.

La **fine** di una voce e' l'inizio della prima voce dopo di lei, nell'ordine
dell'indice, che non sia sua figlia (livello uguale o piu' alto), o la fine
del libro: una parte contiene i suoi capitoli. La lunghezza e' la
differenza.

**Esatta o no.** `exact` e' falso quando l'ancora non si trova nel file (la
voce comincia allora all'inizio del file) o il file non si legge: la voce
resta, col suo posto piu' vicino, e lo dice.

**Niente si salva.** I conti si fanno al volo (decisione del 14/12): la
parte cara, la mappa, e' gia' salvata per impronta; qui si leggono solo i
file in cui cadono ancore. Il risultato si tiene in memoria per impronta e
versione del convertitore, mentre il server gira.

Non solleva per un EPUB strano: un indice che non si legge e' un indice
vuoto.
"""

import threading
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote

from sqlalchemy.orm import Session

from .position_converter import chapter_resolver
from .position_converter.html_dom import is_element_node, is_text_node

#: (impronta, versione) -> risultato. Una voce per file: cresce coi libri
#: guardati, non col tempo.
_MEMORIA: Dict[Tuple[str, int], dict] = {}
_LOCK = threading.Lock()

#: Quante volte si e' calcolato davvero (per le prove: la memoria si usa).
CALCOLI = {"indici": 0}


def _in_ordine(nodo):
    """Tutti i nodi sotto `nodo`, in ordine di documento (lui compreso)."""
    pila = [nodo]
    while pila:
        n = pila.pop()
        yield n
        pila.extend(reversed(n.children or []))


def _elementi_con_id(radice, ancora: str) -> List:
    cercati = {ancora, unquote(ancora)}
    return [n for n in _in_ordine(radice) if is_element_node(n) and (n.attribs or {}).get("id") in cercati]


def _testo(elemento) -> str:
    return " ".join("".join(n.data or "" for n in _in_ordine(elemento) if is_text_node(n)).split())


def _carattere_dell_elemento(doc, elemento) -> Optional[int]:
    """Il primo carattere di testo dell'elemento, o del primo testo dopo di
    lui nel file; None se dopo non c'e' piu' testo."""
    indice = doc.index
    run = indice.first_run_within(elemento)
    if run is not None:
        return indice.collapsed_for_run_offset(run, 0)
    visto = False
    for n in _in_ordine(doc.root):
        if n is elemento:
            visto = True
            continue
        if not visto or not is_text_node(n):
            continue
        # I discendenti dell'elemento non hanno testo (sopra): il primo
        # nodo di testo con un tratto, dopo di lui, e' quello giusto.
        run = indice.run_of_text_node(n)
        if run is not None:
            return indice.collapsed_for_run_offset(run, 0)
    return None


def calcola(offsets: List[int], totale: int, documenti, segni) -> List[dict]:
    """
    Le voci con i loro caratteri. `segni`: [(ordine, titolo, livello,
    spine_index, ancora)] nell'ordine dell'indice; `documenti[i]` il
    documento analizzato del file i (si legge solo se serve).
    """
    voci = []
    for ordine, titolo, livello, spine_index, ancora in segni:
        esatta = 0 <= spine_index < len(offsets)
        inizio_file = offsets[spine_index] if esatta else 0
        dentro = 0
        if esatta and ancora:
            doc = documenti[spine_index] if spine_index in documenti else None
            trovato = None
            if doc is not None:
                elementi = _elementi_con_id(doc.root, ancora)
                if elementi:
                    scelto = next((e for e in elementi if chapter_resolver._same_title(_testo(e), titolo)),
                                  elementi[0])
                    trovato = _carattere_dell_elemento(doc, scelto)
                    if trovato is None:
                        # L'ancora c'e' ma dopo non c'e' testo: la voce sta
                        # alla fine del file.
                        fine_file = offsets[spine_index + 1] if spine_index + 1 < len(offsets) else totale
                        trovato = fine_file - inizio_file
            if trovato is None:
                esatta = False
            else:
                dentro = trovato
        voci.append({"order": ordine, "title": titolo, "level": livello, "spine_index": spine_index,
                     "anchor": ancora, "char_start": min(totale, inizio_file + dentro), "exact": esatta})
    for i, voce in enumerate(voci):
        fine = totale
        for dopo in voci[i + 1:]:
            if dopo["level"] <= voce["level"]:
                fine = dopo["char_start"]
                break
        # Un indice fuori ordine (una voce dopo che punta prima) non da' una
        # lunghezza negativa: la voce finisce dove comincia.
        voce["char_end"] = max(voce["char_start"], fine)
    return voci


def _segni_del_libro(epub_path: str, book_id) -> List[tuple]:
    """Le voci dell'indice coi loro file, dalla memoria di chapter_resolver."""
    try:
        libro = chapter_resolver._libro(epub_path, book_id)
    except Exception:
        return []
    if libro is None:
        return []
    visti, segni = set(), []
    for s in libro.segni:
        if s.voce.ordine in visti:
            continue
        visti.add(s.voce.ordine)
        segni.append((s.voce.ordine, s.voce.titolo, s.voce.livello, s.spine_index, s.ancora))
    segni.sort(key=lambda x: x[0])
    return segni


def indice_del_libro(db: Session, book_id: int) -> dict:
    """
    `{"status", "book_chars", "entries"}` per un libro. `status`: `ok`,
    `book_missing` (il file non c'e'), `not_epub`, `no_toc` (l'indice non si
    legge o e' vuoto), `failed` (il testo non si legge).
    """
    from . import fingerprints
    from .letture_service import _il_file_del_libro, _mappa_del_libro
    from .position_converter.core import CONVERTER_VERSION

    mancanza, percorso = _il_file_del_libro(db, book_id)
    if mancanza:
        return {"status": mancanza, "book_chars": None, "entries": []}
    impronta = fingerprints.live(db, book_id, "EPUB")
    chiave = (impronta.file_hash, CONVERTER_VERSION) if impronta and impronta.file_hash else None
    if chiave:
        with _LOCK:
            if chiave in _MEMORIA:
                return _MEMORIA[chiave]
    try:
        offsets, totale, documenti = _mappa_del_libro(db, impronta.file_hash if impronta else None, percorso)
        # La mappa appena fatta si salva (come nella conversione delle righe).
        db.commit()
    except Exception:
        db.rollback()
        return {"status": "failed", "book_chars": None, "entries": []}
    if not offsets or not totale:
        return {"status": "failed", "book_chars": None, "entries": []}
    segni = _segni_del_libro(percorso, book_id)
    CALCOLI["indici"] += 1
    esito = {"status": "ok" if segni else "no_toc", "book_chars": totale,
             "entries": calcola(offsets, totale, documenti, segni)}
    if chiave:
        with _LOCK:
            _MEMORIA[chiave] = esito
    return esito
