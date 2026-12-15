from datetime import datetime

from typing import Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import config, models, schemas, database, auth
from ...istanti import quando
from ...logging_utils import log_message
from ...catalog.models import LiveBook
from ...services import book_records, capitoli_delle_note, link_condivisibile
from .libraries import esigi_biblioteca_leggibile


#: Le note dei libri nel cestino (D10) restano, ma non si vedono: tornano
#: col ripristino del libro.
_DI_LIBRI_VIVI = models.Highlight.book_id.in_(select(LiveBook.id))


def _serialize(h: models.Highlight, book_meta: dict = None, device_names: dict = None,
               voci: Optional[dict] = None) -> dict:
    """Una nota per le pagine di Kolibre. `voci` ({id della nota: voce
    dell'indice}, da `capitoli_delle_note.voci_delle_note`) da' il capitolo
    calcolato dal punto; senza, il capitolo e' l'etichetta del lettore."""
    meta = (book_meta or {}).get(h.book_id, {})
    return {
        "id": h.id,
        "book_id": h.book_id,
        # Solo un'informazione: il libro e' `book_id`. La cartella della sua
        # biblioteca, `None` se il libro non e' nel catalogo.
        "library": meta.get("library"),
        "text": h.text,
        "notes": h.comment or "",
        # Il capitolo dal punto della nota (la voce dell'indice), o
        # l'etichetta del lettore per una nota senza voce (Q22).
        "chapter": capitoli_delle_note.capitolo_da_mostrare(h, (voci or {}).get(h.id)),
        "page": h.page or 0,
        "cfi_start": h.cfi_start,
        "cfi_end": h.cfi_end,
        "source": h.source,
        "device_id": h.device_id,
        "device_name": (device_names or {}).get(h.device_id),
        "position_status": h.position_status,
        "color": h.color,
        "trashed": h.deleted_at is not None,
        "created_at": quando(h.created_at),
        "updated_at": quando(h.updated_at),
        # The frontend's Annotations page only ever has the ACTIVE library's
        # books loaded (App.vue's books.value), so a highlight on a book from
        # a DIFFERENT library used to render as "Sconosciuto" there — not
        # actually missing, just unrecognizable, which reads as "some
        # annotations disappeared" from the outside. Enriching here (same
        # cross-library book_meta lookup /export already builds) fixes that
        # regardless of which library happens to be active in the sidebar.
        "book_title": meta.get("title"),
        "book_author": meta.get("author"),
        "book_formats": meta.get("formats") or [],
        # Sempre falso: le orfane non ci sono piu' (C6). DEBITO, vedi
        # schemas_risposte.Evidenziazione.
        "is_orphan": False,
    }


def _indirizzo_base(richiesta: Request) -> Optional[str]:
    """L'indirizzo di questa installazione. Le tre regole stanno in
    `link_condivisibile.indirizzo_base`: qui si passano solo i pezzi che
    arrivano dalla richiesta."""
    return link_condivisibile.indirizzo_base(
        host=richiesta.headers.get("host"),
        schema=richiesta.url.scheme,
        porta_del_frontend=config.PUBLIC_FRONTEND_PORT,
        host_inoltrato=richiesta.headers.get("x-forwarded-host"),
        schema_inoltrato=richiesta.headers.get("x-forwarded-proto"),
        scritto_a_mano=config.PUBLIC_BASE_URL,
    )


def _build_book_meta(highlights: list, db: Session) -> dict:
    """book_id -> {"library":..., "title":..., "author":..., "formats": [...]},
    dal catalogo (book_records.schede_brevi), per tutti i libri in poche
    query. Fino al 04/12/2026 si apriva la cartella di Calibre di ogni
    biblioteca: se non si apriva, il libro restava senza biblioteca, e la
    chiave del frontmatter di Obsidian diventava «/<id>».

    I formati servono al frontend per aprire il lettore GIUSTO: una nota puo'
    essere di un libro di solo PDF (services/operations/devices_annotations.py ha un ramo di
    deduplica apposta), e il lettore EPUB su un PDF dice «Impossibile caricare
    il libro nel web reader»."""
    book_meta = book_records.schede_brevi(db, {h.book_id for h in highlights})
    for m in book_meta.values():
        m["author"] = m["author"] or "Unknown Author"
    return book_meta


def _build_device_names(device_ids, db: Session) -> dict:
    """device_id -> name, one query for every device actually referenced (not per highlight)."""
    device_ids = {d for d in device_ids if d is not None}
    if not device_ids:
        return {}
    rows = db.query(models.Device.id, models.Device.name).filter(models.Device.id.in_(device_ids)).all()
    return {device_id: name for device_id, name in rows}


def _link_della_nota(h, meta: dict, base: Optional[str]) -> Optional[str]:
    """
    L'indirizzo condivisibile di una nota, o `None` se non si puo' comporre.

    Dal cambio dell'id l'indirizzo e' `/{cartella}/{book_id}/n/{id della
    nota}` (`link_condivisibile.percorso_della_nota`): bastano la cartella
    del libro e i due id. Non si puo' comporre quando il libro non si trova
    in nessuna biblioteca su disco (manca la cartella): li' si dice niente,
    perche' un link che non apre e' peggio di nessun link, dato che finisce
    scritto in un appunto.
    """
    if not meta.get("library"):
        return None
    percorso = link_condivisibile.percorso_della_nota(meta["library"], h.book_id, h.id)
    return f"{base}{percorso}" if base else percorso


def righe_esportate(db: Session, utente: models.User, base: Optional[str] = None) -> list:
    """Le note dell'esportazione (vedi `esportazione`), senza gli indici."""
    return esportazione(db, utente, base)["note"]


def esportazione(db: Session, utente: models.User, base: Optional[str] = None) -> dict:
    """
    L'esportazione, pronta: `{"libri": {book_id: {"indice": [...]}},
    "note": [...]}`.

    **L'indice si manda una volta per libro, completo** (Q22, modello (P)):
    ogni voce dell'indice dell'EPUB con titolo, livello (1 per il primo
    livello) e ordine. Ogni nota rimanda alla sua voce con `voce`, l'ordine
    nell'indice; il plugin Obsidian ne ricava il ramo (gli antenati) e fa i
    titoli del file solo per le voci che portano a una nota. L'indice intero
    serve anche al rifacimento, per riconoscere un titolo che era una voce e
    che non ha piu' note. Un libro senza EPUB, o senza un indice leggibile,
    ha l'indice vuoto.

    **Sta in una funzione e non solo dentro la rotta** perche' le legge anche
    la pagina degli Appunti (`services/operations/appunti.py`): per dire in che stato e' il
    vault bisogna sapere quali note ci dovrebbero essere, e quella domanda ha
    una risposta sola. Due giri che la calcolassero per conto loro
    divergerebbero al primo campo aggiunto.

    `base` e' l'indirizzo di questa installazione, quando chi chiama lo
    conosce: serve a scrivere nel campo `link` un indirizzo intero invece del
    solo percorso.

    Dentro ci sono le evidenziazioni attive arricchite col titolo e l'autore
    veri del libro, che `Highlight` non conserva (ha solo `book_id`). Fino al blocco C6 di F3 c'erano anche le orfane, con
    una biblioteca finta `device:<id>`: con N2 non ci sono piu'.
    """
    hls = (
        db.query(models.Highlight)
        .filter(models.Highlight.user_id == utente.id, models.Highlight.deleted_at.is_(None), _DI_LIBRI_VIVI)
        .order_by(models.Highlight.book_id, models.Highlight.page)
        .all()
    )
    book_meta = _build_book_meta(hls, db)
    device_names = _build_device_names([h.device_id for h in hls], db)
    indici: dict = {}
    voci = capitoli_delle_note.voci_delle_note(db, hls, indici)

    results = []
    for h in hls:
        meta = book_meta.get(h.book_id, {})
        results.append({
            "id": h.id,
            "book_title": meta.get("title") or f"Libro #{h.book_id}",
            "book_author": meta.get("author") or "Unknown Author",
            # La cartella della biblioteca: il plugin Obsidian raggruppa i
            # file per `biblioteca::titolo`, quindi resta. Il libro pero' e'
            # `book_id`.
            "library": meta.get("library") or "",
            # **L'id del libro** (`books.id`, unico in tutto Kolibre). Serve
            # alla pagina Appunti e al plugin: le decisioni («non mandarlo»,
            # «rifallo da zero») si scrivono sul libro, e il plugin rimanda
            # indietro questo numero quando ha rifatto un file. Il titolo
            # non basta: due biblioteche possono avere lo stesso titolo, e
            # un titolo cambia. Fino alla 1.x era `calibre_book_id`, il
            # numero dentro la biblioteca.
            "book_id": h.book_id,
            # **Il capitolo** (Q22, modello (P)). `voce` e' l'ordine, nell'indice
            # del libro (in `libri`), della voce in cui cade il punto della
            # nota. Una nota senza voce ha `voce` nullo e porta solo
            # `chapter`: l'etichetta del lettore, un pezzo solo.
            "chapter": capitoli_delle_note.etichetta(h.chapter),
            "voce": voci[h.id].voce.ordine if voci.get(h.id) else None,
            "page": h.page,
            "text": h.text,
            "note": h.comment or "",
            "color": h.color,
            "created_at": quando(h.created_at),
            # 'web' (Kolibre reader/manual), 'device' (KOReader sync), or
            # 'calibre' (Calibre Desktop's built-in viewer) — see
            # models.Highlight.source's own docstring. device_name is only
            # ever set for source='device', and only if that device is
            # still registered (None if it was deleted since).
            "source": h.source,
            "device_name": device_names.get(h.device_id),
            # **Il nome che non cambia**: e' quello che il plugin scrive nel
            # marcatore dentro il file, ed e' il solo modo perche' un blocco
            # resti riconoscibile quando la riga del database viene rifatta
            # (un'orfana accoppiata, due note fuse).
            "id_durevole": h.id_durevole,
            # L'indirizzo che riapre quel punto nel lettore. Per scelta
            # va su **ogni singola evidenziazione**, non in testa al
            # file.
            "link": _link_della_nota(h, meta, base),
        })
    libri = {str(book_id): {"indice": [v.per_l_esportazione() for v in indici.get(book_id, [])]}
             for book_id in dict.fromkeys(h.book_id for h in hls)}
    return {"libri": libri, "note": results}


# ── Perche' in queste righe non c'e' il TESTO di una nota ──────────────────
#
# Un'annotazione e' la cosa piu' personale che questo server conserva: il
# brano che una persona ha scelto, e quello che ci ha scritto accanto. Un
# registro che li citasse sarebbe una seconda copia dei suoi appunti, in un
# file di testo che nessuno pensa come «dove stanno le mie note» — e che si
# manda a qualcuno quando si chiede aiuto per un guasto.
#
# Quindi qui si scrive **cosa e' cambiato e su quale riga**, mai cosa dice:
# l'id della nota, il libro, la biblioteca, lo stato dell'ancora. Sono le cose
# che servono a rispondere alle domande vere («da quando quella nota apre il
# punto sbagliato?», «chi l'ha cancellata?»), e nessuna di loro e' il
# contenuto di un appunto. La regola, del 17/11/2026: niente dati
# personali oltre l'id.
#
# L'unica eccezione e' il **colore**, che e' una scelta di aspetto e non un
# contenuto: serve perche' «mi sono cambiati i colori delle note» e' una
# segnalazione plausibile, e senza il colore nel registro non si distingue da
# «non li ho cambiati io».


def _chi(utente) -> str:
    """Il nome dell'account che ha fatto la richiesta, o un segnaposto."""
    return getattr(utente, "username", None) or "?"


def create_annotation(
    payload: schemas.HighlightCreate,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    Manual annotation creation. Until the web reader (Fase 7) or KOReader sync
    (Fase 5) exist, this is the only way to actually put something in the
    Annotations page for real end-to-end testing.
    """
    # Il libro si dice col suo id e basta: la biblioteca e' la sua. Si
    # controlla che ci sia (la chiave esterna lo rifiuterebbe comunque, ma
    # con un 500) e che questa persona possa leggerne la biblioteca.
    biblioteca = book_records.library_of(db, payload.book_id)
    if not biblioteca:
        raise HTTPException(status_code=404, detail="Book not found")
    esigi_biblioteca_leggibile(db, current_user, biblioteca)
    highlight = models.Highlight(
        user_id=current_user.id,
        book_id=payload.book_id,
        text=payload.text,
        comment=payload.comment,
        # L'etichetta del lettore web: il titolo della voce, un pezzo solo
        # (Q22). Una stringa vecchia con « ▸ » si ripulisce.
        chapter=capitoli_delle_note.etichetta(payload.chapter),
        page=payload.page,
        color=payload.color or "yellow",
        cfi_start=payload.cfi_position,
        source="web",
    )
    db.add(highlight)
    db.commit()
    log_message("info", "annotations",
                f"'{_chi(current_user)}' created annotation {highlight.id} by "
                f"hand on book {payload.book_id} of library "
                f"'{biblioteca}'.")
    return _serialize(highlight, _build_book_meta([highlight], db))


def update_annotation(
    id: int,
    payload: dict,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    h = db.query(models.Highlight).filter(
        models.Highlight.id == id, models.Highlight.user_id == current_user.id
    ).first()
    if not h:
        raise HTTPException(status_code=404, detail="Annotation not found")
    if "notes" in payload:
        h.comment = payload["notes"]
    if "color" in payload:
        h.color = payload["color"]
    # Si scrive qui e non in fondo: il ramo del riposizionamento a mano, qui
    # sotto, esce con un `return` suo, e una modifica al commento fatta nella
    # stessa richiesta sarebbe stata salvata senza comparire da nessuna parte.
    cambiati = [c for c in ("notes", "color") if c in payload]
    if cambiati:
        log_message("info", "annotations",
                    f"'{_chi(current_user)}' changed {', '.join(cambiati)} of "
                    f"annotation {id}"
                    f"{f' (colour {h.color})' if 'color' in payload else ''}.")
    # L'ancora ritrovata dal lettore, da non ricercare mai piu'.
    #
    # Quando il lettore apre una nota il cui punto non serve piu', la
    # ritrova cercandone il testo dentro il libro — e finora rifaceva
    # quella ricerca A OGNI APERTURA, perche' il risultato non veniva
    # salvato da nessuna parte. Lo si notava come lentezza: aprendo una
    # nota nel lettore l'ePub veniva caricato MOLTO piu' lentamente del
    # normale, come se un ancoraggio una volta effettuato non venisse
    # ricordato.
    #
    # Ed era proprio cosi'. Ora il lettore rimanda indietro il
    # CFI che ha trovato: si cerca una volta, poi si apre e basta.
    #
    # Chi puo' sovrascrivere chi.
    #
    # La regola era «si scrive SOLO su una nota che un'ancora non ce l'ha»,
    # per impedire che una posizione trovata per somiglianza coprisse quella
    # esatta prodotta dalla conversione. Il principio e' giusto e resta; la
    # regola pero' proteggeva allo stesso modo le ancore ESATTE e quelle
    # ROTTE, e un'ancora rotta diventava percio' incorreggibile per sempre.
    #
    # Il caso reale (04/10/2026): una nota di 659 caratteri con un'ancora che
    # ne copriva 300. Era stata prodotta da una ricerca che non sapeva
    # attraversare i soft hyphen, e si era fermata esattamente sul trattino
    # invisibile dentro «co-struite», a meta' del brano. Risolveva, disegnava
    # un rettangolo, e quindi nessuno la toccava piu'.
    #
    # Ora: una posizione ritrovata dal testo puo' sostituire SOLO un'altra
    # posizione ritrovata dal testo (o una nota che non ne ha). Davanti a
    # 'exact' e 'repaired' — che vengono dalla conversione dell'xpointer, cioe'
    # da dove la nota e' stata presa davvero — non si tocca niente.
    #
    # Il lettore manda un'ancora solo quando il testo e' stato trovato UNA
    # VOLTA SOLA nel libro (vedi ritrovaDalTesto), quindi quello che arriva qui
    # non e' un tentativo fra tanti: e' un riscontro univoco.
    # Il riposizionamento a mano vince su tutto, e su tutto vuol dire anche
    # sulla conversione dell'xpointer.
    #
    # E' il caso di «Estendi»: la persona ha appena selezionato con il dito o
    # col mouse dove arriva davvero quel passaggio. Non esiste fonte piu'
    # attendibile di cosi' — nessun algoritmo che indovina da una struttura o
    # da una somiglianza di testo puo' saperne di piu'. Quindi non passa dalla
    # regola qui sotto, che serve a impedire che una SUPPOSIZIONE copra una
    # conversione riuscita.
    #
    # Lo stato diventa 'manuale', un valore nuovo: i consumatori cercano
    # 'failed', 'libro_assente' o NULL per sapere cosa ha bisogno di
    # attenzione, e una posizione messa a mano non ne ha. Per la stessa
    # ragione il ripasso periodico non la riesaminera' mai.
    if payload.get("cfi_start") and payload.get("riposizionamento_manuale"):
        prima = h.position_status
        h.cfi_start = payload["cfi_start"]
        h.cfi_end = payload.get("cfi_end") or payload["cfi_start"]
        h.position_status = "manuale"
        # **La posizione messa a mano vince su tutto**, conversione compresa.
        # E' la scrittura piu' autorevole che una nota possa ricevere, e
        # l'unica che nessun automatismo riesaminera' mai: se un giorno quel
        # punto risultasse sbagliato, questa riga e' la sola che dice che non
        # e' stato il server a metterlo li'.
        log_message("info", "annotations",
                    f"'{_chi(current_user)}' repositioned annotation {id} by "
                    f"hand (was {prima or 'without an anchor'}, now manuale)"
                    f"{', and its text changed with it' if payload.get('text') else ''}.")
        # Estendere o restringere cambia anche IL TESTO della nota: senza
        # questo resterebbe quello di prima, e il ripiego «ritrova dal testo»
        # cercherebbe per sempre un brano diverso da quello evidenziato.
        if payload.get("text"):
            h.text = payload["text"]
        db.commit()
        return _serialize(h, _build_book_meta([h], db), _build_device_names([h.device_id], db))

    # 'importata' sta con loro (rimessa il 01/12/2026, Q5): la
    # posizione delle note importate il 25/11 l'ha calcolata e verificata chi
    # le ha importate, non e' un ripiego. Togliendo l'importazione (82ae5a5)
    # era uscita anche da qui, e il 29/11 una di quelle note (1335) ha perso
    # la sua ancora per una ritrovata dal testo. Le altre 485 sono ancora
    # «importata», su un libro in due volumi.
    ANCORE_DA_CONVERSIONE = ("exact", "repaired", "importata")
    if payload.get("cfi_start") and h.position_status not in ANCORE_DA_CONVERSIONE:
        prima = h.position_status
        h.cfi_start = payload["cfi_start"]
        h.cfi_end = payload.get("cfi_end") or payload["cfi_start"]
        h.position_status = "ritrovata_dal_testo"
        log_message("info", "annotations",
                    f"Annotation {id} of '{_chi(current_user)}' got an anchor "
                    f"found from its text (was {prima or 'without one'}).")
    elif payload.get("cfi_start"):
        # **Il rifiuto piu' importante di questo file, e fino a oggi era
        # muto.** Il lettore ha trovato il brano e manda un'ancora, e il
        # server la butta via perche' quella nota ha gia' un'ancora venuta
        # dalla conversione dell'xpointer — che e' da dove la nota e' stata
        # presa davvero, quindi vale di piu' di una somiglianza di testo.
        # E' una regola giusta, ma vista da fuori e' «il lettore riancora
        # quella nota a ogni apertura e non se lo ricorda mai»: senza questa
        # riga non c'e' modo di distinguerla da un guasto.
        log_message("warning", "annotations",
                    f"An anchor found from the text was refused for annotation "
                    f"{id} of '{_chi(current_user)}': it already has a "
                    f"{h.position_status} anchor from the conversion, which "
                    f"wins.")
    db.commit()
    return _serialize(h, _build_book_meta([h], db), _build_device_names([h.device_id], db))


def delete_annotation(
    id: int,
    permanent: bool = False,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    h = db.query(models.Highlight).filter(
        models.Highlight.id == id, models.Highlight.user_id == current_user.id
    ).first()
    if not h:
        raise HTTPException(status_code=404, detail="Annotation not found")
    libro, biblioteca = h.book_id, book_records.library_of(db, h.book_id)
    if permanent:
        db.delete(h)
    else:
        h.deleted_at = datetime.utcnow()
    db.commit()
    log_message("info", "annotations",
                f"'{_chi(current_user)}' "
                f"{'permanently deleted' if permanent else 'moved to the bin'} "
                f"annotation {id} of book {libro} in library '{biblioteca}'.")
    return {"status": "ok"}


def restore_annotation(
    id: int,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    h = db.query(models.Highlight).filter(
        models.Highlight.id == id, models.Highlight.user_id == current_user.id
    ).first()
    if not h:
        raise HTTPException(status_code=404, detail="Annotation not found")
    h.deleted_at = None
    db.commit()
    log_message("info", "annotations",
                f"'{_chi(current_user)}' restored annotation {id}.")
    return _serialize(h, _build_book_meta([h], db), _build_device_names([h.device_id], db))
