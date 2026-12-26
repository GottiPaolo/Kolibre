"""
Le letture fuori biblioteca: i libri letti sui lettori che Kolibre non
riconosce (N8; Kolibre 2.0, fase F3, blocco C3).

**Da zero.** Ogni lettore KOReader tiene le sue statistiche di lettura in
`statistics.sqlite3`, e il server ne conserva una copia intera per lettore:
il «deposito» (BACKUPS_DIR/<device_id>/statistics.sqlite3). Nella tabella
`book` del deposito c'e' una riga per ogni file aperto sul lettore, con il
titolo e gli autori che il lettore ha letto nel file, l'impronta (`md5`,
l'MD5 parziale di KOReader), il tempo di lettura, le pagine lette e l'ultima
apertura.

Con N2 Kolibre gestisce **solo i suoi libri**: le letture di un file la cui
impronta non e' di nessun libro del catalogo (ne' viva ne' storica,
services/fingerprints.py) restano nel deposito e non diventano righe nel
database. Questa pagina le **ricalcola** ogni volta dai depositi: non c'e'
una tabella delle letture fuori biblioteca, e non deve esserci (fino alla
1.x c'erano le sessioni orfane, `orphan_reading_sessions`, tolte col blocco
C6).

**Le due azioni:**
- «questo e' il libro X» (`assign`): l'impronta del file diventa
  un'impronta STORICA del libro X. Da li' in poi quel file e' un libro di
  Kolibre, su tutti i lettori e per tutte le persone: le righe di lettura
  gia' arrivate col libro vuoto lo prendono, lo storico di KOReader di
  quel file entra nelle righe (A7i), e le righe che arriveranno lo trovano
  (letture_service._risolvi_dall_impronta guarda anche le storiche);
- «nascondi» (`hide`): il libro non compare piu' nella pagina per questa
  persona. E' l'unica cosa che si scrive (`models.HiddenForeignReading`):
  una scelta della persona, non una lettura. «Rimetti» (`unhide`) la toglie.

**Le note dei libri estranei non si raccolgono** (scelta di Paolo: «se le
note non le abbiamo non ci accorgeremo mai, poco male»): se il libro entra
in biblioteca, le note arrivano con la sincronizzazione successiva del
lettore, che le ha ancora nella sua `.sdr`.

**Le maiuscole.** Una voce e' un'impronta, mai un titolo: due libri il cui
titolo differisce solo per le maiuscole sono due voci, come nell'esportazione
(richiesta di pm). L'ordine per titolo non le fonde.

Nessuna funzione fa commit, tranne `assign`, che deve committare l'impronta
prima di rileggere i depositi (la rilettura committa da se').
"""

import os
import sqlite3
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from .. import models
from ..istanti import quando
from ..logging_utils import log_message
from . import book_records, deposits, fingerprints, stats_purges


def _deposit_path(device_id: int) -> str:
    return deposits.deposit_path(device_id)


def _read_deposit(device_id: int) -> list:
    """
    Le righe della tabella `book` di un deposito, come dizionari: md5,
    titolo, autori, secondi, pagine, ultima apertura (istante unix).

    Le colonne del tempo e delle pagine si leggono se ci sono (le versioni
    di KOReader le hanno tutte da anni); se mancano o sono vuote, si
    ricavano da `page_stat_data`, che e' la stessa fonte delle sessioni. Un deposito che
    non si apre e' un deposito vuoto: la pagina non deve cadere per un file
    rovinato di un lettore.
    """
    percorso = _deposit_path(device_id)
    if not os.path.exists(percorso):
        return []
    try:
        conn = deposits.open_read_only(percorso)
    except sqlite3.Error:
        return []
    try:
        colonne = {r[1] for r in conn.execute("PRAGMA table_info(book)").fetchall()}
        if not {"id", "md5"} <= colonne:
            return []

        def col(nome):
            return nome if nome in colonne else "NULL"

        righe = conn.execute(
            f"SELECT id, md5, {col('title')}, {col('authors')}, {col('total_read_time')}, "
            f"{col('total_read_pages')}, {col('last_open')} FROM book WHERE md5 IS NOT NULL AND md5 != ''"
        ).fetchall()
        dalle_pagine = {}
        try:
            for id_book, secondi, pagine, fine in conn.execute(
                "SELECT id_book, SUM(duration), COUNT(DISTINCT page), MAX(start_time + duration) "
                "FROM page_stat_data GROUP BY id_book"
            ).fetchall():
                dalle_pagine[id_book] = (secondi, pagine, fine)
        except sqlite3.Error:
            pass
    except sqlite3.Error as exc:
        log_message("warning", "stats", f"Could not read the statistics deposit of device {device_id}: {exc}")
        return []
    finally:
        conn.close()

    out = []
    for id_book, md5, titolo, autori, secondi, pagine, ultima in righe:
        ripiego = dalle_pagine.get(id_book, (None, None, None))
        secondi = secondi if secondi is not None else ripiego[0]
        pagine = pagine if pagine is not None else ripiego[1]
        ultima = ultima if ultima is not None else ripiego[2]
        out.append({
            "md5": md5, "title": titolo, "authors": autori,
            "seconds": int(secondi or 0), "pages": int(pagine or 0),
            "last_open": int(ultima) if ultima else None,
        })
    return out


def _devices_of(db: Session, user: models.User) -> list:
    return db.query(models.Device).filter(models.Device.user_id == user.id).order_by(models.Device.id).all()


def _hidden_md5s(db: Session, user_id: int) -> set:
    return {m for (m,) in db.query(models.HiddenForeignReading.md5).filter(
        models.HiddenForeignReading.user_id == user_id).all()}


def _istante(unix: Optional[int]) -> Optional[str]:
    if not unix:
        return None
    try:
        return quando(datetime.utcfromtimestamp(unix))
    except (OverflowError, OSError, ValueError):
        return None


def list_for_user(db: Session, user: models.User) -> list:
    """
    Le letture fuori biblioteca di una persona: una voce per impronta, con
    una riga per ogni suo lettore che l'ha letta.

    Ogni voce: `md5`, `title`, `authors` (dal lettore che l'ha aperta per
    ultimo), `last_open`, `hidden`, e `readers` — per lettore `device_id`,
    `device_name`, `seconds`, `pages`, `last_open`. Il tempo NON si somma
    fra lettori: due lettori che si passano statistics.sqlite3 (Syncthing)
    hanno le stesse letture, e la somma le raddoppierebbe.

    Fuori dalla pagina:
    - le impronte di un libro di Kolibre (vive o storiche);
    - quelle che un lettore deve ancora togliere perche' il libro e' stato
      eliminato (services/stats_purges.py): stanno per sparire dal deposito,
      e non sono una lettura «fuori» ma di un libro che c'era;
    - i file mai letti davvero (zero secondi e zero pagine): KOReader scrive
      una riga anche per un libro solo aperto.

    Le voci nascoste ci sono, con `hidden` vero: la pagina le tiene in fondo
    per poterle rimettere.
    """
    per_device = {}
    tutte = set()
    for device in _devices_of(db, user):
        righe = [r for r in _read_deposit(device.id) if r["seconds"] > 0 or r["pages"] > 0]
        if not righe:
            continue
        in_uscita = stats_purges.pending_md5s(db, device.id, [r["md5"] for r in righe])
        righe = [r for r in righe if r["md5"] not in in_uscita]
        per_device[device] = righe
        tutte |= {r["md5"] for r in righe}

    conosciute = fingerprints.known_among(db, tutte)
    nascoste = _hidden_md5s(db, user.id)

    voci = {}
    for device, righe in per_device.items():
        for r in righe:
            if r["md5"] in conosciute:
                continue
            voce = voci.setdefault(r["md5"], {
                "md5": r["md5"], "title": None, "authors": None, "last_open": None,
                "hidden": r["md5"] in nascoste, "readers": [], "_ultima": -1,
            })
            # Un lettore puo' avere due righe con la stessa impronta (lo
            # stesso file in due cartelle): si sommano, sono letture diverse
            # dello stesso file sullo stesso lettore.
            lettore = next((x for x in voce["readers"] if x["device_id"] == device.id), None)
            if lettore is None:
                lettore = {"device_id": device.id, "device_name": device.name,
                           "seconds": 0, "pages": 0, "last_open": None, "_ultima": -1}
                voce["readers"].append(lettore)
            lettore["seconds"] += r["seconds"]
            lettore["pages"] += r["pages"]
            ultima = r["last_open"] or 0
            if ultima > lettore["_ultima"]:
                lettore["_ultima"] = ultima
                lettore["last_open"] = _istante(r["last_open"])
            # Titolo e autori dalla riga aperta per ultima che ne ha uno.
            if ultima > voce["_ultima"]:
                voce["_ultima"] = ultima
                voce["last_open"] = _istante(r["last_open"])
                if r["title"]:
                    voce["title"], voce["authors"] = r["title"], r["authors"]
            if voce["title"] is None and r["title"]:
                voce["title"], voce["authors"] = r["title"], r["authors"]

    out = []
    for voce in voci.values():
        voce.pop("_ultima")
        for lettore in voce["readers"]:
            lettore.pop("_ultima")
        voce["readers"].sort(key=lambda x: x["device_id"])
        out.append(voce)
    # Le piu' recenti prima; a parita', per titolo (senza fondere le
    # maiuscole: la chiave e' l'impronta) e per impronta, cosi' l'ordine non
    # cambia fra due aperture.
    out.sort(key=lambda v: (v["last_open"] is None, _neg(v["last_open"]),
                            (v["title"] or "").casefold(), v["title"] or "", v["md5"]))
    return out


def _neg(iso: Optional[str]):
    """Una chiave che mette gli istanti piu' recenti prima (ISO si ordina come testo)."""
    if not iso:
        return ""
    return "".join(chr(0x10FFFF - ord(c)) for c in iso)


def _devices_with(db: Session, user: models.User, md5: str) -> list:
    return [d for d in _devices_of(db, user) if any(r["md5"] == md5 for r in _read_deposit(d.id))]


def _format_for(db: Session, book_id: int) -> str:
    """
    Il formato a cui attaccare un'impronta che viene da un lettore: quello
    di un'impronta viva del libro, l'EPUB se c'e'. Un libro senza impronte
    vive (nessun file misurato) prende «EPUB», come
    `record_device_hash` quando il lettore non dice il formato.
    """
    formati = [f.format for f in fingerprints.of_book(db, book_id, only_live=True)]
    if "EPUB" in formati:
        return "EPUB"
    return formati[0] if formati else "EPUB"


class NotAForeignReading(Exception):
    """L'impronta non e' una lettura fuori biblioteca di questa persona."""


class AlreadyInTheLibrary(Exception):
    """L'impronta e' gia' di un libro di Kolibre."""


class BookNotFound(Exception):
    """Il libro scelto non c'e' nel catalogo."""


def assign(db: Session, user: models.User, md5: str, book_id: int) -> dict:
    """
    «Questo e' il libro X»: l'impronta diventa un'impronta STORICA del
    libro (non verificata: viene dal lettore, il server non ha quel file),
    e i depositi dei lettori della persona che l'hanno letta si rileggono
    subito, cosi' le sessioni nascono adesso. I lettori delle altre persone
    le avranno al prossimo giro della rielaborazione (main.py), come per
    qualunque impronta nuova.

    Storica e non viva: la viva e' il file del server, e quella non cambia.
    E' lo stesso posto dove la migrazione 27 ha messo gli accoppiamenti a
    mano della 1.x.

    **Le righe di lettura** (A7i, 26/12/2026), per tutte le persone, perche'
    l'impronta vale per tutti:
      * quelle gia' arrivate dal plugin con questa impronta e senza libro
        prendono il libro;
      * lo storico di KOReader di questo file (prima del primo giorno del
        plugin) entra da ogni fonte che lo ha nella sua copia, con le regole
        di sempre (services/import_koreader.py, `solo_impronta`): solo questo
        file, non gli altri libri della copia.

    Torna `{"rows_added", "pages_added", "devices", "libraries"}`: le righe
    riagganciate piu' quelle importate, e di queste quante sono pagine (il
    messaggio del sito); i lettori di chi chiede che hanno letto il file; la
    biblioteca del libro.

    Il libro e' `book_id` (books.id; fino alla 1.x la coppia biblioteca e
    numero di Calibre). Il permesso sulla sua biblioteca lo controlla chi
    chiama (services/operations/stats.py).
    """
    if not md5:
        raise NotAForeignReading(md5)
    if fingerprints.is_known(db, md5):
        raise AlreadyInTheLibrary(md5)
    lettori = _devices_with(db, user, md5)
    if not lettori:
        raise NotAForeignReading(md5)
    library = book_records.library_of(db, book_id)
    if library is None or not fingerprints.add_historical(
            db, book_id, _format_for(db, book_id), md5, verified=False):
        raise BookNotFound(book_id)
    # Non e' piu' un libro estraneo: il «nascondi» non ha piu' oggetto.
    db.query(models.HiddenForeignReading).filter(
        models.HiddenForeignReading.md5 == md5).delete(synchronize_session=False)
    db.commit()

    # Le righe di lettura: prima quelle gia' arrivate, poi lo storico.
    R = models.RigaDiLettura
    senza_libro = db.query(R).filter(R.book_id.is_(None), R.impronta == md5)
    pagine = senza_libro.filter(R.tipo == R.PAGINA).count()
    riagganciate = senza_libro.update({R.book_id: book_id}, synchronize_session=False)
    db.commit()
    # Lo storico e' best-effort, come quello che entra con la copia di un
    # lettore: se non riesce, l'impronta e le righe riagganciate restano, e
    # il registro dice perche'.
    from . import import_koreader
    try:
        storico = import_koreader.importa(db, scrivi=True, solo_impronta=md5)
        importate = sum(r["imported"] for r in storico["sources"])
        db.commit()
    except Exception as exc:  # noqa: BLE001 — l'assegnazione e' gia' fatta
        db.rollback()
        importate = 0
        log_message("warning", "stats", f"KOReader history of fingerprint {md5[:8]} not imported: {exc}")

    return {"rows_added": riagganciate + importate, "pages_added": pagine + importate,
            "devices": [d.id for d in lettori], "libraries": [library]}


def hide(db: Session, user: models.User, md5: str) -> bool:
    """«Nascondi». Torna True se la voce era visibile. Non fa commit."""
    if db.query(models.HiddenForeignReading).filter(
            models.HiddenForeignReading.user_id == user.id,
            models.HiddenForeignReading.md5 == md5).first():
        return False
    db.add(models.HiddenForeignReading(user_id=user.id, md5=md5))
    db.flush()
    return True


def unhide(db: Session, user: models.User, md5: str) -> bool:
    """«Rimetti». Torna True se la voce era nascosta. Non fa commit."""
    return bool(db.query(models.HiddenForeignReading).filter(
        models.HiddenForeignReading.user_id == user.id,
        models.HiddenForeignReading.md5 == md5).delete(synchronize_session=False))
