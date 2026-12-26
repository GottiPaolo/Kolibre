"""
Le preferenze che sono della persona, non dello schermo.

**Perche' esiste questo file** (04/11/2026). Il modello `User` non aveva
nessuna colonna di preferenze: la lingua dell'interfaccia viveva soltanto in
`localStorage` di quel browser. Un client nativo partirebbe in un'altra
lingua e non ci sarebbe nessun modo di farli accordare; svuotare i dati del
sito perdeva la scelta; due persone sullo stesso browser non potevano averne
due diverse.

**Il criterio di cosa entra qui**, scritto per intero in
`docs/inventario-regole-nel-browser.md` e in una riga questo: *se due client
dessero risposte diverse, uno dei due sarebbe in torto?* Per la lingua si' —
chi ha scelto l'italiano e si sente parlare inglese ha ragione lui. Per il
formato della data no: un client Windows che segue Windows e uno Android che
segue Android hanno ragione entrambi, e imporre loro la scelta fatta su un
portatile sarebbe un peggioramento. Delle sedici cose che il browser ricorda,
qui dentro ne viene **una**.

Il che e' il punto: questo file non e' il posto dove far migrare le
preferenze, e' il posto per le poche che sono della persona. Aggiungerne una
vuol dire prima passarla dal criterio.

**Il «non ha scelto» e' un valore, non un vuoto.** `lingua: None` vuol dire
«decidi tu, client», ed e' diverso da `lingua: "it"`. Serve a chi apre
Kolibre per la prima volta: il client guarda la lingua del sistema e parla
quella, che e' la cosa gentile. Se qui ci fosse un difetto — «italiano» —
quella gentilezza sarebbe impossibile da entrambe le parti, e un tedesco si
troverebbe l'italiano per sempre.

**Perche' un JSON e non una colonna per preferenza.** Lo stesso motivo di
`app_settings.py`, che fa cosi' da sempre: una preferenza nuova non deve
chiedere una migrazione dello schema. Si paga leggendo tutto insieme, che e'
quello che il client vuole comunque — una richiesta sola all'avvio.
"""

import json
from typing import Optional

from sqlalchemy.orm import Session

from .. import models

# Il valore di ogni preferenza quando la persona non ha scelto. `None`
# significa «decidi tu, client»: vedi la nota qui sopra.
PREDEFINITE = {
    "lingua": None,
    # Il lettore web scrive righe di lettura (statistiche T4, decisione P1 (a)):
    # un'opzione della persona, spenta all'inizio. Passa il criterio:
    # e' il server a decidere se prendere le righe, e due client che
    # rispondessero diverso sarebbero uno in torto. Vale solo se e' acceso
    # anche l'interruttore di tutto il server (app_settings, web_reader_tracking).
    "righe_dal_lettore_web": False,
    # Le impostazioni «Statistiche» (fase di analisi, tappa A1, 23/12/2026):
    # che cosa le pagine delle statistiche contano. Passano il criterio:
    # due client che contassero con soglie diverse darebbero alla stessa
    # persona due tempi di lettura diversi, e uno dei due sarebbe in torto.
    # Non cambiano i dati raccolti: le righe fuori soglia o di un lettore
    # spento restano, i conti (nel frontend) le saltano.
    "statistiche": None,
}

# I valori di partenza delle statistiche. Le soglie sono provvisorie: quelle
# suggerite, dalla mediana della persona, arrivano con la tappa A0.
STATISTICHE_PREDEFINITE = {
    # Sotto questa velocita' (caratteri all'ora) una riga non e' lettura:
    # il lettore acceso e posato.
    "velocita_minima": 6000,
    # Sopra questa, le pagine scorse.
    "velocita_massima": 110000,
    # I lettori (id delle fonti di tipo `device`) le cui righe non contano.
    "lettori_esclusi": [],
    # Se le righe del lettore web contano: una scelta sola per tutti i
    # browser, perche' ogni browser e' una fonte e uno nuovo non deve
    # rientrare nei conti da solo.
    "lettore_web_conta": True,
    # La pagina di un libro: `finiti` (di base, come premio) o `tutti`.
    "pagina_del_libro": "finiti",
}

#: Il tetto delle soglie, in caratteri all'ora: oltre non e' un valore
#: sensato, e' un errore di battitura.
VELOCITA_TETTO = 1_000_000
PAGINE_DEL_LIBRO = {"finiti", "tutti"}

LINGUE_AMMESSE = {"it", "en"}


class PreferenzaRifiutata(ValueError):
    """Un valore che non si scrive. Il messaggio e' per chi l'ha mandato."""


def leggi(db: Session, user_id: int) -> dict:
    """Le preferenze di una persona, complete dei difetti."""
    riga = db.query(models.PreferenzeUtente).filter(
        models.PreferenzeUtente.user_id == user_id).first()
    if not riga:
        return {**PREDEFINITE, "statistiche": _statistiche_complete(None)}
    try:
        salvate = json.loads(riga.valore_json)
    except (TypeError, ValueError):
        # Un JSON rotto non deve impedire di entrare: si riparte dai difetti,
        # e la prossima scrittura lo sistema.
        salvate = {}
    if not isinstance(salvate, dict):
        salvate = {}
    tutte = {**PREDEFINITE, **{k: v for k, v in salvate.items() if k in PREDEFINITE}}
    tutte["statistiche"] = _statistiche_complete(tutte.get("statistiche"))
    return tutte


def _statistiche_complete(salvate) -> dict:
    """Le statistiche salvate, completate coi valori di partenza: una chiave
    nuova (o un oggetto mai scritto) prende il suo valore di partenza."""
    base = {k: (list(v) if isinstance(v, list) else v) for k, v in STATISTICHE_PREDEFINITE.items()}
    if not isinstance(salvate, dict):
        return base
    return {**base, **{k: v for k, v in salvate.items() if k in STATISTICHE_PREDEFINITE}}


def _controlla(cambi: dict) -> None:
    """
    Rifiuta quello che non si puo' scrivere, **dicendo cosa**.

    Una chiave sconosciuta si rifiuta invece di essere ignorata: ignorarla
    vorrebbe dire che un client con un errore di battitura crede di aver
    salvato, e il giorno che quella chiave esistera' per davvero si
    ritroverebbe un valore scritto da nessuno.
    """
    if not isinstance(cambi, dict):
        raise PreferenzaRifiutata("preferences must be sent as an object")
    sconosciute = sorted(set(cambi) - set(PREDEFINITE))
    if sconosciute:
        raise PreferenzaRifiutata(
            "these preferences do not exist: " + ", ".join(sconosciute)
            + " (the ones that do are: " + ", ".join(sorted(PREDEFINITE)) + ")"
        )
    if "righe_dal_lettore_web" in cambi and not isinstance(cambi["righe_dal_lettore_web"], bool):
        raise PreferenzaRifiutata("righe_dal_lettore_web must be true or false")
    if "statistiche" in cambi:
        _controlla_statistiche(cambi["statistiche"])
    if "lingua" in cambi:
        lingua = cambi["lingua"]
        if lingua is not None and lingua not in LINGUE_AMMESSE:
            raise PreferenzaRifiutata(
                f"language not allowed: {lingua!r} (allowed: "
                + ", ".join(sorted(LINGUE_AMMESSE)) + ", or none)"
            )


def _intero(valore) -> bool:
    # bool e' un int in Python: True come soglia non e' un numero.
    return isinstance(valore, int) and not isinstance(valore, bool)


def _controlla_statistiche(cambi) -> None:
    """Le statistiche si cambiano anche una chiave alla volta; qui si guarda
    ogni chiave mandata. Il confronto fra le due soglie si fa in `scrivi`,
    sul risultato, perche' se ne puo' mandare una sola."""
    if not isinstance(cambi, dict):
        raise PreferenzaRifiutata("statistics must be sent as an object")
    sconosciute = sorted(set(cambi) - set(STATISTICHE_PREDEFINITE))
    if sconosciute:
        raise PreferenzaRifiutata(
            "these statistics settings do not exist: " + ", ".join(sconosciute))
    # I messaggi nominano le impostazioni a parole, non con le chiavi di
    # qui: chi li legge parla con l'API v1, dove le chiavi sono altre.
    for chiave, nome in (("velocita_minima", "the minimum speed"), ("velocita_massima", "the maximum speed")):
        if chiave in cambi:
            v = cambi[chiave]
            if not _intero(v) or v < 0 or v > VELOCITA_TETTO:
                raise PreferenzaRifiutata(
                    f"{nome} must be a whole number of characters per hour, from 0 to {VELOCITA_TETTO}")
    if "lettori_esclusi" in cambi:
        lettori = cambi["lettori_esclusi"]
        if not isinstance(lettori, list) or not all(_intero(x) for x in lettori):
            raise PreferenzaRifiutata("the excluded e-readers must be a list of reading source ids")
    if "lettore_web_conta" in cambi and not isinstance(cambi["lettore_web_conta"], bool):
        raise PreferenzaRifiutata("whether the web reader counts must be true or false")
    if "pagina_del_libro" in cambi and cambi["pagina_del_libro"] not in PAGINE_DEL_LIBRO:
        raise PreferenzaRifiutata(
            "the book page setting must be one of: " + ", ".join(sorted(PAGINE_DEL_LIBRO)))


def _lettori_della_persona(db: Session, user_id: int, ids: list) -> list:
    """
    Gli id mandati, senza doppioni e in ordine, se sono tutti lettori della
    persona (fonti di tipo `device`, anche eliminati: le loro righe restano).
    Un id che non e' suo si rifiuta, senza dire di chi e': le letture sono
    private, e «non e' tuo» e «non esiste» devono sembrare uguali.
    """
    F = models.FonteDiLettura
    voluti = sorted(set(ids))
    if not voluti:
        return []
    suoi = {f.id for f in db.query(F.id).filter(
        F.user_id == user_id, F.tipo == F.TIPO_LETTORE, F.id.in_(voluti))}
    estranei = [i for i in voluti if i not in suoi]
    if estranei:
        raise PreferenzaRifiutata(
            "these are not your e-readers: " + ", ".join(str(i) for i in estranei))
    return voluti


def scrivi(db: Session, user_id: int, cambi: dict) -> dict:
    """
    Cambia le preferenze indicate e lascia stare le altre, e torna il quadro
    completo come lo tornerebbe `leggi`.

    Chi manda `{"lingua": "en"}` cambia la lingua e non tocca niente che non
    ha nominato: e' quello che serve a un client che vuole cambiare una cosa
    sola senza prima leggere tutto.
    """
    _controlla(cambi)
    attuali = leggi(db, user_id)
    nuove = {**attuali, **cambi}
    if "statistiche" in cambi:
        # Si fonde chiave per chiave: chi manda una soglia sola non tocca
        # le altre impostazioni delle statistiche.
        statistiche = {**attuali["statistiche"], **cambi["statistiche"]}
        if "lettori_esclusi" in cambi["statistiche"]:
            statistiche["lettori_esclusi"] = _lettori_della_persona(
                db, user_id, cambi["statistiche"]["lettori_esclusi"])
        if statistiche["velocita_minima"] >= statistiche["velocita_massima"]:
            raise PreferenzaRifiutata(
                "the minimum speed must be lower than the maximum speed (now "
                f"{statistiche['velocita_minima']} and {statistiche['velocita_massima']})")
        nuove["statistiche"] = statistiche
    riga = db.query(models.PreferenzeUtente).filter(
        models.PreferenzeUtente.user_id == user_id).first()
    if riga:
        riga.valore_json = json.dumps(nuove)
    else:
        db.add(models.PreferenzeUtente(user_id=user_id, valore_json=json.dumps(nuove)))
    db.commit()
    return nuove


def lingua_di(db: Session, user_id: int) -> Optional[str]:
    """Scorciatoia per chi ha bisogno solo della lingua (es. un'email)."""
    return leggi(db, user_id).get("lingua")
