"""
Il limite ai tentativi di login (voce 8.4, sosta S1 del piano della
sicurezza, 14/12/2026).

**Da zero.** Fino a qui chiunque raggiungesse il backend poteva provare
password all'infinito: il login non contava gli errori e non li scriveva da
nessuna parte. Qui si contano, e oltre una soglia si risponde 429
(`Retry-After` in secondi) invece di guardare la password.

**Due conti, nessuno per indirizzo.**
  * **Per nome:** 5 errori sullo stesso nome bloccano quel nome per un
    minuto; ogni errore in piu', a blocco finito, raddoppia l'attesa, fino a
    15 minuti. Il conto si azzera dopo 15 minuti senza errori, contati dalla
    fine dell'ultimo blocco: con una finestra fissa le attese lunghe farebbero
    uscire gli errori vecchi, e il raddoppio tornerebbe indietro. Ferma il caso vero: qualcuno che prova password su
    `admin`. Il prezzo, accettato: chi sbaglia apposta puo' bloccare il
    login di una persona; le sessioni e i token gia' dati restano buoni.
  * **Per tutti:** 200 errori in 10 minuti, in tutto il server, bloccano
    OGNI login per un minuto. Frena chi prova tanti nomi diversi.
  * **Niente conto per indirizzo:** dietro Caddy e dalla 8089 diretta il
    backend vede lo stesso indirizzo (`docker-proxy`), quindi non saprebbe
    di chi fidarsi (piano, 3.2). L'indirizzo si scrive nel registro, come
    informazione.

**Durante un blocco anche la password giusta riceve 429** (pm, 14/12/2026):
il blocco si guarda PRIMA della password. Se una password giusta passasse,
chi prova se ne accorgerebbe lo stesso e il blocco non frenerebbe niente; e
cosi' un tentativo bloccato non costa nemmeno un bcrypt.

**Chi e' gia' dentro non si tocca:** il limite sta sul login e sul cambio
password, non sulle richieste con una sessione o un token.

**Lo stesso tempo per un nome che non c'e'** (Q74): `check_password` fa un
bcrypt anche quando la persona non esiste, contro un'impronta fissa, cosi'
dalla durata della risposta non si capisce quali nomi esistono.

**Il registro** scrive il nome solo se la persona esiste (`known`): un nome
che non c'e' diventa `<unknown>`, perche' spesso e' una password finita nel
campo del nome.

**In memoria**, come il freno degli inviti (`accoppiamento.py`): riparte a
ogni riavvio, e chi prova password non sa riavviare il server. Con un tetto
ai nomi ricordati: un freno che si mangia la memoria e' peggio di nessuno.
"""

import threading
import time
from typing import Optional

from fastapi import HTTPException

from .. import auth
from ..logging_utils import log_message

NAME_MAX_FAILURES = 5
NAME_WINDOW_SECONDS = 15 * 60
NAME_FIRST_BLOCK_SECONDS = 60
NAME_MAX_BLOCK_SECONDS = 15 * 60

GLOBAL_MAX_FAILURES = 200
GLOBAL_WINDOW_SECONDS = 10 * 60
GLOBAL_BLOCK_SECONDS = 60

MAX_NAMES_REMEMBERED = 1024

_lock = threading.Lock()
#: nome -> (errori di fila, istante dell'ultimo errore)
_failures_by_name: dict[str, tuple[int, float]] = {}
_global_failures: list[float] = []
_global_blocked_until = 0.0
_dummy_hash: Optional[str] = None


def _now() -> float:
    """L'orologio, in un punto solo: le prove lo spostano."""
    return time.monotonic()


def _key(username) -> str:
    """Il nome come chiave: senza spazi ai lati e senza maiuscole, cosi'
    «Admin» e «admin» contano insieme."""
    return str(username or "").strip().casefold()


def _clean(testo, massimo: int = 60) -> str:
    """Un nome scritto da chi prova, per il registro: una riga sola, corta."""
    pulito = "".join(c if c.isprintable() and not c.isspace() else "_" for c in str(testo or ""))
    return pulito[:massimo] or "-"


def _who(username, known: bool) -> str:
    """Il nome per il registro, SOLO se e' di una persona che esiste. Un nome
    che non c'e' e' spesso una password scritta nel campo sbagliato: del suo
    testo non si scrive niente (pm, 14/12/2026)."""
    return _clean(username) if known else "<unknown>"


def reset() -> None:
    """Dimentica tutto (per le prove)."""
    global _global_blocked_until
    with _lock:
        _failures_by_name.clear()
        _global_failures.clear()
        _global_blocked_until = 0.0


def _name_block_seconds(n_failures: int) -> int:
    """Quanto dura il blocco dopo l'errore numero `n_failures`."""
    if n_failures < NAME_MAX_FAILURES:
        return 0
    return min(NAME_FIRST_BLOCK_SECONDS * 2 ** (n_failures - NAME_MAX_FAILURES), NAME_MAX_BLOCK_SECONDS)


def _count(chiave: str, adesso: float) -> tuple[int, float]:
    """Gli errori di fila di un nome, o (0, 0) se il conto e' scaduto."""
    n, ultimo = _failures_by_name.get(chiave, (0, 0.0))
    if n and adesso - (ultimo + _name_block_seconds(n)) > NAME_WINDOW_SECONDS:
        return 0, 0.0
    return n, ultimo


def retry_after(username) -> int:
    """I secondi di attesa per questo nome adesso: 0 se si puo' provare."""
    adesso = _now()
    with _lock:
        attesa = max(0.0, _global_blocked_until - adesso)
        n, ultimo = _count(_key(username), adesso)
        if n:
            attesa = max(attesa, ultimo + _name_block_seconds(n) - adesso)
    return int(attesa + 0.999)


def ensure_allowed(username, path: str, client: Optional[str] = None, known: bool = False) -> None:
    """429 se il nome o il server sono bloccati. Si chiama PRIMA della password."""
    attesa = retry_after(username)
    if attesa <= 0:
        return
    minuti = max(1, (attesa + 59) // 60)
    log_message("warning", "auth",
                f"Login rate limited user={_who(username, known)} path={path} client={_clean(client, 45)} "
                f"retry_after={attesa}s")
    raise HTTPException(
        status_code=429,
        detail=f"Too many failed sign-in attempts. Try again in {minuti} minute{'s' if minuti != 1 else ''}.",
        headers={"Retry-After": str(attesa)},
    )


def record_failure(username, path: str, client: Optional[str] = None, known: bool = False) -> None:
    """Un errore: si conta per nome e per tutti, e si scrive (mai la password)."""
    global _global_blocked_until
    adesso = _now()
    chiave = _key(username)
    with _lock:
        n, _ultimo = _count(chiave, adesso)
        if chiave in _failures_by_name or len(_failures_by_name) < MAX_NAMES_REMEMBERED or _prune(adesso):
            _failures_by_name[chiave] = (n + 1, adesso)
        # Altrimenti il nome non si ricorda: resta il tetto per tutti.
        _global_failures[:] = [t for t in _global_failures if t > adesso - GLOBAL_WINDOW_SECONDS] + [adesso]
        if len(_global_failures) >= GLOBAL_MAX_FAILURES:
            _global_blocked_until = max(_global_blocked_until, adesso + GLOBAL_BLOCK_SECONDS)
    log_message("warning", "auth",
                f"Login failed user={_who(username, known)} path={path} client={_clean(client, 45)}")


def _prune(adesso: float) -> bool:
    """Butta i nomi senza errori recenti; vero se c'e' di nuovo posto."""
    for nome in list(_failures_by_name):
        if _count(nome, adesso)[0] == 0:
            _failures_by_name.pop(nome, None)
    return len(_failures_by_name) < MAX_NAMES_REMEMBERED


def record_success(username) -> None:
    """Un login riuscito: per quel nome il conto riparte."""
    with _lock:
        _failures_by_name.pop(_key(username), None)


def check_password(password, user) -> bool:
    """
    La password contro la persona, con lo STESSO costo quando la persona non
    c'e' (Q74): bcrypt contro un'impronta fissa, che non corrisponde mai.
    """
    global _dummy_hash
    if user is None:
        if _dummy_hash is None:
            _dummy_hash = auth.get_password_hash("kolibre-login-guard-dummy")
        auth.verify_password(str(password or ""), _dummy_hash)
        return False
    return bool(auth.verify_password(str(password or ""), user.hashed_password))
