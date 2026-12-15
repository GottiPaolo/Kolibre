"""
Il catalogo per i moduli che non passano dalla porta (Kolibre 2.0).

**Da zero.** Quasi tutto il server chiede i libri alla porta
(`CalibreLibrary`, che dalla fine di F2 e' sempre la porta del catalogo,
app/catalog/door.py). Una manciata di moduli pero' non passa dalla porta:
contano libri e byte per biblioteca (services/operations/libraries.py), leggono i nomi
dei file (services/duplicates.py), guardano se il catalogo e' cambiato
(services/operations/books.py) o se una biblioteca e' registrata (services/operations/library_transfer.py).
Questi leggono app.db direttamente, con gli attrezzi di questo modulo.

**Che cosa c'era prima.** Durante F2 questo modulo si chiamava
`app/catalog_switch.py` e conteneva anche `catalog_in_app_db()`, che
leggeva l'interruttore `KOLIBRE_CATALOG=app`: ogni modulo qui sopra aveva
due rami, quello dei metadata.db di Calibre e quello del catalogo, e una
prova li confrontava nello stesso processo. Alla fine di F2 (decisione D2
del piano) l'interruttore e' stato tolto e con lui il ramo vecchio: resta
solo il catalogo.

**I numeri dei libri** che escono da questi moduli sono `books.id`, l'id
del libro in tutto Kolibre (dalla migrazione 30; fino ad allora erano i
numeri di Calibre, tradotti con `old_book_addresses`).
"""

import os
from contextlib import contextmanager
from typing import Optional


@contextmanager
def catalog_connection():
    """
    Una connessione sqlite3 ad app.db, la stessa della porta del catalogo
    (righe `sqlite3.Row`, chiavi esterne accese). L'import e' qui dentro
    perche' la porta importa mezzo server, e questo modulo lo importano
    moduli che la porta a sua volta importa.
    """
    from .door import open_catalog_connection
    conn = open_catalog_connection()
    try:
        yield conn
    finally:
        conn.close()


def catalog_library_id(conn, folder_name: str) -> Optional[int]:
    """L'id in app.db della biblioteca viva con questa cartella, o None (anche
    se la biblioteca e' nel cestino: per chi legge il catalogo non c'e')."""
    row = conn.execute("SELECT id FROM live_libraries WHERE folder_name = ?", (folder_name,)).fetchone()
    return row[0] if row else None


def app_db_path() -> str:
    from .door import app_db_path as percorso
    return percorso()


def sqlite_fingerprint(percorso: str):
    """Tutto quello che, cambiando, dice che questo database è cambiato.

    (Spostata qui da services/operations/books.py, dov'era `_impronta_di_sqlite`, perche'
    con il catalogo in app.db serviva anche alle note vedove, tolte in D10.)

    **Tre numeri e non uno, e la ragione è il modo WAL.** Kolibre apre le
    biblioteche di Calibre con `journal_mode=WAL`
    (`calibre/connection.py:109`), e in quel modo un commit **non scrive
    affatto** nel file principale: va in coda al file `-wal`, e `metadata.db`
    resta identico fino al checkpoint successivo. Quindi:

      * la **dimensione** e il **mtime** di `metadata.db` da soli non vedono
        niente di quello che fa la webapp — nessuna modifica a un libro,
        finché non scatta un checkpoint;
      * il **contatore di modifiche** nell'intestazione (byte 24-27, che
        SQLite incrementa a ogni commit) non si muove nemmeno lui in WAL:
        verificato, resta 1 mentre il file `-wal` cresce;
      * il file **`-wal`**, invece, cresce a ogni commit.

    Trovato il 16/11/2026 dalla prova `cosa_e_cambiato`,
    non leggendo il codice: avevo scritto il contatore dell'intestazione
    convinto che bastasse, e la prova ha detto che non cambiava. Senza di
    lei, un client si sarebbe sentito rispondere «non è cambiato niente»
    dopo ogni modifica fatta dalla webapp — cioè il difetto esatto che
    questo gettone esiste per non avere.

    Si guardano tutti e tre, perché nessuno dei due modi è garantito per
    sempre: in modo `delete` si muovono i primi due e il contatore, in WAL
    si muove il `-wal`, e dopo un checkpoint si muovono gli altri. Un
    cambiamento in più è innocuo (il client riscarica una volta di troppo);
    un cambiamento mancato no. Vale anche per app.db (anche lui in WAL,
    vedi database.py).
    """
    pezzi = []
    try:
        stato = os.stat(percorso)
        pezzi.append(f"{stato.st_size}:{stato.st_mtime_ns}")
    except OSError:
        return None
    try:
        with open(percorso, "rb") as f:
            testa = f.read(28)
        pezzi.append(str(int.from_bytes(testa[24:28], "big")) if len(testa) >= 28 else "?")
    except OSError:
        pezzi.append("?")
    # Il `-wal`: se non c'è, il database non è in modo WAL (o è stato chiuso
    # pulito), e la sua assenza è a sua volta un fatto che vale registrare.
    try:
        wal = os.stat(percorso + "-wal")
        pezzi.append(f"wal{wal.st_size}:{wal.st_mtime_ns}")
    except OSError:
        pezzi.append("wal-")
    return "|".join(pezzi)
