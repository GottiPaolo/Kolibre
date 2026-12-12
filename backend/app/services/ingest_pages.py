"""
Le pagine di un file in attesa d'importazione, contate in sottofondo.

**Perche' esiste** (22/11/2026, su richiesta): «nell'ingest deve
caricare anche le pagine di lunghezza del libro». Il numero serve a
scegliere fra due copie simili PRIMA di importare — molto spesso si
scaricano due versioni dello stesso libro per tenerne una sola — quindi
deve essere gia' li' quando si guarda la pagina, come la qualita'
(qualita_job.analizza_ingest, che e' il modello di questo file).

**In sottofondo, come la qualita'**, e dalla tappa 1a del piano API nello
stesso lavoro della coda unica (`ingest.analyze_item`,
services/ingest_jobs.py). Contare le pagine di un EPUB vuol
dire estrarne tutto il testo (page_counter): il watcher ha altri file da
mettere in lista e la pagina Ingest non deve aspettare. Il conteggio usa
le stesse impostazioni della biblioteca (modo parole/caratteri e relative
soglie), cosi' il numero del file in attesa e quello del libro gia' in
casa si confrontano alla pari.

**E' un'anteprima, non IL conteggio.** All'importazione le pagine si
ricontano sul file spostato, con le impostazioni di quel momento, ed e'
quel numero che finisce nella colonna #pages di Calibre: qui non cambia
niente di quel percorso.
"""

from .. import database, models
from . import app_settings, page_counter

# I formati che page_counter sa leggere: per gli altri il numero non ci
# sara' mai, e non si mette in coda nessun lavoro per scoprirlo.
COUNTABLE_FORMATS = ("EPUB", "PDF", "TXT")


def count_in_background(item_id: int) -> None:
    """Mette in coda la misura della voce (pagine e qualita': il lavoro
    `ingest.analyze_item`, services/ingest_jobs.py). Fino alla tappa 1a era
    un thread per voce. Innocuo chiamarla due volte: la coda non raddoppia
    un lavoro in attesa."""
    from . import ingest_jobs
    ingest_jobs.analyze_item(item_id)


def count_now(item_id: int) -> None:
    """Le pagine di una voce, subito (la chiama il lavoro della coda). Un
    errore sale: lo registra la coda, nella riga del lavoro."""
    db = database.SessionLocal()
    try:
        item = db.query(models.IngestedBook).filter(models.IngestedBook.id == item_id).first()
        if not item or item.pages is not None:
            return
        if (item.file_format or "").upper() not in COUNTABLE_FORMATS:
            return
        conf = app_settings.get_page_count_settings(db)
        pages = page_counter.count_pages(
            item.file_path, item.file_format, conf["mode"],
            conf["words_per_page"], conf["chars_per_page"],
        )
        if pages is not None:
            item.pages = pages
            db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
