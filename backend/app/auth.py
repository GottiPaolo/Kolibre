import hashlib
import logging
import os
import re
import secrets
from datetime import datetime, timedelta
from typing import Optional
# PyJWT, non python-jose (voce 9.2, 09/12/2026): python-jose si porta
# dietro ecdsa, che ha una debolezza nota non corretta, e qui serve solo
# HS256. I token firmati prima restano validi: stesso formato, stessa chiave.
import jwt
import bcrypt
from fastapi import Depends, HTTPException, status, Query, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from . import config, models, database

# ── La chiave che firma i token di accesso ───────────────────────────────
#
# Prima c'era un valore di ripiego scritto nel codice. Finche' il codice e'
# privato e' un difetto; il giorno che diventa pubblico quella stringa la
# conosce chiunque, e chi non ha impostato SECRET_KEY si ritrova un'istanza
# dove un estraneo puo' FABBRICARE un token valido per qualunque account —
# senza password, senza lasciare traccia di un tentativo fallito.
#
# Il ripiego non e' pero' "rifiutarsi di partire": un programma che si
# autoinstalla con `docker compose up` deve funzionare al primo colpo, e una
# installazione che muore all'avvio con un messaggio su una variabile manda
# via chi stava provando. Quindi: se la chiave non c'e', se ne genera una
# vera e si tiene su disco. Casuale, unica per installazione, e stabile fra
# un riavvio e l'altro — rigenerarla ogni volta scollegherebbe tutti ad ogni
# aggiornamento.
#
# I valori-segnaposto vengono RIFIUTATI anche quando sono nell'ambiente: sono
# scritti in .env.example e in vecchie guide, quindi finiranno copiati
# tali e quali, e accettarli sarebbe lo stesso buco con un altro nome.
#
# Cosa si rompe cambiandola: le sessioni aperte nei browser, che devono
# rifare l'accesso. I dispositivi NO — KOReader e il plugin Calibre usano un
# token loro (`kolibre_tok_…`, cercato per impronta nella colonna
# `devices.device_token_hash`), non un JWT, quindi le sincronizzazioni
# continuano come prima.

_SEGNAPOSTO = {
    "your-secret-key-for-kolibre-CHANGE-IN-PRODUCTION",
    "change-me-this-default-is-not-secure-generate-a-real-one",
    "changeme",
    "secret",
    "",
}
_FILE_CHIAVE = os.path.join(config.DATA_DIR, "secret_key")
# Sotto questa lunghezza una chiave e' indovinabile a forza bruta: meglio
# generarne una vera che fidarsi di quella che e' stata scritta. 32 dal
# 09/12/2026 (era 16): e' il minimo che PyJWT raccomanda per HS256 (RFC 7518,
# 3.2), e sotto scrive un avviso a ogni token. Chi aveva una chiave da 16 a
# 31 caratteri rifa' l'accesso nel sito una volta; i dispositivi no.
_LUNGHEZZA_MINIMA = 32


def _chiave_dal_disco() -> str:
    """La chiave di questa installazione: letta, o generata e salvata."""
    try:
        if os.path.exists(_FILE_CHIAVE):
            with open(_FILE_CHIAVE, "r", encoding="utf-8") as f:
                salvata = f.read().strip()
            if len(salvata) >= _LUNGHEZZA_MINIMA:
                return salvata
        nuova = secrets.token_hex(32)
        os.makedirs(config.DATA_DIR, exist_ok=True)
        # 0600: la chiave vale quanto tutte le password insieme, e la cartella
        # dei dati e' montata da fuori nel container.
        fd = os.open(_FILE_CHIAVE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(nuova)
        logging.info(
            "Generated a new signing key in %s. Sessions open in browsers have "
            "to be made again; devices are not affected.", _FILE_CHIAVE,
        )
        return nuova
    except OSError as exc:
        # Disco in sola lettura, permessi sbagliati: si va avanti con una
        # chiave buona ma solo in memoria. Chi riavvia dovra' riaccedere, ed
        # e' comunque meglio di una chiave che conoscono tutti.
        logging.warning(
            "Could not save the signing key to %s (%s): using one that lasts "
            "only until the next restart.", _FILE_CHIAVE, exc,
        )
        return secrets.token_hex(32)


def _scegli_chiave() -> str:
    dall_ambiente = (os.environ.get("SECRET_KEY") or "").strip()
    if dall_ambiente and dall_ambiente not in _SEGNAPOSTO and len(dall_ambiente) >= _LUNGHEZZA_MINIMA:
        return dall_ambiente
    if dall_ambiente:
        logging.warning(
            "SECRET_KEY is an example value or too short: ignoring it and using "
            "this installation's own key. To set your own: "
            "openssl rand -hex 32",
        )
    return _chiave_dal_disco()


SECRET_KEY = _scegli_chiave()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 7 days
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")
oauth2_scheme_optional = OAuth2PasswordBearer(tokenUrl="token", auto_error=False)


def verify_password(plain_password: str, hashed_password: str):
    try:
        return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))
    except Exception:
        return False

def get_password_hash(password: str):
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=15)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt

#: Il prefisso dei token delle applicazioni, distinto da quello dei
#: dispositivi (`kolibre_tok_`) perche' sono due cose diverse: un dispositivo
#: e' un lettore, un'applicazione agisce **a nome di una persona**.
APP_TOKEN_PREFIX = "kolibre_app_"


def impronta_del_token(token: str) -> str:
    """
    L'impronta con cui un token al portatore si cerca nel database — quelli
    d'applicazione (`token_applicazione.token_hash`) e, dal 20/11/2026,
    quelli di dispositivo (`devices.device_token_hash`).

    Si conserva questa e **non il token**: un token nasce per vivere sul
    computer (o sull'e-reader) di qualcun altro, e se un giorno il database
    finisse in mano a qualcuno non dovrebbe regalargli degli accessi
    funzionanti.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def crea_token_applicazione(db: Session, utente: "models.User", nome: str) -> str:
    """
    Fabbrica un token nuovo, ne salva l'impronta, e torna **il token in
    chiaro — l'unica volta che esiste**. Chi chiama lo mostra una volta e poi
    non lo ha piu': da quel momento il server non e' in grado di ridirlo, ed
    e' il punto di tutto questo.
    """
    token = APP_TOKEN_PREFIX + secrets.token_urlsafe(32)
    db.add(models.TokenApplicazione(
        user_id=utente.id, nome=nome, token_hash=impronta_del_token(token),
    ))
    db.commit()
    return token


#: L'intestazione con cui i plugin di Obsidian e di Calibre dicono chi sono:
#: `X-Kolibre-Plugin: obsidian/1.7.1`. Vedi `_ricorda_il_plugin`.
PLUGIN_HEADER = "X-Kolibre-Plugin"

#: I plugin che la mandano. Un nome diverso si ignora: la pagina Integrazioni
#: sa mostrare questi due, e una riga con un nome che nessuno legge sarebbe
#: un dato scritto per niente.
PLUGIN_DICHIARABILI = ("obsidian", "calibre")

_VERSIONE_DICHIARATA = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+-]{0,31}$")


def plugin_dichiarato(request: Optional[Request]) -> Optional[tuple]:
    """
    `(plugin, versione)` dall'intestazione della richiesta, o `None` se non
    c'e' o non ha la forma `nome/versione` con un nome conosciuto.

    Si legge con sospetto, perche' e' testo che arriva da fuori e finisce in
    una pagina: nome fra quelli attesi, versione corta e fatta di cifre,
    lettere, punti e trattini. Tutto il resto vale come «non dichiarato».
    """
    if request is None:
        return None
    grezzo = (request.headers.get(PLUGIN_HEADER) or "").strip()
    nome, barra, versione = grezzo.partition("/")
    nome = nome.strip().lower()
    versione = versione.strip()
    if not barra or nome not in PLUGIN_DICHIARABILI or not _VERSIONE_DICHIARATA.match(versione):
        return None
    return nome, versione


def _ricorda_il_plugin(riga, dichiarato: Optional[tuple]) -> None:
    """
    Scrive sul token il plugin e la versione che la richiesta dichiara.

    **Solo quando cambiano**: il valore e' lo stesso per mesi, e riscriverlo
    a ogni richiesta sarebbe lavoro per niente. `plugin_seen_at` dice quindi
    da quando il token parla con QUESTA versione. Una richiesta che non
    dichiara niente (un plugin piu' vecchio, uno script, il browser) non
    cancella quello che c'e': non dire non e' dire «nessun plugin».
    """
    if dichiarato is None:
        return
    nome, versione = dichiarato
    if riga.plugin == nome and riga.plugin_version == versione:
        return
    riga.plugin = nome
    riga.plugin_version = versione
    riga.plugin_seen_at = datetime.utcnow()


def _utente_dal_token_applicazione(token: str, db: Session, dichiarato: Optional[tuple] = None):
    """
    La persona a nome della quale parla questo token, o `None`.

    Segna anche **quando e' stato usato**: e' la sola cosa che poi dice se un
    token serve ancora o e' stato dimenticato su un computer che non c'e'
    piu'. Un token revocato non risolve: la riga resta (dire «spento il
    giorno tale» e' un'informazione) ma non apre niente.
    """
    riga = db.query(models.TokenApplicazione).filter(
        models.TokenApplicazione.token_hash == impronta_del_token(token),
        models.TokenApplicazione.revocato_il.is_(None),
    ).first()
    if not riga:
        return None
    riga.ultimo_uso_il = datetime.utcnow()
    _ricorda_il_plugin(riga, dichiarato)
    db.commit()
    utente = db.query(models.User).filter(models.User.id == riga.user_id).first()
    # **Si segna da dove viene questa autenticazione**, e serve a una cosa
    # sola: vietare di fabbricare un token **usando un token**. Senza quel
    # divieto la catena non si rompe piu' — chi ne ruba uno se ne fa dieci, e
    # revocare quello rubato non serve a niente. Si attacca all'oggetto in
    # memoria e non a una colonna, perche' e' una proprieta' di **questa
    # richiesta**, non della persona.
    if utente is not None:
        utente._da_token_applicazione = True
        # E **quale** token, perche' un token d'applicazione ha un nome: e' il
        # modo di riconoscere un client senza chiedergli di registrarsi (vedi
        # `api/appunti.py`). Anche questo sta sull'oggetto in memoria, perche'
        # e' una proprieta' di questa richiesta.
        utente._token_applicazione_id = riga.id
    return utente


def _decode_token(token: str, db: Session, request: Optional[Request] = None):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    # **Un token d'applicazione non e' un JWT**, e va riconosciuto prima di
    # provare a decodificarlo: `jwt.decode` su una stringa che non e' un JWT
    # alza, e il risultato sarebbe un 401 su un token perfettamente valido.
    # E' il punto unico da cui passa ogni autenticazione di persona, quindi
    # da qui il token vale su **ogni** indirizzo che l'account puo' usare —
    # che e' quello che serve al plugin Obsidian, il quale chiama
    # l'esportazione delle annotazioni e non il proprio profilo.
    if token.startswith(APP_TOKEN_PREFIX):
        utente = _utente_dal_token_applicazione(token, db, plugin_dichiarato(request))
        if utente is None:
            raise credentials_exception
        return utente
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except jwt.InvalidTokenError:
        raise credentials_exception
    user = db.query(models.User).filter(models.User.username == username).first()
    if user is None:
        raise credentials_exception
    # **Un token di sessione non e' un token d'applicazione, e va detto a
    # chiaro.** `_utente_dal_token_applicazione` (sopra) scrive
    # `_token_applicazione_id` sull'oggetto utente, e quell'oggetto puo'
    # essere riusato: se l'attributo resta appiccicato, una richiesta fatta
    # dal browser si comporta come se arrivasse dal plugin. E' una
    # differenza che conta — e' con quell'attributo che gli Appunti decidono
    # **chi sta raccontando** — e un comportamento che dipende da quale
    # richiesta e' passata prima e' un difetto che si manifesta a giorni
    # alterni. Azzerarlo qui costa una riga.
    user._token_applicazione_id = None
    return user

def get_current_user(request: Request, token: str = Depends(oauth2_scheme), db: Session = Depends(database.get_db)):
    return _decode_token(token, db, request)

def get_current_user_flexible(request: Request, token_header: Optional[str] = Depends(oauth2_scheme_optional), token: Optional[str] = Query(None), db: Session = Depends(database.get_db)):
    """Accepts token from Authorization header OR ?token= query param (for browser downloads)."""
    resolved = token_header or token
    if not resolved:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    if resolved.startswith("Bearer "):
        resolved = resolved.replace("Bearer ", "")
    return _decode_token(resolved, db, request)

def get_current_active_admin(current_user: models.User = Depends(get_current_user)):
    if not current_user.is_admin:
        # 403, non 400 (tappa 0 del piano API): la richiesta e' giusta, e'
        # chi la fa a non avere il permesso.
        raise HTTPException(status_code=403, detail="The user doesn't have enough privileges")
    return current_user


DEVICE_TOKEN_PREFIX = "kolibre_tok_"


def new_device_token() -> str:
    """
    Fabbrica il token di un dispositivo: prefisso riconoscibile + 16 cifre
    esadecimali casuali (la forma di sempre, nata in POST /register).

    Chi lo chiama ne salva **l'impronta** (`impronta_del_token`) in
    `devices.device_token_hash` e consegna il chiaro una volta sola — alla
    registrazione, o dentro il gconfig.lua dello zip preconfigurato. Da quel
    momento il server non e' piu' in grado di ridirlo, ed e' il punto:
    chi legge app.db o un suo backup non trova token funzionanti
    (20/11/2026, revisione critica del 19/11, punto C2/D1).
    """
    return DEVICE_TOKEN_PREFIX + secrets.token_hex(8)


def find_device_by_token(db: Session, raw_token: str) -> Optional["models.Device"]:
    """
    Il dispositivo che possiede questo token in chiaro, o None.

    E' l'unico punto che traduce «token presentato» in «riga del database»:
    il dispositivo manda il chiaro nell'header, come ha sempre fatto, e qui
    lo si fa passare per la stessa SHA-256 con cui e' stato salvato — il
    confronto in chiaro non e' piu' possibile, perche' il chiaro non c'e'.
    """
    return db.query(models.Device).filter(
        models.Device.device_token_hash == impronta_del_token(raw_token)
    ).first()


_device_token_header = OAuth2PasswordBearer(tokenUrl="token", auto_error=False)


def get_current_device(
    token: Optional[str] = Depends(_device_token_header),
    db: Session = Depends(database.get_db),
) -> "models.Device":
    """
    Authenticates a KOReader/device client via its permanent `kolibre_tok_...`
    bearer token (distinct from the short-lived JWT issued to human users at
    /token). Devices never log in with a username/password; the token is
    generated once by POST /api/devices/register and embedded in the
    downloadable, pre-configured plugin package.

    Dal 20/11/2026 il server conserva solo l'impronta del token
    (`devices.device_token_hash`): il dispositivo continua a mandare il
    chiaro, qui lo si cerca per impronta (`find_device_by_token`).
    """
    if not token or not token.startswith(DEVICE_TOKEN_PREFIX):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid device token")
    device = find_device_by_token(db, token)
    if not device:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device is not registered")
    # Single choke point for "device was heard from": every device-token
    # request refreshes last_seen_at, so no endpoint has to remember to.
    # FastAPI caches get_db per request, so this is the same session the
    # endpoint will use — committing here is safe (nothing else is pending
    # yet, auth runs before the endpoint body).
    device.last_seen_at = datetime.utcnow()
    db.commit()
    return device


def get_user_or_device(
    request: Request,
    token_header: Optional[str] = Depends(oauth2_scheme_optional),
    token: Optional[str] = Query(None),
    db: Session = Depends(database.get_db),
):
    """
    Accetta l'accesso di una PERSONA (il JWT breve di /token) oppure quello
    di un DISPOSITIVO (il token permanente `kolibre_tok_...`).

    Serve a quei pochi endpoint che devono rispondere a tutti e due, e il
    caso vero e' uno solo: scaricare il file di un libro. Il server stesso
    dice al dispositivo di chiamare
    `/api/kolibre/books/{id}/download` (vedi il campo `download_url` in
    api/devices/sync.py), ma quel percorso stava dietro l'autenticazione utente,
    che un dispositivo non ha e non puo' avere: dalla chiusura delle API
    (18/09/2026) ogni download dal plugin KOReader rispondeva 401. Riscontrato
    in uso, con il log del dispositivo.

    Non e' un allentamento: un token di dispositivo e' una credenziale a
    tutti gli effetti, legata a un dispositivo registrato da un utente, ed e'
    gia' quella che apre il catalogo e la sincronizzazione. Qui vale per
    leggere un file che quel dispositivo ha comunque il diritto di ricevere.
    """
    resolved = token_header or token
    if not resolved:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    if resolved.startswith("Bearer "):
        resolved = resolved.replace("Bearer ", "", 1)
    if resolved.startswith(DEVICE_TOKEN_PREFIX):
        device = find_device_by_token(db, resolved)
        if not device:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device is not registered")
        device.last_seen_at = datetime.utcnow()
        db.commit()
        return device
    return _decode_token(resolved, db, request)


def utente_effettivo_opzionale(
    request: Request,
    token_header: Optional[str] = Depends(oauth2_scheme_optional),
    token: Optional[str] = Query(None),
    db: Session = Depends(database.get_db),
) -> Optional["models.User"]:
    """
    Chi sta chiedendo, quando serve saperlo ma non e' obbligatorio saperlo.

    Torna l'utente per un token di persona, il PROPRIETARIO del dispositivo
    per un token di dispositivo — i dispositivi sono uno a uno con gli utenti,
    quindi l'accesso di un lettore e' quello di chi l'ha registrato — e None
    per una richiesta senza credenziali (le poche rotte pubbliche: copertine,
    caratteri, aggiornamento dei plugin).

    Non solleva mai 401: e' il controllo dei permessi sulla biblioteca a
    decidere, e un endpoint che deve essere autenticato lo e' gia' per conto
    suo. Un token illeggibile qui vale come "non so chi sei", non come "sei
    fuori": chiudere qui sarebbe un secondo cancello d'accesso nascosto in
    una funzione che si chiama "opzionale".
    """
    resolved = token_header or token
    if not resolved:
        return None
    if resolved.startswith("Bearer "):
        resolved = resolved.replace("Bearer ", "", 1)
    if resolved.startswith(DEVICE_TOKEN_PREFIX):
        device = find_device_by_token(db, resolved)
        return device.user if device else None
    try:
        return _decode_token(resolved, db, request)
    except HTTPException:
        return None


# ── Immagini: chi ha un account, oppure un dispositivo registrato ────────
#
# Copertine, foto degli autori, foto profilo e font erano raggiungibili SENZA
# autenticazione. La ragione era buona — un `<img src>` non puo' allegare un
# header `Authorization`, e lo stesso vale per un `url()` dentro una regola
# @font-face — ma la conseguenza era che chiunque raggiungesse il server
# poteva sfogliare le copertine di tutta la biblioteca senza accedere, con gli
# id che sono sequenziali.
#
# La soluzione esisteva gia' per meta': `get_current_user_flexible` accetta il
# token anche come `?token=` in query, ed e' cosi' che funzionano i download
# aperti con window.open. Mancava l'altra meta': i DISPOSITIVI. KOReader e il
# plugin Calibre scaricano le copertine, e mandano gia' il loro
# `Authorization: Bearer …` su ogni richiesta — solo che il loro e' un
# `kolibre_tok_…` (cercato per impronta in `devices.device_token_hash`), non un JWT, e il decoder
# dei JWT lo rifiuterebbe.
#
# Quindi: si accetta l'uno o l'altro. Il dispositivo non diventa un utente —
# restituisce il proprietario del dispositivo, che e' chi ha diritto a vedere
# quelle immagini.
#
# Il prezzo, dichiarato: un token in query finisce nei log del server e nella
# cronologia del browser. Per un'immagine e' un compromesso accettabile; per
# qualunque altra cosa si usa l'header.

def utente_o_dispositivo(
    request: Request,
    token_header: Optional[str] = Depends(oauth2_scheme_optional),
    token: Optional[str] = Query(None),
    db: Session = Depends(database.get_db),
):
    grezzo = (token_header or token or "").strip()
    if grezzo.startswith("Bearer "):
        grezzo = grezzo[len("Bearer "):].strip()
    if not grezzo:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    # Il token di un dispositivo si riconosce dal prefisso che gli diamo noi
    # alla registrazione: non e' una scorciatoia, e' il solo modo di sapere
    # quale dei due decoder provare senza far fallire l'altro per finta.
    if grezzo.startswith(DEVICE_TOKEN_PREFIX):
        dispositivo = find_device_by_token(db, grezzo)
        if dispositivo is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
        proprietario = db.query(models.User).filter(models.User.id == dispositivo.user_id).first()
        if proprietario is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
        # Chi chiama col token di un lettore lo ritrova qui: la foto di un
        # autore per id (api/authors_v1.py) ne guarda la visibilita'.
        request.state.lettore = dispositivo
        return proprietario

    return _decode_token(grezzo, db, request)

