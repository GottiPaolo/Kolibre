"""
Il «deposito» di un lettore: la copia intera del suo `statistics.sqlite3`
che il server conserva in BACKUPS_DIR/<device_id>/statistics.sqlite3.

**Come si apre in sola lettura.** Il file di KOReader e' in WAL. Aperto
con `mode=ro`, sqlite crea comunque `-wal` e `-shm` accanto al file e, non
potendo scrivere, non li toglie alla chiusura: restano nella cartella dei
backup del lettore, dove la pagina del lettore li conta, lo zip per il
ripristino li porta via e il confronto dei backup col lettore li elenca
(trovato sulla copia dei dati veri il 02/12/2026, dopo la migrazione 27).

Qui si apre come lo apriva la 1.7, in lettura e scrittura, con
`PRAGMA query_only` acceso: nessuna scrittura passa, e alla chiusura sqlite
toglie da se' i file del WAL. Non `immutable=1` (la prima correzione, rivista
su critica di pm il 02/12): senza lock, una lettura non vede la cucitura
incrementale (stats_service.cuci_statistiche, che scrive il deposito con
sqlite) e puo' leggere pagine a meta' di un checkpoint.

**Chi scrive il deposito**, e come resta leggibile:
- l'upload intero (api/devices/backups_stats.upload_device_backup): scrive
  in un file temporaneo e lo sostituisce con `os.replace` (`write_atomically`
  qui sotto), cosi' chi legge vede il file vecchio intero o il nuovo intero;
- la cucitura incrementale: sqlite, con i suoi lock;
- l'eliminazione del lettore toglie la cartella intera.
"""

import os
import sqlite3
import tempfile

from .. import config


def deposit_path(device_id: int) -> str:
    return os.path.join(config.BACKUPS_DIR, str(device_id), "statistics.sqlite3")


def open_read_only(path: str) -> sqlite3.Connection:
    """Una connessione che legge soltanto e non lascia file accanto al deposito."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA query_only = ON")
    return conn


def write_atomically(path: str, body: bytes) -> None:
    """
    Scrive `body` in `path` in un colpo solo: un file temporaneo, fsync,
    `os.replace`. Il temporaneo sta in BACKUPS_DIR (stesso disco, quindi la
    sostituzione e' atomica) ma fuori dalla cartella del lettore, che la
    pagina del lettore, lo zip e il confronto dei backup elencano per intero.
    """
    os.makedirs(config.BACKUPS_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".in-arrivo-", dir=config.BACKUPS_DIR)
    try:
        # mkstemp crea il file con 0600; il deposito aveva i permessi di un
        # file normale, e cosi' resta.
        os.chmod(tmp, 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
