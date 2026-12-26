"""
Un istante come un client deve poterlo leggere.

**Perche' esiste questo file** (04/11/2026). Il server tiene le date in UTC —
`datetime.utcnow()` in tutto `models.py` — e le mandava **senza dirlo**:
`"2026-11-04 21:00:00"`, oppure `"2026-11-04T21:00:00"`. Un client che le
legge con gli strumenti normali (`new Date(...)` in JavaScript,
`fromisoformat` in Python) le interpreta come **ora locale**, perche' e' cosi'
che dicono di fare le specifiche quando il fuso non c'e'. Lo sbaglio e' di
tutto l'offset: in Italia un'ora d'inverno e due d'estate, e per un istante
vicino a mezzanotte e' il giorno sbagliato.

Non era ipotetico: il plugin Obsidian scriveva negli appunti veri le date
spostate di un'ora, e per un'evidenziazione presa dopo le 22 il giorno prima.
Il lettore web faceva lo stesso. Il frontend no, ma solo perche' ha una
funzione che rimette la «Z» che il server non metteva — cioe' il silenzio del
server costava a ogni client una funzione che non dovrebbe servire. E il
server lo sapeva fare: dove doveva parlare con uno standard (l'OPDS)
dichiarava il fuso da sempre.

**Perche' `+00:00` e non `Z`**, che sono entrambi ISO 8601 validi: e' la forma
che `datetime.fromisoformat` accetta in ogni versione di Python, e' quella che
`calibre/library.py::_now_iso` usa gia', e JavaScript le legge entrambe. Una
forma sola in tutto il progetto vale piu' della sua brevita'.

**Cosa NON fa questa funzione.** Non tocca una data senza ora: un giorno di
calendario (`.date().isoformat()`, "2026-11-04") non ha un fuso, e
dichiararglielo vorrebbe dire inventare un'ora.
"""

import os
from datetime import date, datetime, timezone
from typing import Optional, Union
from zoneinfo import ZoneInfo

#: Il fuso di chi usa Kolibre, dove serve un giorno di calendario «suo» (le
#: date delle schede di Calibre, il giorno di un «Letto» messo a mano). Non
#: c'e' un fuso per persona: uno per server, KOLIBRE_TIMEZONE, Europe/Rome se
#: non e' detto. Fino al 26/12/2026 stava in services/opf_writer.py.
LOCAL_TIMEZONE = os.environ.get("KOLIBRE_TIMEZONE", "Europe/Rome")


def zona_locale():
    """Il fuso LOCAL_TIMEZONE; UTC se il sistema non lo conosce (niente
    dati dei fusi): meglio un giorno di UTC che un errore."""
    try:
        return ZoneInfo(LOCAL_TIMEZONE)
    except Exception:
        return timezone.utc


def giorno_locale(istante: Optional[datetime]) -> Optional[str]:
    """
    Il giorno di calendario, `YYYY-MM-DD`, di un istante nel fuso locale
    (LOCAL_TIMEZONE). Un istante senza fuso e' UTC, come tutto in app.db.

    **Perche'** (26/12/2026): il giorno di un «Letto» messo a mano era il
    giorno UTC del clic, e un clic in Italia fra mezzanotte e l'una (le due
    d'estate) finiva al giorno prima.
    """
    if istante is None:
        return None
    if istante.tzinfo is None:
        istante = istante.replace(tzinfo=timezone.utc)
    return istante.astimezone(zona_locale()).date().isoformat()


def quando(dt: Optional[datetime]) -> Optional[str]:
    """
    Un istante in ISO 8601 col fuso dichiarato, o `None` se non c'e' istante.

    Una data **senza** fuso viene dal nostro database, dove si scrive UTC:
    quindi si dichiara UTC, non si converte. Una data che il fuso ce l'ha
    gia' si **converte** in UTC: dichiararla sarebbe spostare l'istante di
    cui si sta parlando.
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def istante_z(dt: Optional[datetime]) -> Optional[str]:
    """
    Un istante nella forma delle rotte `/api/v1`: UTC, al secondo, con la
    `T` e la `Z` in fondo (`2026-12-09T07:30:15Z`), o `None`.

    **Perche' una seconda funzione accanto a `quando`.** La nuova API (sezione
    3.6 del piano API) fissa una forma sola e corta per gli istanti: la «Z»
    invece di `+00:00`, e niente frazioni di secondo. Le rotte vecchie (tolte
    con lo stacco della 7a) usavano `quando`, e lo usano ancora i servizi
    interni: cambiarla li' sarebbe cambiare forme che altri leggono. Questa
    si usa in cio' che finisce sotto `/api/v1`.

    Come `quando`: una data senza fuso viene dal nostro database ed e' gia'
    UTC, quindi si dichiara; una data col fuso si converte in UTC. I
    microsecondi si tagliano (non si arrotonda: un istante non deve finire
    nel secondo dopo quello in cui e' successo).
    """
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def giorno(d: Optional[Union[date, datetime]]) -> Optional[str]:
    """
    Un giorno di calendario, `YYYY-MM-DD`, o `None`.

    **Esiste per dire a voce che non e' un istante.** La striscia di giorni di
    lettura comincia «il 3 ottobre», non «il 3 ottobre alle 00:00 UTC»: quelle
    sono date, e appiccicare loro un fuso vorrebbe dire inventare un'ora che
    nessuno ha misurato — e poi vederla slittare al giorno prima per chi legge
    da un fuso a ovest.

    Il motivo per cui questa funzione non si limita a un `.isoformat()`
    scritto sul posto e' il controllo sul sorgente in
    `prove/istanti_col_fuso.py`: quel controllo rifiuta ogni `.isoformat()`
    nei moduli dell'API, perche' nove volte su dieci e' un istante senza
    fuso. Chiamare `giorno()` e' il modo di dire «questa volta e' la decima»,
    e di dirlo in un posto dove si legge.
    """
    if d is None:
        return None
    if isinstance(d, datetime):
        return d.date().isoformat()
    return d.isoformat()
