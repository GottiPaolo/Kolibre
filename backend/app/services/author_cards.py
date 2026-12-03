"""
Le schede degli autori (Wikipedia e Wikidata), trovate attraverso l'autore
del catalogo.

**Da zero.** Kolibre tiene per ogni autore una scheda (`author_metadata`,
con le biografie nelle altre lingue in `author_bios` e la foto in
DATA_DIR/authors). Fino alla 1.7 la scheda era legata a un NOME scritto e
si cercava per nome esatto. Nella 2.0 gli autori sono una tabella globale
del catalogo (`authors`: una persona, una riga, nome unico senza badare
alle maiuscole), e la scheda punta a `authors.id` (blocco C4 di F3).

Fuori, pero', le rotte parlano ancora per nome (`/api/kolibre/authors/
{nome}`, gli indirizzi delle foto): cambiarle e' lavoro dei bordi (F4).
Questo modulo e' il punto solo in cui un nome diventa un autore: lo si
cerca nel catalogo SENZA badare alle maiuscole (la colonna `authors.name`
e' NOCASE, quindi l'uguaglianza in SQL lo fa da se'), e da li' si va per
id. Cosi' «dante alighieri» nell'indirizzo trova la scheda di «Dante
Alighieri».

Qui stanno anche le regole che valgono quando due righe dello stesso autore
si incontrano (la migrazione delle schede e la rinomina della porta del
catalogo): **la scheda e' della persona.** Se per la stessa persona nasce
una riga nuova (S6: rinomina in una biblioteca sola) la scheda si copia; se
due righe si uniscono ne resta una, la piu' completa, che PRENDE DALL'ALTRA
i campi che le mancano (foto compresa) e le biografie nelle lingue che non
ha (C4a, `take_missing`: la regola sta li' e solo li').

E qui sta il viaggio delle schede nel file del catalogo di una biblioteca
eliminata (C4b, `cards_only_in_library` e `merge_into`).
"""

import os
import shutil
from typing import Optional

from .. import config, models

Author = models.CATALOG_MODELS.Author


class AuthorNotFound(LookupError):
    """Il nome non e' di nessun autore del catalogo."""


# I campi che contano per dire quanto e' completa una scheda: quelli che una
# persona legge. Gli esiti dei tentativi (scrape_status, date) no: dicono
# come e' andata la ricerca, non che cosa si sa dell'autore.
CAMPI_DELLA_SCHEDA = (
    "bio_it", "bio_en", "wikipedia_url_it", "wikipedia_url_en", "image_cached",
    "wikidata_qid", "gender", "nationality", "birth_date", "death_date", "occupations",
)


# ── Per nome, nelle rotte e nei servizi (sessione di SQLAlchemy) ─────────

def find_author(db, name: str) -> Optional["Author"]:
    """L'autore del catalogo con quel nome, senza badare alle maiuscole."""
    name = (name or "").strip()
    if not name:
        return None
    return db.query(Author).filter(Author.name == name).first()


def card_of(db, name: str) -> Optional[models.AuthorMetadata]:
    """La scheda dell'autore con quel nome (maiuscole libere), o None."""
    autore = find_author(db, name)
    if autore is None:
        return None
    return db.query(models.AuthorMetadata).filter(models.AuthorMetadata.author_id == autore.id).first()


def card_for_writing(db, name: str) -> models.AuthorMetadata:
    """
    La scheda dell'autore con quel nome, creata vuota se non c'e' ancora
    (aggiunta alla sessione, non confermata). Solleva AuthorNotFound se il
    nome non e' di nessun autore: una scheda senza autore non puo' piu'
    esistere (nella 1.x si poteva scrivere la scheda di qualunque nome).
    """
    autore = find_author(db, name)
    if autore is None:
        raise AuthorNotFound(name)
    riga = db.query(models.AuthorMetadata).filter(models.AuthorMetadata.author_id == autore.id).first()
    if riga is None:
        riga = models.AuthorMetadata(author_id=autore.id)
        riga.author = autore
        db.add(riga)
    return riga


def cards_by_name(db, names=None) -> dict:
    """
    Nome dell'autore (come e' scritto nel catalogo) → scheda, in una query
    sola. Con `names` solo quegli autori (il confronto e' senza maiuscole,
    le chiavi sono comunque la grafia del catalogo).
    """
    q = db.query(models.AuthorMetadata).join(Author, Author.id == models.AuthorMetadata.author_id)
    if names is not None:
        names = list(names)
        if not names:
            return {}
        q = q.filter(Author.name.in_(names))
    return {riga.author.name: riga for riga in q.all()}


def ids_by_name(db) -> dict:
    """Nome dell'autore (come e' scritto nel catalogo) → `authors.id`, per
    tutti gli autori, in una query sola."""
    return {name: author_id for author_id, name in db.query(Author.id, Author.name).all()}


# ── Quanto e' completa una scheda ────────────────────────────────────────

def completeness(campi: dict, bios: int = 0) -> int:
    """Quanti campi pieni (piu' le biografie nelle altre lingue)."""
    return sum(1 for c in CAMPI_DELLA_SCHEDA if campi.get(c)) + bios


# ── La regola della fusione (C4a) ────────────────────────────────────────
#
# Quando due schede della stessa persona diventano una (la migrazione 25 con
# due grafie della 1.x sullo stesso autore; l'unione di due righe nella
# porta e nella pagina delle entita'; il ripristino di una biblioteca la cui
# scheda trova l'autore che ne ha gia' una), quale resta lo decide la
# completezza. Fino al 02/12 l'altra si perdeva intera: sulla copia vera un
# caso su 52 teneva la scheda senza la foto che l'altra aveva. Ora quella
# che resta prende dall'altra quello che le manca. Tutti i casi passano da
# qui, cosi' la regola e' una.

def take_missing(kept: dict, kept_bios, other: dict, other_bios) -> tuple:
    """
    Che cosa la scheda tenuta (`kept`, con le sue biografie `kept_bios`)
    prende dall'altra: (campi, biografie).

    - i campi: quelli di CAMPI_DELLA_SCHEDA vuoti nella tenuta e pieni
      nell'altra. La foto solo se il suo file c'e' su disco: un nome che
      non porta a niente non vale piu' del vuoto (e la scheda tenuta, senza
      foto, si fa riprovare dalla ricerca);
    - le biografie (dizionari con lang, bio, wikipedia_url, fetched_at):
      quelle piene dell'altra nelle lingue in cui la tenuta non ne ha una
      piena.

    Non scrive niente: applicare e' di chi chiama (sqlite3, SQLAlchemy o la
    migrazione, ciascuno col suo modo).
    """
    campi = {}
    for c in CAMPI_DELLA_SCHEDA:
        if kept.get(c) or not other.get(c):
            continue
        if c == "image_cached" and not os.path.isfile(os.path.join(config.AUTHORS_DIR, other[c])):
            continue
        campi[c] = other[c]
    piene = {b["lang"] for b in kept_bios if b.get("bio")}
    bios = []
    for b in other_bios:
        if b.get("bio") and b["lang"] not in piene:
            bios.append({k: b.get(k) for k in _CAMPI_BIO})
            piene.add(b["lang"])
    return campi, bios


_CAMPI_BIO = ("lang", "bio", "wikipedia_url", "fetched_at")


# ── Quando due righe dello stesso autore si incontrano (connessione sqlite3) ─
#
# Le usa la porta del catalogo (catalog/door_entities.py, `_rinomina_autore`)
# dentro la sua transazione, sulla sua connessione sqlite3: la scheda si
# sposta insieme ai libri, o non si sposta niente.

def copy_card(conn, from_author: int, to_author: int) -> bool:
    """
    Copia la scheda di `from_author` su `to_author`, che non ne ha una: e' la
    stessa persona con una riga in piu' (S6). Si copiano anche le biografie
    nelle altre lingue e la foto, in un file suo: eliminare la foto da una
    delle due schede non deve toglierla all'altra. Restituisce se ha copiato.
    """
    if conn.execute("SELECT 1 FROM author_metadata WHERE author_id = ?", (to_author,)).fetchone():
        return False
    sorgente = conn.execute("SELECT * FROM author_metadata WHERE author_id = ?", (from_author,)).fetchone()
    if sorgente is None:
        return False
    colonne = [d[0] for d in conn.execute("SELECT * FROM author_metadata LIMIT 0").description]
    valori = dict(zip(colonne, tuple(sorgente)))
    vecchio_id = valori.pop("id")
    valori["author_id"] = to_author
    valori["image_cached"] = _copy_photo(valori.get("image_cached"), to_author)
    nomi = list(valori)
    nuovo_id = conn.execute(
        f"INSERT INTO author_metadata ({', '.join(nomi)}) VALUES ({', '.join('?' * len(nomi))})",
        [valori[n] for n in nomi]).lastrowid
    conn.execute(
        "INSERT INTO author_bios (author_metadata_id, lang, bio, wikipedia_url, fetched_at) "
        "SELECT ?, lang, bio, wikipedia_url, fetched_at FROM author_bios WHERE author_metadata_id = ?",
        (nuovo_id, vecchio_id))
    return True


def merge_cards(conn, from_author: int, to_author: int) -> str:
    """
    `from_author` si unisce a `to_author` e sta per sparire: delle due
    schede ne resta una, sull'autore che resta. Se `to_author` non ne ha,
    gli passa quella di `from_author`; se le hanno entrambi, resta la piu'
    completa (a pari merito quella di `to_author`, che e' la riga che
    sopravvive), e prende dall'altra quello che le manca (`take_missing`,
    `merge_into`). La foto della scheda scartata resta su disco (un file non
    si cancella per una scelta fra due schede): se la tenuta non ne aveva,
    ora indica quel file. Restituisce che cosa ha fatto: «none», «moved»,
    «kept» o «replaced».
    """
    da = full_card(conn, from_author)
    if da is None:
        return "none"
    if not conn.execute("SELECT 1 FROM author_metadata WHERE author_id = ?", (to_author,)).fetchone():
        conn.execute("UPDATE author_metadata SET author_id = ? WHERE id = ?", (to_author, da["id"]))
        return "moved"
    # La scheda di `from_author` esce dalla tabella e rientra come scheda
    # «che arriva» su `to_author`: lo stesso caso del ripristino.
    conn.execute("DELETE FROM author_bios WHERE author_metadata_id = ?", (da["id"],))
    conn.execute("DELETE FROM author_metadata WHERE id = ?", (da["id"],))
    return merge_into(conn, to_author, da, da["bios"])


def full_card(conn, author_id: int) -> Optional[dict]:
    """
    La scheda di un autore con TUTTE le sue colonne (id compreso) e le sue
    biografie in `bios`, o None.
    """
    cur = conn.execute("SELECT * FROM author_metadata WHERE author_id = ?", (author_id,))
    riga = cur.fetchone()
    if riga is None:
        return None
    scheda = dict(zip([d[0] for d in cur.description], tuple(riga)))
    scheda["bios"] = _bios_of(conn, scheda["id"])
    return scheda


def _bios_of(conn, card_id: int) -> list:
    return [dict(zip(_CAMPI_BIO, tuple(r))) for r in conn.execute(
        "SELECT " + ", ".join(_CAMPI_BIO) + " FROM author_bios WHERE author_metadata_id = ? ORDER BY id",
        (card_id,))]


def merge_into(conn, author_id: int, card: dict, bios: list) -> str:
    """
    Una scheda che arriva (`card`, dizionario con le colonne di
    author_metadata; `id`, `author_id` e `bios` si ignorano) va sull'autore
    `author_id`. Se l'autore non ne ha, la si scrive com'e' («restored»). Se
    ne ha gia' una, sono due schede della stessa persona: resta la piu'
    completa (a pari merito quella che c'era, «kept»; altrimenti quella che
    arriva prende il posto, «replaced», nella stessa riga), e prende
    dall'altra quello che le manca (`take_missing`).
    """
    colonne = [d[0] for d in conn.execute("SELECT * FROM author_metadata LIMIT 0").description]
    # Solo le colonne che la scheda porta davvero: una che manca (un file
    # del catalogo scritto prima che la colonna nascesse) prende il default
    # della tabella invece di un NULL che una NOT NULL rifiuterebbe.
    arriva = {c: card[c] for c in colonne if c in card and c not in ("id", "author_id")}
    attuale = full_card(conn, author_id)
    if attuale is None:
        nomi = ["author_id", *arriva]
        nuovo = conn.execute(
            f"INSERT INTO author_metadata ({', '.join(nomi)}) VALUES ({', '.join('?' * len(nomi))})",
            [author_id, *arriva.values()]).lastrowid
        _write_bios(conn, nuovo, bios)
        return "restored"
    if completeness(attuale, _piene(attuale["bios"])) >= completeness(arriva, _piene(bios)):
        campi, prese = take_missing(attuale, attuale["bios"], arriva, bios)
        esito = "kept"
    else:
        campi, prese = take_missing(arriva, bios, attuale, attuale["bios"])
        campi = {**arriva, **campi}
        prese = [*bios, *prese]
        conn.execute("DELETE FROM author_bios WHERE author_metadata_id = ?", (attuale["id"],))
        esito = "replaced"
    if campi:
        conn.execute(
            f"UPDATE author_metadata SET {', '.join(f'{c} = ?' for c in campi)} WHERE id = ?",
            [*campi.values(), attuale["id"]])
    _write_bios(conn, attuale["id"], prese)
    return esito


def _write_bios(conn, card_id: int, bios: list) -> None:
    """Le biografie sulla scheda; una lingua che c'e' gia' si sovrascrive."""
    for b in bios:
        conn.execute(
            "INSERT INTO author_bios (author_metadata_id, lang, bio, wikipedia_url, fetched_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (author_metadata_id, lang) DO UPDATE SET "
            "bio = excluded.bio, wikipedia_url = excluded.wikipedia_url, fetched_at = excluded.fetched_at",
            (card_id, *(b.get(k) for k in _CAMPI_BIO)))


def _piene(bios) -> int:
    return sum(1 for b in bios if b.get("bio"))


# ── Le schede nel file del catalogo di una biblioteca eliminata (C4b) ────
#
# Eliminata una biblioteca, gli autori che avevano libri solo li' se ne
# vanno dal catalogo, e la loro scheda con loro (CASCADE). Il file del
# catalogo (catalog/library_snapshot.py) le porta con se', e il ripristino
# le rimette sull'autore ricreato. Le foto restano su disco (nessuno le
# cancella all'eliminazione), quindi la scheda ripristinata le ritrova.

def cards_only_in_library(conn, lib_id: int) -> list:
    """
    Le schede (con le biografie) degli autori che hanno libri SOLO nella
    biblioteca `lib_id`: {"author": nome, "card": colonne, "bios": [...]}.
    Quelle degli autori con libri anche altrove restano vive e non servono.
    """
    autori = conn.execute(
        "SELECT a.id, a.name FROM authors a WHERE EXISTS ("
        "  SELECT 1 FROM book_authors ba JOIN books b ON b.id = ba.book_id"  # anche-nel-cestino: la scheda segue i libri della biblioteca eliminata, anche nel cestino
        "  WHERE ba.author_id = a.id AND b.library_id = ?) "
        "AND NOT EXISTS ("
        "  SELECT 1 FROM book_authors ba JOIN books b ON b.id = ba.book_id"  # anche-nel-cestino: la scheda segue i libri della biblioteca eliminata, anche nel cestino
        "  WHERE ba.author_id = a.id AND b.library_id != ?) ORDER BY a.id",
        (lib_id, lib_id)).fetchall()
    schede = []
    for author_id, nome in (tuple(r) for r in autori):
        scheda = full_card(conn, author_id)
        if scheda is None:
            continue
        bios = scheda.pop("bios")
        for c in ("id", "author_id"):
            scheda.pop(c)
        schede.append({"author": nome, "card": scheda, "bios": bios})
    return schede


def restore_cards(conn, cards: list) -> dict:
    """
    Le schede salvate da `cards_only_in_library` tornano sui loro autori,
    cercati per nome senza badare alle maiuscole (come fa l'importatore).
    Un autore che non c'e' (non dovrebbe succedere: i libri appena
    reimportati lo hanno ricreato) si conta e la scheda non si scrive.
    """
    esito = {"restored": 0, "kept": 0, "replaced": 0, "without_author": 0}
    for voce in cards:
        riga = conn.execute("SELECT id FROM authors WHERE name = ?", (voce["author"],)).fetchone()
        if riga is None:
            esito["without_author"] += 1
            continue
        esito[merge_into(conn, tuple(riga)[0], voce["card"], voce["bios"])] += 1
    return esito


def _copy_photo(nome: Optional[str], author_id: int) -> Optional[str]:
    """La foto, in un file nuovo per la scheda copiata; None se il file non c'e'."""
    if not nome:
        return None
    sorgente = os.path.join(config.AUTHORS_DIR, nome)
    if not os.path.isfile(sorgente):
        return None
    nuovo = f"author-{author_id}{os.path.splitext(nome)[1] or '.jpg'}"
    os.makedirs(config.AUTHORS_DIR, exist_ok=True)
    shutil.copyfile(sorgente, os.path.join(config.AUTHORS_DIR, nuovo))
    return nuovo


# ── L'unione dalla pagina delle entita' (api/entities.py, unisci_entita) ──
#
# Li' l'unione di due grafie passa riscrivendo l'autore su ogni libro: la
# porta, quando un autore resta senza libri, lo elimina, e la sua scheda se
# ne va con lui (CASCADE) PRIMA che si sappia dove doveva andare. Per questo
# le schede delle grafie da unire si fotografano prima e si sistemano dopo.

def snapshot_cards(db, names) -> list:
    """Le schede degli autori `names`, copiate in memoria prima dell'unione."""
    fotografie = []
    for name in names:
        riga = card_of(db, name)
        if riga is None:
            continue
        colonne = [c.name for c in models.AuthorMetadata.__table__.columns if c.name not in ("id", "author_id")]
        fotografie.append({
            "author_id": riga.author_id,
            "campi": {c: getattr(riga, c) for c in colonne},
            "bios": [{"lang": b.lang, "bio": b.bio, "wikipedia_url": b.wikipedia_url,
                      "fetched_at": b.fetched_at} for b in (riga.extra_bios or [])],
        })
    return fotografie


def settle_merged_cards(db, snapshots: list, dest_name: str) -> dict:
    """
    Dopo l'unione: l'autore `dest_name` riceve la scheda della persona.
    Se non ne ha una, gli va quella fotografata (copiata, se l'autore da cui
    viene esiste ancora in un'altra biblioteca; la foto in un file suo). Se
    ne ha gia' una e la grafia unita e' sparita, resta la piu' completa delle
    due, che prende dall'altra quello che le manca (`take_missing`). Se la
    grafia unita vive ancora altrove, le schede restano due e non si toccano.
    Conferma la sessione. Restituisce i conteggi.
    """
    esito = {"copied": 0, "replaced": 0, "kept": 0}
    # Nel frattempo la porta ha scritto su un'altra connessione: quello che
    # la sessione ricorda puo' essere vecchio.
    db.expire_all()
    dest = find_author(db, dest_name)
    if dest is None:
        return esito
    for foto in snapshots:
        if foto["author_id"] == dest.id:
            continue
        sopravvive = db.query(models.AuthorMetadata).filter(
            models.AuthorMetadata.author_id == foto["author_id"]).first() is not None
        scheda = db.query(models.AuthorMetadata).filter(models.AuthorMetadata.author_id == dest.id).first()
        if scheda is None:
            scheda = models.AuthorMetadata(author_id=dest.id)
            db.add(scheda)
            esito["copied"] += 1
            for campo, valore in foto["campi"].items():
                setattr(scheda, campo, valore)
            if sopravvive:
                # Due schede vive: la foto in un file suo.
                scheda.image_cached = _copy_photo(foto["campi"].get("image_cached"), dest.id)
            db.flush()
            _upsert_bios(scheda, foto["bios"])
            continue
        if sopravvive:
            esito["kept"] += 1
            continue
        attuale = {c: getattr(scheda, c) for c in CAMPI_DELLA_SCHEDA}
        bios_attuali = [{k: getattr(b, k) for k in _CAMPI_BIO} for b in scheda.extra_bios or []]
        if completeness(foto["campi"], _piene(foto["bios"])) > completeness(attuale, _piene(bios_attuali)):
            campi, prese = take_missing(foto["campi"], foto["bios"], attuale, bios_attuali)
            campi = {**foto["campi"], **campi}
            prese = [*foto["bios"], *prese]
            esito["replaced"] += 1
            sostituisci = True
        else:
            campi, prese = take_missing(attuale, bios_attuali, foto["campi"], foto["bios"])
            esito["kept"] += 1
            sostituisci = False
        for campo, valore in campi.items():
            setattr(scheda, campo, valore)
        _upsert_bios(scheda, prese, replace=sostituisci)
    db.commit()
    return esito


def _upsert_bios(scheda, bios: list, replace: bool = False) -> None:
    """
    Le biografie sulla scheda (sessione SQLAlchemy): una lingua che c'e' gia'
    si aggiorna nella sua riga (toglierla e rimetterla nello stesso flush
    urterebbe l'unicita' di scheda e lingua); con `replace` quelle nelle
    lingue che non arrivano se ne vanno.
    """
    per_lingua = {b["lang"]: b for b in bios}
    for riga in list(scheda.extra_bios or []):
        if riga.lang in per_lingua:
            for k, v in per_lingua.pop(riga.lang).items():
                setattr(riga, k, v)
        elif replace:
            scheda.extra_bios.remove(riga)
    for b in per_lingua.values():
        scheda.extra_bios.append(models.AuthorBio(author_metadata_id=scheda.id, **b))
