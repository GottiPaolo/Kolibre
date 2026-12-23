"""
Le tabelle del catalogo (piano della 2.0, sezione 4.2).

**Da zero.** Fino alla 1.7 i libri stanno nei `metadata.db` di Calibre, uno
per biblioteca, e ogni dato di Kolibre (sessioni, note, impronte) li
indica con la coppia (cartella della biblioteca, numero del libro dentro
quella biblioteca). Il database non puo' controllare quella coppia: e'
in un altro file. Qui i libri entrano in app.db con un numero unico in tutto
Kolibre (`books.id`, scelta S1), e ogni dato ci punta con una chiave
esterna vera (migrazione 30, il cambio dell'id).

**Le regole del disegno:**
- gli id non si riusano: `AUTOINCREMENT` (sqlite tiene il massimo mai
  dato in `sqlite_sequence`, anche dopo una cancellazione);
- ogni legame dice che cosa succede quando si elimina il padrone
  (`ondelete`). Le chiavi esterne valgono solo con `PRAGMA
  foreign_keys=ON`, che database.py accende su ogni connessione;
- autori globali, una persona una riga (S6); serie, etichette ed editori
  per biblioteca (S7). I nomi sono unici senza badare alle maiuscole,
  come in Calibre;
- il percorso del libro su disco e' un dato conservato, non ricalcolato
  dall'id (S4): i libri migrati tengono la cartella col numero vecchio.

I nomi delle tabelle sono in inglese, come gli identificatori; quelli del
piano («libri», «autori»…) erano provvisori.
"""

from datetime import datetime

from sqlalchemy import (
    Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint, event, text,
)
from sqlalchemy.orm import declarative_base

from ..database import Base

# I nomi si confrontano senza maiuscole: «Dante» e «DANTE» sono la stessa
# riga, come in Calibre (che dichiara COLLATE NOCASE sugli stessi campi).
NOCASE = String(collation="NOCASE")


class Book(Base):
    """Un libro di una biblioteca. `id` e' il numero di Kolibre (S1)."""
    __tablename__ = "books"
    __table_args__ = (
        UniqueConstraint("library_id", "path", name="uq_books_library_path"),
        {"sqlite_autoincrement": True},
    )

    id = Column(Integer, primary_key=True)
    library_id = Column(Integer, ForeignKey("libraries.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    title = Column(String, nullable=False)
    title_sort = Column(String)
    author_sort = Column(String)
    uuid = Column(String, unique=True)
    # La cartella del libro, relativa a quella della biblioteca (S4).
    path = Column(String, nullable=False)
    # Un giorno vero o NULL: niente «data non definita» di Calibre (anno
    # 101), niente cinque forme di scrittura (piano, 4.2).
    pubdate = Column(Date)
    added_at = Column(DateTime)
    modified_at = Column(DateTime)
    # 0-10, come in Calibre (le stelle sono la meta').
    rating = Column(Integer)
    has_cover = Column(Boolean, nullable=False, default=False)
    # Le pagine stimate dal server (Q42, tappa 2 del piano API, migrazione
    # 37): un campo vero di Kolibre. Fino alla tappa 2 stavano nella colonna
    # personalizzata `pages` (custom_values); la colonna resta come nome con
    # cui il valore viaggia (`#pages`: il sito, le statistiche, il catalogo
    # per il lettore), ma la porta del catalogo lo legge e lo scrive qui.
    page_count = Column(Integer)
    # Il cestino dei libri (cambio dell'id, blocco D10): NULL vuol dire vivo.
    # Un libro nel cestino e' ancora qui, con tutte le sue righe; le letture
    # del catalogo passano dalla vista `live_books`, che non lo vede (vedi
    # services/book_trash.py).
    deleted_at = Column(DateTime, nullable=True)


# ── La vista dei libri vivi ─────────────────────────────────────────────
#
# **Perche'** (cambio dell'id, blocco D10, piano 8.9). Un libro eliminato va
# nel cestino per 30 giorni: la riga resta, e con lei ogni chiave esterna
# verso di lui (sessioni, note, posizioni). Per non nasconderlo punto per
# punto, ogni LETTURA del catalogo passa da `live_books`, cioe' `books`
# senza i libri nel cestino; solo le scritture della porta, le migrazioni e
# il cestino usano `books`. La prova `nessuno_legge_books_senza_la_vista`
# cerca nel codice le letture che si dimenticano la vista.
#
# **Come nasce.** `create_all` non crea le viste: la crea l'ascoltatore qui
# sotto, dopo le tabelle, su un database nuovo; su uno vecchio la crea la
# migrazione 30 (app/cambio_id.py, `ensure_book_trash`), che aggiunge anche
# la colonna. Lo stesso testo, da una costante sola. Una migrazione futura
# che ricostruisca `books` deve togliere e rifare la vista.
LIVE_BOOKS_VIEW_SQL = (
    "CREATE VIEW IF NOT EXISTS live_books AS SELECT * FROM books WHERE deleted_at IS NULL")

#: Le viste non stanno nei metadati di `create_all`: una base a parte, solo
#: per poter scrivere le letture con l'ORM (`LiveBook.id`).
ViewBase = declarative_base()


class LiveBook(ViewBase):
    """La vista `live_books`: i libri che non sono nel cestino. Solo lettura."""
    __tablename__ = "live_books"

    id = Column(Integer, primary_key=True)
    library_id = Column(Integer)
    title = Column(String)
    title_sort = Column(String)
    author_sort = Column(String)
    uuid = Column(String)
    path = Column(String)
    pubdate = Column(Date)
    added_at = Column(DateTime)
    modified_at = Column(DateTime)
    rating = Column(Integer)
    has_cover = Column(Boolean)
    page_count = Column(Integer)
    deleted_at = Column(DateTime)


def create_live_books_view(connection) -> None:
    """La vista, se `books` c'e' e ha gia' la colonna del cestino (su un
    database della 2.0 di prima della 30 la colonna la aggiunge la 30)."""
    colonne = {r[1] for r in connection.exec_driver_sql("PRAGMA table_info(books)")}
    if "deleted_at" in colonne:
        connection.exec_driver_sql(LIVE_BOOKS_VIEW_SQL)


@event.listens_for(Base.metadata, "after_create")
def _crea_la_vista_dei_vivi(target, connection, **_kw) -> None:
    create_live_books_view(connection)


class BookFile(Base):
    """Un formato del libro: il file `<nome_file>.<formato>` nella sua cartella."""
    __tablename__ = "book_files"
    __table_args__ = (UniqueConstraint("book_id", "format", name="uq_book_files_book_format"),)

    id = Column(Integer, primary_key=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    format = Column(String, nullable=False)
    file_name = Column(String, nullable=False)
    size = Column(Integer)


class BookIdentifier(Base):
    """ISBN, Google, Amazon…: una trentina di tipi, si tengono tutti."""
    __tablename__ = "book_identifiers"
    __table_args__ = (UniqueConstraint("book_id", "type", name="uq_book_identifiers_book_type"),)

    id = Column(Integer, primary_key=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    type = Column(String, nullable=False)
    value = Column(String, nullable=False)


class BookDescription(Base):
    """La descrizione (HTML), a parte perche' e' il campo pesante."""
    __tablename__ = "book_descriptions"

    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    html = Column(Text, nullable=False)


# ── I dati dell'edizione (piano dei metadati, tappa M1, 22/12/2026) ──────
#
# **Da zero.** I campi di Calibre (titolo, autori, editore, serie...) non
# dicono tutto di un'edizione: manca il sottotitolo, chi l'ha tradotta o
# curata, la collana dell'editore, e i dati dell'opera da cui viene
# (titolo e lingua originali, anno della prima pubblicazione). Stanno in
# tre tabelle a parte, nuove, che create_all fa nascere anche su un
# database esistente: nessuna riga di prima cambia.
#
#   * `book_editions`: una riga per libro, solo se ha almeno uno di quei
#     campi. La collana (S1 (a)) e' un campo a se': non tocca la serie;
#   * `book_contributors`: traduttori, curatori, prefatori... nomi sul
#     libro con il loro ruolo (S2 (a)), NON persone del catalogo come gli
#     autori: niente pagina, niente biografia, niente statistiche;
#   * `book_field_sources`: da dove viene il valore di ogni campo, quando e'
#     arrivato e se l'ha scelto una persona. Serve all'ordine di fiducia e
#     a non sovrascrivere un campo pieno senza chiedere (D9).


class BookEdition(Base):
    """Sottotitolo, collana e i dati dell'opera di un libro."""
    __tablename__ = "book_editions"

    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    subtitle = Column(String)
    # La collana dell'editore e il numero dentro la collana, come lo
    # stampa l'editore («512», «XII», «12a»): testo, non un numero.
    collection = Column(String)
    collection_number = Column(String)
    original_title = Column(String)
    # Un codice di lingua come quelli del libro (ISO 639-2, «rus», «eng»).
    original_language = Column(String)
    # L'anno della prima pubblicazione dell'opera (l'anno dell'edizione e'
    # `books.pubdate`).
    first_published = Column(Integer)


class BookContributor(Base):
    """Un contributore del libro che non e' un autore, col suo ruolo."""
    __tablename__ = "book_contributors"

    id = Column(Integer, primary_key=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    position = Column(Integer, nullable=False)
    name = Column(String, nullable=False)
    # Il codice MARC del ruolo (services/book_edition.py, RUOLI): lo stesso
    # che va nell'OPF, `<meta property="role" scheme="marc:relators">`.
    role = Column(String, nullable=False)


class BookCoverInFile(Base):
    """La casella «Scrivi la copertina anche nel file EPUB» di un libro
    (piano dei metadati, tappa M7b): una riga se e' accesa. Allora la
    copertina di Kolibre va anche nell'EPUB, ora e a ogni cambio
    (services/opf_cover.py). Spenta, il file tiene la copertina che ha."""
    __tablename__ = "book_cover_in_file"

    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    set_at = Column(DateTime, nullable=False)


class BookFieldSource(Base):
    """Da dove viene il valore di un campo di un libro."""
    __tablename__ = "book_field_sources"

    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    # Il nome del campo nell'API (`title`, `publisher`, `contributors`...).
    field = Column(String, primary_key=True)
    # `hand` (scritto da una persona), `file` (letto dal file), o il nome
    # della fonte esterna (`Open Library`, `SBN`...).
    source = Column(String, nullable=False)
    # Se l'ha scelto una persona: scritto a mano, o scelto fra i candidati
    # di una ricerca. Falso per quello che Kolibre mette da se' (l'ingest
    # da ISBN, tappa M6).
    by_hand = Column(Boolean, nullable=False, default=False)
    set_at = Column(DateTime, nullable=False)


class Author(Base):
    """Una persona, in tutte le biblioteche (S6)."""
    __tablename__ = "authors"
    __table_args__ = ({"sqlite_autoincrement": True},)

    id = Column(Integer, primary_key=True)
    name = Column(NOCASE, nullable=False, unique=True)
    sort = Column(String)
    link = Column(String)


class BookAuthor(Base):
    """Il legame libro-autore. L'ordine conta: il primo e' l'autore principale."""
    __tablename__ = "book_authors"

    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    # RESTRICT: un autore con dei libri non si elimina per sbaglio.
    author_id = Column(Integer, ForeignKey("authors.id", ondelete="RESTRICT"),
                       primary_key=True, index=True)
    position = Column(Integer, nullable=False)


class Series(Base):
    __tablename__ = "series"
    __table_args__ = (UniqueConstraint("library_id", "name", name="uq_series_library_name"),)

    id = Column(Integer, primary_key=True)
    library_id = Column(Integer, ForeignKey("libraries.id", ondelete="CASCADE"), nullable=False)
    name = Column(NOCASE, nullable=False)
    sort = Column(String)
    link = Column(String)


class BookSeries(Base):
    """Un libro sta in una serie sola, con il suo numero (come in Calibre)."""
    __tablename__ = "book_series"

    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    series_id = Column(Integer, ForeignKey("series.id", ondelete="CASCADE"), nullable=False, index=True)
    series_index = Column(Float, nullable=False, default=1.0)


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("library_id", "name", name="uq_tags_library_name"),)

    id = Column(Integer, primary_key=True)
    library_id = Column(Integer, ForeignKey("libraries.id", ondelete="CASCADE"), nullable=False)
    name = Column(NOCASE, nullable=False)
    link = Column(String)


class BookTag(Base):
    __tablename__ = "book_tags"

    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    tag_id = Column(Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True)


class Publisher(Base):
    __tablename__ = "publishers"
    __table_args__ = (UniqueConstraint("library_id", "name", name="uq_publishers_library_name"),)

    id = Column(Integer, primary_key=True)
    library_id = Column(Integer, ForeignKey("libraries.id", ondelete="CASCADE"), nullable=False)
    name = Column(NOCASE, nullable=False)
    sort = Column(String)
    link = Column(String)


class BookPublisher(Base):
    __tablename__ = "book_publishers"

    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    publisher_id = Column(Integer, ForeignKey("publishers.id", ondelete="CASCADE"),
                          primary_key=True, index=True)


class Language(Base):
    """Il vocabolario delle lingue, globale (codici ISO 639, come in Calibre)."""
    __tablename__ = "languages"

    id = Column(Integer, primary_key=True)
    code = Column(String, nullable=False, unique=True)


class BookLanguage(Base):
    __tablename__ = "book_languages"

    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    language_id = Column(Integer, ForeignKey("languages.id", ondelete="RESTRICT"),
                         primary_key=True, index=True)
    position = Column(Integer, nullable=False)


class CustomColumn(Base):
    """
    Una colonna personalizzata di una biblioteca (in Calibre `custom_columns`).
    `display` e' il JSON di Calibre cosi' com'e': formato delle date, valori
    di un'enumerazione, descrizione. Oggi sono tutte «piatte» (nessuna
    multipla), e il disegno a quattro colonne di valori le copre.
    """
    __tablename__ = "custom_columns"
    __table_args__ = (UniqueConstraint("library_id", "label", name="uq_custom_columns_library_label"),)

    id = Column(Integer, primary_key=True)
    library_id = Column(Integer, ForeignKey("libraries.id", ondelete="CASCADE"), nullable=False)
    label = Column(String, nullable=False)
    name = Column(String, nullable=False)
    datatype = Column(String, nullable=False)
    display = Column(Text)


class CustomValue(Base):
    """
    Il valore di una colonna personalizzata per un libro, in una delle
    quattro colonne secondo il tipo: `bool`, `int` e `rating` in
    `v_int`; `float` in `v_real`; `datetime` in `v_date`; testo ed
    enumerazioni in `v_text`.
    """
    __tablename__ = "custom_values"

    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    column_id = Column(Integer, ForeignKey("custom_columns.id", ondelete="CASCADE"),
                       primary_key=True, index=True)
    v_text = Column(Text)
    v_int = Column(Integer)
    v_real = Column(Float)
    v_date = Column(DateTime)


# `OldBookAddress` e `LibraryBookCounter` (le tabelle `old_book_addresses` e
# `library_book_counters`, la traduzione dei numeri di Calibre) non sono piu'
# modelli dal cambio dell'id (blocco D-base, 03/12/2026): servono solo a un
# database della 1.x che sale di versione, e le crea la migrazione 24 con una
# forma congelata (app/catalog/import_calibre.py, TRANSLATION_DDL). La 30 le
# toglie.


class BookFingerprint(Base):
    """
    L'impronta del file di un formato di un libro, viva o storica (piano
    della 2.0, sezione 7; fase F3, blocco C1).

    **Da zero.** L'«impronta» e' l'MD5 parziale che KOReader calcola su ogni
    file che apre (services/koreader_hash.py): un lettore indica un libro
    con quella, nelle statistiche, nelle note, nell'inventario dei file che
    ha a bordo. Il server la calcola sul suo file e la tiene qui, per
    rispondere a «quale libro ha questa impronta?». Quando un file viene
    riscritto la sua impronta cambia, ma un lettore puo' avere ancora la
    copia di prima: l'impronta vecchia resta, come STORICA.

    Fino alla 1.7 erano due tabelle, `book_hashes` (la viva) e
    `book_hash_history` (le vecchie), indicizzate per (cartella della
    biblioteca, numero di Calibre), senza una chiave che il database
    potesse controllare: un libro eliminato lasciava le sue impronte a
    rispondere per lui. Qui c'e' una tabella sola, che punta al libro con
    una chiave vera: si elimina il libro, se ne vanno le sue impronte.

    **Le regole:**
    - `valid_until` NULL vuol dire viva; una sola viva per (libro, formato)
      (indice parziale `uq_book_fingerprints_live`);
    - la stessa impronta compare una volta sola per (libro, formato), viva
      o storica: un file che torna uguale a una sua versione vecchia
      riprende quella riga (services/fingerprints.py);
    - si legge e si scrive solo da services/fingerprints.py, che parla con
      il resto del server in `books.id` (dal cambio dell'id).

    Le colonne sono quelle che qualcuno legge: `verified` (il distintivo
    «non verificato per checksum» dei lettori, e la scelta fra due righe
    con la stessa impronta), `chapter_fingerprint` (i conflitti coi lettori
    e i traslochi), `content_fingerprint` (il riconoscimento di un file per
    il testo). L'ora del calcolo di `book_hashes` (`computed_at`) diventa
    `valid_from`.
    """
    __tablename__ = "book_fingerprints"
    __table_args__ = (
        UniqueConstraint("book_id", "format", "file_hash", name="uq_book_fingerprints_book_format_hash"),
        Index("uq_book_fingerprints_live", "book_id", "format", unique=True,
              sqlite_where=text("valid_until IS NULL")),
    )

    id = Column(Integer, primary_key=True)
    book_id = Column(Integer, ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    format = Column(String, nullable=False)
    # La ricerca piu' frequente: ogni nota, posizione e statistica che
    # arriva da un lettore passa da qui.
    file_hash = Column(String, nullable=False, index=True)
    # True quando l'impronta e' calcolata dal server sul SUO file; False
    # quando viene dal lettore (un accoppiamento a mano), mai controllata
    # sul file del server.
    verified = Column(Boolean, nullable=False, default=True)
    # Solo per gli EPUB (services/chapter_fingerprint.py): dice se una copia
    # riscritta tiene le note di KOReader al loro posto.
    chapter_fingerprint = Column(String, nullable=True)
    # L'impronta del testo (services/text_fingerprint.py); si legge solo
    # sulle righe vive.
    content_fingerprint = Column(String, nullable=True, index=True)
    valid_from = Column(DateTime, nullable=False, default=datetime.utcnow)
    valid_until = Column(DateTime, nullable=True)
