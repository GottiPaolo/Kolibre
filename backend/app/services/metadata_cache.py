"""
La cache dei candidati dei metadati (decisione D6 del piano API, Q58).

**Da zero.** Cercare i metadati di un libro vuol dire chiedere il suo titolo
e il suo autore a tre fonti esterne (Open Library, Google Books, Wikidata:
services/metadata_scraper.py). E' lenta e le fonti hanno dei limiti, quindi
il risultato si tiene per 30 giorni nella tabella `metadata_search_cache`
(models.MetadataSearchCache), una riga per libro: chi lo vuole riguardare
(il sito, la CLI, l'MCP) lo rilegge senza rifare la ricerca.

Le regole:
  * una riga vale finche' non scade (`expires_at`): 30 giorni **senza
    utilizzo**, come dice D6. La ricerca la fa partire, e ogni volta che
    qualcuno la rilegge o ne applica un candidato (`read(..., touch=True)`)
    riparte da capo. Vale solo per il titolo e l'autore con cui si e'
    cercato: se il libro li ha cambiati, la riga non vale piu' per la
    ricerca successiva;
  * una ricerca nuova sostituisce la riga del libro;
  * la manutenzione del giorno toglie le righe scadute (`prune`, chiamata da
    services/system_jobs.py).
"""

import json
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from .. import models

#: Quanti giorni vale una ricerca.
TTL_DAYS = 30


def _now() -> datetime:
    return datetime.utcnow()


def read(db: Session, book_id: int, now: Optional[datetime] = None,
         touch: bool = False) -> Optional[models.MetadataSearchCache]:
    """La riga del libro se non e' scaduta, altrimenti None. Con `touch` la
    lettura e' un utilizzo: la scadenza riparte da adesso (non fa il commit)."""
    adesso = now or _now()
    riga = db.query(models.MetadataSearchCache).filter(
        models.MetadataSearchCache.book_id == book_id,
        models.MetadataSearchCache.expires_at > adesso,
    ).first()
    if riga is not None and touch:
        riga.expires_at = adesso + timedelta(days=TTL_DAYS)
        db.flush()
    return riga


def matches(riga: Optional[models.MetadataSearchCache], title: str, author: str, isbn: str = "") -> bool:
    """Se la riga e' stata cercata con questo titolo, questo autore e
    questo ISBN. L'ISBN sta nella risposta tenuta (`query_isbn`), non in una
    colonna sua: una riga di prima, senza, vale per un libro senza ISBN."""
    return (riga is not None and riga.query_title == (title or "") and riga.query_author == (author or "")
            and (result(riga).get("query_isbn") or "") == (isbn or ""))


def result(riga: models.MetadataSearchCache) -> dict:
    """La risposta delle fonti tenuta nella riga (`candidates`, `fonti`)."""
    try:
        dati = json.loads(riga.result_json or "{}")
    except ValueError:
        dati = {}
    return dati if isinstance(dati, dict) else {}


def store(db: Session, book_id: int, title: str, author: str, risultato: dict,
          now: Optional[datetime] = None) -> models.MetadataSearchCache:
    """Tiene la risposta di una ricerca, al posto di quella di prima.
    Non conferma: conferma chi chiama."""
    adesso = now or _now()
    riga = db.query(models.MetadataSearchCache).filter(models.MetadataSearchCache.book_id == book_id).first()
    if riga is None:
        riga = models.MetadataSearchCache(book_id=book_id)
        db.add(riga)
    riga.query_title = title or ""
    riga.query_author = author or ""
    riga.result_json = json.dumps(risultato, ensure_ascii=False)
    riga.fetched_at = adesso
    riga.expires_at = adesso + timedelta(days=TTL_DAYS)
    db.flush()
    return riga


def prune(db: Session, now: Optional[datetime] = None) -> int:
    """Toglie le righe scadute e ne torna il numero. Non conferma."""
    adesso = now or _now()
    return db.query(models.MetadataSearchCache).filter(
        models.MetadataSearchCache.expires_at <= adesso,
    ).delete(synchronize_session=False)
