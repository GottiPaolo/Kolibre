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

**Dalla 2.6.0 il plugin parla solo con le rotte `/api/v1`** (tappa 4 del
piano API). Fino alla 2.5.1 usava le rotte vecchie (`/token`,
`/api/kolibre/library-transfer/...`, `/api/kolibre/books/...`,
`/api/tools/...`), che il server tiene montate per chi non ha ancora
aggiornato. Il resto del plugin non se ne accorge: qui le risposte di v1
si rimettono nella forma che `main_dialog.py`, `action.py` e `workers.py`
leggevano gia' (le biblioteche con `folder_name`, il manifest coi libri
dentro, i valori delle colonne con `#`). Le traduzioni stanno tutte in
questo file, in un posto solo:

    accesso            POST /api/v1/auth/token
    token              POST /api/v1/users/me/tokens, DELETE .../{id}
    biblioteche        GET e POST /api/v1/libraries
    colonne            GET e POST /api/v1/libraries/{slug}/custom-columns
    scaricare          GET /api/v1/libraries/{slug}/sync-manifest
                       GET /api/v1/books?library_slug=... (a pagine)
                       GET /api/v1/books/{id}/download, /{id}/cover
                       GET /api/v1/libraries/{slug}/fulltext/download
    caricare           POST /api/v1/libraries/{slug}/books/upload
                       POST /api/v1/libraries/{slug}/fulltext/index (202)
                       PATCH /api/v1/books/{id}
    il sito            GET /api/v1/system/public-endpoints
    aggiornarsi        GET /api/v1/plugins/calibre/version, /package

Gli errori di v1 arrivano nella busta `{"error": {"code", "message",
"details"}}`: il messaggio che si mostra e' `error.message`.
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

#: Il prefisso di tutte le rotte che il plugin chiama (2.6.0).
API = '/api/v1'

#: Quanti libri per pagina chiedere a `GET /api/v1/books` scaricando una
#: biblioteca: il massimo che il server accetta (`book_list.MAX_LIMIT`).
BOOKS_PAGE_SIZE = 500


def _slug(folder: str) -> str:
    """La cartella di una biblioteca dentro un indirizzo. Oggi uno slug non
    ha caratteri da proteggere, ma un indirizzo non deve dipenderne."""
    return urllib.parse.quote(str(folder), safe='')


def messaggio_d_errore(corpo: bytes):
    """
    Il messaggio di un errore del server, o None. Le rotte v1 rispondono
    con la busta `{"error": {"code", "message", "details"}}`; un server senza
    v1 (piu' vecchio di questo plugin) risponde ancora `{"detail": "..."}`,
    e anche quel messaggio vale la pena di mostrarlo.
    """
    try:
        dati = json.loads(corpo.decode('utf-8', 'replace'))
    except Exception:
        return None
    if not isinstance(dati, dict):
        return None
    errore = dati.get('error')
    if isinstance(errore, dict) and isinstance(errore.get('message'), str) and errore['message']:
        return errore['message']
    dettaglio = dati.get('detail')
    return dettaglio if isinstance(dettaglio, str) and dettaglio else None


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

    def riscatta_il_codice(self, codice: str) -> dict:
        """
        2.8.0: il primo accesso senza nome e password (Q90). Il codice
        d'invito, creato nel frontend (Devices ▸ Pair a client ▸ Create a
        code), si scambia con `POST /api/v1/pairing/redeem`, che non chiede
        credenziali e torna un token d'applicazione. Il nome mandato e'
        quello del token nella pagina dei token, se l'invito non ne ha uno
        suo: «Calibre (nome del computer)». Torna `{'token', 'user'}`.
        """
        corpo = {'code': codice, 'name': nome_del_token(), 'platform': 'Calibre'}
        req = urllib.request.Request(
            self._url(f'{API}/pairing/redeem'), data=json.dumps(corpo).encode('utf-8'), method='POST',
            headers={'Content-Type': 'application/json', 'Accept': 'application/json', **self._plugin_header()},
        )
        raw = self._open_and_read(req, timeout=REACHABILITY_TIMEOUT)
        data = json.loads(raw.decode('utf-8')) if raw else {}
        token = data.get('token')
        if not (isinstance(token, str) and token.startswith(APP_TOKEN_PREFIX)):
            raise KolibreApiError(t('calibre.client.no_token'))
        self.auth_token = token
        return {'token': token, 'user': data.get('user') or data.get('username')}

    def _open(self, request: urllib.request.Request, timeout=None):
        effective_timeout = timeout or self.timeout
        try:
            return self._opener.open(request, timeout=effective_timeout)
        except urllib.error.HTTPError as exc:
            try:
                detail = messaggio_d_errore(exc.read())
            except Exception:
                detail = None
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
        plugin Obsidian: `POST /api/v1/users/me/tokens` (dalla 2.6.0; prima
        `/api/users/me/tokens`), con `scopes: ["full"]`, l'unico che c'e'.

        Torna `{'token': ..., 'id': ...}` — l'id e' quello con cui la pagina
        dei token lo identifica, e serve a revocarlo quando verra' sostituito
        — o `None` se il server e' piu' vecchio e quella rotta non la conosce
        (404/405): allora si resta sulla sessione, come prima.
        Ogni altro errore si rilancia — in particolare il 401 di una sessione
        gia' scaduta, che chi chiama deve poter distinguere.
        """
        try:
            data = self.request_json('POST', f'{API}/users/me/tokens', {'name': nome, 'scopes': ['full']},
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
        """`DELETE /api/v1/users/me/tokens/{id}`, la revoca della pagina dei
        token. Alza KolibreApiError se non va."""
        self.request_json('DELETE', f'{API}/users/me/tokens/{int(token_id)}', timeout=REACHABILITY_TIMEOUT)

    # -- high level: reads ----------------------------------------------

    def list_libraries(self) -> list:
        """
        Le biblioteche che chi e' entrato puo' vedere, nell'ordine
        dell'installazione (`GET /api/v1/libraries`). Ognuna porta anche
        `folder_name`, che e' lo `slug` di v1: e' la chiave che il resto del
        plugin usa per le rotte di quella biblioteca.
        """
        # Same reachability logic as login(): this is typically the very
        # first request made after opening the dialog, so it must fail fast
        # rather than tie up the caller for the full default timeout.
        pagina = self.request_json('GET', f'{API}/libraries', timeout=REACHABILITY_TIMEOUT)
        return [dict(b, folder_name=b['slug']) for b in (pagina or {}).get('items') or []]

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
            risposta = self.request_json('GET', f'{API}/system/public-endpoints',
                                         timeout=REACHABILITY_TIMEOUT) or {}
        except KolibreApiError:
            risposta = {}
        # 2.7.0: l'indirizzo intero del frontend, se il backend lo sa
        # (`web_base_url`: PUBLIC_BASE_URL, o il proxy); con un backend dietro
        # un nome suo (https, senza porta) il calcolo con la porta qui sotto
        # darebbe un indirizzo sbagliato.
        base = risposta.get('web_base_url')
        if isinstance(base, str) and base.startswith(('http://', 'https://')):
            return base.rstrip('/')
        port = risposta.get('web_port')
        if not port:
            return self.server_url
        parsed = urllib.parse.urlsplit(self.server_url)
        return f'{parsed.scheme}://{parsed.hostname}:{port}'

    def update_book(self, book_id: int, fields: dict) -> dict:
        """
        `PATCH /api/v1/books/{id}` — a partial update: only the keys present
        in `fields` are touched, and they are v1's field names (`page_count`,
        `custom_fields`, ...; see backend/app/api/books_v1.py::patch_book).
        Serve al numero di pagine (workers.py, UploadWorker: si applica dopo
        che l'intero lotto e' salito), che oggi e' l'unico uso.

        Solo l'id (Kolibre 2.0, plugin 2.5.0): l'id che il server
        restituisce caricando un libro e' l'id di Kolibre, unico su tutto il
        server.
        """
        return self.request_json('PATCH', f'{API}/books/{int(book_id)}', fields)

    def get_manifest(self, folder: str) -> dict:
        """
        Il piano per scaricare una biblioteca, **nella forma che il plugin
        leggeva fino alla 2.5.1**: `folder_name`, `display_name`,
        `custom_columns`, `fulltext`, `books` (ognuno con `title`, `author`,
        `series`, `series_index`, `tags`, `formats` come elenco di nomi,
        `cover_url`, e i valori delle colonne personalizzate come `#etichetta`)
        e `total_books`.

        In v1 il manifesto e' leggero (`sync-manifest`: colonne, indice del
        testo, quanti libri) e i libri si chiedono a pagine a
        `GET /api/v1/books`, in ordine di id perche' due pagine di fila non
        perdano e non ripetano libri. Qui si mettono insieme.

        Tre campi cambiano posto in v1 e qui tornano colonne: le pagine
        (`page_count` → `#pages`), «Letto» (`read`, che dal 6.9 e' di chi
        chiede → `#letto`, solo se la biblioteca ha quella colonna), e
        l'autore, che v1 da' come elenco (`authors`) e il plugin vuole come
        una stringa sola, coi nomi separati da « & » come la scriveva il
        server.
        """
        piano = self.request_json('GET', f'{API}/libraries/{_slug(folder)}/sync-manifest', timeout=60)
        colonne = piano.get('custom_columns') or []
        con_letto = any(c.get('label') == 'letto' for c in colonne)
        libri = []
        offset = 0
        while True:
            query = urllib.parse.urlencode({'library_slug': folder, 'sort': 'id:asc',
                                            'limit': BOOKS_PAGE_SIZE, 'offset': offset})
            pagina = self.request_json('GET', f'{API}/books?{query}', timeout=60) or {}
            elementi = pagina.get('items') or []
            libri.extend(_libro_del_manifest(b, con_letto) for b in elementi)
            offset += len(elementi)
            if not elementi or not (pagina.get('pagination') or {}).get('has_more'):
                break
        return {
            'folder_name': piano.get('library_slug') or folder,
            'display_name': piano.get('name') or folder,
            'custom_columns': colonne,
            'fulltext': piano.get('fulltext') or {'available': False, 'size_bytes': 0},
            'books': libri,
            'total_books': len(libri),
        }

    @staticmethod
    def book_download_path(book_id, fmt: str) -> str:
        """L'indirizzo del file di un formato di un libro (per id, Kolibre 2.0)."""
        return f'{API}/books/{int(book_id)}/download?' + urllib.parse.urlencode({'format': fmt})

    @staticmethod
    def fulltext_download_path(folder: str) -> str:
        """L'indirizzo dell'indice della ricerca nel testo di una biblioteca:
        404 se non c'e', che `try_download_to_file` legge come «non c'e'»."""
        return f'{API}/libraries/{_slug(folder)}/fulltext/download'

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
        data = self.request_json('GET', f'{API}/plugins/calibre/version')
        return (data or {}).get('version') or t('calibre.client.unknown_version')

    def download_plugin_zip(self, dest_path: str) -> int:
        """
        Scarica lo zip del plugin — lo stesso che si scaricherebbe a mano
        dalla pagina Integrazioni, quindi non c'e' una seconda strada da
        tenere allineata. Richiede l'accesso, come ogni download.
        """
        return self.download_to_file(f'{API}/plugins/calibre/package', dest_path)

    # -- high level: library/column creation (reuses existing endpoints) --

    def create_library(self, name: str) -> dict:
        """Una biblioteca nuova e vuota. Torna la biblioteca com'e' nata,
        con `folder_name` (lo `slug` che il server le ha dato)."""
        nata = self.request_json('POST', f'{API}/libraries', {'name': name}) or {}
        if nata.get('slug'):
            nata['folder_name'] = nata['slug']
        return nata

    def create_custom_column(self, folder: str, label: str, name: str, datatype: str, display: dict) -> None:
        self.request_json(
            'POST', f'{API}/libraries/{_slug(folder)}/custom-columns',
            {'label': label, 'name': name, 'datatype': datatype, 'display': display or {}},
        )

    def list_custom_columns(self, folder: str) -> list:
        pagina = self.request_json('GET', f'{API}/libraries/{_slug(folder)}/custom-columns')
        return (pagina or {}).get('items') or []

    def reindex_fulltext(self, folder: str) -> None:
        """Mette in coda l'indice della ricerca nel testo (202). Un lavoro
        uguale gia' in corso risponde 409 `job_already_running`, una
        biblioteca con la ricerca spenta 409 `fulltext_disabled`: chi chiama
        li ignora tutti e due, come ignorava gli errori della rotta vecchia."""
        self.request_json('POST', f'{API}/libraries/{_slug(folder)}/fulltext/index')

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
            self._url(f'{API}/libraries/{_slug(folder)}/books/upload'),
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


def _libro_del_manifest(libro: dict, con_letto: bool) -> dict:
    """Un libro di `GET /api/v1/books` nella forma del manifest di prima
    (vedi `KolibreClient.get_manifest`)."""
    valori = {f'#{etichetta}': valore for etichetta, valore in (libro.get('custom_fields') or {}).items()}
    if libro.get('page_count') is not None:
        valori['#pages'] = libro['page_count']
    if con_letto:
        valori['#letto'] = bool(libro.get('read'))
    formati = libro.get('formats') or []
    return {
        'id': libro['id'],
        'title': libro.get('title'),
        'author': ' & '.join(libro.get('authors') or []),
        'series': libro.get('series'),
        'series_index': libro.get('series_index'),
        'tags': libro.get('tags') or [],
        'formats': [f['format'] for f in formati if f.get('format')],
        'size': sum(f.get('size_bytes') or 0 for f in formati),
        # Solo se c'e' davvero: in v1 `/cover` di un libro senza copertina ne
        # costruisce una, e una copertina costruita finirebbe scritta nella
        # biblioteca di Calibre come se fosse vera.
        'cover_url': f"{API}/books/{int(libro['id'])}/cover" if libro.get('has_cover') else None,
        **valori,
    }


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


def identita_del_server(client) -> 'str | None':
    """
    Il numero dell'installazione che risponde a `client.server_url`
    (`instance_id` di `GET /api/v1/system/public-endpoints`), chiesto SENZA
    token: si chiama proprio per decidere se a quel server il token si puo'
    mandare. `None` se non risponde o se e' un server vecchio che non lo dice.
    """
    if client.auth_token:
        raise ValueError('identita_del_server: the client must not carry a token')
    try:
        risposta = client.request_json('GET', f'{API}/system/public-endpoints', timeout=REACHABILITY_TIMEOUT) or {}
    except KolibreApiError:
        return None
    valore = risposta.get('instance_id')
    return valore if isinstance(valore, str) and valore else None


def tieni_il_token_su_un_indirizzo_nuovo(nuovo_url: str, vecchio_url: str, token: str, nome_atteso: str,
                                         id_atteso: str = '', conservato=None, fabbrica=None):
    """
    2.7.1: cambiare solo l'indirizzo del server non chiede di rifare
    l'accesso, e **il token parte solo verso un server di cui si sa che e'
    lo stesso**.

    **Il perche'.** Lo stesso server si raggiunge da piu' indirizzi
    (`http://192.168.1.10:8089` e `https://kolibre-backend...`), e il token
    d'applicazione vale su tutti. Fino alla 2.7.0 la finestra delle
    impostazioni faceva sempre un accesso con la password: nasceva un token
    nuovo, e quello vecchio non si revocava (il plugin lo riconosce per
    indirizzo, `conservato['server']`).

    **La regola** (pm, 14/12/2026): un indirizzo scritto male, o di qualcun
    altro, non deve mai ricevere il token permanente. Quindi, in ordine:
      1. il numero atteso: quello salvato all'accesso (`id_atteso`), o, per
         chi viene dalla 2.7.0 e non l'ha salvato, quello che dice
         l'indirizzo di adesso, che e' fidato (chiesto senza token);
      2. il numero che dice l'indirizzo nuovo, chiesto SENZA token;
      3. solo se coincidono, `GET /api/v1/users/me` col token, e il nome
         deve essere quello atteso.
    Torna `(True, conservato con l'indirizzo nuovo, numero)`, oppure
    `(False, None, numero o None)`: allora serve la password, e il token non
    e' partito. `fabbrica(url, token)` fa il client (le prove la cambiano).
    """
    fabbrica = fabbrica or (lambda url, token=None: KolibreClient(url, auth_token=token))
    id_atteso = id_atteso or (identita_del_server(fabbrica(vecchio_url)) if vecchio_url else None)
    if not id_atteso or not token or not nome_atteso:
        return False, None, id_atteso
    if identita_del_server(fabbrica(nuovo_url)) != id_atteso:
        return False, None, id_atteso
    try:
        io = fabbrica(nuovo_url, token).request_json('GET', f'{API}/users/me', timeout=REACHABILITY_TIMEOUT) or {}
    except KolibreApiError:
        return False, None, id_atteso
    if io.get('username') != nome_atteso:
        return False, None, id_atteso
    nuovo = dict(conservato or {})
    if nuovo:
        nuovo['server'] = nuovo_url
    return True, nuovo, id_atteso


def _id_del_token(client) -> 'int | None':
    """L'id del token con cui il client parla (`current` nella pagina dei
    token): serve a revocarlo quando un giorno sara' sostituito."""
    try:
        elenco = client.request_json('GET', f'{API}/users/me/tokens', timeout=REACHABILITY_TIMEOUT) or {}
    except KolibreApiError:
        return None
    for voce in elenco.get('items') or []:
        if voce.get('current'):
            return voce.get('id')
    return None


def _revoca_il_vecchio(client, conservato, nuovo_id) -> None:
    vecchio = (conservato or {}).get('id')
    if (vecchio is not None and vecchio != nuovo_id
            and (conservato or {}).get('server') == client.server_url):
        try:
            client.revoca_token_d_applicazione(vecchio)
        except Exception as exc:   # noqa: BLE001 — qualunque cosa, il token nuovo resta
            _nel_log(f'the replaced application token {vecchio} could not be revoked: {exc}')


def collega(server_url: str, codice: str = '', token: str = '', attuali=None, fabbrica=None):
    """
    2.8.0 (Q90): il collegamento del plugin al server, senza nome e
    password. Lo usa la finestra delle impostazioni; qui, senza Qt, perche'
    le prove lo chiamino.

    In ordine:
      1. un **codice d'invito**: si riscatta (`riscatta_il_codice`);
      2. un **token fatto a mano** (`kolibre_app_...`, dalla pagina dei
         token): si controlla con `GET /api/v1/users/me`;
      3. niente dei due, ma il plugin e' **gia' collegato**: si tiene il token
         che c'e', anche su un indirizzo nuovo dello stesso server
         (`tieni_il_token_su_un_indirizzo_nuovo`, il token parte solo dopo
         che il numero dell'installazione coincide). Chi aggiorna dalla 2.7
         non vede niente di nuovo.
    Un token nuovo prende il posto di quello conservato, che si revoca (solo
    quello, solo sullo stesso server), come in `assicura_token_d_applicazione`.

    Torna `(None, impostazioni_da_scrivere)` oppure `(chiave_del_messaggio, None)`.
    """
    attuali = attuali or {}
    fabbrica = fabbrica or (lambda url, token=None: KolibreClient(url, auth_token=token or ''))
    codice, token = (codice or '').strip(), (token or '').strip()
    if codice:
        client = fabbrica(server_url)
        try:
            riscatto = client.riscatta_il_codice(codice)
        except KolibreApiError as exc:
            return ({404: 'calibre.settings.code_not_valid', 422: 'calibre.settings.code_malformed',
                     429: 'calibre.settings.too_many_codes'}.get(exc.status, str(exc)), None)
        nome = riscatto['user']
    elif token:
        if not token.startswith(APP_TOKEN_PREFIX):
            return 'calibre.settings.token_not_app', None
        client = fabbrica(server_url, token)
        try:
            nome = (client.request_json('GET', f'{API}/users/me', timeout=REACHABILITY_TIMEOUT) or {}).get('username')
        except KolibreApiError as exc:
            return ('calibre.settings.token_not_valid' if exc.status in (401, 403) else str(exc)), None
    else:
        if not (attuali.get('auth_token') and attuali.get('username')):
            return 'calibre.settings.needs_code', None
        stesso, conservato, numero = tieni_il_token_su_un_indirizzo_nuovo(
            server_url, attuali.get('server_url', ''), attuali.get('auth_token'), attuali.get('username'),
            attuali.get('server_instance_id', ''), attuali.get('token_conservato') or {}, fabbrica)
        if not stesso:
            return 'calibre.settings.address_needs_code', None
        return None, {'server_url': server_url, 'token_conservato': conservato, 'server_instance_id': numero}

    nuovo_id = _id_del_token(client)
    _revoca_il_vecchio(client, attuali.get('token_conservato'), nuovo_id)
    return None, {
        'server_url': server_url, 'auth_token': client.auth_token, 'username': nome or '',
        'token_conservato': {'server': server_url, 'id': nuovo_id},
        'server_instance_id': identita_del_server(fabbrica(server_url)) or '',
    }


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

    _revoca_il_vecchio(client, conservato, nuovo['id'])
    return 'scambiato'
