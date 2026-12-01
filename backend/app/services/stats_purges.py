"""
Le statistiche dei libri eliminati, tolte dai lettori (D3, Paolo 01/12/2026,
strada d4 con un tetto di 60 giorni).

**Da zero.** Quando un libro si elimina dalla biblioteca, il server toglie
le sue sessioni di lettura. Ma KOReader tiene le righe di quel libro nel suo
`statistics.sqlite3` per sempre, e il server ne conserva una copia intera
per ogni lettore (il «deposito»), che rielabora tutta a ogni giro: senza
fare niente, quelle righe tornerebbero come «Sessioni senza libro». Fino al
30/11 le fermava una riga permanente in `stats_hash_discards`, cioe' uno
storico delle impronte dei libri eliminati, che Paolo non vuole.

Adesso:
  1. all'eliminazione nasce un ordine per ogni lettore (`DeviceStatsPurge`),
     con TUTTE le impronte del libro (`queue_for_deleted_book`);
  2. il lettore che sa farlo (capacita' `stats_purge`, plugin 1.0.8) lo
     riceve nell'handshake (`build_for_device`), cancella quelle righe dal
     suo `statistics.sqlite3` e conferma nell'ack (`apply_ack`);
  3. SOLO dopo la conferma il server toglie le stesse righe dal deposito:
     se le togliesse prima, il conto delle righe non tornerebbe, il lettore
     ricaricherebbe il file intero e le righe rientrerebbero;
  4. finche' l'ordine aspetta, le sessioni di quel lettore con quelle
     impronte si saltano (`pending_md5s`, in stats_service);
  5. dopo 60 giorni senza conferma l'ordine si dimentica
     (`forget_expired`): da quel lettore si accettano gli orfani.

Le stesse righe servono, finche' la rimozione forzata non arriva a un
lettore, a riconoscere i file e le note del libro eliminato che quel
lettore rimanda (`protected_hashes`, il criterio del §3 di D3).
"""

from datetime import datetime, timedelta
import os
import sqlite3
from typing import Iterable, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import config, models
from ..logging_utils import log_message

#: Dopo quanto un ordine non confermato si dimentica (Paolo, 01/12/2026).
PURGE_TTL = timedelta(days=60)

#: La capacita' che il plugin dichiara nell'handshake (kolibre_file_updates.lua,
#: `CAPABILITIES`): il server manda `stats_purges` solo a chi l'ha.
CAP_STATS_PURGE = "stats_purge"


def _cutoff(now: Optional[datetime] = None) -> datetime:
    return (now or datetime.utcnow()) - PURGE_TTL


def _describes_another_book(db: Session, file_hash: str, library: str, calibre_book_id: int) -> bool:
    """L'impronta descrive anche un altro libro? Lo stesso file sta spesso in
    due biblioteche: togliere le sue statistiche le toglierebbe al libro che
    resta."""
    for model in (models.BookHash, models.BookHashHistory):
        if db.query(model.id).filter(
            model.file_hash == file_hash,
            or_(model.library != library, model.calibre_book_id != calibre_book_id),
        ).first():
            return True
    return False


def queue_for_deleted_book(db: Session, hashes: Iterable[str], library: str, calibre_book_id: int,
                           title: Optional[str] = None, fmt: Optional[str] = None) -> int:
    """
    Le impronte di un libro (o di un suo formato) eliminato: un ordine per
    ogni lettore, per ognuna. Torna quante impronte sono entrate.

    **Mai un'impronta che descrive anche un altro libro**, come prima con lo
    scarto: quella si salta, ed e' giusto — un lettore che la manda parla
    del libro vivo. Va chiamata DOPO aver tolto le impronte del libro, cosi'
    il controllo non trova il libro stesso.

    Le sessioni orfane gia' arrivate con quelle impronte si tolgono, come fa
    lo «Scarta» (stats_service.discard_orphan_sessions). Non fa commit.
    """
    device_ids = [d for (d,) in db.query(models.Device.id).all()]
    queued = 0
    for file_hash in sorted(set(h for h in hashes if h)):
        if _describes_another_book(db, file_hash, library, calibre_book_id):
            continue
        queued += 1
        gia = {d for (d,) in db.query(models.DeviceStatsPurge.device_id).filter(
            models.DeviceStatsPurge.md5 == file_hash).all()}
        for device_id in device_ids:
            if device_id in gia:
                continue
            db.add(models.DeviceStatsPurge(
                device_id=device_id, md5=file_hash, library=library,
                calibre_book_id=calibre_book_id, format=(fmt or None), title=title))
        db.query(models.OrphanReadingSession).filter(
            models.OrphanReadingSession.md5 == file_hash).delete(synchronize_session=False)
    if queued:
        db.flush()
    return queued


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
    return {m for (m,) in q.all()}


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
    if not rows:
        return {}
    books = {(r.library, r.calibre_book_id) for r in rows}
    out = {}
    titles = {}
    for p in db.query(models.DeviceStatsPurge).filter(models.DeviceStatsPurge.md5.in_(hashes)).all():
        if (p.library, p.calibre_book_id) in books:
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
    for r in rows:
        key = (r.library, r.calibre_book_id, r.format)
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
        deposito = os.path.join(config.BACKUPS_DIR, str(device.id), "statistics.sqlite3")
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
                    f"Statistics of deleted book '{rows[0].title or rows[0].calibre_book_id}' removed "
                    f"from '{device.name}' ({item.get('rows', '?')} rows on the device, "
                    f"{tolte} in the server copy)")
        return True
    if result == "failed":
        log_message("warning", "sync",
                    f"'{device.name}' could not remove the statistics of a deleted book: "
                    f"{item.get('error') or 'no detail from the plugin'}")
        return True
    return result == "deferred"
