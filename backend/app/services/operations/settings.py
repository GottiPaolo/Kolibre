"""
Le impostazioni del server, e **chi le ha cambiate**.

**Da zero: perche' questo file ha un registro e prima no.** Qui vivono le nove
impostazioni che cambiano il comportamento del server: come si contano le
pagine di un libro, se il lettore web raccoglie i
tempi di lettura, da quanti libri in su la biblioteca si impagina. Sono le
cose che si cambiano una volta e poi non si ricorda di aver cambiato — ed e'
esattamente la ragione per cui un registro serve: la domanda non e' «com'e'
impostato?» (lo dice la pagina) ma **«perche' da ieri si comporta cosi'?»**.

Fino al 17/11/2026 questo modulo aveva **nove scritture e zero righe di
registro**: il piu' silenzioso di tutto il backend, misurato. La segnalazione:
*«scrive decisamente troppi pochi log… andrebbero aggiunti un po' ovunque»*.

**La regola, decisa allora**: si scrive quando il server **decide** o
**cambia** qualcosa, non quando risponde. Qui vuol dire due cose:

  * **INFO quando un valore cambia davvero**, col prima e il dopo. Il «prima»
    non e' un ornamento: senza di lui una riga dice «qualcuno ha toccato la
    paginazione» e non «l'ha portata da 10000 a 50», che e' la differenza fra
    sapere e indovinare.
  * **WARNING quando il server stringe quello che gli e' stato chiesto.**
    Tutti questi valori passano per un `max(min(...))` nei loro setter: chi
    chiede una pagina da cinquantamila libri ne ottiene una da duemila, e
    fino a oggi **non restava scritto da nessuna parte** — ne' nella risposta,
    che torna il valore vero senza dire che e' un altro, ne' a schermo. E' il
    caso in cui il registro e' la sola traccia che qualcosa non e' andato come
    chiesto.

**Un PUT che non cambia niente non si scrive.** Il sito rimanda l'impostazione
intera anche quando una persona ne ha toccato un pezzo, e certe pagine la
rimandano all'apertura: scrivere una riga per ognuna vorrebbe dire un registro
in cui le righe vere non si trovano piu'. «Si scrive quando si cambia» va
preso alla lettera.

**Chi puo' cambiarle: l'amministratore** (dall'11/12/2026). Sono tutte
impostazioni del server, non preferenze di una persona: una chiave sola in
`app_settings`, che vale per tutti. Fino ad allora le dieci `PUT` chiedevano
soltanto di essere entrati, e chiunque poteva accendere il feed OPDS o la
raccolta dei tempi del lettore web. Le letture restano per tutti.

**Chi**: il nome dell'account, che qui e' l'identificatore (non c'e' altro
nome di persona in una riga di questo registro, e il contenuto di
un'impostazione non e' un dato personale).

Spostato da app/api/settings.py nella tappa 7a (Strada B): qui vivono
soltanto gli attrezzi del registro (`_chi`, `_annota` e quelli da cui
dipendono), che usano anche le rotte v1 delle impostazioni; le funzioni
sono le stesse, con la stessa firma e lo stesso corpo. Le rotte vecchie
restavano in app/api/settings.py, che li importava da qui, fino allo
stacco della 7a, che lo ha tolto.
"""

from ...logging_utils import log_message


def _chi(utente) -> str:
    """Il nome dell'account che ha fatto la richiesta, o un segnaposto."""
    return getattr(utente, "username", None) or "?"


def _breve(valore, massimo: int = 120) -> str:
    """
    Un valore reso leggibile su una riga sola.

    Le impostazioni sono numeri, interruttori e dizionari di tre campi: ci
    stanno. Il taglio c'e' perche' un registro in cui una riga va a capo e'
    un registro che non si legge piu' con `grep`.
    """
    testo = repr(valore)
    return testo if len(testo) <= massimo else testo[:massimo - 1] + "…"


def _diverso(chiesto, ottenuto) -> bool:
    """
    Vero se il server ha tenuto un valore diverso da quello chiesto.

    **Il confronto e' morbido di proposito.** Il sito manda JSON, e un campo
    numerico puo' arrivare come testo («"500"») oppure come numero: confrontare
    con `!=` farebbe comparire un avviso per ogni richiesta andata benissimo —
    cioe' avvisi falsi, che sono peggio di nessun avviso perche' si impara a
    ignorarli.
    """
    if chiesto == ottenuto:
        return False
    try:
        if isinstance(ottenuto, bool):
            return bool(chiesto) is not ottenuto
        if isinstance(ottenuto, (int, float)):
            return float(chiesto) != float(ottenuto)
    except (TypeError, ValueError):
        return True
    return str(chiesto) != str(ottenuto)


def _annota_le_strette(chi: str, nome: str, chiesto, ottenuto) -> None:
    """I campi che il server ha stretto nei suoi limiti, uno per riga."""
    if isinstance(chiesto, dict) and isinstance(ottenuto, dict):
        for campo, valore in chiesto.items():
            if campo in ottenuto and _diverso(valore, ottenuto[campo]):
                log_message(
                    "warning", "settings",
                    f"'{chi}' asked {nome}.{campo} = {_breve(valore)}, "
                    f"the server kept {_breve(ottenuto[campo])}")
        return
    if chiesto is not None and _diverso(chiesto, ottenuto):
        log_message(
            "warning", "settings",
            f"'{chi}' asked {nome} = {_breve(chiesto)}, "
            f"the server kept {_breve(ottenuto)}")


def _annota(chi: str, nome: str, prima, dopo, chiesto=None) -> None:
    """
    Il cambio di un'impostazione: una riga se e' cambiata, nessuna se no.

    `chiesto` e' quello che e' arrivato nella richiesta, quando c'e': serve
    solo a dire se il server l'ha stretto. Vedi in testa al file.
    """
    _annota_le_strette(chi, nome, chiesto, dopo)
    if prima == dopo:
        return
    log_message("info", "settings",
                f"'{chi}' changed {nome}: {_breve(prima)} -> {_breve(dopo)}")
