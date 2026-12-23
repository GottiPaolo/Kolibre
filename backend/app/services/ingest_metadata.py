"""
I metadati di una voce in ingest: la ricerca nelle fonti e la scelta, che
arriva fino al libro quando la voce si importa (piano dei metadati, tappa
M5, decisione D7 e risposta (a) del 22/12/2026).

**Da zero.** Dalla pagina di ingest si puo' cercare una voce nelle fonti
dei metadati come un libro (services/metadata_scraper.py), e applicarne un
candidato. La voce pero' non e' ancora un libro: i campi che ha (titolo,
autore, descrizione, etichette, lingua, ISBN, data, copertina) si scrivono
subito su di lei, dove la persona li vede e li puo' ancora correggere; gli
altri (editore, identificatori delle fonti, sottotitolo, contributori,
collana, dati dell'opera) aspettano nella tabella
`ingest_metadata_choices` e vanno sul libro all'importazione
(`applica_al_libro`), con la provenienza di ogni campo (M1). La riga se ne
va all'importazione e, in cascata, quando la voce si scarta.

Se il libro importato diventa poi un doppione accorpato, valgono le regole
di M1 (duplicates.accorpa): passano solo i campi vuoti.
"""

import json
import os
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from .. import config, models
from ..logging_utils import log_message
from . import book_edition

#: I campi di apply-metadata che la voce ha, e la sua colonna.
CAMPI_DELLA_VOCE = {"title": "title", "authors": "author", "description": "description", "tags": "tags",
                    "language": "language", "pub_date": "pubdate", "cover_url": "cover_path"}
#: Quelli che aspettano l'importazione.
CAMPI_IN_ATTESA = ("publisher", "identifiers", "subtitle", "contributors", "collection", "collection_number",
                   "original_title", "original_language", "first_published")
#: Il nome del campo del libro (per la provenienza), dove e' diverso.
_CAMPO_DEL_LIBRO = {"language": "languages", "cover_url": "cover"}


def riga(db: Session, ingest_id: int, crea: bool = False) -> Optional[models.IngestMetadataChoice]:
    r = db.get(models.IngestMetadataChoice, ingest_id)
    if r is None and crea:
        # Due richieste insieme per la stessa voce (un doppio clic, o React
        # che in sviluppo lancia due volte un effetto) creerebbero due volte
        # la stessa riga: la seconda cadeva sulla chiave unica. Si crea
        # solo se non c'e', nel database stesso.
        from sqlalchemy.dialects.sqlite import insert
        db.execute(insert(models.IngestMetadataChoice).values(ingest_id=ingest_id).on_conflict_do_nothing())
        db.flush()
        r = db.get(models.IngestMetadataChoice, ingest_id)
    return r


def _json(testo, predefinito):
    try:
        valore = json.loads(testo or "")
    except ValueError:
        return predefinito
    return valore if isinstance(valore, type(predefinito)) else predefinito


def risultato(r: Optional[models.IngestMetadataChoice]) -> dict:
    return _json(r.result_json, {}) if r is not None else {}


def in_attesa(r: Optional[models.IngestMetadataChoice]) -> dict:
    return _json(r.chosen_json, {}) if r is not None else {}


def dati_per_la_ricerca(item: models.IngestedBook) -> tuple:
    """Titolo, autore, ISBN (valido o "") e lingua della voce."""
    from . import metadata_scraper
    titolo = item.title if item.title and item.title != item.isbn else ""
    return titolo, item.author or "", metadata_scraper.valid_isbn(item.isbn) or "", item.language or ""


def cerca(db: Session, item: models.IngestedBook, refresh: bool = False) -> tuple:
    """La ricerca della voce: quella tenuta, se titolo, autore e ISBN sono
    gli stessi e non si chiede `refresh`; altrimenti una nuova. Torna
    (riga, cached). Conferma."""
    from . import metadata_scraper
    titolo, autore, isbn, lingua = dati_per_la_ricerca(item)
    r = riga(db, item.id, crea=True)
    # Si conferma subito: durante la ricerca il registro delle fonti scrive
    # (salute, cache) su altre connessioni, che aspetterebbero il lucchetto
    # di questa scrittura per tutta la ricerca.
    db.commit()
    stessa = (r.fetched_at is not None and r.query_title == titolo and r.query_author == autore
              and r.query_isbn == isbn)
    if stessa and not refresh:
        return r, True
    esito = metadata_scraper.cerca_metadati_con_esito(titolo, autore, rif=f"ingest item {item.id}", isbn=isbn,
                                                     lingua=lingua)
    r.query_title, r.query_author, r.query_isbn = titolo, autore, isbn
    r.result_json = json.dumps(esito, ensure_ascii=False)
    r.fetched_at = datetime.utcnow()
    db.commit()
    return r, False


def campi_pieni_della_voce(item: models.IngestedBook, r) -> dict:
    """I campi che la voce ha gia' (coi nomi di apply-metadata), per
    `only_empty`: il titolo uguale all'ISBN non conta, e' il segnaposto
    della voce appena arrivata; i campi gia' in attesa contano."""
    pieni = {campo: True for campo, colonna in CAMPI_DELLA_VOCE.items()
             if getattr(item, colonna) and not (campo == "title" and item.title == item.isbn)}
    pieni.update({k: True for k in in_attesa(r) if not k.startswith("_")})
    pieni["_identifiers"] = {"isbn"} if item.isbn else set()
    return pieni


def proposta(r) -> Optional[str]:
    """Lo stato della ricerca automatica di una voce (tappa M6):
    `applied` se Kolibre ha riempito da se' i campi vuoti (candidato
    sicuro), `to_confirm` se ha trovato dei candidati ma non e' sicuro e la
    persona deve scegliere, None altrimenti."""
    if r is None or r.fetched_at is None:
        return None
    if _json(r.chosen_json, {}).get("_automatici"):
        return "applied"
    dati = risultato(r)
    if r.chosen_at is None and dati.get("candidates") and dati.get("confidence") != "sure":
        return "to_confirm"
    return None


def da_confermare(db: Session, ingest_id: int) -> bool:
    """La voce ha dei candidati da confermare: non si importa finche' una
    persona non ne sceglie uno, o dice «nessuno di questi» (decisione 9,
    23/12/2026)."""
    return proposta(riga(db, ingest_id)) == "to_confirm"


def nessuno_di_questi(db: Session, ingest_id: int) -> bool:
    """«Nessuno di questi»: la scelta e' fatta, senza prendere niente. La
    voce si importa coi dati che ha (quelli del suo file). False se non
    c'era niente da confermare. Conferma."""
    r = riga(db, ingest_id)
    if proposta(r) != "to_confirm":
        return False
    r.chosen_at = datetime.utcnow()
    db.commit()
    return True


def applica_alla_voce(db: Session, item: models.IngestedBook, valori: dict, applicati: list,
                      fonti: dict, automatico: bool = False) -> dict:
    """Scrive sulla voce i campi che ha, e mette in attesa gli altri.
    `valori` e `applicati` coi nomi di apply-metadata (gia' controllati);
    `fonti`: {campo: fonte}. Torna {"applied": [...], "pending": [...]}.
    Conferma."""
    from . import immagini_remote
    sulla_voce, attesa = [], {}
    for campo in applicati:
        valore = valori.get(campo)
        if campo == "authors":
            item.author = " & ".join(valore)
        elif campo == "tags":
            gia = [t.strip() for t in (item.tags or "").split(",") if t.strip()]
            item.tags = ",".join(gia + [t for t in valore if t not in gia])
        elif campo == "cover_url":
            try:
                contenuto, _ext = immagini_remote.scarica_immagine(valore)
            except Exception as e:
                log_message("warning", "ingest", f"Cover download refused for ingest item {item.id}: "
                            f"{getattr(e, 'detail', type(e).__name__)}")
                continue
            os.makedirs(config.INGEST_COVERS_DIR, exist_ok=True)
            percorso = os.path.join(config.INGEST_COVERS_DIR, f"{item.id}.jpg")
            with open(percorso, "wb") as f:
                f.write(contenuto)
            item.cover_path = percorso
        elif campo in CAMPI_DELLA_VOCE:
            setattr(item, CAMPI_DELLA_VOCE[campo], valore)
            if campo == "title":
                item.filename = valore if item.record_only else item.filename
        if campo == "identifiers":
            # L'ISBN la voce ce l'ha; gli altri identificatori aspettano.
            isbn = (valore or {}).get("isbn")
            if isbn and not item.isbn:
                item.isbn = isbn
            altri = {t: v for t, v in (valore or {}).items() if t != "isbn"}
            if altri:
                attesa["identifiers"] = altri
            if isbn:
                sulla_voce.append("identifiers")
            continue
        if campo in CAMPI_DELLA_VOCE:
            sulla_voce.append(campo)
        elif campo in CAMPI_IN_ATTESA:
            attesa[campo] = valore
    r = riga(db, item.id, crea=True)
    gia_in_attesa = in_attesa(r)
    if "identifiers" in attesa and "identifiers" in gia_in_attesa:
        attesa["identifiers"] = {**gia_in_attesa["identifiers"], **attesa["identifiers"]}
    unito = {**gia_in_attesa, **attesa}
    # Quello che Kolibre ha messo da se' (M6) va sul libro come «non scelto
    # da una persona» (by_hand falso); una scelta a mano dopo lo corregge.
    automatici = set(gia_in_attesa.get("_automatici") or [])
    toccati = set(sulla_voce) | set(attesa)
    automatici = (automatici | toccati) if automatico else (automatici - toccati)
    if automatici:
        unito["_automatici"] = sorted(automatici)
    else:
        unito.pop("_automatici", None)
    r.chosen_json = json.dumps(unito, ensure_ascii=False)
    r.chosen_sources_json = json.dumps({**_json(r.chosen_sources_json, {}),
                                        **{c: fonti.get(c) for c in sulla_voce + list(attesa) if fonti.get(c)}},
                                       ensure_ascii=False)
    r.chosen_at = datetime.utcnow()
    db.commit()
    return {"applied": sulla_voce, "pending": list(attesa)}


def completa_da_isbn(db: Session, item: models.IngestedBook) -> str:
    """La ricerca automatica di una voce arrivata da ISBN (tappa M6, D7):
    la cascata delle fonti per il suo ISBN; se il candidato e' sicuro (una
    sola edizione, con quell'ISBN: D15 (b)) riempie da se' solo i campi
    vuoti della voce (D9 (c)), e il resto aspetta l'importazione; se non e'
    sicuro, la ricerca resta come proposta da confermare. Torna lo stato
    (`applied`, `to_confirm`, o "" se non ha trovato niente). Conferma."""
    from ..api.books_v1_actions import valori_scelti
    from ..schemas_v1_actions import ApplyMetadataRequest
    r, _cached = cerca(db, item, refresh=True)
    dati = risultato(r)
    if dati.get("confidence") == "sure" and dati.get("candidates"):
        # Tutti i campi tranne la copertina: la copertina si sceglie a mano
        # (D15). Quella per ISBN la cerca ingest_isbn, come prima.
        from ..api.books_v1_actions import _APPLICABLE, _EDIZIONE_APPLICABILE
        campi = [k for k in list(_APPLICABLE) + list(_EDIZIONE_APPLICABILE) if k != "cover_url"]
        # Solo i campi vuoti (D9 (c)): li dice campi_pieni_della_voce.
        corpo = ApplyMetadataRequest(candidate_id=0, fields=campi)
        scelta = valori_scelti(corpo, dati["candidates"], campi_pieni_della_voce(item, r), {"ingest_id": item.id})
        applica_alla_voce(db, item, scelta["valori"], scelta["applicati"], scelta["fonti"], automatico=True)
    return proposta(riga(db, item.id)) or ""


async def applica_al_libro(db: Session, ingest_id: int, book_id: int, library_path: str, write_queue) -> list:
    """All'importazione: i campi in attesa sul libro nuovo, la provenienza
    di tutti i campi scelti, e la riga via. Torna i campi scritti. Non
    solleva: una scelta che non si applica non ferma l'importazione (il
    registro lo dice). Non conferma."""
    r = riga(db, ingest_id)
    if r is None:
        return []
    scritti = []
    try:
        # La coda di scrittura scrive su app.db da un'altra connessione:
        # con le scritture di questa sessione aperte aspetterebbe il loro
        # lucchetto, e l'importazione lei. Prima si conferma.
        db.commit()
        attesa = in_attesa(r)
        fonti = _json(r.chosen_sources_json, {})
        if attesa.get("publisher"):
            await write_queue.submit("set_publisher", {"book_id": book_id, "name": attesa["publisher"]}, library_path)
            scritti.append("publisher")
        for tipo, valore in (attesa.get("identifiers") or {}).items():
            await write_queue.submit("set_identifier", {"book_id": book_id, "id_type": tipo, "value": valore},
                                     library_path)
        if attesa.get("identifiers"):
            scritti.append("identifiers")
        edizione = book_edition.normalizza_edizione({k: attesa[k] for k in book_edition.CAMPI_EDIZIONE
                                                     if k in attesa})
        contributori = (book_edition.normalizza_contributori(attesa["contributors"])
                        if attesa.get("contributors") else None)
        db.expire_all()
        book_edition.scrivi(db, book_id, edizione, contributori)
        scritti += list(edizione) + (["contributors"] if contributori else [])
        automatici = set(attesa.get("_automatici") or [])
        per_fonte: dict = {}
        for campo, fonte in fonti.items():
            per_fonte.setdefault((fonte, campo not in automatici), []).append(_CAMPO_DEL_LIBRO.get(campo, campo))
        for (fonte, a_mano), campi in per_fonte.items():
            book_edition.segna_provenienza(db, book_id, campi, fonte, by_hand=a_mano)
        if attesa.get("identifiers") and "identifiers" in fonti:
            book_edition.segna_identificatori(db, book_id, attesa["identifiers"], fonti["identifiers"],
                                              by_hand="identifiers" not in automatici)
    except Exception as e:
        log_message("warning", "ingest", f"The metadata chosen for ingest item {ingest_id} were not applied to "
                    f"book {book_id}: {type(e).__name__}")
    db.delete(r)
    return scritti
