"""
Togliere una persona (Q91, 15/12/2026).

**Da zero.** Una persona si toglie dalla pagina delle persone. Con lei se ne
vanno da sempre i suoi lettori, le sue note, le sue letture, i suoi token e
le sue condivisioni (cascata dell'ORM o del database). Fino a qui mancavano
tre cose, e una rompeva tutto:

- **tre tabelle senza cascata** (`stats_cache`, `suggerimenti_rifiutati`,
  `ingested_books`): con una sola riga la cancellazione falliva con un 500,
  e chiunque apra le Statistiche ne ha una. Qui si tolgono prima;
- **le sue biblioteche** restavano senza proprietario (e dove `libraries.owner_id` non ha la
  chiave esterna, come negli impianti di prima, una persona ricreata con lo
  stesso id ne diventava proprietaria). La regola (Q91): **nessuna
  biblioteca senza proprietario**. Per ognuna chi toglie sceglie: **nel
  cestino** (la scelta di partenza), dove diventa di chi toglie, oppure
  **a un'altra persona**, che perde la sua riga di permesso su di lei, come
  nel cambio di proprietario. Anche quelle che aveva gia' nel cestino
  passano a chi toglie;
- **i file in sala d'attesa**: si cancellano con lei (Q91), con la sua
  cartella di ingest. La cartella si riconosce dall'id in testa
  (`3-anna`), e SQLite riusa gli id: lasciata li', i suoi file
  diventerebbero della prossima persona con quell'id.

`impatto` dice tutto questo PRIMA, per la finestra di conferma; `togli` lo
fa. Le persone che condividono una biblioteca si contano senza il fondatore
(che vede tutto comunque) e senza la persona che si toglie (pm, 15/12).
"""

import os
import shutil
from typing import Optional

from sqlalchemy.orm import Session

from .. import config, models
from ..catalog.models import Book
from ..logging_utils import log_message
from . import ingest_folders, library_trash


class SceltaNonValida(ValueError):
    """Una scelta sulle biblioteche che non si puo' fare: `dettagli` dice quale."""

    def __init__(self, messaggio: str, dettagli: dict):
        super().__init__(messaggio)
        self.dettagli = dettagli


def _fondatori(db: Session) -> set:
    return {u for (u,) in db.query(models.User.id).filter(models.User.is_founder.is_(True)).all()}


def _biblioteche(db: Session, user_id: int) -> list:
    """Le biblioteche della persona, vive e nel cestino, in ordine."""
    # anche-nel-cestino: anche quelle gia' nel cestino restano di qualcuno (passano a chi toglie)
    return db.query(models.Library).filter(models.Library.owner_id == user_id).order_by(
        models.Library.sort_order, models.Library.id).all()


def _condivisa_con(db: Session, library_id: int, escludi: set) -> int:
    return db.query(models.LibraryPermission).filter(
        models.LibraryPermission.library_id == library_id,
        models.LibraryPermission.user_id.notin_(escludi)).count()


def _file_sul_disco(db: Session, persona: models.User) -> set:
    """I file che togliere la persona cancella dal disco: quelli della sua
    cartella di ingest (in attesa o no) e quelli delle sue voci in attesa
    che stanno altrove."""
    file = set()
    cartella = ingest_folders.find_user_folder(persona.id)
    if cartella:
        for radice, _cartelle, nomi in os.walk(cartella):
            file.update(os.path.abspath(os.path.join(radice, n)) for n in nomi)
    for voce in db.query(models.IngestedBook).filter(
            models.IngestedBook.user_id == persona.id, models.IngestedBook.status == "pending").all():
        file.update(os.path.abspath(p) for p in (voce.file_path, voce.cover_path) if p and os.path.isfile(p))
    return file


def impatto(db: Session, persona: models.User) -> dict:
    """Che cosa toglierla porta via, e che cosa chiede di decidere."""
    escludi = _fondatori(db) | {persona.id}
    biblioteche = []
    for lib in _biblioteche(db, persona.id):
        biblioteche.append({
            "library_id": lib.id, "library_slug": lib.folder_name, "name": lib.name,
            "in_trash": lib.deleted_at is not None,
            # anche-nel-cestino: i libri della biblioteca, anche quelli nel cestino dei libri
            "books": db.query(Book).filter(Book.library_id == lib.id).count(),
            "shared_with": _condivisa_con(db, lib.id, escludi),
        })
    in_attesa = db.query(models.IngestedBook).filter(
        models.IngestedBook.user_id == persona.id, models.IngestedBook.status == "pending").count()
    return {
        "user_id": persona.id, "username": persona.username,
        "libraries": biblioteche,
        "ingest_entries": in_attesa,
        "ingest_files": len(_file_sul_disco(db, persona)),
        "devices": db.query(models.Device).filter(models.Device.user_id == persona.id).count(),
        "highlights": db.query(models.Highlight).filter(models.Highlight.user_id == persona.id).count(),
        "reading_sessions": db.query(models.ReadingSession).filter(
            models.ReadingSession.user_id == persona.id).count(),
    }


def _esigi_le_scelte(db: Session, persona: models.User, scelte: dict) -> dict:
    """Le scelte per slug, controllate: solo biblioteche vive della persona,
    solo `trash` o `transfer` verso un'altra persona che esiste."""
    vive = {lib.folder_name: lib for lib in _biblioteche(db, persona.id) if lib.deleted_at is None}
    fuori = {}
    for slug, scelta in (scelte or {}).items():
        if slug not in vive:
            raise SceltaNonValida(f"'{slug}' is not a library this person owns", {"library_slug": slug})
        azione = (scelta or {}).get("action")
        if azione == "trash":
            fuori[slug] = ("trash", None)
        elif azione == "transfer":
            verso = (scelta or {}).get("to_user_id")
            if verso == persona.id:
                raise SceltaNonValida("A library cannot go to the person being deleted",
                                      {"library_slug": slug, "to_user_id": verso})
            if not isinstance(verso, int) or db.get(models.User, verso) is None:
                raise SceltaNonValida("No such person to give the library to",
                                      {"library_slug": slug, "to_user_id": verso})
            fuori[slug] = ("transfer", verso)
        else:
            raise SceltaNonValida("action is 'trash' or 'transfer'", {"library_slug": slug, "action": azione})
    for slug in vive:
        fuori.setdefault(slug, ("trash", None))
    return fuori


def _togli_i_file_in_attesa(db: Session, persona: models.User) -> list:
    """Le righe della sala d'attesa della persona; i percorsi dei file da
    togliere dopo il commit (quelli in attesa, fuori dalla sua cartella)."""
    da_togliere = []
    for voce in db.query(models.IngestedBook).filter(models.IngestedBook.user_id == persona.id).all():
        if voce.status == "pending":
            da_togliere += [p for p in (voce.file_path, voce.cover_path) if p]
        db.delete(voce)
    return da_togliere


def _cancella_dopo(percorsi: list, cartella: Optional[str]) -> None:
    for p in percorsi:
        try:
            if os.path.isfile(p):
                os.remove(p)
        except OSError as e:
            log_message("warning", "auth", f"Removing a staged file of a deleted person failed: {e}")
    # La cartella si toglie solo se sta davvero dentro la cartella di ingest.
    if cartella and os.path.commonpath([os.path.abspath(cartella), os.path.abspath(config.INGEST_DIR)]) \
            == os.path.abspath(config.INGEST_DIR) and os.path.abspath(cartella) != os.path.abspath(config.INGEST_DIR):
        try:
            shutil.rmtree(cartella)
        except OSError as e:
            log_message("warning", "auth", f"Removing the ingest folder of a deleted person failed: {e}")


def togli(db: Session, chi: models.User, persona: models.User, scelte: Optional[dict] = None) -> dict:
    """
    Toglie la persona con le scelte sulle sue biblioteche (slug -> {"action":
    "trash"} o {"action": "transfer", "to_user_id": n}; una biblioteca non
    nominata va nel cestino). Fa il commit. `SceltaNonValida` prima di
    toccare qualunque cosa.
    """
    decise = _esigi_le_scelte(db, persona, scelte)
    nel_cestino, cedute, gia_nel_cestino = [], [], []
    for lib in _biblioteche(db, persona.id):
        if lib.deleted_at is not None:
            lib.owner_id = chi.id
            gia_nel_cestino.append(lib.folder_name)
            continue
        azione, verso = decise[lib.folder_name]
        if azione == "transfer":
            lib.owner_id = verso
            # Chi riceve non tiene una condivisione sulla sua biblioteca, come
            # nel cambio di proprietario (operations.libraries.set_library_owner).
            db.query(models.LibraryPermission).filter(
                models.LibraryPermission.library_id == lib.id,
                models.LibraryPermission.user_id == verso).delete(synchronize_session=False)
            cedute.append({"library_slug": lib.folder_name, "to_user_id": verso})
        else:
            library_trash.move_to_trash(db, lib, chi.id)
            lib.owner_id = chi.id
            nel_cestino.append(lib.folder_name)
    for modello in (models.StatsCache, models.SuggerimentoRifiutato):
        db.query(modello).filter(modello.user_id == persona.id).delete(synchronize_session=False)
    in_attesa = db.query(models.IngestedBook).filter(
        models.IngestedBook.user_id == persona.id, models.IngestedBook.status == "pending").count()
    sul_disco = _file_sul_disco(db, persona)
    file_in_attesa = _togli_i_file_in_attesa(db, persona)
    cartella = ingest_folders.find_user_folder(persona.id)
    nome = persona.username
    db.delete(persona)
    db.commit()
    _cancella_dopo(file_in_attesa, cartella)
    tolti = sum(1 for p in sul_disco if not os.path.exists(p))
    if nel_cestino:
        # Come l'eliminazione di una biblioteca: le statistiche e le pagine
        # per autore non contano piu' quelle del cestino.
        from . import author_stats_service, stats_service
        stats_service.schedule_refresh(nel_cestino)
        author_stats_service.safe_mark_author_pages_dirty(db)
    log_message("warning", "auth",
                f"User '{nome}' deleted by '{chi.username}': {len(nel_cestino)} libraries to the trash, "
                f"{len(cedute)} given to another person, {in_attesa} staged entries and {tolti} files removed.")
    return {"trashed_libraries": nel_cestino, "transferred_libraries": cedute,
            "trashed_libraries_kept": gia_nel_cestino, "ingest_entries_removed": in_attesa,
            "ingest_files_removed": tolti}
