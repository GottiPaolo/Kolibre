"""
I doppioni, e come si decide cosa farne.

La pipeline e' questa, e l'ordine conta piu' di quanto sembri:

  0. prima i doppioni CERTI, per IMPRONTA (Kolibre 2.0, fase F3, blocco
     C8; il buco E3): due libri della biblioteca con la stessa impronta
     viva (l'MD5 parziale di KOReader, che il server tiene per ogni file in
     `book_fingerprints`) sono lo stesso file in due posti, qualunque cosa
     dicano titolo e autore. Non costa niente — l'impronta e' gia' nella
     tabella — e trova anche quelli che i metadati non accostano mai (un
     titolo scritto in un'altra lingua, un autore mancante). Questi gruppi
     vengono per primi, col `tipo` «stesso_file»; gli altri hanno
     «simili»;
  1. si cercano i candidati per AFFINITA' DI METADATI (titolo + autore);
  2. solo su quelli si calcola un hash vero, perche' hashare un'intera
     biblioteca per trovare tre doppioni sarebbe leggere gigabyte per
     niente;
  3. dove l'hash coincide sono lo STESSO FILE, e lo scarto si puo'
     proporre con un bottone solo;
  4. dove non coincide sono due file diversi dello stesso libro, e allora
     si misura la qualita' (vedi services/qualita_epub.py) e decide una
     persona.

**La misura e' cambiata il 14/11/2026**, e qui cambia una decisione, non una
schermata: la vecchia `epub_quality` dava cinque indizi (integrita', indice,
struttura, CSS, PESO del file), e il peso bastava a far vincere una scansione
pesante su un'edizione curata. La misura nuova guarda indice, struttura,
pulizia (residui di OCR), presentazione e metadati, e il peso non lo guarda
piu' apposta. In piu' porta una risposta che prima non c'era — se il libro si
apre cosi' com'e' (`pronto`) — e un libro che non si apre non vince mai,
nemmeno con cento di punteggio.

L'hash e' uno SHA-256 pieno e non il partial MD5 che il server gia'
calcola per i dispositivi. Quello campiona dodici blocchi da un kilobyte:
basta e avanza per riconoscere un file su un Kindle, non basta per
autorizzare una cancellazione. Se si cancella per conto dell'utente, la
prova dev'essere completa.

**«Stessi capitoli» e' un'idea, SPENTA** (`SAME_BOOK_BY_CHAPTERS`, qui
sotto). Dal 01/12/2026: «stesso libro» per i doppioni, la copia fra
biblioteche (E4) e «Copia ed elimina» (F5) NON e' «stessi capitoli», e non
lo e' mai stato per decisione: vale lo stesso file, byte per byte. Che cosa
voglia dire «stesso libro» e' la domanda aperta D2. Quello che segue descrive il ramo dei
capitoli com'era stato scritto (30/11/2026, piano «metadati nel file
EPUB», fase 8), e che si riaccende solo con l'interruttore. Da quando Kolibre scrive i metadati
dentro gli EPUB (services/epub_aligner.py), due copie dello stesso libro con
titolo, tag o serie diversi in metadata.db hanno byte diversi: lo SHA-256
non le riconosce piu'. Per gli EPUB quindi la prova e' anche l'impronta dei
capitoli (services/chapter_fingerprint.py): uno SHA-256 pieno dei documenti
dello spine, in ordine, senza l'OPF. Due EPUB con la stessa impronta hanno
lo stesso testo negli stessi capitoli — e' la stessa prova che decide se una
copia su un lettore si puo' sovrascrivere senza spostarne le note — e si
trattano come lo stesso file. Lo SHA-256 resta il primo controllo, il piu'
economico; l'impronta vale solo se si e' potuta calcolare su TUTTI E DUE i
file (None non e' mai uguale a None: due EPUB illeggibili non sono lo
stesso libro).
"""

import hashlib
import json
import os
import sqlite3
import re
import unicodedata
from collections import defaultdict
from datetime import datetime
from difflib import SequenceMatcher

from sqlalchemy.orm import Session

from .. import config, models
from ..istanti import quando
from ..logging_utils import log_message
from . import book_records
from ..calibre.functions import string_to_authors
from ..calibre.library import CalibreLibrary
from ..catalog.direct_access import catalog_connection, catalog_library_id
from ..catalog.models import LiveBook
from . import chapter_fingerprint, fingerprints, koreader_hash, qualita_epub

# «Stesso libro» = stesso file, byte per byte (01/12/2026). Con
# True, per gli EPUB conterebbe anche la stessa impronta dei capitoli: nei
# gruppi dei doppioni (chiave_stesso_libro), in gia_nella_biblioteca (la
# copia che salta il libro gia' presente, E4, e «Copia ed elimina», F5).
# Si accende solo per una decisione esplicita (domanda D2).
SAME_BOOK_BY_CHAPTERS = False

# Formati che vale la pena confrontare. Gli altri (immagini, txt) non sono
# libri, e l'elenco e' lo stesso di una precedente migrazione di biblioteca.
FORMATI = ("EPUB", "MOBI", "AZW3", "PDF")

# A parita' di tutto il resto si preferisce l'EPUB, come da nota: e' il
# formato che Kolibre sa leggere, convertire, impaginare e indicizzare.
PREFERENZA_FORMATO = {"EPUB": 3, "AZW3": 2, "MOBI": 1, "PDF": 0}


def _normalizza(testo: str) -> str:
    """
    Titolo o autore ridotti alla loro forma confrontabile.

    Via accenti, punteggiatura, articoli iniziali e spazi doppi. Serve a
    far combaciare "L'Idiota" con "Idiota, L'" e "Dostoevskij, Fedor" con
    "Fëdor Dostoevskij", che sono esattamente le differenze che una
    biblioteca vera contiene.
    """
    t = unicodedata.normalize("NFD", testo or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"^(il|lo|la|i|gli|le|un|uno|una|the|a|an|l)\s+", "", t.strip())
    return re.sub(r"\s+", " ", t).strip()


# I segnaposto di «autore ignoto» non sono un autore (22/11/2026, per
# scelta). Il parser dei metadati scrive la STRINGA «Unknown Author» quando
# l'EPUB non dichiara un creatore, e Calibre usa «Unknown»: trattarli come
# cognomi veri creava un blocco fantasma in cui nessun libro reale abita —
# e nel controllo doppioni dell'ingest un file senza autore non veniva MAI
# accostato a niente, mentre la regola e' l'opposto: senza autore si
# confronta con tutto.
_PLACEHOLDER_AUTHORS = {"unknown author", "unknown", "sconosciuto", "autore sconosciuto"}


def _chiave_autore(autore: str) -> str:
    """
    I cognomi degli autori, ordinati: l'insieme dentro cui cercare
    affinita' di titolo. Un segnaposto di «autore ignoto» torna chiave
    vuota, come un autore assente (vedi _PLACEHOLDER_AUTHORS).

    I cognomi e non i nomi interi perche' "Fedor Dostoevskij" e "F.
    Dostoevskij" sono la stessa persona e devono finire nello stesso
    blocco, mentre includere il nome li separerebbe.

    Il confronto fra titoli avviene SOLO dentro un blocco, e non e' una
    scorciatoia: e' quello che rende la ricerca praticabile. Confrontare
    ogni titolo con ogni altro su 5.843 libri sarebbe diciassette milioni
    di confronti; dentro l'opera di un autore sono qualche decina.
    """
    if (autore or "").strip().lower() in _PLACEHOLDER_AUTHORS:
        return ""
    cognomi = sorted(
        filter(None, (_cognome(a) for a in string_to_authors(autore or "")))
    )
    return "|".join(cognomi)


def _cognome(nome: str) -> str:
    """
    Il cognome dentro un nome d'autore, nelle due forme che una biblioteca
    vera contiene davvero.

    "L'ultima parola" non basta: "Calvino, Italo" darebbe *italo* e
    "Italo Calvino" *calvino*, e i due finirebbero in blocchi diversi pur
    essendo la stessa persona. L'inversione "Cognome, Nome" e' una delle tre
    classi di disordine misurate sui 4.982 autori di una biblioteca reale
    (le altre due sono gli accenti e la punteggiatura), ed e' la piu'
    meccanica da riconoscere: la virgola, per Calibre, non separa due autori
    — quello lo fa '&' — quindi dentro un singolo nome segna la forma
    d'ordinamento, e cio' che la precede e' il cognome.
    """
    grezzo = nome or ""
    if "," in grezzo:
        grezzo = grezzo.split(",", 1)[0]
    parti = _normalizza(grezzo).split()
    return parti[-1] if parti else ""


# Nome pubblico della chiave d'autore. Il controllo doppioni della pagina
# Ingest usa la stessa, e attraversare un nome privato da un altro modulo e'
# il modo in cui due criteri che devono restare identici prendono strade
# diverse senza che nessuno se ne accorga.
chiave_autore = _chiave_autore


# Quanto due titoli devono somigliarsi per finire nello stesso gruppo.
#
# Misurata, non scelta a occhio: sulla biblioteca di prova le tre edizioni
# vere della stessa opera in piu' volumi stanno fra 0,87 e 0,91 — lo stesso
# titolo catalogato una volta con l'articolo, una volta senza e una volta
# con "V1" al posto di "Volume 1" — e la prima coppia NON imparentata sta
# sotto 0,50. In mezzo c'e' parecchio spazio: 0,85 sta dalla parte giusta
# con margine.
#
# Un margine che serve, perche' il costo dei due errori non e' lo stesso:
# un doppione non trovato resta li' in silenzio, un falso positivo chiede
# all'utente di esaminare due libri che non c'entrano — e dopo tre di
# quelli nessuno guarda piu' l'elenco.
SOGLIA_AFFINITA = 0.85


def _numeri(testo: str) -> list:
    """I numeri dentro un titolo, in ordine. "Vol. 2" -> ["2"]."""
    return re.findall(r"\d+", testo or "")


# Le parentesi che non contengono cifre: collana, edizione, provenienza.
#
# Su una biblioteca reale 723 titoli su 7.057 ne hanno almeno una, e 641 di
# quelle sono il solo "(Italian Edition)" che Kindle attacca a tutto. Non
# dicono NIENTE su quale libro sia, e in un confronto di somiglianza pesano
# come testo vero: "La casa grigia (Narrativa) (Italian Edition)" e "La casa
# bianca (Narrativa) (Italian Edition)" sono due romanzi diversi che il
# suffisso condiviso spingeva sopra soglia.
#
# Misurato togliendole: quattro falsi doppioni spariti (le due case di Bang,
# due Manganelli diversi, i due Padre Brown di Chesterton) e cinque doppioni
# veri trovati — sempre lo stesso libro presente due volte, una con il
# suffisso e una senza, che e' esattamente il modo in cui nascono.
#
# Le parentesi CON cifre restano dove sono: "(Vol. 2)" distingue due tomi, e
# toglierla disinnescherebbe la regola dei numeri qui sotto.
_PARENTESI_SENZA_CIFRE = re.compile(r"\((?!\s*\d)[^()\d]*\)")


def _senza_collana(titolo: str) -> str:
    return _PARENTESI_SENZA_CIFRE.sub(" ", titolo or "")


def affinita_titoli(a: str, b: str) -> float:
    """
    Quanto due titoli si somigliano, con una regola in piu' sui NUMERI.

    Se entrambi i titoli contengono cifre e le cifre sono diverse, non
    sono lo stesso libro — e non importa quanto si somiglino le lettere.
    "Guerra e pace vol. 1" e "Guerra e pace vol. 2" stanno sopra 0,95 di
    somiglianza testuale: senza questa regola un'opera in dieci tomi
    diventa un unico gruppo di doppioni, e accorparlo cancellerebbe nove
    volumi veri.

    Trovato provando: nella biblioteca di prova "Magazzino 00" e
    "Magazzino 07" dello stesso autore finivano insieme, e con loro altri
    quindici gruppi inventati.

    I numeri si confrontano come INSIEME e non in ordine, perche' "Vol. 1"
    e "1 - Volume" sono lo stesso; e la regola scatta solo se li hanno
    tutti e due: un titolo con l'indicazione del tomo e uno senza possono
    benissimo essere la stessa edizione catalogata in due modi, che e'
    proprio il caso delle tre edizioni citate in SOGLIA_AFFINITA.

    Prima del confronto cadono le parentesi di collana/edizione: vedi
    `_PARENTESI_SENZA_CIFRE`.
    """
    na, nb = _normalizza(_senza_collana(a)), _normalizza(_senza_collana(b))
    ca, cb = _numeri(na), _numeri(nb)
    if ca and cb and sorted(int(x) for x in ca) != sorted(int(x) for x in cb):
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def sha256(percorso: str) -> str | None:
    """L'hash intero del file. None se non si legge."""
    try:
        h = hashlib.sha256()
        with open(percorso, "rb") as f:
            for blocco in iter(lambda: f.read(1024 * 1024), b""):
                h.update(blocco)
        return h.hexdigest()
    except OSError as e:
        # Un file non hashabile rompe la prova «stesso file» del suo gruppo
        # e lo fa sembrare solo «non misurabile»: va detto quale file era.
        log_message("warning", "duplicates",
                    f"File could not be read for hashing: '{os.path.basename(percorso)}' ({e})")
        return None


def nomi_file(cartella_biblioteca: str) -> dict:
    """
    (id libro, FORMATO) -> nome del file, come lo sa Calibre.

    Si legge dalla tabella `data`, che e' l'unico posto dove il nome vero
    e' scritto: i file importati da altrove non seguono la convenzione
    Calibre — nella biblioteca di prova ce n'e' uno chiamato "Titolo
    (z-library.sk, 1lib.sk, z-lib.sk).epub" — quindi comporlo da titolo e
    autore non funziona.

    E nemmeno funziona guardare nella cartella e prendere il primo file
    con l'estensione giusta, che era la prima versione di questa funzione:
    dove `path` e' vuoto o due libri condividono una cartella, ogni libro
    si vedeva attribuito lo STESSO file. Su una funzione che poi autorizza
    una cancellazione, indovinare non e' accettabile.

    Nella 1.x il nome si leggeva da `data` nel metadata.db; con il
    catalogo in app.db (Kolibre 2.0) sta in `book_files`, e il libro e'
    `books.id` (dal cambio dell'id, migrazione 30). Se il catalogo non si legge,
    ogni libro della biblioteca risulta senza file, quindi non misurabile:
    `_righe_dal_catalogo` lo scrive nel log.
    """
    righe = _righe_dal_catalogo(
        cartella_biblioteca,
        "SELECT b.id, f.format, f.file_name FROM book_files f "
        "JOIN live_books b ON b.id = f.book_id "
        "WHERE b.library_id = ?")
    return {(r[0], (r[1] or "").upper()): r[2] for r in righe or []}


def _righe_dal_catalogo(cartella_biblioteca: str, sql: str) -> list | None:
    """
    Le righe di una interrogazione sui file di una biblioteca, nel catalogo
    in app.db. `sql` riceve l'id della biblioteca come unico parametro, e la
    sua prima colonna e' l'id del libro (`books.id`, lo stesso che danno la
    porta e le impronte). None se la biblioteca non c'e' o non si legge, come prima
    un metadata.db assente.

    SQL qui e non un metodo della porta: la porta da' i formati di UN libro
    (`get_formats`), e qui servono quelli di tutta la biblioteca in una
    interrogazione sola.
    """
    nome = os.path.basename(os.path.normpath(cartella_biblioteca))
    try:
        with catalog_connection() as conn:
            lib_id = catalog_library_id(conn, nome)
            if lib_id is None:
                return None
            return [tuple(r) for r in conn.execute(sql, (lib_id,))]
    except sqlite3.Error as e:
        log_message("warning", "duplicates",
                    f"The catalog could not be queried for the files of '{nome}' ({e})")
        return None


def _file_del_libro(cartella_biblioteca: str, libro: dict, nomi: dict) -> list:
    """
    I file veri di un libro, uno per formato.

    Un formato senza il suo nome in `data`, o il cui file non esiste sul
    disco, viene SALTATO: meglio un libro che risulta non misurabile —
    caso che la pipeline sa gestire, si ferma e chiede — di un libro a cui
    e' stato attribuito il file di un altro.
    """
    cartella = os.path.join(cartella_biblioteca, libro.get("path") or "")
    fuori = []
    for fmt in {f.upper() for f in (libro.get("formats") or [])} & set(FORMATI):
        nome = nomi.get((libro["id"], fmt))
        if not nome:
            continue
        percorso = os.path.join(cartella, f"{nome}.{fmt.lower()}")
        if os.path.exists(percorso):
            fuori.append({"formato": fmt, "percorso": percorso})
    return fuori


def _coppie_distinte(db: Session) -> set:
    return {r.chiave for r in db.query(models.DuplicatiDistinti).all()}


def trova_doppioni(db: Session, biblioteca: str, limite_gruppi: int = 200) -> dict:
    """
    I gruppi di libri che potrebbero essere lo stesso, DENTRO una sola
    biblioteca: prima quelli con lo stesso file (stessa impronta viva,
    `tipo` «stesso_file»), poi quelli simili per titolo e autore (`tipo`
    «simili»). Vedi la testa del modulo, passo 0.

    Una sola, per scelta: lo stesso libro presente in due
    biblioteche diverse non e' un problema da segnalare. Fra una
    biblioteca personale e un magazzino la sovrapposizione e' il
    funzionamento normale — e' proprio cosi' che un libro passa dal
    secondo alla prima — e trattarla come un doppione riempirebbe la coda
    di lavoro di cose che nessuno vuole risolvere.
    """
    per_autore = defaultdict(list)
    try:
        cartella = config.library_path(biblioteca)
        libri = CalibreLibrary(cartella).list_books()
        mappa_nomi = nomi_file(cartella)
    except Exception as e:
        # Il risultato vuoto e' indistinguibile da «nessun doppione»: la
        # differenza fra le due cose sta solo in questa riga.
        log_message("error", "duplicates",
                    f"Library '{biblioteca}' could not be read ({type(e).__name__}): duplicate search aborted, empty result returned")
        return {"gruppi": [], "gruppi_totali": 0, "non_mostrati": 0}

    for b in libri:
        chiave = _chiave_autore(b.get("author") or "")
        if not chiave or not (b.get("title") or "").strip():
            continue
        per_autore[chiave].append({
            "library": biblioteca, "cartella": cartella, "libro": b, "nomi": mappa_nomi,
        })

    distinte = _coppie_distinte(db)

    # ── 0. Lo stesso file: i doppioni per impronta ───────────────────
    # Un libro di un gruppo «stesso file» non entra nei gruppi per
    # metadati, tranne il primo (il numero piu' basso, quello che
    # l'accorpamento terrebbe): cosi' nessun libro sta in due gruppi da
    # accorpare, e una terza edizione simile per titolo resta accanto al
    # libro che restera'.
    per_id = {b["id"]: b for b in libri}
    stessi = []
    gia_in_un_gruppo = set()
    for chiave, ids, formati in _stesso_file(db, biblioteca, set(per_id)):
        voci = [{"library": biblioteca, "cartella": cartella, "libro": per_id[i], "nomi": mappa_nomi}
                for i in ids]
        if _tutte_distinte(voci, distinte):
            continue
        stessi.append((chiave, voci, formati))
        gia_in_un_gruppo |= set(ids[1:])
    stessi.sort(key=lambda g: (-len(g[1]), g[0]))
    for chiave_autore in list(per_autore):
        per_autore[chiave_autore] = [v for v in per_autore[chiave_autore]
                                     if v["libro"]["id"] not in gia_in_un_gruppo]

    gruppi = []
    for chiave_autore, voci in per_autore.items():
        if len(voci) < 2:
            continue
        for gruppo in _raggruppa_per_affinita(voci):
            if len(gruppo) < 2:
                continue
            # Se OGNI coppia del gruppo e' gia' stata dichiarata distinta,
            # il gruppo e' chiuso e non va riproposto.
            if _tutte_distinte(gruppo, distinte):
                continue
            gruppi.append((f"{chiave_autore}|{_normalizza(gruppo[0]['libro']['title'])}", gruppo))

    # Prima i gruppi piu' numerosi: sono quelli dove si guadagna di piu' a
    # decidere, e dove un errore di raggruppamento si vede subito. Ma tutti
    # DOPO quelli dello stesso file, che sono certi.
    gruppi.sort(key=lambda g: (-len(g[1]), g[0]))
    tutti = [(chiave, voci, formati) for chiave, voci, formati in stessi] + \
        [(chiave, voci, None) for chiave, voci in gruppi]
    troncati = max(0, len(tutti) - limite_gruppi)

    fuori = []
    for chiave, voci, formati in tutti[:limite_gruppi]:
        gruppo = _descrivi_gruppo(chiave, voci, distinte)
        gruppo["tipo"] = TIPO_STESSO_FILE if formati else TIPO_SIMILI
        gruppo["formati_stesso_file"] = formati or []
        fuori.append(gruppo)
    return {"gruppi": fuori, "gruppi_totali": len(tutti), "non_mostrati": troncati}


#: Il `tipo` di un gruppo: «stesso_file» (la stessa impronta viva, un
#: doppione certo) o «simili» (titolo e autore affini, un indizio).
TIPO_STESSO_FILE = "stesso_file"
TIPO_SIMILI = "simili"


def _stesso_file(db: Session, biblioteca: str, ids_vivi: set) -> list:
    """
    I gruppi di libri della biblioteca che hanno un file con la stessa
    impronta viva e verificata: (chiave, id dei libri in ordine, formati
    in comune).

    Transitivo: se A e B hanno lo stesso EPUB e B e C lo stesso PDF, i tre
    sono un gruppo solo (si accorpa su un libro). Contano solo i libri che
    la porta elenca (`ids_vivi`): un'impronta di un libro che non c'e' piu'
    non fa un doppione.

    **Perche' basta l'impronta per dire «stesso file», e non per
    cancellare.** L'MD5 parziale campiona il file a pezzi: due file diversi
    con la stessa impronta sono possibili in teoria e mai visti in pratica,
    abbastanza per metterli in cima come certi. L'accorpamento automatico
    resta pero' legato allo SHA-256 pieno (`identici`, calcolato da
    `_descrivi_gruppo` come per gli altri gruppi): la prova per cancellare
    dev'essere completa, come dice la testa del modulo.
    """
    per_impronta = defaultdict(set)
    formato_di = {}
    for f in fingerprints.live_of_library(db, biblioteca):
        # Solo le impronte VERIFICATE, calcolate dal server sul suo file.
        # Una non verificata viene da un lettore (l'accoppiamento a mano
        # registra l'impronta della copia del lettore sul libro scelto): non
        # descrive il file del server, e due libri non sono lo stesso file
        # perche' un lettore li ha accoppiati alla stessa copia.
        if f.book_id in ids_vivi and f.verified:
            per_impronta[f.file_hash].add(f.book_id)
            formato_di[f.file_hash] = f.format
    condivise = {h: ids for h, ids in per_impronta.items() if len(ids) > 1}
    if not condivise:
        return []

    # Le componenti connesse: un libro e' un nodo, un'impronta condivisa
    # un arco fra tutti i suoi libri.
    capo = {}

    def trova(x):
        while capo.setdefault(x, x) != x:
            capo[x] = capo[capo[x]]
            x = capo[x]
        return x

    for ids in condivise.values():
        primo, *altri = sorted(ids)
        for i in altri:
            capo[trova(i)] = trova(primo)
    componenti = defaultdict(lambda: {"ids": set(), "impronte": set()})
    for h, ids in condivise.items():
        c = componenti[trova(min(ids))]
        c["ids"] |= ids
        c["impronte"].add(h)
    return [(f"{TIPO_STESSO_FILE}|{min(c['impronte'])}", sorted(c["ids"]),
             sorted({formato_di[h] for h in c["impronte"]}))
            for c in componenti.values()]


def _raggruppa_per_affinita(voci: list) -> list:
    """
    Dentro l'opera di un autore, mette insieme i titoli che si somigliano.

    Aggregazione avida e TRANSITIVA: se A somiglia a B e B a C, i tre
    finiscono insieme anche quando A e C da soli starebbero appena sotto
    soglia. E' voluto — sono proprio le tre edizioni della stessa opera con
    titoli scritti in tre modi, il caso da cui questa funzione nasce — e il
    rischio di catena resta piccolo perche' il confronto avviene gia'
    dentro un solo autore.
    """
    gruppi: list = []
    for v in voci:
        titolo = v["libro"].get("title") or ""
        for g in gruppi:
            if any(affinita_titoli(titolo, m["libro"].get("title") or "") >= SOGLIA_AFFINITA for m in g):
                g.append(v)
                break
        else:
            gruppi.append([v])
    return gruppi


def _tutte_distinte(voci: list, distinte: set) -> bool:
    for i in range(len(voci)):
        for j in range(i + 1, len(voci)):
            k = models.chiave_coppia(voci[i]["libro"]["id"], voci[j]["libro"]["id"])
            if k not in distinte:
                return False
    return True


def _descrivi_gruppo(chiave: str, voci: list, distinte: set) -> dict:
    """
    Un gruppo con tutto quello che serve a decidere: hash, qualita',
    formati, dimensione.

    L'hash si calcola QUI e non prima: e' il passo 2 della pipeline, e
    girare su tutta la biblioteca invece che sui candidati vorrebbe dire
    leggere ogni file del server per trovare tre doppioni.
    """
    membri = []
    for v in voci:
        b = v["libro"]
        file = _file_del_libro(v["cartella"], b, v["nomi"])
        # Il file migliore di questo libro e' quello su cui si decide: un
        # libro con epub+pdf vale quanto il suo epub.
        file.sort(key=lambda f: -PREFERENZA_FORMATO.get(f["formato"], 0))
        principale = file[0] if file else None
        qualita = _qualita_del_file(principale["percorso"], principale["formato"]) if principale else None
        impronta_capitoli = (
            chapter_fingerprint.chapter_fingerprint(principale["percorso"])
            if SAME_BOOK_BY_CHAPTERS and principale and principale["formato"] == "EPUB" else None
        )
        membri.append({
            "library": v["library"],
            "id": b["id"],
            "title": b.get("title"),
            "author": b.get("author"),
            "formats": b.get("formats") or [],
            "size": b.get("size") or 0,
            "date_added": b.get("date_added"),
            "formato_principale": principale["formato"] if principale else None,
            "hash": sha256(principale["percorso"]) if principale else None,
            "impronta_capitoli": impronta_capitoli,
            "qualita": qualita["punteggio"] if qualita else None,
            "qualita_dettaglio": _dettaglio(qualita),
            "leggibile": qualita["leggibile"] if qualita else None,
            "pronto": qualita["pronto"] if qualita else None,
        })

    # Sottogruppi a hash identico: quelli sono lo STESSO file, e per loro
    # la decisione e' meccanica. La chiave e' lo SHA-256 del file; con
    # SAME_BOOK_BY_CHAPTERS acceso (oggi no) per un EPUB sarebbe l'impronta
    # dei capitoli: vedi chiave_stesso_libro.
    per_hash = defaultdict(list)
    for m in membri:
        chiave_file = chiave_stesso_libro(m)
        if chiave_file:
            per_hash[chiave_file].append(m["id"])
    identici = [ids for ids in per_hash.values() if len(ids) > 1]

    return {
        "chiave": chiave,
        "titolo": membri[0]["title"],
        "autore": membri[0]["author"],
        "membri": membri,
        "identici": identici,
        # Il migliore per qualita', a parita' il formato preferito, a
        # parita' il piu' grande. None quando nessuno e' misurabile: e'
        # proprio il caso in cui l'automatismo deve fermarsi.
        "migliore": _migliore(membri),
    }


def chiave_stesso_libro(membro: dict):
    """
    La chiave per cui due membri di un gruppo sono lo stesso libro: lo
    SHA-256 del file, o None (non misurabile: non e' uguale a niente). Con
    SAME_BOOK_BY_CHAPTERS acceso (oggi no), per un EPUB leggibile prima
    l'impronta dei capitoli.
    """
    if SAME_BOOK_BY_CHAPTERS and membro.get("impronta_capitoli"):
        return ("capitoli", membro["impronta_capitoli"])
    if membro.get("hash"):
        return ("file", membro["hash"])
    return None


def _migliore(membri: list) -> int | None:
    misurabili = [m for m in membri if m["qualita"] is not None]
    if not misurabili:
        return None
    return max(
        misurabili,
        key=lambda m: (
            m["qualita"],
            PREFERENZA_FORMATO.get(m["formato_principale"] or "", -1),
            m["size"] or 0,
        ),
    )["id"]


def dichiara_distinti(db: Session, coppie: list) -> int:
    """Ricorda che queste coppie non sono lo stesso libro. Ogni coppia e'
    `{"book_a": id, "book_b": id}` (`books.id`); una coppia con un libro che
    non c'e' si salta, invece di far cadere la chiave esterna."""
    gia = _coppie_distinte(db)
    nuove = 0
    for c in coppie:
        a, b = int(c["book_a"]), int(c["book_b"])
        k = models.chiave_coppia(a, b)
        if k in gia or a == b:
            continue
        if db.query(LiveBook.id).filter(LiveBook.id.in_((a, b))).count() < 2:
            continue
        db.add(models.DuplicatiDistinti(chiave=k, book_a=min(a, b), book_b=max(a, b)))
        gia.add(k)
        nuove += 1
    db.commit()
    return nuove


# ── Decidere ─────────────────────────────────────────────────────────────

# Di quanto il migliore deve staccare gli altri perche' l'automatismo se la
# senta. Cinque punti su cento sono poco in assoluto ed e' voluto: il vero
# freno e' il dominio su OGNI criterio, questo serve solo a scartare i
# pareggi tecnici.
STACCO_MINIMO = 5


CRITERI = ("indice", "struttura", "pulizia", "presentazione", "metadati")


def _qualita_del_file(percorso: str, formato: str):
    """
    Il punteggio di un file qualsiasi.

    Solo gli EPUB si sanno misurare davvero. Per gli altri formati si torna
    `None` — «non lo so» — invece di inventare un numero: e' proprio il caso
    in cui un accorpamento automatico deve fermarsi e chiedere.
    """
    if (formato or "").upper() != "EPUB":
        return None
    try:
        return qualita_epub.qualita_epub(percorso)
    except Exception as e:
        # Un file che fa cadere la misura e' un file di cui non si sa niente,
        # e «non si sa niente» qui vuol dire che non si accorpa. Ma quale
        # file fosse va scritto: la misura non dovrebbe mai cadere.
        log_message("warning", "duplicates",
                    f"Quality measurement crashed on '{os.path.basename(percorso)}' ({type(e).__name__}): the file stays unmeasured")
        return None


def _dettaglio(qualita):
    """
    Le dimensioni nella forma che la pagina Doppioni gia' si aspetta:
    `{nome: {"punteggio": 0-100}}`. La misura nuova le da' come numeri secchi;
    l'involucro sta qui e non nel modulo della misura, che resta puro.
    """
    if not qualita:
        return None
    return {k: {"punteggio": v} for k, v in (qualita.get("dimensioni") or {}).items()}


def domina(vincitore: dict, altri: list) -> bool:
    """
    Se il perdente perde su TUTTI i fronti — la regola di partenza.

    Tradotta con cura, perche' la prima stesura la prendeva alla lettera
    ("strettamente meglio su ogni criterio") e non scattava mai: due file
    sani hanno entrambi integrita' 100, e piu' intatto di intatto non si
    puo' essere. Chiedere il segno di maggiore su una scala che ha un
    tetto raggiungibile significa chiedere l'impossibile.

    Quello che conta davvero e' l'altra meta': NESSUN criterio in cui il
    perdente sia migliore. Se il file che sta per essere accorpato ha un
    indice migliore, o pesa di piu' perche' contiene immagini che l'altro
    non ha, il punteggio complessivo sta nascondendo qualcosa e la
    decisione torna a una persona.

    Quindi: il vincitore non e' mai sotto su niente, e stacca di almeno
    STACCO_MINIMO in totale. Sulle tre edizioni citate sopra (87, 85, 85) non
    scatta — lo stacco e' due — ed e' giusto cosi'.
    """
    mio = vincitore.get("qualita_dettaglio")
    if not mio or vincitore.get("qualita") is None:
        return False
    # Un libro che il lettore non apre non vince mai, per quanto sia fatto
    # bene dentro: «pronto» e «punteggio» sono due domande diverse (vedi
    # services/qualita_epub.py), e tenere la copia che non si apre sarebbe
    # il peggiore degli errori possibili qui.
    if vincitore.get("pronto") is False:
        return False
    for a in altri:
        suo = a.get("qualita_dettaglio")
        # Un file non misurabile non e' un file peggiore: e' un file di cui
        # non si sa niente, e ci si ferma.
        if not suo or a.get("qualita") is None:
            return False
        if vincitore["qualita"] - a["qualita"] < STACCO_MINIMO:
            return False
        for criterio in CRITERI:
            # Un dettaglio PARZIALE arriva davvero: per un file illeggibile
            # la misura torna presto, senza nessuna dimensione (un EPUB
            # troncato a meta' download e' il caso di punta). Prima bastava
            # un file cosi' per rendere la pagina Doppioni un 500 permanente,
            # quindi il controllo resta anche ora che la guardia qui sopra
            # dovrebbe averlo gia' fermato: a questo punto si sta decidendo
            # di cancellare un file, e due controlli costano meno di uno.
            if criterio not in mio or criterio not in suo:
                return False
            if mio[criterio]["punteggio"] < suo[criterio]["punteggio"]:
                return False
    return True


def ha_roba_dell_utente(db: Session, book_id: int) -> bool:
    """
    Se su questo libro c'e' qualcosa che l'utente ha prodotto: note, o ore
    di lettura. Le ore sono le righe di lettura, di qualunque tipo, fonte e
    persona (A7g, 26/12/2026: prima le sessioni).

    Regola ferma: un libro cosi' si preserva A PRESCINDERE. Non e' un
    di piu' — le note sono ancorate al testo di QUELLA edizione, e le ore
    sono un fatto accaduto. Un automatismo che le sposta altrove fa una
    scommessa; un automatismo che si ferma no.
    """
    if db.query(models.Highlight).filter(models.Highlight.book_id == book_id).first():
        return True
    return bool(db.query(models.RigaDiLettura.id).filter(
        models.RigaDiLettura.book_id == book_id).first())


def accorpa(db: Session, tenere: int, scartare: int) -> dict:
    """
    Sposta sul libro da tenere tutto quello che era attaccato all'altro, e
    poi lo toglie dal catalogo.

    ACCORPARE e non scartare: posizioni, sessioni,
    accoppiamenti di hash e note passano al vincitore invece di sparire con
    il perdente.

    Le note migrano con il loro TESTO ma senza la loro posizione: il CFI
    puntava dentro l'altro file e li' non vale piu' niente. Azzerare
    cfi/position_status le rimette nella conversione normale, che le
    riaggancia cercando il loro testo nel nuovo libro — lo stesso
    meccanismo gia' usato quando si accoppia una nota orfana. Se il passo
    non c'e' (edizioni con traduzioni diverse, per dire) la nota sopravvive
    come testo senza posizione: non si perde niente in silenzio.

    `tenere` e `scartare` sono id di libri (`books.id`).

    NON committa: decide il chiamante, cosi' l'operazione puo' unirsi alla
    cancellazione del libro nella stessa transazione.
    """
    id_da, id_a = int(scartare), int(tenere)

    note = db.query(models.Highlight).filter(models.Highlight.book_id == id_da).count()

    book_records.release_book(db, id_da, migrate_to=id_a)

    # Le note migrate perdono l'ancora: si riconverte tutto il libro, che e'
    # piu' semplice e piu' sicuro che indovinare quali erano le arrivate.
    db.query(models.Highlight).filter(models.Highlight.book_id == id_a).update(
        {"cfi_start": None, "cfi_end": None, "position_status": None},
        synchronize_session=False,
    )

    # Il conteggio caratteri resta appeso a un libro che non esiste piu'
    # (release_book non lo tocca, ne' sul percorso di cancellazione ne' su
    # quello di spostamento). La cascata della chiave esterna lo toglierebbe
    # alla cancellazione del libro, ma il chiamante puo' cancellarlo dopo, o
    # da un'altra connessione (la porta): qui si toglie subito, nella stessa
    # transazione. (Fino ad A7j, 26/12/2026, anche la copertura.)
    db.query(models.BookTextStats).filter(models.BookTextStats.book_id == id_da).delete(synchronize_session=False)

    # I dati dell'edizione (metadati M1): il libro che resta prende quelli
    # che non ha, senza perdere i suoi.
    from . import book_edition
    book_edition.copia(db, id_da, id_a, solo_i_vuoti=True)

    return {"note_migrate": note}


def cosa_si_puo_fare(db: Session, gruppo: dict) -> dict:
    """
    Cosa si puo' fare su questo gruppo, distinguendo la PROVA
    dall'INDIZIO. Sono due cose diverse e devono restare separate anche
    nel nome, o prima o poi qualcuno tratta la seconda come la prima.

    `automatico=True` SOLO quando i file sono identici byte per byte (con
    `SAME_BOOK_BY_CHAPTERS` acceso anche, per gli EPUB, con la stessa
    impronta dei capitoli: vedi la testa del modulo; oggi e' spento).
    Li' non serve credere a niente: due file con lo stesso SHA-256 sono lo
    stesso file, e tenerne uno solo e' una constatazione. Vale anche se il
    raggruppamento fosse sbagliato a monte — restano identici comunque.

    In tutti gli altri casi `automatico=False`, per quanto netto sia il
    punteggio, e per una ragione precisa: la qualita' risponde a
    "quale dei due e' migliore", ma da' per scontato "sono lo stesso
    libro", e quella certezza viene da una somiglianza di titolo sopra
    0,85 — un indizio forte, non una prova. Un falso positivo li' dentro
    piu' un accorpamento automatico fa sparire un libro che non c'entrava
    niente, e nessuno se ne accorge finche' non lo cerca.

    Quando il punteggio e' netto si offre un SUGGERIMENTO: quale tenere,
    gia' scelto, a un clic di distanza. La differenza fra suggerire e fare
    e' tutta la sicurezza di questa funzione.

    Poi il freno di sempre: mai su un libro che ha note o righe di
    lettura.
    """
    membri = gruppo["membri"]
    per_id = {m["id"]: m for m in membri}
    niente = {
        "automatico": False, "suggerimento": None,
        "tenere": None, "scartare": [], "trattenuti": [],
    }

    def senza_roba_dell_utente(ids: list) -> tuple:
        tengono = [i for i in ids if not ha_roba_dell_utente(db, i)]
        return tengono, [i for i in ids if i not in tengono]

    # ── La prova: stesso file ────────────────────────────────────────
    if gruppo["identici"]:
        ids = sorted(gruppo["identici"][0])
        scartare, trattenuti = senza_roba_dell_utente(ids[1:])
        if not scartare:
            return {**niente, "trattenuti": trattenuti}
        return {
            "automatico": True, "suggerimento": "identici",
            "tenere": ids[0], "scartare": scartare, "trattenuti": trattenuti,
        }

    # ── L'indizio: file diversi, uno nettamente migliore ─────────────
    migliore = gruppo.get("migliore")
    if migliore is None:
        return niente
    altri = [m for m in membri if m["id"] != migliore]
    if not altri or not domina(per_id[migliore], altri):
        return niente
    scartare, trattenuti = senza_roba_dell_utente([m["id"] for m in altri])
    if not scartare:
        return {**niente, "trattenuti": trattenuti}
    return {
        # File diversi: si propone, non si fa.
        "automatico": False, "suggerimento": "qualita",
        "tenere": migliore, "scartare": scartare, "trattenuti": trattenuti,
    }


# ── La ricerca tenuta da parte ───────────────────────────────────────────
#
# Cercare i doppioni costa: per sapere se due file sono lo stesso si
# leggono dal disco e se ne calcola lo SHA-256. Rifarlo a ogni apertura
# della pagina vuol dire aspettare ogni volta, e rifarlo dopo ogni azione
# vuol dire che l'azione sembra non aver fatto niente.
#
# Quindi il risultato si conserva, e si aggiorna in due modi diversi: per
# intero quando si chiede una nuova ricerca, e per SOTTRAZIONE quando si
# accorpa o si dichiara una coppia distinta. E' il secondo che rende la
# pagina viva — il gruppo esce dall'elenco subito, senza rileggere un byte.


#: La forma della ricerca conservata. «2»: dal cambio dell'id (migrazione 30)
#: gli id dei membri sono `books.id`. Una ricerca salvata prima porta i
#: numeri vecchi, che adesso indicano altri libri: «accorpa i file identici»
#: lavora proprio su quella, e cancellerebbe libri sbagliati. Una ricerca di
#: un'altra forma vale quindi «mai fatta», e si rifa'.
FORMA_SCANSIONE = 2


def leggi_scansione(db: Session, biblioteca: str) -> dict | None:
    riga = db.query(models.DoppioniScansione).filter(
        models.DoppioniScansione.ambito == biblioteca
    ).first()
    if not riga:
        return None
    try:
        dati = json.loads(riga.risultato_json)
    except ValueError:
        # Riga presente ma illeggibile: alla pagina sembra che la ricerca
        # non sia mai stata fatta, e rifarla sistema. Ma va distinto da
        # «mai fatta», o il guasto non ha nessun posto dove vedersi.
        log_message("warning", "duplicates",
                    f"Saved duplicate scan for '{biblioteca}' is not readable JSON: it will look as if no scan was ever run")
        return None
    if not isinstance(dati, dict) or dati.pop("forma", None) != FORMA_SCANSIONE:
        log_message("info", "duplicates",
                    f"Saved duplicate scan for '{biblioteca}' is from before the change of book ids: "
                    f"it counts as never run")
        return None
    dati["calcolato_il"] = quando(riga.calcolato_il)
    return dati


def salva_scansione(db: Session, biblioteca: str, risultato: dict) -> None:
    riga = db.query(models.DoppioniScansione).filter(
        models.DoppioniScansione.ambito == biblioteca
    ).first()
    if not riga:
        riga = models.DoppioniScansione(ambito=biblioteca, risultato_json="{}")
        db.add(riga)
    # `calcolato_il` viene ricalcolato dalla riga in lettura: non va nel
    # JSON, o una sottrazione successiva lo riscriverebbe come se fosse
    # stata rifatta la ricerca.
    riga.risultato_json = json.dumps({**{k: v for k, v in risultato.items() if k != "calcolato_il"},
                                      "forma": FORMA_SCANSIONE})
    riga.calcolato_il = datetime.utcnow()
    db.commit()


def cerca_e_conserva(db: Session, biblioteca: str) -> dict:
    risultato = trova_doppioni(db, biblioteca)
    for g in risultato["gruppi"]:
        g["azioni"] = cosa_si_puo_fare(db, g)
    salva_scansione(db, biblioteca, risultato)
    # Una ricerca esplicita, una riga: e' il riepilogo che data la scansione
    # conservata quando la si rilegge fra un mese.
    log_message("info", "duplicates",
                f"Duplicates: {risultato['gruppi_totali']} groups found in '{biblioteca}'"
                + (f" ({risultato['non_mostrati']} not shown)" if risultato.get("non_mostrati") else ""))
    return leggi_scansione(db, biblioteca) or risultato


def togli_libri(db: Session, biblioteca: str, ids: list) -> None:
    """
    Toglie dei libri dal risultato conservato, senza rifare la ricerca.

    Un gruppo che scende sotto i due membri non e' piu' un doppione e
    sparisce: e' quello che deve succedere dopo un accorpamento.
    """
    dati = leggi_scansione(db, biblioteca)
    if not dati:
        return
    fuori = []
    for g in dati.get("gruppi", []):
        g["membri"] = [m for m in g["membri"] if m["id"] not in ids]
        if len(g["membri"]) < 2:
            continue
        # Gli hash identici vanno ripuliti anche loro, o un gruppo
        # continuerebbe a dirsi "automatico" per un libro che non c'e' piu'.
        g["identici"] = [
            [i for i in gruppo if i not in ids]
            for gruppo in g.get("identici", [])
        ]
        g["identici"] = [gruppo for gruppo in g["identici"] if len(gruppo) > 1]
        g["azioni"] = cosa_si_puo_fare(db, g)
        fuori.append(g)
    dati["gruppi"] = fuori
    dati["gruppi_totali"] = len(fuori) + dati.get("non_mostrati", 0)
    salva_scansione(db, biblioteca, dati)


def togli_gruppo(db: Session, biblioteca: str, chiave: str) -> None:
    """Toglie un gruppo intero: serve dopo "sono libri distinti"."""
    dati = leggi_scansione(db, biblioteca)
    if not dati:
        return
    dati["gruppi"] = [g for g in dati.get("gruppi", []) if g.get("chiave") != chiave]
    dati["gruppi_totali"] = len(dati["gruppi"]) + dati.get("non_mostrati", 0)
    salva_scansione(db, biblioteca, dati)


def gia_nella_biblioteca(db: Session, biblioteca: str, file_per_formato: dict) -> dict | None:
    """
    Se uno di questi file c'e' gia', byte per byte, in un libro della
    biblioteca `biblioteca`: il libro che lo contiene, o None.

    **A cosa serve** (26/11/2026, su richiesta). Prima di copiare un
    libro in un'altra biblioteca («Copia nella biblioteca», singola o in
    massa) si guarda se la destinazione lo ha gia': copiare due volte creava
    due copie, e in massa venti doppioni in un colpo.

    **Il criterio e' lo stesso file**, non lo stesso titolo: lo SHA-256 pieno
    di un formato dell'origine coincide con quello di un file dello STESSO
    formato nella destinazione. Basta UN formato: se l'EPUB e' gia' li', il
    libro c'e' gia' — anche se l'origine ha in piu' un PDF che la
    destinazione non ha (il campo `format` dice quale formato coincide).
    Un'edizione diversa dello stesso libro ha byte diversi e si copia: e' la
    stessa scelta di `trova_doppioni`, dove fra biblioteche diverse la
    sovrapposizione di titoli e' il funzionamento normale.

    **Perche' non si hasha tutta la destinazione.** Su ottomila libri vuol
    dire leggere gigabyte per ogni copia. Si scelgono prima i candidati da
    due indici che il server gia' tiene, e si leggono solo quelli:

      * le impronte vive (l'impronta a campioni di KOReader,
        services/fingerprints.py): `chiudi_i_formati`
        la riscrive dopo ogni scrittura su un file, quindi e' l'indice fresco;
      * la dimensione che Calibre annota nella tabella `data`, come rete
        sotto il primo: un libro mai passato da Kolibre (una biblioteca
        Calibre importata e non ancora ricalcolata) fra le impronte non c'e'.

    Il candidato si conferma solo con lo SHA-256 pieno dei due file veri:
    l'impronta a campioni basta per riconoscere un file su un Kindle, non per
    dire «non lo copio» a nome dell'utente (vedi la testa di questo modulo).

    **Solo con SAME_BOOK_BY_CHAPTERS acceso (oggi no, dal 01/12): per un
    EPUB basterebbe la stessa impronta dei capitoli** (30/11/2026, fase 8
    del piano «metadati nel file EPUB»): con i metadati scritti nel file, lo
    stesso libro catalogato in due modi ha byte diversi. Un terzo indice
    sceglie i candidati — l'impronta dei capitoli delle impronte vive, che lo scrittore
    dei metadati e `chiudi_i_formati` tengono freschi — e il candidato si
    conferma ricalcolando l'impronta dei capitoli sul file vero della
    destinazione. Un EPUB la cui impronta non si calcola (illeggibile, senza
    spine) non e' mai «gli stessi capitoli» di niente. Una destinazione mai
    passata da Kolibre non ha impronte dei capitoli registrate: li' vale
    solo lo stesso file.

    Torna `{book_id, title, format, same}`, con `same` = "file" (byte
    uguali) o "chapters" (stessi capitoli, OPF diverso).
    """
    cartella = config.library_path(biblioteca)
    if not file_per_formato:
        return None
    # (libro, FORMATO, nome, dimensione, cartella, titolo), dal catalogo con
    # l'id del libro (nella 1.x da `data` e `books` del metadata.db).
    # Se non si legge non si sa: si copia, come prima di questo controllo. Un
    # doppione in piu' si toglie; un libro non copiato per un errore di
    # lettura no.
    righe = _righe_dal_catalogo(
        cartella,
        "SELECT b.id, UPPER(f.format), f.file_name, f.size, b.path, b.title "
        "FROM book_files f JOIN live_books b ON b.id = f.book_id "
        # In ordine di id: se due libri hanno lo stesso file vince
        # il piu' vecchio, come nell'ordine di inserimento di `data`.
        "WHERE b.library_id = ? ORDER BY b.id, f.id")
    if righe is None:
        return None
    return _cerca_lo_stesso_file(db, biblioteca, cartella, righe, file_per_formato)


def _cerca_lo_stesso_file(db: Session, biblioteca: str, cartella: str, righe: list,
                          file_per_formato: dict) -> dict | None:
    """Il confronto di `gia_nella_biblioteca`, sulle righe gia' lette."""
    for formato, sorgente in file_per_formato.items():
        formato = (formato or "").upper()
        if not sorgente or not os.path.exists(sorgente):
            continue
        dimensione = os.path.getsize(sorgente)
        impronta = koreader_hash.partial_md5(sorgente)
        per_impronta = set()
        if impronta:
            per_impronta = fingerprints.books_in_library_with(db, biblioteca, formato, file_hash=impronta)
        capitoli = (chapter_fingerprint.chapter_fingerprint(sorgente)
                    if SAME_BOOK_BY_CHAPTERS and formato == "EPUB" else None)
        per_capitoli = set()
        if capitoli:
            per_capitoli = fingerprints.books_in_library_with(
                db, biblioteca, formato, chapter_fingerprint=capitoli)
        pieno = None
        for libro_id, fmt, nome, taglia, percorso_libro, titolo in righe:
            if fmt != formato or not nome:
                continue
            stesso_file = libro_id in per_impronta or taglia == dimensione
            if not stesso_file and libro_id not in per_capitoli:
                continue
            candidato = os.path.join(cartella, percorso_libro or "", f"{nome}.{formato.lower()}")
            if not os.path.exists(candidato):
                continue
            # Il primo controllo, il piu' economico: lo stesso file.
            if stesso_file and os.path.getsize(candidato) == dimensione:
                if pieno is None:
                    pieno = sha256(sorgente)
                if pieno is not None and sha256(candidato) == pieno:
                    return {"book_id": libro_id, "title": titolo, "format": formato, "same": "file"}
            # Poi, per un EPUB, gli stessi capitoli: l'impronta registrata ha
            # scelto il candidato, quella del file vero lo conferma.
            if libro_id in per_capitoli and capitoli \
                    and chapter_fingerprint.chapter_fingerprint(candidato) == capitoli:
                return {"book_id": libro_id, "title": titolo, "format": formato, "same": "chapters"}
    return None
