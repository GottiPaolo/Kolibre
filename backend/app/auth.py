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

# ── Il token per i link (S5) ─────────────────────────────────────────────
#
# **Da zero.** Un `<img>`, un link aperto in una scheda o un download non
# possono mandare l'intestazione `Authorization`: per loro la credenziale va
# nell'indirizzo (`?token=`), e un indirizzo finisce nella cronologia del
# browser e nei registri di qualunque proxy. Fino a S5 nell'indirizzo andava
# la SESSIONE (7 giorni, e apriva tutto, anche un DELETE).
#
# Il token per i link e' un JWT breve (5 minuti) con `scope: media`: il
# frontend lo chiede al clic, e basta che il browser apra il link. Le
# immagini non lo usano piu' (passo P3): il frontend le chiede con fetch e
# l'intestazione, cosi' il loro indirizzo non cambia e la cache del browser
# funziona (con un token nell'indirizzo che cambia, ogni copertina rivista si
# riscaricava: misurato il 15/12/2026, sulla biblioteca grande 220 MB e 4,6
# minuti di CPU del server a ogni rinnovo).
# Porta la persona, quindi i permessi restano i suoi; ma non vale mai come
# sessione: `_decode_token`, da cui passa ogni credenziale di persona, rifiuta
# ogni JWT che porta uno `scope`. Lo legge solo `decode_media_token`, che
# usano le rotte di immagini e file, e solo dalla query.
MEDIA_SCOPE = "media"
MEDIA_TOKEN_MINUTES = 5


# ── Chi e' la persona di un JWT (S6-4, il debito 6.4 del piano) ──────────
#
# Il JWT portava solo il NOME (`sub`), e il server cercava la persona per
# nome: una persona tolta e ricreata col nome uguale avrebbe ereditato le
# sessioni e i token per i link di quella di prima. Non basta aggiungere
# l'id: la tabella `users` non ha AUTOINCREMENT, e SQLite da' alla riga nuova
# il massimo id piu' uno, quindi la persona ricreata subito dopo riprende lo
# STESSO id (misurato il 15/12/2026). Il JWT porta quindi l'id (`uid`) e
# l'istante di nascita della persona (`ucr`, `created_at` coi microsecondi),
# e vale solo se tutti e due corrispondono.

def _nascita(user) -> str:
    """L'istante di nascita della persona, come va nel JWT (`ucr`)."""
    return user.created_at.isoformat() if getattr(user, "created_at", None) else ""


def _chi_e(user) -> dict:
    """Le chiavi che legano un JWT a QUESTA persona, non solo al suo nome."""
    return {"uid": user.id, "ucr": _nascita(user)}


def e_la_stessa_persona(payload: dict, user) -> bool:
    """Il JWT e' di questa persona: `uid` e `ucr` corrispondono."""
    return payload.get("uid") == user.id and payload.get("ucr") == _nascita(user)


#: **Fino a quando si accetta un JWT di sessione senza `uid`** (S6-4). I JWT
#: di `POST /api/v1/auth/token` emessi prima del deploy di S6 portano solo il
#: nome; durano 7 giorni, e servono al passaggio dei browser al loro token
#: (`/api/v1/auth/web-session/from-session`). Con S6 in produzione entro il
#: 24/01/2027 sono tutti scaduti entro questa data; dopo, un JWT senza `uid`
#: non vale piu' e questo ramo si toglie (debito «JWT senza uid» nel piano S6,
#: con la stessa data).
JWT_SENZA_UID_FINO_AL = datetime(2027, 1, 31)


def create_media_token(user) -> str:
    """Il token per i link di questa persona: 5 minuti, `scope: media`."""
    return create_access_token({"sub": user.username, "scope": MEDIA_SCOPE, **_chi_e(user)},
                               expires_delta=timedelta(minutes=MEDIA_TOKEN_MINUTES))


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


def _ricorda_il_plugin(riga, dichiarato: Optional[tuple]) -> bool:
    """
    Scrive sul token il plugin e la versione che la richiesta dichiara.

    **Solo quando cambiano**: il valore e' lo stesso per mesi, e riscriverlo
    a ogni richiesta sarebbe lavoro per niente. `plugin_seen_at` dice quindi
    da quando il token parla con QUESTA versione. Una richiesta che non
    dichiara niente (un plugin piu' vecchio, uno script, il browser) non
    cancella quello che c'e': non dire non e' dire «nessun plugin».
    """
    if dichiarato is None:
        return False
    nome, versione = dichiarato
    if riga.plugin == nome and riga.plugin_version == versione:
        return False
    riga.plugin = nome
    riga.plugin_version = versione
    riga.plugin_seen_at = datetime.utcnow()
    return True


#: **Ogni quanto si scrive l'ultimo uso di un token** (S6, pm 15/12/2026).
#: Il frontend fa molte richieste: scrivere `ultimo_uso_il` a ogni chiamata
#: sarebbe una scrittura su SQLite per ogni richiesta. Si scrive solo se il
#: valore salvato e' piu' vecchio di questo: per dire «usato di recente» e
#: per una scadenza di 30 giorni dieci minuti non cambiano niente. Vale per
#: i token web e per quelli app (fino a S6 questi scrivevano a ogni uso).
ULTIMO_USO_OGNI = timedelta(minutes=10)


def _segna_l_uso(riga, adesso: datetime) -> bool:
    """`ultimo_uso_il` aggiornato, se e' vuoto o piu' vecchio di
    `ULTIMO_USO_OGNI`. Vero se l'ha cambiato."""
    if riga.ultimo_uso_il is not None and adesso - riga.ultimo_uso_il < ULTIMO_USO_OGNI:
        return False
    riga.ultimo_uso_il = adesso
    return True


def _utente_dal_token_applicazione(token: str, db: Session, dichiarato: Optional[tuple] = None):
    """
    La persona a nome della quale parla questo token, o `None`.

    Segna anche **quando e' stato usato** (al piu' ogni `ULTIMO_USO_OGNI`):
    e' la sola cosa che poi dice se un token serve ancora o e' stato
    dimenticato su un computer che non c'e' piu'. Un token revocato non
    risolve: la riga resta (dire «spento il giorno tale» e'
    un'informazione) ma non apre niente.
    """
    riga = db.query(models.TokenApplicazione).filter(
        models.TokenApplicazione.token_hash == impronta_del_token(token),
        models.TokenApplicazione.revocato_il.is_(None),
        models.TokenApplicazione.tipo == "app",
    ).first()
    if not riga:
        return None
    cambiato = _segna_l_uso(riga, datetime.utcnow())
    cambiato = _ricorda_il_plugin(riga, dichiarato) or cambiato
    if cambiato:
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
        # `services/operations/appunti.py`). Anche questo sta sull'oggetto in memoria, perche'
        # e' una proprieta' di questa richiesta.
        utente._token_applicazione_id = riga.id
    return utente


# ── Il token del browser (S6, Q73 B) ─────────────────────────────────────
#
# **Da zero.** Fino a S6 il frontend entrava con un JWT di 7 giorni: non stava
# in nessuna tabella, non si vedeva nella pagina dei token, non si spegneva
# uno per uno, e il logout lo dimenticava nel browser lasciandolo valido sul
# server. Ora il browser riceve al login un token suo, `kolibre_web_...`,
# nella stessa tabella dei token d'applicazione (`tipo = "web"`), salvato come
# impronta come gli altri. Scade dopo `WEB_TOKEN_IDLE_DAYS` giorni senza uso,
# e ogni uso lo allunga; il logout lo revoca davvero. Vale come sessione vera:
# crea inviti, token per i link, zip preconfigurati.
WEB_TOKEN_PREFIX = "kolibre_web_"
WEB_TOKEN_IDLE_DAYS = 30


def crea_token_web(db: Session, utente: "models.User", nome: str) -> str:
    """Un token web nuovo per `utente`, col nome del browser; torna il chiaro,
    l'unica volta che esiste (sul server resta l'impronta)."""
    token = WEB_TOKEN_PREFIX + secrets.token_urlsafe(32)
    db.add(models.TokenApplicazione(
        user_id=utente.id, nome=nome, token_hash=impronta_del_token(token), tipo="web",
    ))
    db.commit()
    return token


def riga_del_token_web(db: Session, token: str):
    """La riga viva di un token web, o None (anche per un token che non e'
    web: `tipo` lo dice la riga, non solo il prefisso)."""
    if not token or not token.startswith(WEB_TOKEN_PREFIX):
        return None
    return db.query(models.TokenApplicazione).filter(
        models.TokenApplicazione.token_hash == impronta_del_token(token),
        models.TokenApplicazione.revocato_il.is_(None),
        models.TokenApplicazione.tipo == "web",
    ).first()


def _utente_dal_token_web(token: str, db: Session):
    """La persona di un token web, o None. Un token fermo da piu' di
    `WEB_TOKEN_IDLE_DAYS` giorni (dall'ultimo uso, o dalla nascita se non e'
    mai stato usato) si revoca adesso e non apre niente."""
    riga = riga_del_token_web(db, token)
    if riga is None:
        return None
    adesso = datetime.utcnow()
    ultimo = riga.ultimo_uso_il or riga.creato_il or adesso
    if adesso - ultimo > timedelta(days=WEB_TOKEN_IDLE_DAYS):
        riga.revocato_il = adesso
        db.commit()
        logging.getLogger(__name__).info("web token %s expired after %s idle days", riga.id, WEB_TOKEN_IDLE_DAYS)
        return None
    if _segna_l_uso(riga, adesso):
        db.commit()
    utente = db.query(models.User).filter(models.User.id == riga.user_id).first()
    if utente is not None:
        # Una sessione vera: niente segno di token d'applicazione. Si ricorda
        # QUALE token web, per il logout e per «questo browser».
        utente._da_token_applicazione = False
        utente._token_applicazione_id = None
        utente._token_web_id = riga.id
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
    if token.startswith(WEB_TOKEN_PREFIX):
        utente = _utente_dal_token_web(token, db)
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
    # Un JWT con uno `scope` (il token per i link, S5) non e' una
    # sessione: non apre niente da qui, ne' in intestazione ne' in query.
    if payload.get("scope") is not None:
        raise credentials_exception
    user = db.query(models.User).filter(models.User.username == username).first()
    if user is None:
        raise credentials_exception
    # La stessa persona, non solo lo stesso nome (S6-4). Un JWT di prima di
    # S6, senza `uid`, vale ancora fino a `JWT_SENZA_UID_FINO_AL`.
    if "uid" in payload:
        if not e_la_stessa_persona(payload, user):
            raise credentials_exception
    elif datetime.utcnow() > JWT_SENZA_UID_FINO_AL:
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

def decode_media_token(token: Optional[str], db: Session):
    """
    La persona di un token per i link (5 minuti, solo i download), o None.
    Solo un JWT con
    `scope: media`: una sessione, un token d'applicazione o di un lettore
    qui non valgono (la query non deve portare credenziali che aprono altro).
    """
    if not token or token.startswith((APP_TOKEN_PREFIX, DEVICE_TOKEN_PREFIX, WEB_TOKEN_PREFIX)):
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.InvalidTokenError:
        return None
    if payload.get("scope") != MEDIA_SCOPE or not payload.get("sub"):
        return None
    user = db.query(models.User).filter(models.User.username == payload["sub"]).first()
    # La stessa persona, non solo lo stesso nome (S6-4): il token per i link
    # vale 5 minuti, quindi qui nessun ramo per i token senza `uid`.
    if user is None or not e_la_stessa_persona(payload, user):
        return None
    user._token_applicazione_id = None
    return user


#: **Le sole rotte che accettano una credenziale in query** (S5, passi P2 e
#: P3): le GET che il frontend apre come LINK (un download in una scheda),
#: dove l'intestazione non si puo' mandare. Le immagini non ci sono piu': dal
#: passo P3 il frontend le chiede con fetch e l'intestazione. In query vale
#: SOLO il token per i link (5 minuti); una
#: sessione, un token d'applicazione o di un lettore in query non valgono
#: (sono come nessuna credenziale). Fuori da questo elenco la query non si
#: legge. I plugin non ne hanno bisogno: mandano sempre l'intestazione.
#: La prova il_token_per_le_immagini percorre tutte le rotte dell'app e
#: cade se una rotta fuori dall'elenco accetta `?token=`.
MEDIA_ROUTES = frozenset({
    "/api/v1/books/{book_id}/download",              # «Scarica» di un libro
    "/api/v1/ingest/{ingest_id:int}/file",           # il file in sala d'attesa
    "/api/v1/devices/{device_id:int}/backups/download",  # lo zip dei backup di un lettore
})

#: Il messaggio di un link il cui token non vale (scaduto, o non e' un token
#: per i link): chi lo legge e' una persona che ha aperto il link in una
#: scheda, e deve sapere che cosa fare.
LINK_EXPIRED_DETAIL = "This download link has expired or is not valid: start the download again from Kolibre."


def _rotta_per_i_link(request: Optional[Request]) -> bool:
    """Se la richiesta e' una GET su una rotta di `MEDIA_ROUTES`."""
    if request is None or request.method != "GET":
        return False
    return getattr(request.scope.get("route"), "path", None) in MEDIA_ROUTES


def _persona_dalla_query(request: Optional[Request], token: Optional[str], db: Session):
    """La persona del token per i link in query, solo su una rotta
    dell'elenco; altrimenti None (la query non conta)."""
    if not token or not _rotta_per_i_link(request):
        return None
    return decode_media_token(token, db)


def _non_autenticato(request: Optional[Request], token: Optional[str]) -> HTTPException:
    """Il 401: col messaggio del link scaduto se un token in query c'era, su
    una rotta dell'elenco; altrimenti quello di sempre."""
    if token and _rotta_per_i_link(request):
        return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=LINK_EXPIRED_DETAIL)
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")


def _togli_bearer(grezzo: Optional[str]) -> str:
    grezzo = (grezzo or "").strip()
    return grezzo[len("Bearer "):].strip() if grezzo.startswith("Bearer ") else grezzo


def get_current_user(request: Request, token: str = Depends(oauth2_scheme), db: Session = Depends(database.get_db)):
    return _decode_token(token, db, request)

def get_current_user_flexible(request: Request, token_header: Optional[str] = Depends(oauth2_scheme_optional), token: Optional[str] = Query(None, include_in_schema=False), db: Session = Depends(database.get_db)):
    """
    La persona dall'intestazione; in query (`?token=`) solo il token per i
    link, e solo sulle rotte di `MEDIA_ROUTES` (S5). Fino a S5 la query
    accettava qualunque credenziale, su ogni rotta.
    """
    if token_header:
        return _decode_token(_togli_bearer(token_header), db, request)
    persona = _persona_dalla_query(request, token, db)
    if persona is None:
        raise _non_autenticato(request, token)
    return persona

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
    token: Optional[str] = Query(None, include_in_schema=False),
    db: Session = Depends(database.get_db),
):
    """
    Accetta l'accesso di una PERSONA (il JWT breve di /token) oppure quello
    di un DISPOSITIVO (il token permanente `kolibre_tok_...`).

    Serve a quei pochi endpoint che devono rispondere a tutti e due, e il
    caso vero e' uno solo: scaricare il file di un libro. Il server stesso
    dice al dispositivo di chiamare
    `/api/kolibre/books/{id}/download` (vedi il campo `download_url` in
    services/operations/devices_sync.py), ma quel percorso stava dietro l'autenticazione utente,
    che un dispositivo non ha e non puo' avere: dalla chiusura delle API
    (18/09/2026) ogni download dal plugin KOReader rispondeva 401. Riscontrato
    in uso, con il log del dispositivo.

    Non e' un allentamento: un token di dispositivo e' una credenziale a
    tutti gli effetti, legata a un dispositivo registrato da un utente, ed e'
    gia' quella che apre il catalogo e la sincronizzazione. Qui vale per
    leggere un file che quel dispositivo ha comunque il diritto di ricevere.
    """
    if not token_header:
        # In query solo il token per i link (S5): mai quello di un
        # lettore, che i plugin mandano sempre nell'intestazione.
        persona = _persona_dalla_query(request, token, db)
        if persona is None:
            raise _non_autenticato(request, token)
        return persona
    resolved = _togli_bearer(token_header)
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
    token: Optional[str] = Query(None, include_in_schema=False),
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
    if not token_header:
        # In query solo il token per i link, sulle rotte dell'elenco (S5).
        return _persona_dalla_query(request, token, db)
    resolved = _togli_bearer(token_header)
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
# cronologia del browser. Dal passo P2 di S5 (15/12/2026) in query vale solo
# il token per i link (5 minuti, apre solo i download di `MEDIA_ROUTES`),
# mai la sessione ne' il token di un lettore: per qualunque altra cosa si usa
# l'intestazione.

def utente_o_dispositivo(
    request: Request,
    token_header: Optional[str] = Depends(oauth2_scheme_optional),
    token: Optional[str] = Query(None, include_in_schema=False),
    db: Session = Depends(database.get_db),
):
    if not token_header:
        # In query solo il token per i link, sulle rotte dell'elenco (S5).
        persona = _persona_dalla_query(request, token, db)
        if persona is None:
            raise _non_autenticato(request, token)
        return persona
    grezzo = _togli_bearer(token_header)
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

