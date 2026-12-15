"""
Gli indirizzi da incollare in un appunto: biblioteca, libro, nota, autore.

**Il contesto, da zero.** Un link che finisce in un file di Obsidian ci resta
per anni. Fino alla 1.x un libro era una coppia (cartella, numero di Calibre),
e il numero non diceva da solo di quale biblioteca fosse: per questo i link
condivisibili usavano l'`uuid` di Calibre dietro un prefisso `/k/`. Dal cambio
dell'id (Kolibre 2.0, migrazione 30) ogni libro ha un id unico in tutto
Kolibre (`books.id`), e l'indirizzo del libro e' quello (decisioni Q7 e Q9 del
03/12/2026):

    /libreria                      una biblioteca
    /libreria/1033                 un libro
    /libreria/1033/n/58211         una nota (highlights.id)
    /autori/412                    un autore (authors.id)

**Tre regole dentro questa forma.**

1. **L'id decide.** La biblioteca nell'indirizzo e' un pezzo di gerarchia, che
   dice a chi legge l'appunto dove sta il libro e si puo' tagliare per salire
   (nota → libro → biblioteca). Se non coincide con quella del libro (un libro
   spostato in un'altra biblioteca) vince il libro, e chi risolve restituisce
   l'indirizzo giusto, che il sito mette al posto di quello vecchio.
2. **La cartella si scrive cosi' com'e'**, non ridotta a slug: due cartelle
   possono differire solo per una maiuscola (`libreria` e `Libreria`), e su
   Linux sono due cartelle diverse.
3. **I nomi delle pagine del sito sono riservati** (`NOMI_RISERVATI`): una
   biblioteca non puo' avere come cartella `autori`, `impostazioni`, `api`...,
   perche' `/autori` sarebbe insieme una pagina e una biblioteca. Il controllo
   sta nella creazione e nell'importazione (services/operations/libraries.py); una prova
   (prove/link_condivisibili.py) confronta l'elenco con le rotte di
   `frontend-react/src/router.tsx`, cosi' una pagina nuova senza il suo nome
   qui fa cadere la prova.

**I link `/k/…` della 1.x non si risolvono piu'**, senza rimandi: e' la scelta
di Paolo («perdiamo pure questi link»). L'`uuid` resta solo per
l'esportazione verso Calibre.

Questo modulo **non interroga nessun database**: compone e legge stringhe, e
niente altro. Chi risolve davvero sta in `services/operations/link.py`.
"""

import re
import unicodedata
from typing import Optional
from urllib.parse import quote, unquote

#: Il primo pezzo degli indirizzi degli autori: e' anche la pagina del sito.
PEZZO_AUTORI = "autori"
#: Il pezzo che introduce una nota dentro un libro.
PEZZO_NOTE = "n"

#: **I primi pezzi di indirizzo che non possono essere la cartella di una
#: biblioteca.** Le pagine del sito (le rotte di primo livello di
#: `frontend-react/src/router.tsx`, che una prova confronta con questo
#: elenco), piu' i percorsi che il server o il proxy servono da se':
#: l'API, l'OPDS, i file del sito costruito, l'accesso, e `k` (la forma dei
#: link della 1.x: un indirizzo `/k/...` incollato in un vecchio appunto non
#: deve aprire una biblioteca che si chiama `k`). Si confrontano senza
#: maiuscole: `Autori` e `autori` sono la stessa parola per chi legge.
NOMI_RISERVATI = frozenset({
    "autori", "serie", "entita", "libri", "annotazioni", "vocabolario",
    "appunti", "dispositivi", "statistiche", "interventi", "importa",
    "impostazioni",
    "api", "opds", "assets", "login", "k",
    # I file e le cartelle del sito costruito (D10): quello che sta in
    # `frontend-react/public/` e le pagine HTML della radice del frontend
    # finiscono alla radice del sito. Una prova (link_condivisibili.py, 11)
    # li legge di li' e cade se uno manca.
    "favicon.svg", "icons", "icons.svg", "licenses", "licenze", "logo",
    "manifest.webmanifest", "index.html", "reader.html", "pdf-reader.html",
    # Scritto all'avvio del container del frontend (sicurezza, S3).
    "config.js",
})

#: **Tutti** i motivi per cui un indirizzo non si risolve. E' un elenco
#: chiuso, e sta qui perche' lo leggono in tre: `services/operations/link.py` che li
#: risponde, il browser che per ognuno ha una frase da mostrare
#: (`src/pages/ApriIndirizzo.tsx`), e la prova che controlla che il codice
#: non ne inventi altri (prove/risolvere_un_link.py).
#:
#: Dal cambio dell'id non ci sono piu' `libro_ambiguo`, `biblioteca_ambigua`
#: e `indirizzo_senza_libro`: un id e' un id, e un pezzo che non e' un
#: numero non e' un nostro indirizzo (400).
MOTIVI = (
    "nota_sparita",
    "libro_sparito",
    "biblioteca_sparita",
    "autore_sparito",
)

_NON_PAROLE = re.compile(r"[^a-z0-9]+")


def nome_riservato(cartella: Optional[str]) -> bool:
    """Se `cartella` non puo' essere la cartella di una biblioteca."""
    return (cartella or "").strip().casefold() in NOMI_RISERVATI


def biblioteche_con_nome_riservato(db) -> list:
    """
    Le biblioteche la cui cartella e' un nome riservato (D10, piano 8.6:
    i nomi riservati valgono nei due sensi). La creazione e l'importazione
    lo rifiutano, ma una versione nuova puo' aggiungere una pagina col nome
    di una biblioteca che esiste gia': la sua pagina e quella del sito si
    contenderebbero lo stesso indirizzo. All'avvio main.py lo dice nel
    registro; la pagina degli interventi lo mostra
    (`GET /api/kolibre/interventions/reserved-library-folders`). Si risolve
    rinominando la cartella della biblioteca. [{folder_name, name}]
    """
    from .. import models

    return [{"folder_name": r.folder_name, "name": r.name}
            for r in db.query(models.LiveLibrary).order_by(models.LiveLibrary.folder_name).all()
            if nome_riservato(r.folder_name)]


def slug(testo: Optional[str]) -> str:
    """
    Il testo ridotto a quello che si puo' scrivere in un indirizzo.

    Gli accenti si **srotolano** invece di sparire (`à` diventa `a`, non
    niente). Tutto il resto — spazi, punteggiatura, virgolette tipografiche —
    diventa un trattino, e i trattini non si accumulano. Non entra piu'
    negli indirizzi condivisibili (che portano gli id), ma resta il modo
    unico di ridurre un nome a parola.
    """
    if not testo:
        return ""
    senza_accenti = "".join(
        c for c in unicodedata.normalize("NFKD", testo)
        if not unicodedata.combining(c)
    )
    return _NON_PAROLE.sub("-", senza_accenti.lower()).strip("-")


def pezzo_della_biblioteca(cartella: str) -> str:
    """
    Il nome della cartella **cosi' com'e'**, in forma percentuale.

    **Perche' non lo slug**, che sarebbe piu' bello da leggere: il nome di una
    cartella su Linux **distingue le maiuscole**, e lo slug appiattirebbe
    `libreria` e `Libreria` sulla stessa parola. Il prezzo si paga solo su un
    nome con spazi o accenti, dove compare un `%20`.
    """
    return quote(cartella or "", safe="")


def percorso_della_biblioteca(cartella: str) -> str:
    return f"/{pezzo_della_biblioteca(cartella)}"


def percorso_del_libro(cartella: str, book_id: int) -> str:
    return f"{percorso_della_biblioteca(cartella)}/{int(book_id)}"


def percorso_della_nota(cartella: str, book_id: int, nota_id: int) -> str:
    return f"{percorso_del_libro(cartella, book_id)}/{PEZZO_NOTE}/{int(nota_id)}"


def percorso_dell_autore(author_id: int) -> str:
    return f"/{PEZZO_AUTORI}/{int(author_id)}"


# ── L'indirizzo da mettere davanti al percorso ──────────────────────────
#
# **Perche' non e' scritto da nessuna parte nel codice.** Un percorso
# (`/libreria/1033`) e' uguale su ogni impianto; l'indirizzo davanti no:
# dipende dalla macchina su cui il server gira, e il server non puo'
# inventarselo. La richiesta, 05/11/2026: *«L'indirizzo pubblico deve essere
# preso dal server; se e' un indirizzo di rete locale va bene che sia cosi',
# basta che si adatti alla macchina su cui gira»*.
#
# Si ricava da tre cose, in ordine di autorita':
#
# 1. **`PUBLIC_BASE_URL`**, se chi ha installato l'ha scritto. E' l'unico modo
#    di avere un indirizzo giusto quando ce n'e' uno vero (un dominio, un
#    nome interno) che il server da dentro non puo' conoscere.
# 2. **Le intestazioni di inoltro** (`X-Forwarded-Host`/`-Proto`), se c'e' un
#    proxy davanti. In quel caso **la porta non si tocca**: chi passa da un
#    proxy arriva sulla stessa origine per tutto, e aggiungerci la porta del
#    frontend romperebbe l'indirizzo invece di completarlo.
# 3. **L'indirizzo con cui la richiesta e' arrivata**, cambiando la porta con
#    quella del frontend. E' il caso normale di casa: il plugin o il browser
#    parlano col backend su 8089 e l'interfaccia sta su 5566, e il link deve
#    portare all'interfaccia.
#
# **Nota su chi decide.** Nel caso 3 il nome della macchina arriva
# dall'intestazione `Host`, che la scrive il client. Va bene qui, e va detto
# perche' non sembri una dimenticanza: questo indirizzo serve a comporre un
# link da incollare, non a decidere se qualcuno puo' entrare — nessun
# controllo di permessi lo guarda. Un client che mente ottiene un link che
# non si apre, e l'unico danneggiato e' lui.

#: Le porte che in un indirizzo non si scrivono.
PORTE_SOTTINTESE = {"http": "80", "https": "443"}


def _nome_senza_porta(host: str) -> str:
    """Il nome della macchina, buttando la porta. Tiene conto di IPv6, dove
    il nome e' fra parentesi quadre e contiene i due punti suo
    (`[::1]:8089`): dividere sul primo `:` lo spezzerebbe a meta'."""
    host = (host or "").strip()
    if host.startswith("["):
        chiusa = host.find("]")
        return host[: chiusa + 1] if chiusa != -1 else host
    return host.split(":", 1)[0]


def indirizzo_base(host: Optional[str], schema: str, porta_del_frontend: Optional[str],
                   host_inoltrato: Optional[str] = None,
                   schema_inoltrato: Optional[str] = None,
                   scritto_a_mano: Optional[str] = None) -> Optional[str]:
    """
    L'indirizzo da mettere davanti a un percorso, senza la barra finale.
    `None` quando non si ricava: meglio dare il solo percorso che un indirizzo
    inventato.
    """
    if scritto_a_mano and scritto_a_mano.strip():
        return scritto_a_mano.strip().rstrip("/")
    if host_inoltrato and host_inoltrato.strip():
        # Puo' essere un elenco separato da virgole (piu' proxy in fila): il
        # primo e' quello piu' vicino a chi guarda, cioe' l'unico che lui sa
        # digitare.
        primo = host_inoltrato.split(",")[0].strip()
        proto = (schema_inoltrato or schema or "http").split(",")[0].strip()
        return f"{proto}://{primo}".rstrip("/")
    if not host or not host.strip():
        return None
    schema = (schema or "http").strip()
    nome = _nome_senza_porta(host)
    if not nome:
        return None
    porta = (porta_del_frontend or "").strip()
    if not porta or porta == PORTE_SOTTINTESE.get(schema):
        return f"{schema}://{nome}"
    return f"{schema}://{nome}:{porta}"


def _numero(pezzo: str) -> Optional[int]:
    """Un id scritto nell'indirizzo: solo cifre, niente segno ne' spazi."""
    return int(pezzo) if pezzo.isascii() and pezzo.isdigit() else None


def leggi(percorso: Optional[str]) -> Optional[dict]:
    """
    Che cosa indica un indirizzo. `None` se non e' uno dei nostri.

    Torna `tipo` piu' i pezzi: `biblioteca` (la cartella), `libro`, `nota`,
    `autore` (id interi). **Non controlla che esistano**: questo modulo legge
    stringhe, chi guarda nel database e' `services/operations/link.py`. Un primo pezzo
    riservato che non sia `autori` (`/libri/1033`, `/k/...`) non e' un nostro
    indirizzo.
    """
    if not percorso:
        return None
    pulito = percorso.split("#", 1)[0].split("?", 1)[0].strip()
    if not pulito:
        return None
    pezzi = [p for p in pulito.split("/") if p]
    if not pezzi:
        return None
    if pezzi[0] == PEZZO_AUTORI:
        # `/autori` da solo e' la pagina degli autori, non un indirizzo da
        # risolvere.
        autore = _numero(pezzi[1]) if len(pezzi) == 2 else None
        return {"tipo": "autore", "autore": autore} if autore is not None else None
    # La biblioteca si scioglie dalla forma percentuale: nell'indirizzo ci
    # finisce il nome vero della cartella, che puo' avere spazi o accenti.
    cartella = unquote(pezzi[0])
    if nome_riservato(cartella):
        return None
    if len(pezzi) == 1:
        return {"tipo": "biblioteca", "biblioteca": cartella}
    libro = _numero(pezzi[1])
    if libro is None:
        return None
    if len(pezzi) == 2:
        return {"tipo": "libro", "biblioteca": cartella, "libro": libro}
    if len(pezzi) == 4 and pezzi[2] == PEZZO_NOTE and _numero(pezzi[3]) is not None:
        return {"tipo": "nota", "biblioteca": cartella, "libro": libro, "nota": _numero(pezzi[3])}
    return None


def genitore(percorso: Optional[str]) -> Optional[str]:
    """L'indirizzo di cui questo e' un pezzo: nota → libro → biblioteca.

    E' la ragione per cui la forma e' gerarchica, e quindi va provata: se
    tagliare un link non da' il suo genitore, la gerarchia e' solo un
    indirizzo piu' lungo.
    """
    letto = leggi(percorso)
    if not letto:
        return None
    if letto["tipo"] == "nota":
        return percorso_del_libro(letto["biblioteca"], letto["libro"])
    if letto["tipo"] == "libro":
        return percorso_della_biblioteca(letto["biblioteca"])
    return None
