"""Scaricare un'immagine da un indirizzo dato dall'utente, senza aprire una
finestra sulla rete di casa.

Vive qui e non dentro un modulo di API perche' serve a due posti che non si
conoscono: la foto di un autore (`services/operations/authors.py`) e la copertina di un libro
presa dai metadati online (`services/operations/books.py`). Finche' e' stato un solo
chiamante e' rimasto li'; quando il secondo e' arrivato ha fatto la sua
richiesta HTTP per conto proprio, senza nessuno dei controlli, ed e' per
questo che adesso sta in un posto solo.
"""

import io
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image
from fastapi import HTTPException


# ── Scaricare un'immagine da un indirizzo dato da chi chiama ─────────────
#
# E' il SERVER a fare la richiesta, quindi un indirizzo qualunque e' una SSRF
# da manuale: puntandolo a http://localhost:8081 o a una macchina della rete di
# casa, la risposta finirebbe salvata come "foto" e si potrebbe rileggere.
# Prima il rimedio era una lista di host ammessi — solo upload.wikimedia.org —
# che chiudeva il buco ma anche la funzione: dal 01/10/2026 si vuole poter
# incollare l'indirizzo di una qualunque immagine.
#
# Il rimedio giusto non e' su QUALE host, e' su DOVE PORTA: si risolve il nome
# e si rifiuta se l'indirizzo e' privato, di loopback, link-local o comunque
# riservato. Cosi' "qualunque sito pubblico" resta possibile e "la mia rete"
# no, che e' esattamente la distinzione che serve.
#
# I reindirizzamenti NON si seguono da soli: un 302 verso 127.0.0.1 passerebbe
# il controllo fatto sul primo indirizzo e lo aggirerebbe. Si seguono a mano,
# ricontrollando ogni salto.
#
# Resta un rischio teorico di DNS rebinding — il nome potrebbe risolvere a un
# indirizzo pubblico durante il controllo e a uno privato un istante dopo.
# Chiuderlo per davvero vorrebbe dire connettersi all'IP verificato forzando
# l'header Host, cioe' riscrivere il trasporto: sproporzionato per un endpoint
# che richiede gia' di essere autenticati.

MAX_SALTI = 3

# ── Il controllo di un'immagine, uno solo (M8, 27/12/2026) ───────────────
#
# Vale per l'immagine scaricata da un indirizzo e per il file caricato a
# mano. **Il tipo lo decide il contenuto** (`Image.format` di Pillow), mai
# l'estensione del nome o il Content-Type dichiarato, che possono mentire.
# SVG non e' fra i formati: Pillow non lo apre, e non lo si vuole.
#
# **La bomba di decompressione:** un PNG di pochi byte puo' dichiarare
# 30000x30000 pixel, e chi lo decodifica davvero (la miniatura, la copertina
# nell'EPUB) si prende gigabyte di memoria. `Image.open` legge solo
# l'intestazione: le dimensioni si guardano li', prima di qualunque
# decodifica. Pillow ha un suo limite (lancia sopra i 179 milioni di pixel)
# ma e' globale e alto; questo e' piu' basso e vale solo qui.
#
# `verify()` lascia l'immagine inservibile: si apre di nuovo se serve altro.

MAX_IMAGE_BYTES = 5_000_000
#: 40 milioni di pixel: una copertina scansionata a 600 dpi e' sotto i 25.
MAX_IMAGE_PIXELS = 40_000_000
IMAGE_FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}


class ImageRejected(ValueError):
    """Un'immagine che non si accetta. `reason`: `too_large` (i byte),
    `too_many_pixels` (le dimensioni dichiarate), `unsupported` (non e' un
    jpg, png, webp o gif leggibile). Il messaggio e' in inglese."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


def check_image(content: bytes, max_bytes: int = MAX_IMAGE_BYTES) -> str:
    """L'estensione dell'immagine (dal contenuto), o `ImageRejected`.
    `max_bytes`: 5 MB di base; le foto delle persone ne hanno 2."""
    if len(content) > max_bytes:
        raise ImageRejected("too_large", f"The image is larger than the {max_bytes // 1_000_000}MB limit")
    try:
        with Image.open(io.BytesIO(content)) as im:
            formato, (larghezza, altezza) = im.format, im.size
    except Image.DecompressionBombError:
        raise ImageRejected("too_many_pixels", "The image declares too many pixels") from None
    except Exception:
        raise ImageRejected("unsupported", "This is not a readable jpg, png, webp or gif image") from None
    if formato not in IMAGE_FORMATS:
        raise ImageRejected("unsupported", "This is not a readable jpg, png, webp or gif image")
    if larghezza * altezza > MAX_IMAGE_PIXELS:
        raise ImageRejected("too_many_pixels", f"The image declares {larghezza}x{altezza} pixels: "
                            f"at most {MAX_IMAGE_PIXELS // 1_000_000} million are allowed")
    try:
        with Image.open(io.BytesIO(content)) as im:
            im.verify()
    except Exception:
        raise ImageRejected("unsupported", "This is not a readable jpg, png, webp or gif image") from None
    return IMAGE_FORMATS[formato]


def indirizzo_raggiungibile(url: str) -> str:
    """Controlla che l'URL sia https e che NON punti dentro la rete locale."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise HTTPException(status_code=400, detail="An https:// address is required")
    try:
        indirizzi = socket.getaddrinfo(parsed.hostname, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise HTTPException(status_code=400, detail=f"Could not resolve the host name: {parsed.hostname}")
    for info in indirizzi:
        ip = ipaddress.ip_address(info[4][0])
        # `is_global` e' falso per privati, loopback, link-local, riservati e
        # multicast insieme: una riga invece di sei controlli da ricordarsi.
        if not ip.is_global:
            raise HTTPException(
                status_code=400,
                detail=f"The address points inside the local network ({ip}): that is not allowed.",
            )
    return parsed.path


_RIMANDI = (301, 302, 303, 307, 308)

#: Il codice di v1 di un'immagine rifiutata, per motivo (check_image).
CODICI_DEI_RIFIUTI = {"too_large": "cover_too_large", "too_many_pixels": "image_too_many_pixels",
                      "unsupported": "unsupported_image_format"}


def codice_del_rifiuto(e: Exception) -> str:
    """Il codice di v1 per un rifiuto di scarica_immagine: quello
    dell'immagine (cover_too_large, image_too_many_pixels,
    unsupported_image_format) se il motivo e' l'immagine; altrimenti
    image_download_failed per uno scaricamento che non riesce (502) e
    invalid_image_url per l'indirizzo (non https, la rete di casa, un nome
    che non si risolve). Gli stessi codici delle foto degli autori."""
    causa = getattr(e, "__cause__", None)
    if isinstance(causa, ImageRejected):
        return CODICI_DEI_RIFIUTI.get(causa.reason, "unsupported_image_format")
    if getattr(e, "status_code", None) == 502:
        return "image_download_failed"
    return "invalid_image_url"


def _un_salto(url: str) -> tuple:
    """
    Una richiesta, senza seguire i rimandi: (stato, intestazioni, corpo).
    **Il corpo si legge a pezzi e la lettura si ferma appena supera i 5
    MB** (M8, 27/12/2026): un indirizzo puo' mandare un corpo enorme, e
    `httpx.get` lo terrebbe tutto in memoria prima di qualunque controllo.
    Un Content-Length dichiarato oltre il limite si rifiuta senza leggere.
    Il corpo si legge solo per un 200: di un rimando o di un errore serve
    lo stato.
    """
    with httpx.stream(
        "GET", url,
        timeout=httpx.Timeout(connect=3.0, read=15.0, write=5.0, pool=5.0),
        headers={"User-Agent": "Kolibre/1.0 (self-hosted library server)"},
        follow_redirects=False,
    ) as resp:
        if resp.status_code != 200:
            return resp.status_code, resp.headers, b""
        dichiarata = resp.headers.get("content-length") or ""
        if dichiarata.isdigit() and int(dichiarata) > MAX_IMAGE_BYTES:
            raise ImageRejected("too_large", "The image is larger than the 5MB limit")
        pezzi, letti = [], 0
        for pezzo in resp.iter_bytes():
            letti += len(pezzo)
            if letti > MAX_IMAGE_BYTES:
                raise ImageRejected("too_large", "The image is larger than the 5MB limit")
            pezzi.append(pezzo)
        return resp.status_code, resp.headers, b"".join(pezzi)


def scarica_immagine(url: str) -> tuple:
    """Scarica l'immagine seguendo a mano i reindirizzamenti. (contenuto, estensione)
    Un rifiuto e' un HTTPException: 400 per l'indirizzo o l'immagine (con
    l'ImageRejected come causa quando e' l'immagine), 502 per lo
    scaricamento. `codice_del_rifiuto` lo traduce nel codice di v1."""
    indirizzo_raggiungibile(url)
    for _ in range(MAX_SALTI + 1):
        try:
            stato, intestazioni, contenuto = _un_salto(url)
        except ImageRejected as e:
            raise HTTPException(status_code=400, detail=e.message) from e
        except httpx.HTTPError:
            raise HTTPException(status_code=502, detail="Could not download the image")
        if stato in _RIMANDI:
            prossimo = intestazioni.get("location")
            if not prossimo:
                raise HTTPException(status_code=502, detail="Redirect without a destination")
            url = urljoin(url, prossimo)
            indirizzo_raggiungibile(url)
            continue
        break
    else:
        raise HTTPException(status_code=502, detail="Troppi reindirizzamenti")

    if stato != 200:
        raise HTTPException(status_code=502, detail=f"Could not download the image (HTTP {stato})")
    # Lo stesso controllo del file caricato a mano (check_image). Qui un
    # rifiuto resta un 400, come prima: le foto degli autori lo traducono in
    # `invalid_image_url`, le copertine lo annotano e vanno avanti. Il
    # motivo resta come causa (`__cause__`, un ImageRejected): da li'
    # apply-metadata dice quale (`cover_error`).
    try:
        ext = check_image(contenuto)
    except ImageRejected as e:
        raise HTTPException(status_code=400, detail=e.message) from e
    return contenuto, ext
