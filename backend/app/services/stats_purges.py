"""
Le statistiche dei libri eliminati, tolte dai lettori (D3, 01/12/2026,
strada d4 con un tetto di 60 giorni).

**Da zero.** Quando un libro si elimina dalla biblioteca, il server toglie
le sue sessioni di lettura. Ma KOReader tiene le righe di quel libro nel suo
`statistics.sqlite3` per sempre, e il server ne conserva una copia intera
per ogni lettore (il «deposito»), che rielabora tutta a ogni giro: senza
fare niente, quelle righe comparirebbero fra le «Letture fuori
biblioteca» (con N2, F3 blocco C6; prima, come sessioni orfane). Fino al
30/11 le fermava una riga permanente in `stats_hash_discards`, cioe' uno
storico delle impronte dei libri eliminati, che non si vuole.

Adesso:
  1. all'eliminazione nasce un ordine (`DeviceStatsPurge`) per ogni lettore
     che ha avuto il libro o che appartiene a chi vede la biblioteca (la
     regola N3, 02/12/2026, sotto), con TUTTE le impronte del libro
     (`queue_for_deleted_book`);
  2. il lettore che sa farlo (capacita' `stats_purge`, plugin 1.0.8) lo
     riceve nell'handshake (`build_for_device`), cancella quelle righe dal
     suo `statistics.sqlite3` e conferma nell'ack (`apply_ack`);
  3. SOLO dopo la conferma il server toglie le stesse righe dal deposito:
     se le togliesse prima, il conto delle righe non tornerebbe, il lettore
     ricaricherebbe il file intero e le righe rientrerebbero;
  4. finche' l'ordine aspetta, le sessioni di quel lettore con quelle
     impronte si saltano (`pending_md5s`, in stats_service);
  5. dopo 60 giorni senza conferma l'ordine si dimentica
     (`forget_expired`): da li' le righe di quel lettore sono letture fuori
     biblioteca come le altre.

Le stesse righe servono, finche' la rimozione forzata non arriva a un
lettore, a riconoscere i file e le note del libro eliminato che quel
lettore rimanda (`protected_hashes`, il criterio del §3 di D3).

**A chi va l'ordine (N3, Paolo 02/12/2026).** Fino al 01/12 andava a
TUTTI i lettori dell'impianto: anche a quelli di un'altra persona che quel
libro non l'aveva mai visto, che ricevevano cosi' il titolo di un libro di
una biblioteca non loro. Adesso va a due gruppi (`_recipients`):
  a. i lettori che hanno AVUTO quel file, riconosciuti dai segnali che il
     server ha davvero: una riga `device_books` del libro (consegnata, in
     rimozione, rifiutata o tolta dal lettore: qualunque stato), il file
     nell'inventario del lettore (`file_sul_dispositivo`) o fra i suoi
     libri non riconosciuti (`device_flagged_books`), una nota del libro
     scritta da quel lettore (`highlights.device_id`, solo per il libro
     intero: le note sono del libro, non del formato), e infine l'impronta nel suo deposito di statistiche. Il deposito e' il
     segnale decisivo, perche' e' proprio cio' che l'ordine pulisce: chi ha
     letto da un file copiato a mano ce l'ha li'. Le sessioni e le
     posizioni del libro NON sono un segnale: all'eliminazione sono gia'
     state tolte (book_records.release_book le cancella prima), e comunque
     le sessioni nascono dal deposito, che si guarda direttamente; una
     posizione senza statistiche non lascia niente da togliere;
  b. i lettori delle persone che possono vedere quella biblioteca (il
     fondatore, il proprietario, chi ha una riga di permesso: la stessa
     regola di permessi.puo_leggere), anche senza segnali: potrebbero aver
     letto il libro da una copia fatta a mano quando il deposito non era
     ancora arrivato al server. Qui stanno sempre i lettori del
     proprietario, per cui non cambia niente.
Gli altri lettori non ricevono niente, e non sanno che il libro c'era.

**Il tempo.** Gli ordini nascono all'eliminazione, per i lettori che ci
sono in quel momento, e aspettano: un lettore che si collega dopo (entro i
60 giorni) li riceve al suo primo handshake, come prima di N3.

**Il libro e' `books.id`** (cambio dell'id, D5, 03/12/2026). Chi chiama
passa l'id del libro eliminato; l'ordine invece non dice piu' di quale libro
era (decisione di pm: la migrazione 30 toglie la coppia senza sostituta),
ma solo impronta, formato e titolo. Per questo «fermo finche' il libro e'
nel catalogo» (`still_in_catalog`) si legge dalle copie dei lettori, che il
libro ce l'hanno ancora (vedi `_held_md5s`).

Un lettore REGISTRATO dopo l'eliminazione non era fra quelli valutati, e
non riceve niente: se il suo deposito ha le righe del libro (un deposito
ripristinato da un altro lettore, un file copiato a mano), tornano come
«Sessioni senza libro», da scartare a mano. La proposta era di raggiungerlo
quando il server rielabora il suo deposito, se la sua persona vede la
biblioteca e l'impronta e' ancora negli ordini vivi; ma il server non sa
distinguere un lettore nuovo da uno che c'era, ha gia' confermato il suo
ordine e poi rilegge il libro da un file suo: `devices` non ricorda quando
un lettore e' nato, e una riga confermata sparisce. Raggiungere il nuovo
vorrebbe dire cancellare di nuovo, fino a 60 giorni, le letture fatte dopo
da chi il libro l'aveva gia' dimenticato una volta. Senza una data di
registrazione del lettore (una colonna su `devices`, con la sua
migrazione) si e' scelto di non farlo: e' fra le domande per Paolo.
"""

from datetime import datetime, timedelta
import os
import sqlite3
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from .. import models
from ..logging_utils import log_message
from . import deposits

#: Dopo quanto un ordine non confermato si dimentica (01/12/2026).
PURGE_TTL = timedelta(days=60)

#: La capacita' che il plugin dichiara nell'handshake (kolibre_file_updates.lua,
#: `CAPABILITIES`): il server manda `stats_purges` solo a chi l'ha.
CAP_STATS_PURGE = "stats_purge"


def _cutoff(now: Optional[datetime] = None) -> datetime:
    return (now or datetime.utcnow()) - PURGE_TTL


def _describes_another_book(db: Session, file_hash: str, book_id: int) -> bool:
    """L'impronta descrive anche un altro libro? Lo stesso file sta spesso in
    due biblioteche: togliere le sue statistiche le toglierebbe al libro che
    resta."""
    from . import fingerprints
    return fingerprints.describes_another_book(db, file_hash, book_id)


def _users_who_see(db: Session, library: Optional[str]) -> set:
    """Le persone che possono vedere questa biblioteca (cartella): il
    fondatore, il proprietario, chi ha una riga di permesso. E' la regola
    di permessi.puo_leggere, scritta per insiemi; una cartella senza riga
    nel registro la vede solo il fondatore, come in cartelle_leggibili."""
    users = {u for (u,) in db.query(models.User.id).filter(models.User.is_founder.is_(True)).all()}
    # anche-nel-cestino: la cancellazione per sempre di una biblioteca parte dal cestino, e i suoi ordini vanno a chi la vedeva
    row = db.query(models.Library).filter(models.Library.folder_name == library).first()
    if row is not None:
        if row.owner_id is not None:
            users.add(row.owner_id)
        users |= {u for (u,) in db.query(models.LibraryPermission.user_id).filter(
            models.LibraryPermission.library_id == row.id).all()}
    return users


def _deposit_path(device_id: int) -> str:
    return deposits.deposit_path(device_id)


def _deposit_md5s(device_id: int, md5s: Iterable[str]) -> set:
    """Quali di queste impronte stanno nel deposito di statistiche del
    lettore. Lettura sola; un deposito che manca o non si legge non ne
    contiene nessuna (si sbaglia dalla parte del non dire il titolo a chi
    forse non l'ha mai visto: le sue righe, se ci sono, tornerebbero orfane,
    da scartare a mano)."""
    md5s = sorted({m for m in md5s if m})
    percorso = _deposit_path(device_id)
    if not md5s or not os.path.exists(percorso) or os.path.getsize(percorso) == 0:
        return set()
    try:
        conn = deposits.open_read_only(percorso)
    except sqlite3.Error:
        return set()
    try:
        segnaposto = ", ".join("?" * len(md5s))
        return {m for (m,) in conn.execute(
            f"SELECT DISTINCT md5 FROM book WHERE md5 IN ({segnaposto})", md5s).fetchall()}
    except sqlite3.Error as exc:
        log_message("warning", "sync",
                    f"Could not read the statistics copy of device {device_id}: {exc}")
        return set()
    finally:
        conn.close()


def _recipients(db: Session, hashes: list, book_id: int, fmt: Optional[str]) -> set:
    """
    I lettori a cui va l'ordine per questo libro (N3, 02/12/2026): chi l'ha
    avuto (segnali) e chi appartiene a una persona che vede la biblioteca.
    Il perche' di ogni segnale e' nel docstring del modulo.
    """
    from . import book_records
    out = set()
    # Il libro puo' essere nel cestino: la cancellazione vera (D10) parte da li'.
    users = _users_who_see(db, book_records.library_of(db, book_id, anche_nel_cestino=True))
    if users:
        out |= {d for (d,) in db.query(models.Device.id).filter(models.Device.user_id.in_(users)).all()}

    q = db.query(models.DeviceBook.device_id).filter(models.DeviceBook.book_id == book_id)
    if fmt:
        q = q.filter(models.DeviceBook.format == fmt)
    out |= {d for (d,) in q.all()}
    # I lettori che avevano la copia quando il libro e' andato nel cestino
    # (D10): la loro riga `device_books` se n'e' andata con la rimozione.
    q = db.query(models.TrashedBookCopy.device_id).filter(models.TrashedBookCopy.book_id == book_id)
    if fmt:
        q = q.filter(models.TrashedBookCopy.format == fmt)
    out |= {d for (d,) in q.all()}
    for colonna_device, colonna_impronta in (
        (models.FileSulDispositivo.device_id, models.FileSulDispositivo.file_hash),
        (models.DeviceFlaggedBook.device_id, models.DeviceFlaggedBook.file_hash),
    ):
        out |= {d for (d,) in db.query(colonna_device).filter(colonna_impronta.in_(hashes)).all()}
    if not fmt:
        out |= {d for (d,) in db.query(models.Highlight.device_id).filter(
            models.Highlight.book_id == book_id,
            models.Highlight.device_id.isnot(None)).all()}

    # Il deposito, per i lettori che nessun altro segnale ha preso.
    for (device_id,) in db.query(models.Device.id).all():
        if device_id not in out and _deposit_md5s(device_id, hashes):
            out.add(device_id)
    out.discard(None)
    return out


def queue_for_deleted_book(db: Session, hashes: Iterable[str], book_id: int,
                           title: Optional[str] = None, fmt: Optional[str] = None) -> int:
    """
    Le impronte di un libro (o di un suo formato) eliminato: un ordine per
    ognuna, a ogni lettore della regola N3 (`_recipients`, vedi il
    docstring del modulo). Torna quante impronte sono entrate.

    **Mai un'impronta che descrive anche un altro libro**, come prima con lo
    scarto: quella si salta, ed e' giusto — un lettore che la manda parla
    del libro vivo. Va chiamata DOPO aver tolto le impronte del libro, cosi'
    il controllo non trova il libro stesso.

    Non fa commit. (Fino al blocco C6 toglieva anche le sessioni orfane con
    quelle impronte: con N2 non ci sono.)
    """
    da_ordinare = [h for h in sorted(set(h for h in hashes if h))
                   if not _describes_another_book(db, h, book_id)]
    if not da_ordinare:
        return 0
    device_ids = sorted(_recipients(db, da_ordinare, book_id, fmt))
    queued = 0
    for file_hash in da_ordinare:
        queued += 1
        gia = {d for (d,) in db.query(models.DeviceStatsPurge.device_id).filter(
            models.DeviceStatsPurge.md5 == file_hash).all()}
        for device_id in device_ids:
            if device_id in gia:
                continue
            db.add(models.DeviceStatsPurge(
                device_id=device_id, md5=file_hash, format=(fmt or None), title=title))
    if queued:
        db.flush()
    return queued


def still_in_catalog(db: Session, book_id: Optional[int], fmt: Optional[str] = None) -> bool:
    """
    Il libro (o il suo formato) c'e' ancora nel catalogo?

    **Perche' serve** (F3, dalla critica di pm del 02/12/2026). Eliminare un
    libro e' in due tempi: prima book_records libera i suoi dati e scrive gli
    ordini per i lettori («togli le statistiche», «togli la copia»), e
    conferma; poi la coda toglie il libro dal catalogo e i file dal disco.
    Se il secondo tempo fallisce, il libro resta, ma gli ordini sono gia'
    scritti: consegnati, un lettore cancellerebbe letture vere e la copia di
    un libro che c'e' ancora, senza nessun errore visibile. Quindi un ordine
    si CONSEGNA solo quando il libro (o il formato) e' davvero uscito dal
    catalogo. La transazione unica database+disco e' il rimedio vero, in F6
    («una coda sola»); questo controllo chiude il rischio grave intanto.

    Dalla 2.0 il libro e' `books.id`: un libro eliminato lascia `book_id`
    vuoto sulle copie dei lettori (ON DELETE SET NULL), e None qui vale
    «uscito».

    **Il cestino dei libri** (D10): un libro nel cestino vale «uscito». La
    sua copia sul lettore si toglie subito (piano 8.9), e i suoi ordini non
    esistono ancora: nascono con la cancellazione vera, nella stessa
    transazione che toglie la riga.

    **Il cestino delle biblioteche** (Q16): lo stesso per un libro la cui
    biblioteca e' nel cestino. Senza, la rimozione forzata delle sue copie
    resterebbe ferma per sempre, perche' il libro e' vivo.
    """
    from sqlalchemy import text
    if book_id is None:
        return False
    if fmt is None:
        return db.execute(text(
            "SELECT 1 FROM live_books b JOIN live_libraries l ON l.id = b.library_id WHERE b.id = :b"),
            {"b": book_id}).first() is not None
    return db.execute(text(
        "SELECT 1 FROM book_files f JOIN live_books b ON b.id = f.book_id "
        "JOIN live_libraries l ON l.id = b.library_id "
        "WHERE f.book_id = :b AND upper(f.format) = upper(:f)"),
        {"b": book_id, "f": fmt}).first() is not None


def _held_md5s(db: Session, md5s: Iterable[str]) -> set:
    """
    Le impronte, fra queste, i cui ordini sono FERMI: il libro (o il
    formato) e' ancora nel catalogo. L'ordine non dice piu' di quale libro
    era (vedi il docstring del modulo); lo dicono le copie dei lettori:
    una rimozione forzata (nasce solo dall'eliminazione) il cui libro c'e'
    ancora, con quell'impronta consegnata. E' il caso del secondo tempo
    dell'eliminazione fallito. Un lettore che il libro non l'ha mai avuto
    non ha copie: il suo ordine non si ferma (il limite, dichiarato; il
    cestino dei libri, D10, toglie i due tempi e con loro il problema).
    """
    md5s = {m for m in md5s if m}
    if not md5s:
        return set()
    # Un'impronta che risolve ancora a un libro del catalogo: l'ordine e'
    # fermo (di norma lo annulla gia' cancel_for_hash, quando il file torna).
    from . import fingerprints
    held = fingerprints.known_among(db, md5s) & md5s
    for r in db.query(models.DeviceBook).filter(
        models.DeviceBook.status == "pending_delete",
        models.DeviceBook.removal_forced.is_(True),
        models.DeviceBook.book_id.isnot(None),
        models.DeviceBook.delivery_hash.in_(md5s),
    ).all():
        if r.delivery_hash not in held and still_in_catalog(db, r.book_id, r.format):
            held.add(r.delivery_hash)
    return held


def forget_expired(db: Session, now: Optional[datetime] = None) -> int:
    """Gli ordini piu' vecchi di `PURGE_TTL` si dimenticano. Non fa commit."""
    n = db.query(models.DeviceStatsPurge).filter(
        models.DeviceStatsPurge.created_at < _cutoff(now),
    ).delete(synchronize_session=False)
    if n:
        log_message("info", "sync", f"Forgot {n} statistics purge orders older than "
                                    f"{PURGE_TTL.days} days (never confirmed)")
    return n


def pending_md5s(db: Session, device_id: Optional[int], md5s: Optional[Iterable[str]] = None,
                 now: Optional[datetime] = None) -> set:
    """Le impronte che questo lettore deve ancora togliere (non scadute)."""
    if device_id is None:
        return set()
    q = db.query(models.DeviceStatsPurge.md5).filter(
        models.DeviceStatsPurge.device_id == device_id,
        models.DeviceStatsPurge.created_at >= _cutoff(now),
    )
    if md5s is not None:
        md5s = {m for m in md5s if m}
        if not md5s:
            return set()
        q = q.filter(models.DeviceStatsPurge.md5.in_(md5s))
    # Un ordine di un libro ancora nel catalogo e' fermo (still_in_catalog):
    # le sue impronte non si scartano.
    found = {m for (m,) in q.all()}
    return found - _held_md5s(db, found)


def protected_hashes(db: Session, device_id: Optional[int], hashes: Iterable[str]) -> dict:
    """
    Le impronte, fra queste, di un libro eliminato la cui rimozione forzata
    non e' ancora arrivata a QUESTO lettore (il criterio del §3 di D3):
    `{impronta: titolo}`.

    C'e' una riga `device_books` del lettore in `pending_delete` con
    `removal_forced`, e l'impronta e' quella consegnata (`delivery_hash`)
    oppure una delle impronte del libro che gli ordini ricordano. Una
    rimozione forzata nasce solo dall'eliminazione del libro o di un suo
    formato (book_records), cioe' quando il file sul server non c'e' piu'.

    Quando il lettore conferma la rimozione la riga sparisce, e da li' in
    poi quel file e' un libro nuovo. Chi chiama controlla prima se
    l'impronta risolve a un libro vivo (reimportato): quello vince.
    """
    hashes = {h for h in hashes if h}
    if device_id is None or not hashes:
        return {}
    rows = db.query(models.DeviceBook).filter(
        models.DeviceBook.device_id == device_id,
        models.DeviceBook.status == "pending_delete",
        models.DeviceBook.removal_forced.is_(True),
    ).all()
    # Il cestino dei libri (D10): la rimozione forzata di un libro nel
    # cestino non lo protegge. Il libro c'e' ancora, e cio' che il lettore
    # manda (note, posizioni, statistiche) deve arrivarci (Q12).
    if rows:
        from . import book_trash
        nel_cestino = book_trash.trashed_titles(db, [r.book_id for r in rows])
        rows = [r for r in rows if r.book_id not in nel_cestino]
    if not rows:
        return {}
    # Gli ordini non dicono piu' di quale libro erano (vedi il docstring
    # del modulo): valgono quelli di QUESTO lettore, finche' una sua
    # rimozione forzata aspetta.
    out = {}
    titles = {}
    for p in db.query(models.DeviceStatsPurge).filter(models.DeviceStatsPurge.md5.in_(hashes)).all():
        if p.device_id == device_id:
            out[p.md5] = p.title
        titles.setdefault(p.md5, p.title)
    for r in rows:
        if r.delivery_hash in hashes and r.delivery_hash not in out:
            out[r.delivery_hash] = titles.get(r.delivery_hash)
    return out


def cancel_for_hash(db: Session, file_hash: str) -> int:
    """Un file che torna in biblioteca per volonta' di qualcuno: i suoi
    ordini si annullano, perche' da qui in poi quelle statistiche sono di un
    libro vivo. Non fa commit."""
    if not file_hash:
        return 0
    return db.query(models.DeviceStatsPurge).filter(
        models.DeviceStatsPurge.md5 == file_hash,
    ).delete(synchronize_session=False)


def build_for_device(db: Session, device: models.Device, capabilities: set,
                     now: Optional[datetime] = None) -> list:
    """`stats_purges[]` per l'handshake: un elemento per libro (e formato),
    con tutte le sue impronte. Vuota per un lettore che non sa farlo."""
    if CAP_STATS_PURGE not in capabilities:
        return []
    rows = db.query(models.DeviceStatsPurge).filter(
        models.DeviceStatsPurge.device_id == device.id,
        models.DeviceStatsPurge.created_at >= _cutoff(now),
    ).order_by(models.DeviceStatsPurge.id).all()
    groups = {}
    # Fermo finche' il libro (o il formato) e' nel catalogo: vedi
    # still_in_catalog e _held_md5s.
    held = _held_md5s(db, [r.md5 for r in rows])
    for r in rows:
        if r.md5 in held:
            continue
        # Un gruppo per libro eliminato: l'ordine non dice piu' quale, e
        # titolo e formato bastano (due libri con lo stesso titolo eliminati
        # insieme fanno un gruppo solo, e il lettore toglie le stesse righe).
        key = (r.title, r.format)
        g = groups.setdefault(key, {"ids": [], "hashes": [], "title": r.title})
        g["ids"].append(r.id)
        g["hashes"].append(r.md5)
    return list(groups.values())


def purge_deposit(db_path: str, md5s: Iterable[str]) -> int:
    """Toglie dal deposito di un lettore le righe di queste impronte (le
    stesse due DELETE che fa il plugin, e che fa KOReader per «Reset
    statistics»). Torna quante righe di `page_stat_data` sono uscite."""
    md5s = sorted({m for m in md5s if m})
    if not md5s or not os.path.exists(db_path) or os.path.getsize(db_path) == 0:
        return 0
    segnaposto = ", ".join("?" * len(md5s))
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute(
            f"DELETE FROM page_stat_data WHERE id_book IN "
            f"(SELECT id FROM book WHERE md5 IN ({segnaposto}))", md5s)
        tolte = cur.rowcount
        cur.execute(f"DELETE FROM book WHERE md5 IN ({segnaposto})", md5s)
        conn.commit()
        return tolte
    finally:
        conn.close()


def apply_ack(db: Session, device: models.Device, item: dict) -> bool:
    """
    L'esito di un ordine, da `file_results` dell'ack:
    `{kind: "stats_purge", ids: [...], result: "purged"|"deferred"|"failed",
    rows?, error?}`.

    «purged»: il lettore ha tolto le righe. Adesso, e non prima, si tolgono
    dal deposito; poi l'ordine sparisce. «deferred» (il libro e' aperto) e
    «failed» lasciano l'ordine com'e': torna al prossimo giro. Non fa
    commit.
    """
    ids = item.get("ids")
    if not isinstance(ids, list) or not ids:
        return False
    rows = db.query(models.DeviceStatsPurge).filter(
        models.DeviceStatsPurge.device_id == device.id,
        models.DeviceStatsPurge.id.in_([i for i in ids if isinstance(i, int)]),
    ).all()
    if not rows:
        return False
    result = item.get("result")
    if result == "purged":
        deposito = _deposit_path(device.id)
        try:
            tolte = purge_deposit(deposito, [r.md5 for r in rows])
        except sqlite3.Error as exc:
            # L'ordine resta: al prossimo giro il lettore conferma di nuovo
            # (non ha piu' niente da togliere) e si riprova qui.
            log_message("warning", "sync",
                        f"Statistics purge on the server copy of '{device.name}' failed: {exc}")
            return False
        for r in rows:
            db.delete(r)
        log_message("info", "sync",
                    f"Statistics of deleted book '{rows[0].title or rows[0].md5}' removed "
                    f"from '{device.name}' ({item.get('rows', '?')} rows on the device, "
                    f"{tolte} in the server copy)")
        return True
    if result == "failed":
        log_message("warning", "sync",
                    f"'{device.name}' could not remove the statistics of a deleted book: "
                    f"{item.get('error') or 'no detail from the plugin'}")
        return True
    return result == "deferred"
