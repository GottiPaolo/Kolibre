from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, object_session

from .. import auth, config, database, models
from ..istanti import quando
from ..logging_utils import log_message
from ..calibre.library import CalibreLibrary
from ..schemas_risposte import (
    ParolaDelVocabolario, SovrapposizioniDelVocabolario, Vocabolario,
)
from ..services import book_records, dictionary_service, permessi, preferenze_utente

router = APIRouter(prefix="/api/kolibre/vocabulary", tags=["vocabulary"])


def _chi(utente) -> str:
    """Il nome dell'account che ha fatto la richiesta, o un segnaposto."""
    return getattr(utente, "username", None) or "?"


# ── Perche' in queste righe NON c'e' la parola ──────────────────────────────
#
# **Una parola cercata dice che cosa stai leggendo, e come lo stai leggendo.**
# Un registro che elenca «miasma», «probity», «egregious» e' il diario di
# lettura di una persona: non e' un segreto come un token, ma e' un dato suo,
# e la regola di questo giro (17/11/2026) e' «niente dati personali
# oltre l'id». Quindi qui si scrive **l'id della voce e l'id del libro**, che
# bastano a ritrovare la riga nel database, e non la parola.
#
# E' la stessa scelta che il registro dei dizionari aveva gia' fatto da se':
# le sue righe dicono la lingua installata, mai le parole cercate.
def _book_title(library: str, book_id: int):
    try:
        book = CalibreLibrary(config.library_path(library)).get_book(book_id)
        return book["title"] if book else None
    except Exception:
        return None


def _serialize_device_entry(v: models.VocabularyEntry, device_name: str) -> dict:
    return {
        "id": f"device:{v.id}",
        "source": "device",
        "source_label": device_name,
        "word": v.word,
        "highlight": v.highlight,
        "book_title": v.book_title,
        "library": None,
        "book_id": None,
        "context_before": v.context_before,
        "context_after": v.context_after,
        "create_time": quando(v.create_time),
        "definition": v.definition,
        "definition_source": v.definition_source,
        "definition_fetched_at": quando(v.definition_fetched_at),
    }


def _serialize_web_entry(v: models.WebVocabularyEntry, library: str = None) -> dict:
    """`library` e' la cartella del libro, solo come informazione: chi
    serializza molte voci la chiede una volta sola (book_records.libraries_of)."""
    if library is None:
        library = book_records.library_of(object_session(v), v.book_id)
    return {
        "id": f"web:{v.id}",
        "source": "web",
        # Vuoto di proposito, non "Lettore Web": il nome di un DISPOSITIVO lo
        # sceglie chi lo registra e non si traduce, ma "lettore web" è
        # un'etichetta d'interfaccia, e il server non sa in che lingua la sta
        # leggendo. Il frontend la scrive da sé partendo da `source`.
        "source_label": "",
        "word": v.word,
        "highlight": v.highlight,
        "book_title": _book_title(library, v.book_id),
        # Il libro e' `book_id` (books.id; fino alla 1.x la coppia
        # biblioteca e numero di Calibre); la biblioteca e' informazione.
        "library": library,
        "book_id": v.book_id,
        "context_before": v.context_before,
        "context_after": v.context_after,
        "create_time": quando(v.create_time),
        "definition": v.definition,
        "definition_source": v.definition_source,
        "definition_fetched_at": quando(v.definition_fetched_at),
    }


@router.get(
    "",
    responses={200: {"model": Vocabolario}},
)
def list_vocabulary(
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    Centralized Vocabulary Builder: merges every KOReader device's own
    vocabulary_entries (see that model's docstring) with this user's
    web-reader lookups (web_vocabulary_entries) into one flat, newest-first
    list — the "one page for all your looked-up words, wherever they came
    from" view, instead of hunting through each device's own tab.
    """
    device_rows = (
        db.query(models.VocabularyEntry, models.Device.name)
        .join(models.Device, models.Device.id == models.VocabularyEntry.device_id)
        .filter(models.Device.user_id == current_user.id)
        .all()
    )
    web_rows = db.query(models.WebVocabularyEntry).filter(
        models.WebVocabularyEntry.user_id == current_user.id
    ).all()

    items = [_serialize_device_entry(v, name) for v, name in device_rows]
    cartelle = book_records.libraries_of(db, [v.book_id for v in web_rows])
    items += [_serialize_web_entry(v, cartelle.get(v.book_id)) for v in web_rows]
    items.sort(key=lambda item: item["create_time"] or "", reverse=True)
    return {"items": items}


@router.get(
    "/sovrapposizioni",
    responses={200: {"model": SovrapposizioniDelVocabolario}},
)
def vocabulary_overlaps(
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    Quali dispositivi hanno le stesse identiche parole, e quante.

    Versione d'insieme di quello che era il riquadro dentro la scheda di ogni
    singolo dispositivo: la sovrapposizione e' una relazione **fra** due
    lettori, e chiedersela un dispositivo alla volta significava non vederla
    mai tutta. Da qui si vede in un colpo solo chi ha copiato da chi.

    Non e' di per se' un difetto: KOReader tiene una riga per parola per
    dispositivo, e due lettori possono legittimamente avere vocabolari
    propri. Lo diventa quando i due hanno lo stesso
    `vocabulary_builder.sqlite3` perche' qualcuno li ha sincronizzati fra
    loro — cosa che fra due dispositivi dello stesso utente e' gia' costata
    743 sessioni di lettura mai avvenute.

    Si conta e basta: togliere resta una decisione di chi guarda
    (`DELETE /api/devices/{id}/vocabulary`).
    """
    parole_per_dispositivo: dict[int, set] = {}
    nomi: dict[int, str] = {}
    for device_id, nome, parola in (
        db.query(models.Device.id, models.Device.name, models.VocabularyEntry.word)
        .join(models.VocabularyEntry, models.VocabularyEntry.device_id == models.Device.id)
        .filter(models.Device.user_id == current_user.id)
    ):
        nomi[device_id] = nome
        parole_per_dispositivo.setdefault(device_id, set()).add(parola)

    dispositivi = [
        {
            "id": device_id,
            "nome": nomi[device_id],
            "parole": len(parole),
            # Le parole che esistono identiche su almeno un ALTRO dispositivo:
            # e' questo il numero che dice se il vocabolario e' una copia.
            "in_comune": [
                {"id": altro_id, "nome": nomi[altro_id], "parole": len(parole & altre)}
                for altro_id, altre in sorted(parole_per_dispositivo.items())
                if altro_id != device_id and parole & altre
            ],
        }
        for device_id, parole in sorted(parole_per_dispositivo.items())
    ]
    return {"dispositivi": dispositivi}


@router.post(
    "",
    responses={200: {"model": ParolaDelVocabolario}},
)
def add_word_from_reader(
    payload: dict,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    "Aggiungi al vocabolario" from the web reader's word-lookup popup. Looking
    the same word up again just updates its context in place (same "one row
    per unique word" identity as VocabularyEntry itself, see that model's
    docstring) — never creates a duplicate.

    `definition`/`definition_source` are optional: the reader popup already
    calls GET /api/kolibre/dictionaries/lookup to show the definition before
    the user decides to add the word, so passing it here avoids fetching it
    a second time right after creating the row.
    """
    word = (payload.get("word") or "").strip()
    try:
        book_id = int(payload.get("book_id"))
    except (TypeError, ValueError):
        book_id = None
    if book_id is None or not word:
        raise HTTPException(status_code=400, detail="book_id and word are required")
    # Il libro c'e' e la persona lo puo' leggere: dalla migrazione 30
    # `book_id` e' una chiave esterna vera, e un id che non porta a nessun
    # libro (o a uno di una biblioteca che la persona non vede) e' un 404,
    # non una riga appesa.
    library = book_records.library_of(db, book_id)
    biblioteca = (db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == library).first()
                  if library else None)
    if biblioteca is None or not permessi.puo_leggere(db, current_user, biblioteca):
        raise HTTPException(status_code=404, detail="Book not found")

    definition = payload.get("definition")
    definition_source = payload.get("definition_source")

    entry = db.query(models.WebVocabularyEntry).filter(
        models.WebVocabularyEntry.user_id == current_user.id,
        models.WebVocabularyEntry.word == word,
    ).first()
    if entry:
        entry.book_id = book_id
        entry.highlight = payload.get("highlight")
        entry.context_before = payload.get("context_before")
        entry.context_after = payload.get("context_after")
    else:
        entry = models.WebVocabularyEntry(
            user_id=current_user.id,
            book_id=book_id,
            word=word,
            highlight=payload.get("highlight"),
            context_before=payload.get("context_before"),
            context_after=payload.get("context_after"),
            create_time=datetime.utcnow(),
        )
        db.add(entry)
    nuova = entry.id is None
    if definition:
        entry.definition = definition
        entry.definition_source = definition_source
        entry.definition_fetched_at = datetime.utcnow()
    db.commit()
    db.refresh(entry)
    # Una parola riaggiunta non crea una riga nuova: aggiorna il contesto di
    # quella che c'e'. Sono due fatti diversi e il registro li distingue,
    # perche' «ne ho aggiunte dieci» e «ne ho riguardate dieci» non sono la
    # stessa cosa quando si guarda crescere un vocabolario.
    log_message("info", "vocabulary",
                f"'{_chi(current_user)}' "
                f"{'added a word to' if nuova else 'refreshed a word of'} "
                f"the vocabulary (entry {entry.id}, book {book_id} "
                f"of library '{library}')"
                f"{', with its definition' if definition else ''}.")
    return _serialize_web_entry(entry, library)


def _resolve_entry(db: Session, current_user: models.User, composite_id: str):
    source, _, raw_id = composite_id.partition(":")
    if not raw_id.isdigit():
        raise HTTPException(status_code=404, detail="Word not found")
    numeric_id = int(raw_id)

    if source == "web":
        entry = db.query(models.WebVocabularyEntry).filter(
            models.WebVocabularyEntry.id == numeric_id, models.WebVocabularyEntry.user_id == current_user.id
        ).first()
        if not entry:
            raise HTTPException(status_code=404, detail="Word not found")
        return entry, _serialize_web_entry
    if source == "device":
        entry = (
            db.query(models.VocabularyEntry)
            .join(models.Device, models.Device.id == models.VocabularyEntry.device_id)
            .filter(models.VocabularyEntry.id == numeric_id, models.Device.user_id == current_user.id)
            .first()
        )
        if not entry:
            raise HTTPException(status_code=404, detail="Word not found")
        device_name = db.query(models.Device.name).filter(models.Device.id == entry.device_id).scalar()
        return entry, lambda v: _serialize_device_entry(v, device_name)
    raise HTTPException(status_code=404, detail="Word not found")


@router.post(
    "/{composite_id}/fetch-definition",
    responses={200: {"model": ParolaDelVocabolario}},
)
def fetch_definition_unified(
    composite_id: str,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Same on-demand lookup as the per-device endpoint (devices.py's
    fetch_vocabulary_definition), reused here for the centralized page so
    both a device-origin and a web-origin word can be looked up from one
    unified list without the frontend needing to know which table a word
    lives in beyond the `source` prefix already in its id."""
    entry, serialize = _resolve_entry(db, current_user, composite_id)

    # **Due esiti, due risposte.** Una parola che Wiktionary non documenta
    # e' un 404 definitivo; Wikimedia che chiede di rallentare e' un 503 da
    # rifare. Fino al 16/11/2026 erano la stessa risposta, e l'utente leggeva
    # «nessuna definizione trovata» anche per una parola che c'era.
    try:
        result = dictionary_service.fetch_definition(
            entry.word, preferenze_utente.lingua_di(db, current_user.id)
        )
    except dictionary_service.RicercaDaRifare as e:
        # **ERROR, e non WARNING**: qui non abbiamo rifiutato niente — una
        # cosa da cui dipendiamo non ha risposto. E' l'unico guasto di questo
        # modulo, ed e' quello che il 16/11 si mascherava da «parola non
        # trovata»: senza questa riga, un dizionario che da due giorni
        # risponde «rallenta» si vede solo come un vocabolario che non si
        # riempie piu'.
        log_message("error", "vocabulary",
                    f"The dictionary did not answer for entry {composite_id} "
                    f"of '{_chi(current_user)}': {e.motivo}.")
        raise HTTPException(
            status_code=503,
            detail=f"The dictionary could not be reached, so we cannot tell whether "
                   f"'{entry.word}' has a definition: {e.motivo}. Try again in a few seconds.",
        )
    if not result:
        # Non e' un guasto: il dizionario ha risposto, e la risposta e' «non
        # ce l'ho». Si scrive comunque, perche' e' la riga che dice che i due
        # esiti sono rimasti distinti — se un giorno tornassero a confondersi,
        # il registro lo mostrerebbe prima di qualunque segnalazione.
        log_message("info", "vocabulary",
                    f"The dictionary has no definition for entry "
                    f"{composite_id} of '{_chi(current_user)}'.")
        raise HTTPException(status_code=404, detail=f"No definition found for '{entry.word}'")

    entry.definition = result["definition"]
    entry.definition_source = result["source"]
    entry.definition_fetched_at = datetime.utcnow()
    db.commit()
    db.refresh(entry)
    log_message("info", "vocabulary",
                f"Entry {composite_id} of '{_chi(current_user)}' got its "
                f"definition from {result['source']}.")
    return serialize(entry)
