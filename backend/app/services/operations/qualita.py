"""
La qualita' degli EPUB: impostazione, coda e lettura dei risultati.

Le rotte sono il calco di quelle della ricerca a testo pieno (`fulltext.py`),
perche' le due cose si somigliano da vicino: un lavoro pesante che gira in
sottofondo su una biblioteca intera, con un interruttore per biblioteca e uno
stato da guardare mentre va. Tenerle simili vuol dire che chi ha imparato una
pagina sa gia' leggere l'altra.

Il dettaglio di un libro esce **cosi' com'e'**, il JSON intero scritto dalla
misura: non lo si rimodella qui. Vedi `QualitaDettaglio` per il perche'.
"""


from fastapi import Depends
from sqlalchemy.orm import Session

from ... import auth, database, models
from ...logging_utils import log_message
from ...services import app_settings, qualita_job
from .libraries import biblioteca_scrivibile


def _chi(utente) -> str:
    """Il nome dell'account che ha fatto la richiesta, o un segnaposto."""
    return getattr(utente, "username", None) or "?"


def scrivi_impostazioni(payload: dict, library: str = Depends(biblioteca_scrivibile),
                        db: Session = Depends(database.get_db),
                        chi: models.User = Depends(auth.get_current_user_flexible)):
    acceso = bool(payload.get("enabled", True))
    prima = app_settings.is_qualita_enabled(db, library)
    app_settings.set_qualita_enabled(db, library, acceso)
    # Accendere vuol dire «fallo»: senza questo l'interruttore sarebbe una
    # promessa che si avvera al prossimo riavvio del server.
    accodata = qualita_job.accoda(library, user_id=getattr(chi, "id", None)) if acceso else False
    # **Due righe e non una**, perche' sono due fatti diversi: l'interruttore
    # e' cambiato, e un lavoro e' partito. Il secondo e' quello che poi
    # spiega il carico sul server per i dieci minuti successivi, e chi legge
    # il registro cercando «perche' era lento alle tre» cerca quello.
    if prima != acceso:
        log_message("info", "qualita",
                    f"'{_chi(chi)}' turned the quality check "
                    f"{'on' if acceso else 'off'} for library '{library}'.")
    if accodata:
        log_message("info", "qualita",
                    f"Library '{library}' was queued for a quality pass.")
    return {"enabled": acceso}


#: I nomi di colonna che NON sono una dimensione. Le dimensioni si chiedono
#: come `dimensioni.<nome>` e non si elencano qui di proposito: la misura puo'
#: aggiungerne (vedi `qualita_job.VERSIONE`), e un elenco scritto a mano
#: smetterebbe di ordinare la colonna nuova in silenzio — che e' il difetto
#: che questa funzione sta chiudendo, visto dall'altro lato.
PREFISSO_DIMENSIONE = "dimensioni."


def _valore_da_ordinare(riga: dict, ordina: str):
    """
    Il valore su cui ordinare, o `None` se quella riga non ce l'ha.

    `None` non vuol dire «zero»: vuol dire «di questa riga non si sa». Chi
    chiama lo tiene separato, vedi `ordina_le_righe`.
    """
    if ordina == "titolo":
        return (riga["title"] or "").lower()
    if ordina == "autore":
        return (riga["author"] or "").lower()
    if ordina == "difetti":
        return riga["difetti"]
    if ordina.startswith(PREFISSO_DIMENSIONE):
        nome = ordina[len(PREFISSO_DIMENSIONE):]
        valore = (riga.get("dimensioni") or {}).get(nome)
        return valore if isinstance(valore, (int, float)) else None
    return riga["punteggio"]


def ordina_le_righe(righe: list, ordina: str, verso: str) -> list:
    """
    La tabella ordinata per la colonna chiesta, con una regola sola.

    **Il difetto che questa funzione chiude** (17/11/2026, richiesta:
    «ogni colonna deve essere ordinabile, non solo alcune»). Prima
    l'ordinamento era un dizionario con due chiavi — titolo e autore — e un
    ripiego:

        chiave = {"titolo": ..., "autore": ...}.get(ordina, lambda f: f["punteggio"])

    cioe' **qualunque altra colonna ordinava per punteggio, senza dirlo**.
    Mettere un bottone sulle colonne delle dimensioni senza toccare questo
    avrebbe dato tre colonne che sembrano ordinare e ordinano per un'altra
    cosa — che e' peggio di una colonna che non si clicca, perche' una
    colonna che non si clicca almeno non mente.

    **Le righe a cui quel valore manca vanno in fondo, in tutti e due i
    versi.** Non sono «le peggiori»: sono quelle di cui non si sa niente, e
    metterle prime fra le peggiori direbbe una cosa falsa. Era la regola che
    c'era gia' per il punteggio, **generalizzata alla colonna chiesta**: se si
    ordina per una dimensione, in fondo vanno i libri che quella dimensione
    non l'hanno (una misura piu' vecchia, un'analisi fallita), non quelli
    senza punteggio.

    **E una conseguenza da dichiarare, perche' e' un cambiamento.** Prima i
    libri con l'analisi fallita stavano in fondo **anche ordinando per
    titolo**, perche' la regola guardava sempre il punteggio. Adesso no: un
    titolo c'e' sempre, quindi ordinando per titolo quei libri si mescolano
    agli altri al loro posto alfabetico. E' la regola applicata per davvero
    invece che a meta' — e chi li vuole tutti insieme ha il filtro «errori»,
    che e' fatto per quello.
    """
    con = [r for r in righe if _valore_da_ordinare(r, ordina) is not None]
    senza = [r for r in righe if _valore_da_ordinare(r, ordina) is None]
    con.sort(key=lambda r: _valore_da_ordinare(r, ordina), reverse=(verso == "desc"))
    return con + senza
