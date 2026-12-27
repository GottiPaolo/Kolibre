"""
La copertina come la scrive Calibre: `cover.jpg` e' sempre un JPEG (M8,
27/12/2026; scelta tecnica, scritta nelle decisioni).

**La regola di Calibre** (calibre-master, letta in sola lettura): il suo
`set_cover` (src/calibre/db/backend.py) passa da `save_cover_data_to`
(src/calibre/utils/img.py), che converte nel formato del nome del file
(`cover.jpg`, quindi JPEG), toglie la trasparenza su fondo bianco e
rimpicciolisce entro `maximum_cover_size`, di base 1650x2200
(resources/default_tweaks.py). Se non serve cambiare niente scrive i byte
com'erano. Il suo server poi la manda sempre come jpg.

Kolibre fa lo stesso con Pillow, al momento di scrivere `cover.jpg` (le due
porte, `set_cover`): cosi' il punto e' uno solo, per la copertina caricata a
mano, quella scaricata, quella dell'importazione e quella copiata da
un'altra biblioteca. Anche la copertina che va nell'EPUB parte da
`cover.jpg` (door_reads.get_file_metadata), quindi e' gia' un JPEG.

**Resta byte per byte** un JPEG RGB o in scala di grigi, che non deve
girare (l'orientamento EXIF assente o 1) e che sta entro 1650x2200. Tutto il
resto si ricodifica in JPEG di qualita' 90: prima si gira secondo l'EXIF
(una foto girata non arriva storta), un CMYK diventa RGB, la trasparenza va
su fondo bianco, di un GIF si prende il primo fotogramma, e si rimpicciolisce
tenendo le proporzioni (LANCZOS, solo verso il basso). La ricodifica toglie
EXIF e gli altri metadati, ed e' voluto.

Un'immagine che Pillow non apre si scrive com'e' (com'era prima): i
chiamanti che la ricevono da fuori la controllano gia' (check_image).
"""

import io

from PIL import Image, ImageOps

#: maximum_cover_size di Calibre, di base.
MAX_COVER_SIZE = (1650, 2200)
JPEG_QUALITY = 90
_ORIENTATION = 0x0112


def _va_bene_com_e(im) -> bool:
    if im.format != "JPEG" or im.mode not in ("RGB", "L"):
        return False
    try:
        orientamento = im.getexif().get(_ORIENTATION, 1)
    except Exception:
        orientamento = 1
    if orientamento not in (None, 1):
        return False
    return im.width <= MAX_COVER_SIZE[0] and im.height <= MAX_COVER_SIZE[1]


def as_calibre_cover(content: bytes) -> bytes:
    """I byte da scrivere in `cover.jpg` (vedi il modulo)."""
    try:
        im = Image.open(io.BytesIO(content))
        if _va_bene_com_e(im):
            return content
        im.seek(0)
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
            im = im.convert("RGBA")
            fondo = Image.new("RGB", im.size, (255, 255, 255))
            fondo.paste(im, mask=im.getchannel("A"))
            im = fondo
        elif im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        im.thumbnail(MAX_COVER_SIZE, Image.LANCZOS)
        uscita = io.BytesIO()
        im.save(uscita, "JPEG", quality=JPEG_QUALITY)
        return uscita.getvalue()
    except Exception:
        return content


def media_type(path: str) -> str:
    """Il tipo vero di un file d'immagine, dai primi byte e non dal nome:
    le copertine scritte prima di M8 possono essere un png dentro cover.jpg."""
    try:
        with open(path, "rb") as f:
            testa = f.read(12)
    except OSError:
        return "image/jpeg"
    if testa[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if testa[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if testa[:4] == b"RIFF" and testa[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"
