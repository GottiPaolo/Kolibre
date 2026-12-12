"""
Le cose che aspettano una decisione umana, raccolte in un posto solo.

Nascono sparse per forza di cose — una sessione di lettura che non trova il
suo libro salta fuori sincronizzando un dispositivo, un libro da spuntare
come letto salta fuori leggendolo — ma finivano tutte in pagine che si
aprono per GUARDARE: il pannello delle sessioni orfane stava in cima alle
Statistiche di lettura, cioe' davanti agli occhi ogni volta che si apriva
la pagina per vedere quanto si aveva letto. Una coda di lavoro in mezzo a un
cruscotto e' fastidiosa quando c'e' e invisibile quando serve.

Qui c'e' il lato server della pagina Interventi. Le sessioni orfane hanno
gia' i loro endpoint in api/stats.py e restano li': questo modulo aggiunge
solo quello che non esisteva.
"""

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from fastapi import HTTPException

from .. import models, database, auth, config
from ..istanti import quando
from ..calibre.library import CalibreLibrary
from ..calibre.write_queue import CatalogWriter
from ..deps import get_write_queue
from ..schemas_risposte import (
    ControlloAvviato, DeviceConflictCheck, DeviceConflictDecisions, DeviceConflictList,
    DistinctPairList, DistintiAnnullati, DistintiRegistrati, DoppioniAccorpati, Esito,
    IdenticiAccorpati, ImpronteRifatte, RicercaDoppioni, RigheDimenticate,
    RigheSenzaFileDimenticate, RigheSenzaLibro, RimozioniAccodate,
    StatoDelLegame, SuggerimentiDaSegnareLetto, SuggerimentoRipreso, BibliotecaConNomeRiservato,
)
from ..services import duplicates, author_stats_service, libri_scomparsi, salute_dei_lettori, user_books
from ..services import book_records, device_conflicts, link_condivisibile
from ..catalog.models import LiveBook
from ..services import permessi
from ..logging_utils import log_message
from .libraries import (
    biblioteca_scrivibile, cartelle_dei_libri, default_library_param, esigi_libro_leggibile,
)

router = APIRouter(prefix="/api/kolibre/interventions", tags=["interventions"])

# Sopra quanta parte di libro "vista" ha senso chiedere se e' finito. La
# copertura e' misurata su posizione normalizzata e non supera mai il 100%,
# ma ha buchi noti (il lettore web non contribuisce, le sessioni orfane
# nemmeno), quindi un libro davvero finito puo' fermarsi sotto. Misurato
# su una biblioteca reale: al 90% sono 3 libri, all'80% sono 9, e nessun libro
# supera il 98,1%.
SOGLIA_COPERTURA = 0.9


@router.get(
    "/books-to-mark-read",
    responses={200: {"model": SuggerimentiDaSegnareLetto}},
)
def books_to_mark_read(
    library: str = Depends(default_library_param),
    threshold: float = SOGLIA_COPERTURA,
    column: str = None,
    values: str = None,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    I libri che RISULTANO letti ma non sono ancora spuntati.

    Due sorgenti, dichiarate una per una nella risposta perche' valgono
    cose diverse:

    - `copertura`: quanto del libro e' stato attraversato, dedotto dalle
      sessioni di KOReader. E' una deduzione, e sbaglia per difetto (vedi
      SOGLIA_COPERTURA).
    - `colonna`: una colonna personalizzata che l'utente gia' compila a
      mano. Vale molto di piu' — e' gia' una decisione umana, presa una
      volta e mai importata. In una biblioteca reale se ne trovano tre
      (stato_lettura su 192 libri, data_inizio_lettura su 143,
      data_fine_lettura su 125), scritte negli anni prima che Kolibre
      esistesse.

    `column` e' l'etichetta della colonna (senza '#'); `values` restringe a
    certi valori separati da virgola, che serve per le enumerazioni — in
    "StatoLettura" il valore che interessa e' "letto", non "in lettura".
    Senza `values` basta che la colonna sia valorizzata, che e' il caso
    giusto per una data di fine lettura: se c'e' una data, il libro e'
    finito.

    Non scrive niente e non spunta niente: torna un elenco da confermare.
    La spunta passa dal solito POST /books/bulk-update, che e' gia' il modo
    con cui si scrive una colonna personalizzata su piu' libri.
    """
    valori_ammessi = None
    if values:
        valori_ammessi = {v.strip().casefold() for v in values.split(",") if v.strip()}

    try:
        lib = CalibreLibrary(config.library_path(library))
        libri = lib.list_books()
    except Exception:
        return {"candidates": [], "already_marked": 0}

    # I libri di QUESTA biblioteca, per id: copertura e rifiuti stanno sul
    # libro (`book_id`), e la biblioteca e' la sua.
    della_biblioteca = (
        db.query(LiveBook.id).join(models.LiveLibrary, models.LiveLibrary.id == LiveBook.library_id)
        .filter(models.LiveLibrary.folder_name == library))
    coperture = {
        r.book_id: r.coverage
        for r in db.query(models.BookReadingCoverage).filter(
            # "Questi libri li hai quasi finiti, vuoi spuntarli?" e' una
            # domanda rivolta a UNA persona: la copertura di qualcun altro
            # sullo stesso libro condiviso non la riguarda.
            models.BookReadingCoverage.user_id == current_user.id,
            models.BookReadingCoverage.book_id.in_(della_biblioteca),
            models.BookReadingCoverage.coverage >= threshold,
        ).all()
    }

    # I suggerimenti che questa persona ha gia' rifiutato. Senza, l'elenco non
    # si accorcia mai: si ricalcola a ogni apertura, quindi un libro che non si
    # vuole spuntare tornerebbe per sempre. Per utente, come la copertura:
    # «l'ho letto» e' di chi legge.
    rifiutati = {
        r.book_id
        for r in db.query(models.SuggerimentoRifiutato).filter(
            models.SuggerimentoRifiutato.user_id == current_user.id,
            models.SuggerimentoRifiutato.book_id.in_(della_biblioteca),
            models.SuggerimentoRifiutato.tipo == "da_segnare_letto",
        ).all()
    }

    chiave_colonna = f"#{column}" if column else None
    candidati = []
    gia_spuntati = 0
    # «Letto» di questa persona (6.9), non della biblioteca.
    letti = user_books.read_ids(db, current_user.id, [b["id"] for b in libri])

    for b in libri:
        if b["id"] in letti:
            gia_spuntati += 1
            continue
        # Un rifiuto non e' «questo libro e' spuntato»: non si conta fra i
        # gia' segnati, si tace e basta. Confonderli direbbe a chi guarda una
        # cosa falsa sul proprio conto dei libri letti.
        if b["id"] in rifiutati:
            continue

        motivi = []
        copertura = coperture.get(b["id"])
        if copertura is not None:
            motivi.append({"tipo": "copertura", "valore": round(copertura, 3)})

        if chiave_colonna:
            valore = b.get(chiave_colonna)
            # Una data, un numero o un testo: basta che ci sia qualcosa.
            # `False` e 0 NON contano come "valorizzato" — su una colonna
            # booleana "non letto" e' proprio la risposta contraria.
            if valore not in (None, "", False, 0):
                if valori_ammessi is None or str(valore).casefold() in valori_ammessi:
                    motivi.append({"tipo": "colonna", "colonna": column, "valore": str(valore)})

        if motivi:
            candidati.append({
                "id": b["id"],
                "title": b["title"],
                "author": b.get("author") or "Unknown Author",
                "reasons": motivi,
            })

    # Prima quelli che hanno una decisione umana alle spalle, poi i dedotti:
    # se la lista e' lunga, quelli piu' sicuri stanno in cima.
    candidati.sort(key=lambda c: (
        not any(m["tipo"] == "colonna" for m in c["reasons"]),
        c["title"].casefold(),
    ))
    return {"candidates": candidati, "already_marked": gia_spuntati}


# ── Doppioni ─────────────────────────────────────────────────────────────


@router.get(
    "/duplicates",
    responses={200: {"model": RicercaDoppioni}},
)
def doppioni_conservati(
    library: str = Depends(default_library_param),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    L'ultima ricerca di doppioni di QUESTA biblioteca, senza rifarla.

    Cercare costa: si leggono i file dal disco per calcolarne lo SHA-256.
    Qui si restituisce cio' che era stato trovato, con la data; per
    rifarla c'e' POST /duplicates/scan.

    Una biblioteca per volta, per scelta: lo stesso libro in due
    biblioteche diverse non e' un problema da segnalare — fra una
    personale e un magazzino la sovrapposizione e' il funzionamento
    normale.
    """
    dati = duplicates.leggi_scansione(db, library)
    if dati is None:
        return {"gruppi": [], "gruppi_totali": 0, "non_mostrati": 0,
                "calcolato_il": None, "mai_cercato": True}
    return {**dati, "mai_cercato": False}


@router.post(
    "/duplicates/scan",
    responses={200: {"model": RicercaDoppioni}},
)
def cerca_doppioni(
    library: str = Depends(biblioteca_scrivibile),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Rifa' la ricerca e la conserva. E' l'operazione cara."""
    return {**duplicates.cerca_e_conserva(db, library), "mai_cercato": False}


@router.post(
    "/duplicates/distinct",
    responses={200: {"model": DistintiRegistrati}},
)
def segna_distinti(
    payload: dict,
    library: str = Depends(biblioteca_scrivibile),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    "Questi non sono lo stesso libro." Body: {coppie: [{book_a, book_b}],
    chiave}, con gli id dei libri (`books.id`), che chi chiede deve poter
    modificare.

    La `chiave` del gruppo serve a toglierlo subito dal risultato
    conservato: senza, l'elenco resterebbe identico finche' non si rifa'
    la ricerca, e l'azione sembrerebbe non aver fatto niente.
    """
    coppie = payload.get("coppie") or []
    try:
        ids = {int(c[k]) for c in coppie for k in ("book_a", "book_b")}
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Every pair needs book_a and book_b")
    if ids:
        cartelle_dei_libri(db, current_user, ids, scrivere=True)
    quante = duplicates.dichiara_distinti(db, coppie)
    if payload.get("chiave"):
        duplicates.togli_gruppo(db, library, payload["chiave"])
    return {"status": "ok", "registrate": quante}


# ── Le coppie «sono diversi» ─────────────────────────────────────────────
#
# (30/11/2026, su richiesta.) «Sono diversi» toglie un gruppo dai
# doppioni e lo ricorda per sempre (models.DuplicatiDistinti): senza un posto
# dove rileggere quelle coppie, un «no» detto per sbaglio era definitivo e
# invisibile. Qui l'elenco e il modo di ritirarlo. La tabella non ha un
# proprietario: si vede una coppia se si possono leggere tutte e due le
# biblioteche, la si ritira se si possono modificare tutte e due — la stessa
# regola di chi la dichiara (/duplicates/distinct). Dal cambio dell'id la
# coppia e' di due libri (`book_a`, `book_b`), e la biblioteca di ognuno si
# ricava dal libro.


def _coppia_visibile(leggibili, cartelle: dict, riga: models.DuplicatiDistinti) -> bool:
    """`leggibili` e' quello di permessi.cartelle_leggibili: None = tutte;
    `cartelle` e' {id del libro: cartella}."""
    return leggibili is None or (cartelle.get(riga.book_a) in leggibili
                                 and cartelle.get(riga.book_b) in leggibili)


@router.get(
    "/duplicates/distinct",
    responses={200: {"model": DistinctPairList}},
)
def coppie_distinte(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Le coppie dichiarate «non sono lo stesso libro», con titolo, autore e
    biblioteca di tutti e due. Di tutte le biblioteche che chi chiede puo'
    leggere, non di una sola: una coppia vive in una biblioteca, ma la pagina
    serve a ritrovarla senza sapere dove sia.
    """
    leggibili = permessi.cartelle_leggibili(db, current_user)
    tutte = (db.query(models.DuplicatiDistinti)
             .order_by(models.DuplicatiDistinti.deciso_il.desc(), models.DuplicatiDistinti.id.desc()).all())
    cartelle = book_records.libraries_of(db, [i for r in tutte for i in (r.book_a, r.book_b)])
    righe = [r for r in tutte if _coppia_visibile(leggibili, cartelle, r)]
    nomi = {lib.folder_name: lib.name for lib in db.query(models.LiveLibrary).all()}
    biblioteche = {}

    def lato(libro: int) -> dict:
        cartella = cartelle.get(libro)
        titolo = autore = None
        try:
            lib = biblioteche.setdefault(cartella, CalibreLibrary(config.library_path(cartella)))
            dati = lib.get_book(libro)
            if dati:
                titolo = dati["title"]
                autore = lib.get_book_author(libro)
        except Exception:
            pass
        return {"library": cartella, "library_name": nomi.get(cartella, cartella),
                "book_id": libro, "title": titolo, "author": autore}

    coppie = [{
        "id": r.id,
        "a": lato(r.book_a),
        "b": lato(r.book_b),
        "deciso_il": quando(r.deciso_il),
    } for r in righe]
    return {"coppie": coppie, "totale": len(coppie)}


@router.post(
    "/duplicates/distinct/{pair_id}/undo",
    responses={200: {"model": DistintiAnnullati}},
)
def ritira_coppia_distinta(
    pair_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    «Non sono più diversi»: la coppia torna a poter essere proposta. Non
    rifà la ricerca dei doppioni (e' l'operazione cara): la coppia ricompare
    alla prossima. 404 se la coppia non c'e' o non si vede, 403 se si vede ma
    una delle due biblioteche non si puo' modificare.
    """
    riga = db.get(models.DuplicatiDistinti, pair_id)
    cartelle = book_records.libraries_of(db, [riga.book_a, riga.book_b]) if riga else {}
    if riga is None or not _coppia_visibile(permessi.cartelle_leggibili(db, current_user), cartelle, riga):
        raise HTTPException(status_code=404, detail="Pair not found")
    for cartella in sorted(set(cartelle.values())):
        biblioteca = db.query(models.LiveLibrary).filter(models.LiveLibrary.folder_name == cartella).first()
        if biblioteca is not None and not permessi.puo_modificare(db, current_user, biblioteca):
            raise HTTPException(status_code=403, detail=f"You cannot edit the '{biblioteca.name}' library.")
    chiave = riga.chiave
    db.delete(riga)
    db.commit()
    log_message("info", "duplicates", f"Distinct pair {chiave} withdrawn")
    return {"status": "ok", "tolte": 1}


@router.post(
    "/duplicates/merge",
    responses={200: {"model": DoppioniAccorpati}},
)
async def accorpa_doppioni(
    payload: dict,
    library: str = Depends(biblioteca_scrivibile),
    write_queue: CatalogWriter = Depends(get_write_queue),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Accorpa uno o piu' libri su quello da tenere.

    Body: {tenere: {id}, scartare: [{id}]}, con gli id dei libri
    (`books.id`); un `library` accanto all'id si ignora.

    Ogni accorpamento e' esplicito: il chiamante dice cosa tenere e cosa
    assorbire, e questo endpoint non ridecide niente. Le regole di
    sicurezza (mai un libro con note o sessioni) valgono per cio' che
    viene PROPOSTO; qui una persona ha gia' scelto, e se decide di
    accorpare un libro annotato e' una sua decisione — le note comunque
    non si perdono, migrano.
    """
    tenere = payload.get("tenere") or {}
    scartare = payload.get("scartare") or []
    if not tenere.get("id") or not scartare:
        raise HTTPException(status_code=400, detail="One book to keep and at least one to merge in are required")
    if any(not isinstance(s, dict) or s.get("id") is None for s in scartare):
        raise HTTPException(status_code=400, detail="Every book to merge needs its id")

    id_a = int(tenere["id"])
    da_scartare = [int(s["id"]) for s in scartare]

    # I libri arrivano dal BODY, non dal parametro `library` della rotta: il
    # cancello di scrittura sopra protegge quella, non questi. Senza questo
    # controllo bastava chiedere {"scartare":[{"id":42}]} con l'id di un
    # libro di un'altra biblioteca per farlo cancellare. Ogni libro deve
    # esserci, vedersi e potersi modificare.
    cartelle = book_records.libraries_of(db, [id_a, *da_scartare])
    cartelle_dei_libri(db, current_user, [id_a, *da_scartare], scrivere=True)

    async def cancella(id_da: int) -> None:
        await write_queue.submit("delete_book", {"book_id": id_da}, config.library_path(cartelle[id_da]))

    esito = await accorpa_e_togli(db, library, id_a, da_scartare, cancella)
    return {"status": "ok", "accorpati": len(esito["tolti"]), "note_migrate": esito["note_migrate"]}


async def accorpa_e_togli(db: Session, library: str, id_a: int, da_scartare: list, togli) -> dict:
    """
    Il corpo dell'accorpamento, comune alla rotta vecchia e a quella di v1
    (api/interventions_v1.py): per ogni libro da scartare sposta sul libro da
    tenere cio' che era attaccato (`duplicates.accorpa`), conferma, e poi lo
    toglie con `togli(book_id)`, una coroutine. La rotta vecchia lo cancella
    dal catalogo (la coda di scrittura, `delete_book`); quella di v1 lo
    mette nel cestino dei libri. I permessi li ha gia' guardati chi chiama.
    Torna `{"tolti": [id, ...], "note_migrate": n}`.
    """
    note_totali, tolti = 0, []
    for id_da in da_scartare:
        if id_da == id_a:
            continue
        # Prima si sposta cio' che era attaccato al libro, poi lo si toglie
        # dal catalogo: al contrario, release_book non troverebbe piu' il
        # libro da cui migrare.
        note_totali += duplicates.accorpa(db, id_a, id_da)["note_migrate"]
        # Si CONFERMA prima di chiedere la cancellazione al catalogo. Con il
        # catalogo in app.db (Kolibre 2.0) la coda scrive nello STESSO file della
        # sessione, da un'altra connessione: con le scritture di `accorpa` ancora
        # aperte, la cancellazione aspetterebbe il lucchetto tenuto da questa
        # richiesta, che aspetta lei («database is locked»). L'ordine resta
        # quello giusto: prima si sposta cio' che era attaccato al libro, poi lo
        # si toglie. Se la cancellazione poi fallisce, il libro resta col suo
        # doppione gia' accorpato: si vede, e si riprova.
        db.commit()
        await togli(id_da)
        tolti.append(id_da)
    db.commit()

    duplicates.togli_libri(db, library, tolti)
    author_stats_service.safe_mark_author_pages_dirty(db)
    log_message(
        "info", "duplicates",
        f"Merged {len(tolti)} books in book {id_a} ({note_totali} notes migrated)",
    )
    return {"tolti": tolti, "note_migrate": note_totali}


@router.post(
    "/duplicates/merge-identical",
    responses={200: {"model": IdenticiAccorpati}},
)
async def accorpa_identici(
    library: str = Depends(biblioteca_scrivibile),
    write_queue: CatalogWriter = Depends(get_write_queue),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Accorpa in un colpo TUTTI e SOLI i gruppi di file identici.

    Solo quelli: due file con lo stesso SHA-256 sono lo stesso file, e
    tenerne uno e' una constatazione, non un giudizio. Dove i file
    differiscono l'automatismo non entra — anche col punteggio piu' netto,
    perche' la prova che siano lo stesso libro e' una somiglianza di
    titolo, e un falso positivo li' dentro farebbe sparire un libro che non
    c'entra niente.

    Lavora sul risultato gia' conservato, non su una ricerca nuova: cosi'
    accorpa esattamente quello che l'utente ha visto sullo schermo.
    """
    async def cancella(book_id: int, cartella: str) -> None:
        await write_queue.submit("delete_book", {"book_id": book_id}, config.library_path(cartella))

    return await accorpa_identici_e_togli(db, library, cancella)


async def accorpa_identici_e_togli(db: Session, library: str, togli) -> dict:
    """
    Il corpo di `accorpa_identici`, comune alla rotta vecchia e a quella di
    v1: `togli(book_id, cartella)`, una coroutine, toglie ogni libro
    accorpato. La rotta vecchia lo cancella dal catalogo; quella di v1 lo
    mette nel cestino dei libri (30 giorni, D5). I permessi li ha gia'
    guardati chi chiama.
    """
    dati = duplicates.leggi_scansione(db, library)
    if not dati:
        return {"status": "ok", "accorpati": 0, "note_migrate": 0, "lasciati": 0}

    fatti, note_totali, saltati, tolti = 0, 0, 0, []
    for g in dati.get("gruppi", []):
        azioni = g.get("azioni") or {}
        if not azioni.get("automatico"):
            saltati += 1
            continue
        cartelle = book_records.libraries_of(db, [azioni["tenere"], *azioni["scartare"]])
        if azioni["tenere"] not in cartelle:
            # Il libro da tenere non c'e' piu': il gruppo si lascia a una
            # persona, come uno che non e' automatico.
            saltati += 1
            continue
        for book_id in azioni["scartare"]:
            if book_id not in cartelle:
                continue
            note_totali += duplicates.accorpa(db, azioni["tenere"], book_id)["note_migrate"]
            # Si CONFERMA prima di chiedere la cancellazione al catalogo. Con il
            # catalogo in app.db (Kolibre 2.0) la coda scrive nello STESSO file della
            # sessione, da un'altra connessione: con le scritture di `accorpa` ancora
            # aperte, la cancellazione aspetterebbe il lucchetto tenuto da questa
            # richiesta, che aspetta lei («database is locked»). L'ordine resta
            # quello giusto: prima si sposta cio' che era attaccato al libro, poi lo
            # si toglie. Se la cancellazione poi fallisce, il libro resta col suo
            # doppione gia' accorpato: si vede, e si riprova.
            db.commit()
            await togli(book_id, cartelle[book_id])
            tolti.append(book_id)
            fatti += 1
    db.commit()

    if fatti:
        duplicates.togli_libri(db, library, tolti)
        author_stats_service.safe_mark_author_pages_dirty(db)
    log_message("info", "duplicates", f"Merged {fatti} file identici, {saltati} groups left for a person to decide")
    return {"status": "ok", "accorpati": fatti, "note_migrate": note_totali, "lasciati": saltati}


# ── Righe di dispositivo senza libro ─────────────────────────────────────


@router.get(
    "/device-books-gone",
    responses={200: {"model": RigheSenzaLibro}},
)
def righe_di_libri_scomparsi(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    I libri che un lettore ha in carico, ma che in biblioteca non ci sono piu'.

    Non e' lo stesso difetto delle note vedove: quelle sono annotazioni
    rimaste senza libro, queste sono RIGHE DI CONSEGNA rimaste senza libro —
    il server crede ancora di avere quel libro su quel dispositivo, lo conta
    fra i suoi, e nessuno lo contraddice perche' il lettore non ha modo di
    sapere che in biblioteca e' stato cancellato.

    Perche' succede, e cosa NON si tocca: vedi services/libri_scomparsi.py,
    che e' anche il posto dove sta la regola di prudenza sulle biblioteche
    che non si riescono ad aprire.
    """
    righe = libri_scomparsi.righe_senza_libro(db, current_user)
    return {"righe": righe, "totale": len(righe)}


@router.post(
    "/device-books-gone/forget",
    responses={200: {"model": RigheDimenticate}},
)
def dimentica_righe_di_libri_scomparsi(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Toglie dal conto del server le righe indicate. Body: {ids: [...]}.

    Il file sul lettore non si tocca — e in un caso visto davvero toccarlo
    sarebbe un danno, perche' quel file e' la copia di un libro vivo
    riabbinata dal lettore stesso. Se invece il file e' una copia orfana,
    dimenticare la riga lo rende "non abbinato" e sara' «Inizializza
    libreria» a proporre cosa farne: una decisione in piu', non una in meno.
    """
    quante = libri_scomparsi.dimentica_righe(db, current_user, payload.get("ids") or [])
    log_message("info", "devices",
                f"Forgotten {quante} device rows whose book no longer exists")
    return {"status": "ok", "dimenticate": quante}


@router.post(
    "/device-books-gone/delete-on-device",
    responses={200: {"model": RimozioniAccodate}},
)
def cancella_dal_lettore_i_libri_scomparsi(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Fa togliere dal lettore il file di un libro che la biblioteca non ha piu'.
    Body: {ids: [...]}.

    E' la strada normale, non quella eccezionale: un libro cancellato dalla
    biblioteca non ha valore sul dispositivo. La riga va in attesa di
    rimozione e il lettore la esegue alla sincronizzazione successiva, con la
    conferma che la sua politica prevede; quando conferma, la riga sparisce
    da se'.

    Le righe il cui file e' la copia di un libro ancora in biblioteca si
    rifiutano, e la risposta dice quante e quali: la' l'unica cosa che si puo'
    fare e' dimenticare la riga (vedi services/libri_scomparsi.py).
    """
    esito = libri_scomparsi.fai_cancellare_dal_lettore(
        db, current_user, payload.get("ids") or [])
    log_message("info", "devices",
                f"Queued {esito['in_coda']} removals of books no longer in the library"
                + (f", {esito['rifiutate']} refused because the file belongs to a live book"
                   if esito["rifiutate"] else "")
                + (f", {esito['rifiutate_politica']} on readers that do not accept removals"
                   if esito["rifiutate_politica"] else ""))
    return {"status": "ok", **esito}


# ── Il legame coi lettori: un controllo che si chiede ─────────────────────
#
# Perche' non e' un conteggio come le altre voci di questa pagina. Verificare
# un'impronta vuol dire aprire il file e ricamparlo: 8217 file in 24 secondi,
# misurati sull'impianto vero. Le altre voci di Interventi si contano a ogni
# apertura della pagina; questa no — sarebbero 24 secondi di lettura disco per
# aprire una pagina, e inutili, perche' il risultato non cambia da solo fra
# un'apertura e l'altra.
#
# Quindi: un controllo che si lancia, il suo avanzamento, e un risultato che
# resta (in memoria del server, come gli altri giri lunghi — vedi il modulo).
# E ogni riparazione passa per una conferma: deciso il 04/11/2026,
# «la metterei in interventi e chiede sempre».


@router.get(
    "/reserved-library-folders",
    responses={200: {"model": list[BibliotecaConNomeRiservato]}},
)
def biblioteche_con_nome_riservato(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Le biblioteche la cui cartella e' un nome riservato del sito (D10, piano
    8.6): succede quando una versione nuova aggiunge una pagina col nome di
    una biblioteca che c'era gia'. All'avvio il server lo scrive anche nel
    registro. Si risolve rinominando la cartella della biblioteca.
    """
    righe = link_condivisibile.biblioteche_con_nome_riservato(db)
    visibili = {b.folder_name for b in permessi.biblioteche_visibili(db, current_user)}
    return [r for r in righe if r["folder_name"] in visibili]


@router.get(
    "/device-link",
    responses={200: {"model": StatoDelLegame}},
)
def stato_del_legame_coi_lettori(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Com'e' andato l'ultimo controllo, o a che punto e' quello in corso.
    Chi non e' amministratore ne vede le sole voci delle sue biblioteche e
    dei suoi lettori (salute_dei_lettori.per_chi)."""
    return salute_dei_lettori.per_chi(db, current_user, salute_dei_lettori.stato())


@router.post(
    "/device-link/check",
    responses={200: {"model": ControlloAvviato}},
)
def avvia_il_controllo_del_legame(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Avvia il controllo su tutte le biblioteche.

    Risponde `avviato: false` se ce n'e' gia' uno in corso, invece di
    accodarne un secondo: la guardia sta nel servizio, cosi' due schede del
    browser aperte sulla stessa pagina non possono far partire due giri sugli
    stessi file. Il controllo e' un lavoro della coda
    (`interventions.check_device_health`).
    """
    nomi = [l.folder_name for l in db.query(models.LiveLibrary).all()]
    avviato = salute_dei_lettori.avvia(nomi, user_id=current_user.id)
    if avviato:
        log_message("info", "devices",
                    f"Reader-link check started on {len(nomi)} libraries")
    return {"avviato": avviato, "stato": salute_dei_lettori.per_chi(db, current_user, salute_dei_lettori.stato())}


def _esigi_voci_scrivibili(db: Session, utente: models.User, voci: list) -> None:
    """
    Le voci della salute dei lettori toccano le impronte dei libri di una
    biblioteca: rifarle o dimenticarle chiede di poter modificare la
    biblioteca di ogni voce (403 se anche una sola non si puo'). Fino
    all'11/12/2026 bastava essere entrati. L'amministratore e il fondatore
    possono su tutte; una voce il cui libro non e' in nessuna biblioteca
    viva e' solo per loro.
    """
    if utente.is_admin or utente.is_founder:
        return
    ids = []
    for v in voci or []:
        try:
            ids.append(int(v.get("book_id")))
        except (TypeError, ValueError, AttributeError):
            continue
    cartelle = book_records.libraries_of(db, ids, anche_nel_cestino=True)
    righe = {r.folder_name: r for r in db.query(models.LiveLibrary).all()}
    for i in ids:
        riga = righe.get(cartelle.get(i))
        if riga is None or not permessi.puo_modificare(db, utente, riga):
            raise HTTPException(status_code=403,
                                detail="You cannot change the fingerprints of a library you cannot edit.")


@router.post(
    "/device-link/recompute",
    responses={200: {"model": ImpronteRifatte}},
)
def rifai_le_impronte(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Rifa' le impronte indicate. Body: {voci: [...]}, nella forma di
    services/salute_dei_lettori.ricalcola.

    E' la riparazione sicura: riscrive soltanto il server, e la vecchia
    impronta viene archiviata invece di buttata — cosi' un lettore che aveva
    scaricato la copia precedente continua a riconoscersi. Non tocca niente
    su nessun dispositivo.
    """
    _esigi_voci_scrivibili(db, current_user, payload.get("voci") or [])
    esito = salute_dei_lettori.ricalcola(db, payload.get("voci") or [])
    return {"status": "ok", **esito}


@router.post(
    "/device-link/forget-missing",
    responses={200: {"model": RigheSenzaFileDimenticate}},
)
def dimentica_le_righe_senza_file(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Toglie le righe che parlano di un file che non c'e' piu'.
    Body: {voci: [...]}, nella forma di
    services/salute_dei_lettori.dimentica_righe_senza_file.

    Innocue per il riconoscimento, ma gonfiano il conto e nascondono i casi
    veri. Una riga il cui file e' RICOMPARSO non si cancella, e la risposta lo
    dice: succede con una biblioteca su un disco esterno ricollegato.
    """
    _esigi_voci_scrivibili(db, current_user, payload.get("voci") or [])
    esito = salute_dei_lettori.dimentica_righe_senza_file(db, payload.get("voci") or [])
    log_message("info", "devices",
                f"Removed {esito['tolte']} fingerprint rows with no file"
                + (f", {esito['tornate']} left alone because the file came back"
                   if esito["tornate"] else ""))
    return {"status": "ok", **esito}


def _id_del_libro_suggerito(payload: dict) -> int:
    """`payload["book_id"]` come numero, o un 400."""
    valore = (payload or {}).get("book_id")
    if valore is None or isinstance(valore, bool):
        raise HTTPException(status_code=400, detail="book_id is required")
    try:
        return int(valore)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="book_id must be a number")


@router.post(
    "/books-to-mark-read/reject",
    responses={200: {"model": Esito}},
)
def rifiuta_suggerimento_da_segnare_letto(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    «Questo libro non suggerirmelo piu'.» Body: {book_id} (`books.id`, un
    libro che chi chiede vede).

    Serve perche' quell'elenco non e' una lista salvata: si ricalcola a ogni
    apertura della pagina da quanto del libro risulta attraversato, quindi un
    suggerimento che non si vuole torna per sempre. E i falsi positivi sono
    comuni e legittimi — un saggio di cui si leggono tre capitoli su dieci puo'
    superare la soglia senza essere stato letto.

    Non spunta il libro come letto, che e' un'altra cosa e sarebbe falsa: lo
    toglie solo dai suggerimenti di chi lo chiede. Idempotente — chiederlo due
    volte non raddoppia niente.
    """
    book_id = _id_del_libro(payload)
    esigi_libro_leggibile(db, current_user, book_id)

    esistente = db.query(models.SuggerimentoRifiutato).filter(
        models.SuggerimentoRifiutato.user_id == current_user.id,
        models.SuggerimentoRifiutato.book_id == book_id,
        models.SuggerimentoRifiutato.tipo == "da_segnare_letto",
    ).first()
    if not esistente:
        db.add(models.SuggerimentoRifiutato(
            user_id=current_user.id, book_id=book_id, tipo="da_segnare_letto",
        ))
        db.commit()
    return {"status": "ok"}


@router.post(
    "/books-to-mark-read/unreject",
    responses={200: {"model": SuggerimentoRipreso}},
)
def riprendi_suggerimento_da_segnare_letto(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Disfa il rifiuto: il libro torna fra i suggerimenti, se la sua copertura
    lo merita ancora. Body: {book_id}.

    Esiste per la stessa accortezza dei doppioni, dove «non sono lo stesso
    libro» si puo' disfare: un «no» detto per sbaglio non deve essere
    definitivo, e senza questo lo sarebbe — la riga non e' raggiungibile da
    nessun'altra parte dell'interfaccia.
    """
    book_id = _id_del_libro(payload)

    quante = db.query(models.SuggerimentoRifiutato).filter(
        models.SuggerimentoRifiutato.user_id == current_user.id,
        models.SuggerimentoRifiutato.book_id == book_id,
        models.SuggerimentoRifiutato.tipo == "da_segnare_letto",
    ).delete(synchronize_session=False)
    db.commit()
    return {"status": "ok", "ripresi": quante}


# ── Conflitti fra i file del server e le copie sui lettori ───────────────
#
# (30/11/2026, piano «metadati nel file EPUB», fase 4.) Quando il server
# riscrive un EPUB, le copie gia' consegnate ai lettori restano quelle di
# prima: ogni copia diversa dal file del server e' un conflitto, registrato
# in services/device_conflicts.py (il perche' e le regole stanno li').
# Qui: l'elenco per la pagina Interventi, le decisioni (per conflitto e per
# libro su tutti i lettori), e il controllo a mano. (Fino a F3 anche
# «sovrascrivi tutto quello che si puo'»: tolto con «un'impronta sola».) Ognuno vede e decide solo i conflitti dei SUOI
# lettori, come per le altre rotte dei dispositivi.


def _id_del_libro(payload: dict) -> int:
    """Il `book_id` del corpo (`books.id`); 400 se manca o non e' un numero."""
    try:
        return int(payload["book_id"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="book_id is required")


def _my_device_ids(db: Session, user: models.User) -> list:
    return [d for (d,) in db.query(models.Device.id).filter(models.Device.user_id == user.id).all()]


def _decide_many(db: Session, conflicts, action: str) -> dict:
    applied, refused = 0, []
    for conflict in conflicts:
        try:
            device_conflicts.decide(db, conflict, action)
            applied += 1
        except device_conflicts.DecisionRefused as exc:
            refused.append({"conflict_id": conflict.id, "reason": str(exc)})
    db.commit()
    if applied:
        log_message("info", "devices", f"Device conflicts: '{action}' decided on {applied} copies")
    return {"status": "ok", "applied": applied, "refused": refused}


@router.get(
    "/device-conflicts",
    responses={200: {"model": DeviceConflictList}},
)
def device_conflicts_list(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    I conflitti aperti dei lettori di chi chiede: per ognuno il lettore, il
    libro, se e' cambiato solo l'OPF o anche il testo (`text`), la
    decisione presa (o nessuna), quanto e quando quel lettore ha letto il
    libro e quante note ci ha preso. Sono i numeri che servono a decidere:
    una copia con molte note non si toglie a cuor leggero.
    """
    conflicts = device_conflicts.open_conflicts_for_devices(db, _my_device_ids(db, current_user))
    devices = {d.id: d for d in db.query(models.Device).filter(
        models.Device.id.in_({c.device_id for c in conflicts})).all()} if conflicts else {}
    # (D5, cambio dell'id) Il libro e' `book_id`; la biblioteca solo
    # informazione. `kind` dice se e' un conflitto «di nome» (un cambio di
    # nome che il lettore non ha fatto, services/device_conflicts.py).
    libraries = {}
    cartelle = book_records.libraries_of(db, [c.book_id for c in conflicts])
    rows = []
    for c in conflicts:
        device = devices.get(c.device_id)
        cartella = cartelle.get(c.book_id)
        title = author = None
        cartella = cartelle.get(c.book_id)
        try:
            lib = libraries.setdefault(cartella, CalibreLibrary(config.library_path(cartella)))
            book = lib.get_book(c.book_id)
            title = book["title"] if book else None
            author = lib.get_book_author(c.book_id)
        except Exception:
            pass
        seconds, last = db.query(
            func.coalesce(func.sum(models.ReadingSession.duration), 0),
            func.max(models.ReadingSession.start_time),
        ).filter(
            models.ReadingSession.device_id == c.device_id,
            models.ReadingSession.book_id == c.book_id,
        ).one()
        notes = db.query(func.count(models.Highlight.id)).filter(
            models.Highlight.device_id == c.device_id,
            models.Highlight.book_id == c.book_id,
            models.Highlight.deleted_at.is_(None),
        ).scalar()
        book_row = db.get(models.DeviceBook, c.device_book_id)
        rows.append({
            "id": c.id,
            "device_id": c.device_id,
            "device_name": device.name if device else "",
            "device_book_id": c.device_book_id,
            "device_book_status": book_row.status if book_row else None,
            "kind": "name" if device_conflicts.name_mismatch(db, book_row) else "file",
            "book_id": c.book_id,
            "library": cartella,
            "format": c.format,
            "title": title,
            "author": author,
            "text": c.text,
            "decision": c.decision,
            "decided_at": quando(c.decided_at),
            "proposed_actions": device_conflicts.proposed_actions(db, c, device),
            "reading_seconds": int(seconds or 0),
            "last_read_at": quando(last),
            "notes_count": int(notes or 0),
            "opened_at": quando(c.opened_at),
            "delivered_hash": c.delivered_hash,
            "server_hash": c.server_hash,
        })
    return {"conflicts": rows, "total": len(rows)}


@router.post(
    "/device-conflicts/{conflict_id}/decide",
    responses={200: {"model": DeviceConflictDecisions}},
)
def device_conflict_decide(
    conflict_id: int,
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Decide un conflitto. Body: {action: "retry_rename" | "remove" |
    "remove_and_resend"}. «Riprova il cambio di nome» (`retry_rename`, D10)
    vale per un conflitto «di nome»: la copia torna in `pending_move` e il
    conflitto si chiude. Una decisione che non si puo' prendere (azione
    sconosciuta, conflitto non «di nome», lettore che non accetta
    rimozioni) e' un 409 col motivo.
    """
    conflict = db.query(models.DeviceConflict).filter(
        models.DeviceConflict.id == conflict_id,
        models.DeviceConflict.device_id.in_(_my_device_ids(db, current_user)),
    ).first()
    if conflict is None:
        raise HTTPException(status_code=404, detail="Conflict not found")
    try:
        device_conflicts.decide(db, conflict, payload.get("action"))
    except device_conflicts.DecisionRefused as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc))
    db.commit()
    log_message("info", "devices",
                f"Device conflict {conflict.id}: '{conflict.decision}' decided")
    return {"status": "ok", "applied": 1, "refused": []}


@router.post(
    "/device-conflicts/decide-book",
    responses={200: {"model": DeviceConflictDecisions}},
)
def device_conflicts_decide_book(
    payload: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    La stessa decisione su un libro, su tutti i lettori di chi chiede.
    Body: {book_id, format? (difetto EPUB), action} (dalla 2.0 il libro e'
    il suo id, senza `library`). Le copie su cui non si puo' tornano in
    `refused`, col motivo.
    """
    action = payload.get("action")
    if action not in device_conflicts.DECISIONS:
        raise HTTPException(status_code=400, detail=f"Unknown action '{action}'")
    book_id = _id_del_libro(payload)
    conflicts = [c for c in device_conflicts.open_conflicts_for_devices(db, _my_device_ids(db, current_user))
                 if c.book_id == book_id
                 and c.format == (payload.get("format") or "EPUB").upper()]
    if not conflicts:
        raise HTTPException(status_code=404, detail="No open conflict for this book")
    return _decide_many(db, conflicts, action)


@router.post(
    "/device-conflicts/check",
    responses={200: {"model": DeviceConflictCheck}},
)
def device_conflicts_check_now(
    current_user: models.User = Depends(auth.get_current_active_admin),
    db: Session = Depends(database.get_db),
):
    """
    Il controllo di tutti i conflitti, subito (di solito gira ogni giorno
    col giro delle statistiche). Solo per chi amministra: guarda i lettori
    di tutti.
    """
    result = device_conflicts.check_all(db)
    log_message("info", "devices",
                f"Device conflicts checked: {result['checked']} books, {result['opened']} new, "
                f"{result['open']} open")
    return {"status": "ok", **result}
