#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
HTTP client for the Kolibre server, stdlib-only (urllib.request), mirroring
the KOReader plugin's kolibre_api.lua in spirit (a thin JSON-in/JSON-out
wrapper plus raw streaming for downloads/uploads) but written against
Python's standard library rather than KOReader's bundled socket.http/ltn12,
since a Calibre Desktop plugin runs inside Calibre's embedded CPython, not
KOReader's Lua runtime. There is no concrete evidence in calibre-master's own
source that the `requests` package is bundled inside Calibre's embedded
Python (no plugin in the tree imports it), so this deliberately avoids it.

Every call here is synchronous and blocking — callers that must not freeze
the GUI (i.e. anything downloading/uploading a whole library) run this from
a QThread (see workers.py), never directly from a slot on the GUI thread.
"""

import json
import mimetypes
import os
import socket
import urllib.parse
import uuid
import urllib.error
import urllib.request

from .lingua import t

# Applies to calls whose whole purpose IS to answer "is the server there at
# all" (login, listing libraries) — these must fail fast with a clear message
# rather than tie up the caller for the full 30s default. Deliberately
# shorter than every other per-endpoint timeout in this file, all of which
# are for calls that legitimately take a while (a real download/upload), not
# for a first contact check.
REACHABILITY_TIMEOUT = 6.0


#: Il prefisso dei token d'applicazione del server (`auth.APP_TOKEN_PREFIX`):
#: un token che comincia cosi' non va scambiato, e' gia' quello giusto.
APP_TOKEN_PREFIX = 'kolibre_app_'


class KolibreApiError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class KolibreClient:
    def __init__(self, server_url: str, auth_token: str = '', timeout: float = 30.0):
        self.server_url = server_url.rstrip('/')
        self.auth_token = auth_token or ''
        self.timeout = timeout
        # A Kolibre server is always the user's own machine or LAN device —
        # never something reachable only through an HTTP proxy. Bypass any
        # system-configured proxy explicitly rather than relying on
        # urllib.request's default opener, which on macOS auto-detects
        # System Settings / environment proxies (via the stdlib's
        # _scproxy integration) and would otherwise route a LAN/localhost
        # request through an unrelated proxy (corporate VPN, Little
        # Snitch/Charles-style local proxy, etc.) if the user happens to
        # have one configured for other apps — a failure mode that would
        # affect Calibre's embedded Python but not necessarily curl/browser
        # traffic, since those often carry their own "bypass for local
        # addresses" exceptions that urllib does not apply the same way.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    # -- low level -----------------------------------------------------

    def _url(self, path: str) -> str:
        return self.server_url + path

    def _plugin_header(self) -> dict:
        """
        `X-Kolibre-Plugin: calibre/<versione>` su ogni richiesta (2.5.1): il
        server la scrive sul token con cui arriva, e la pagina Integrazioni
        dice se questo plugin e' da aggiornare.

        La versione si legge dalla classe del plugin in `__init__.py`, la
        stessa tupla che Calibre mostra e che il server rilegge per dire
        «c'e' una versione nuova»: un numero solo, scritto in un posto solo.
        Si importa qui e non in testa al file perche' `__init__.py` importa
        Calibre, e questo modulo deve restare caricabile anche fuori (le
        prove lo caricano cosi'). Se non si legge, l'intestazione non parte:
        meglio non dire niente che dire un numero inventato.
        """
        try:
            from . import KolibreSyncPlugin
            versione = '.'.join(str(n) for n in KolibreSyncPlugin.version)
        except Exception:
            return {}
        return {'X-Kolibre-Plugin': f'calibre/{versione}'}

    def _auth_headers(self) -> dict:
        intestazioni = self._plugin_header()
        if self.auth_token:
            intestazioni['Authorization'] = f'Bearer {self.auth_token}'
        return intestazioni

    def login(self, username: str, password: str) -> str:
        """
        POSTs to Kolibre's own /token (the same OAuth2-password-flow endpoint
        the web UI itself uses — see backend/app/auth.py) and returns the JWT
        access token on success. Raises KolibreApiError (status=401) on bad
        credentials, so callers can show a real "wrong username/password"
        message instead of a generic connection failure.
        """
        body = urllib.parse.urlencode({'username': username, 'password': password}).encode('utf-8')
        req = urllib.request.Request(
            self._url('/token'), data=body, method='POST',
            headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json',
                     **self._plugin_header()},
        )
        # _open_and_read, not a bare _open()+resp.read(): a stall during the
        # read phase (not just connecting) must also come back as
        # KolibreApiError — the same reasoning _open_and_read's own docstring
        # gives for every other endpoint in this file, which this one had
        # been missing.
        raw = self._open_and_read(req, timeout=REACHABILITY_TIMEOUT)
        data = json.loads(raw.decode('utf-8')) if raw else {}
        token = data.get('access_token')
        if not token:
            raise KolibreApiError(t('calibre.client.no_token'))
        self.auth_token = token
        return token

    def _open(self, request: urllib.request.Request, timeout=None):
        effective_timeout = timeout or self.timeout
        try:
            return self._opener.open(request, timeout=effective_timeout)
        except urllib.error.HTTPError as exc:
            detail = None
            try:
                body = exc.read()
                parsed = json.loads(body.decode('utf-8', 'replace'))
                detail = parsed.get('detail') if isinstance(parsed, dict) else None
            except Exception:
                pass
            raise KolibreApiError(detail or f'HTTP {exc.code} {exc.reason}', status=exc.code) from exc
        except urllib.error.URLError as exc:
            raise KolibreApiError(t('calibre.client.contact_failed', reason=exc.reason)) from exc
        except OSError as exc:
            # A socket-level timeout (socket.timeout, a plain OSError
            # subclass) reaching THIS FAR means it happened establishing the
            # connection itself — the far more common case, a slow server
            # response body, happens inside resp.read() calls AFTER this
            # method returns, which is why _open_and_read below exists: a
            # timeout during .read() used to escape as a raw, unwrapped
            # OSError that callers only ever caught as `KolibreApiError`,
            # which — for a multi-hundred-book upload/download loop in
            # workers.py — silently killed the ENTIRE remaining batch over
            # ONE slow book instead of just marking that one as failed.
            raise KolibreApiError(
                t('calibre.client.unreachable_timeout', timeout=effective_timeout, error=exc)
            ) from exc

    def _open_and_read(self, request: urllib.request.Request, timeout=None) -> bytes:
        """Like _open, but also performs the response read() inside the same
        try/except — see the OSError branch above for why this matters."""
        try:
            with self._open(request, timeout=timeout) as resp:
                return resp.read()
        except KolibreApiError:
            raise
        except OSError as exc:
            raise KolibreApiError(t('calibre.client.read_timeout', error=exc)) from exc

    def request_json(self, method: str, path: str, json_body=None, timeout=None):
        data = None
        headers = {'Accept': 'application/json', **self._auth_headers()}
        if json_body is not None:
            data = json.dumps(json_body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(self._url(path), data=data, headers=headers, method=method)
        raw = self._open_and_read(req, timeout=timeout)
        if not raw:
            return {}
        try:
            return json.loads(raw.decode('utf-8'))
        except ValueError:
            return {}

    def scambia_con_token_d_applicazione(self, nome: str):
        """
        Scambia la sessione corrente (il JWT di `/token`, che scade dopo
        sette giorni) con un **token d'applicazione**: non scade, compare
        nella pagina dei token del portale col suo nome, si revoca da li', e
        porta la versione del plugin (2.5.1). E' la stessa rotta che usa il
        plugin Obsidian: `POST /api/users/me/tokens`.

        Torna `{'token': ..., 'id': ...}` — l'id e' quello con cui la pagina
        dei token lo identifica, e serve a revocarlo quando verra' sostituito
        — o `None` se il server e' piu' vecchio e quella rotta non la conosce
        (404/405): allora si resta sulla sessione, come prima.
        Ogni altro errore si rilancia — in particolare il 401 di una sessione
        gia' scaduta, che chi chiama deve poter distinguere.
        """
        try:
            data = self.request_json('POST', '/api/users/me/tokens', {'nome': nome},
                                     timeout=REACHABILITY_TIMEOUT)
        except KolibreApiError as exc:
            if exc.status in (404, 405):
                return None
            raise
        token = (data or {}).get('token')
        if not (isinstance(token, str) and token.startswith(APP_TOKEN_PREFIX)):
            return None
        return {'token': token, 'id': (data or {}).get('id')}

    def revoca_token_d_applicazione(self, token_id) -> None:
        """`DELETE /api/users/me/tokens/{id}`, la stessa rotta del bottone
        «Revoca» della pagina dei token. Alza KolibreApiError se non va."""
        self.request_json('DELETE', f'/api/users/me/tokens/{int(token_id)}', timeout=REACHABILITY_TIMEOUT)

    # -- high level: reads ----------------------------------------------

    def list_libraries(self) -> list:
        # Same reachability logic as login(): this is typically the very
        # first request made after opening the dialog, so it must fail fast
        # rather than tie up the caller for the full default timeout.
        return self.request_json('GET', '/api/kolibre/library-transfer', timeout=REACHABILITY_TIMEOUT)

    def frontend_url(self) -> str:
        """
        server_url is the BACKEND's address (what every other method here
        talks to) — a human clicking "Naviga su Kolibre" needs the actual
        web UI's address instead, which lives on a different, independently
        configured port (see backend/app/api/tools.py::get_public_frontend_port
        and docker-compose.yml's FRONTEND_PORT/PUBLIC_FRONTEND_PORT pair).
        Falls back to server_url itself if the port lookup fails (an older
        server without this endpoint, or a genuine network hiccup) — wrong
        only in the same way this button always was before this existed,
        not a new failure mode.
        """
        try:
            port = self.request_json('GET', '/api/tools/frontend-port', timeout=REACHABILITY_TIMEOUT).get('port')
        except KolibreApiError:
            port = None
        if not port:
            return self.server_url
        parsed = urllib.parse.urlsplit(self.server_url)
        return f'{parsed.scheme}://{parsed.hostname}:{port}'

    def update_book(self, book_id: int, fields: dict) -> dict:
        """
        PUT /api/kolibre/books/{id} — a partial update (only the keys present
        in `fields` are touched server-side, see
        backend/app/api/books.py::update_book). Serve alla colonna del
        numero di pagine (workers.py, UploadWorker: si applica dopo che
        l'intero lotto e' salito), che oggi e' l'unico uso.

        Solo l'id, senza `?library=` (Kolibre 2.0, plugin 2.5.0): l'id che
        il server restituisce caricando un libro e' l'id di Kolibre, unico
        su tutto il server, e le rotte dei libri non leggono piu' la
        biblioteca.
        """
        return self.request_json('PUT', f'/api/kolibre/books/{book_id}', fields)

    def get_manifest(self, folder: str) -> dict:
        return self.request_json('GET', f'/api/kolibre/library-transfer/{folder}/manifest', timeout=60)

    def download_to_file(self, path: str, dest_path: str, chunk_cb=None) -> int:
        """Streams a GET response straight to disk (books/covers/fulltext.db
        can be tens of MB — never buffered fully in memory). Returns the
        number of bytes written; raises KolibreApiError on any non-2xx."""
        req = urllib.request.Request(self._url(path), method='GET', headers=self._auth_headers())
        total = 0
        try:
            with self._open(req, timeout=120) as resp:
                os.makedirs(os.path.dirname(dest_path), exist_ok=True)
                with open(dest_path, 'wb') as out:
                    while True:
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        out.write(chunk)
                        total += len(chunk)
                        if chunk_cb:
                            chunk_cb(total)
        except KolibreApiError:
            raise
        except OSError as exc:
            # Same reasoning as _open_and_read: a stall between chunks (slow
            # connection, large file) raises here, well outside _open's own
            # try/except, and must not escape as a raw/unwrapped exception —
            # see workers.py's per-book loops, which only catch KolibreApiError.
            raise KolibreApiError(t('calibre.client.download_timeout', error=exc)) from exc
        return total

    def try_download_to_file(self, path: str, dest_path: str) -> bool:
        """Same as download_to_file but treats a 404 as "not available"
        rather than an error — used for the optional fulltext.db sidecar,
        which most libraries won't have."""
        try:
            self.download_to_file(path, dest_path)
            return True
        except KolibreApiError as exc:
            if exc.status == 404:
                return False
            raise

    # -- aggiornamento del plugin stesso --

    def plugin_version(self) -> str:
        """
        La versione del plugin Calibre che il server ha in casa.

        Endpoint pubblico (come quelli dell'aggiornamento di KOReader):
        dice solo un numero di versione, e serve a poter rispondere "c'e'
        qualcosa di nuovo?" anche prima di aver fatto l'accesso.
        """
        data = self.request_json('GET', '/api/tools/plugins/calibre/version')
        return (data or {}).get('version') or t('calibre.client.unknown_version')

    def download_plugin_zip(self, dest_path: str) -> int:
        """
        Scarica lo zip del plugin — lo stesso che si scaricherebbe a mano
        dalla pagina Integrazioni, quindi non c'e' una seconda strada da
        tenere allineata. Richiede l'accesso, come ogni download.
        """
        return self.download_to_file('/api/tools/plugins/calibre', dest_path)

    # -- high level: library/column creation (reuses existing endpoints) --

    def create_library(self, name: str) -> None:
        self.request_json('POST', '/api/kolibre/libraries', {'name': name})

    def create_custom_column(self, folder: str, label: str, name: str, datatype: str, display: dict) -> None:
        self.request_json(
            'POST', f'/api/kolibre/custom-columns?library={folder}',
            {'label': label, 'name': name, 'datatype': datatype, 'display': display or {}},
        )

    def list_custom_columns(self, folder: str) -> list:
        return self.request_json('GET', f'/api/kolibre/custom-columns?library={folder}')

    def reindex_fulltext(self, folder: str) -> None:
        self.request_json('POST', f'/api/kolibre/fulltext/reindex?library={folder}')

    # -- high level: upload -----------------------------------------------

    @staticmethod
    def _build_book_multipart(metadata: dict, format_paths: dict, cover_path: str = None):
        """
        Shared by upload_book (POST, create) and update_remote_book (PUT,
        in-place edit) — same wire shape either way, only the HTTP method
        and URL differ. Whole files are read into memory to build the body —
        fine for typical ebook sizes (a handful to a few hundred MB); a
        fully streamed multipart encoder would need a custom http.client
        body writer, left as a known limitation (see plugin README notes /
        the task report) since Kolibre's own device-backup upload endpoint
        makes the same simplifying trade-off server-side.
        """
        boundary = uuid.uuid4().hex
        parts = []

        def add_field(name, value):
            parts.append(
                (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n')
                .encode('utf-8')
            )

        add_field('metadata', json.dumps(metadata))

        for fmt, path in (format_paths or {}).items():
            filename = os.path.basename(path)
            ctype = mimetypes.guess_type(filename)[0] or 'application/octet-stream'
            with open(path, 'rb') as f:
                data = f.read()
            header = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{filename}"\r\n'
                f'Content-Type: {ctype}\r\n\r\n'
            ).encode('utf-8')
            parts.append(header + data + b'\r\n')

        if cover_path and os.path.exists(cover_path):
            with open(cover_path, 'rb') as f:
                data = f.read()
            header = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="cover"; filename="cover.jpg"\r\n'
                'Content-Type: image/jpeg\r\n\r\n'
            ).encode('utf-8')
            parts.append(header + data + b'\r\n')

        parts.append(f'--{boundary}--\r\n'.encode('utf-8'))
        return b''.join(parts), boundary

    def upload_book(self, folder: str, metadata: dict, format_paths: dict, cover_path: str = None) -> dict:
        """
        metadata: {"title", "author", "series_index"?, "custom_values": {"#label": value, ...}}
        format_paths: {"EPUB": "/local/path/book.epub", ...}
        """
        body, boundary = self._build_book_multipart(metadata, format_paths, cover_path)
        req = urllib.request.Request(
            self._url(f'/api/kolibre/library-transfer/{folder}/books'),
            data=body, method='POST',
            headers={
                'Content-Type': f'multipart/form-data; boundary={boundary}',
                'Content-Length': str(len(body)),
                'Accept': 'application/json',
                **self._auth_headers(),
            },
        )
        raw = self._open_and_read(req, timeout=180)
        return json.loads(raw.decode('utf-8')) if raw else {}

    # Il caricamento dell'indice del testo (`upload_fulltext_db`) non c'e'
    # piu' (Kolibre 2.0, plugin 2.5.0). L'indice che il plugin trovava nella
    # biblioteca locale e' numerato coi numeri dei libri di un'altra
    # biblioteca (quella di Calibre, o una gia' scaricata), e dal cambio
    # dell'id il server lo rifiuta con 409. Dopo un caricamento il server
    # ricostruisce l'indice da se' (`reindex_fulltext`, qui sopra).


# ── Il passaggio al token d'applicazione ────────────────────────────────
#
# **Da zero.** Fino alla 2.5.0 il plugin si collegava con la sessione del
# server (il JWT di `/token`), che scade dopo sette giorni: dopo, ogni
# richiesta rispondeva 401 e il plugin chiedeva di rifare l'accesso. Dalla
# 2.5.1 quella sessione si scambia subito con un token d'applicazione, come
# fa il plugin Obsidian: non scade, si vede e si revoca dalla pagina dei
# token, e il server ci scrive la versione del plugin (la pagina
# Integrazioni dice cosi' se Calibre e' da aggiornare).

# Le sessioni gia' provate in questo avvio di Calibre: una sessione scaduta
# o un server spento non si riprovano a ogni finestra (ogni tentativo puo'
# costare fino a REACHABILITY_TIMEOUT secondi, sul filo dell'interfaccia).
_gia_provate = set()


def nome_del_token() -> str:
    """«Calibre (nome del computer)»: e' quello che si legge fra sei mesi
    nell'elenco dei token, quando si deve decidere quale spegnere."""
    try:
        computer = socket.gethostname().strip()
    except OSError:
        computer = ''
    return t('calibre.token.name', computer=computer) if computer else t('calibre.token.name_bare')


def _nel_log(messaggio: str) -> None:
    """Il log del plugin: l'uscita di Calibre, che si legge col debug
    (`calibre-debug -g`). Niente finestre: e' un fatto da sapere, non una
    domanda da fare."""
    print(f'[Kolibre Sync] {messaggio}')


def assicura_token_d_applicazione(client, salva, conservato=None) -> str:
    """
    Se il client ha ancora una sessione (JWT), la scambia con un token
    d'applicazione, lo mette nel client e lo passa a `salva(token,
    conservato_nuovo)`, che lo scrive nelle impostazioni insieme a
    `{'server': ..., 'id': ...}`: il token che questo plugin conserva.

    **Il token sostituito si revoca** (`conservato`, quello che le
    impostazioni avevano prima): un nuovo accesso o un nuovo zip
    preconfigurato non devono lasciare nella pagina dei token un «Calibre
    (...)» vivo e dimenticato. Si revoca SOLO quello: l'id che il plugin
    stesso aveva salvato, e solo sullo stesso server (lo stesso numero su un
    altro server sarebbe un altro token). Mai gli altri «Calibre (...)»,
    che sono di altri computer. Se la revoca non riesce (rete, 404) il token
    nuovo resta salvato comunque: il fallimento va nel log, e il vecchio si
    spegne a mano dalla pagina. Si chiama dove nasce un client: all'accesso, e
    prima di ogni lavoro (cosi' una configurazione di prima della 2.5.1, o
    lo zip preconfigurato che porta il JWT del browser, passa al token alla
    prima occasione, senza chiedere niente).

    Torna cosa e' successo:
      - `'gia'`      : il token e' gia' d'applicazione (o non c'e'): niente;
      - `'scambiato'`: fatto, e salvato;
      - `'scaduta'`  : la sessione non vale piu' (401): non si salva niente,
                       la prima richiesta vera rispondera' 401 e il plugin
                       chiedera' di rifare l'accesso, come gia' faceva;
      - `'rimandato'`: server vecchio, spento o irraggiungibile: si resta
                       sulla sessione, e si riprova al prossimo avvio.
    """
    token = client.auth_token or ''
    if not token or token.startswith(APP_TOKEN_PREFIX):
        return 'gia'
    chiave = (client.server_url, token)
    if chiave in _gia_provate:
        return 'rimandato'
    _gia_provate.add(chiave)
    try:
        nuovo = client.scambia_con_token_d_applicazione(nome_del_token())
    except KolibreApiError as exc:
        return 'scaduta' if exc.status == 401 else 'rimandato'
    if not nuovo:
        return 'rimandato'
    client.auth_token = nuovo['token']
    salva(nuovo['token'], {'server': client.server_url, 'id': nuovo['id']})

    vecchio = (conservato or {}).get('id')
    if (vecchio is not None and vecchio != nuovo['id']
            and (conservato or {}).get('server') == client.server_url):
        try:
            client.revoca_token_d_applicazione(vecchio)
        except Exception as exc:   # noqa: BLE001 — qualunque cosa, il token nuovo resta
            _nel_log(f'the replaced application token {vecchio} could not be revoked: {exc}')
    return 'scambiato'
