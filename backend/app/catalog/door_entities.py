"""
La porta del catalogo, i metodi del gruppo «entities» (fase F2, blocco B3):
le colonne personalizzate e le entita' (autori, serie, tag, editori). Ogni
metodo ha lo stesso nome, gli stessi argomenti e la stessa risposta del suo
gemello in calibre/library.py.

**Da zero.** In Calibre ogni biblioteca ha le sue tabelle di nomi: il suo
elenco di autori, di serie, di tag, di editori. Nel catalogo serie, tag ed
editori restano per biblioteca (una colonna `library_id`), ma gli autori
sono GLOBALI: una persona e' una riga sola in tutto Kolibre (scelta S6 del
piano). Per serie, tag ed editori quindi i metodi qui sono quelli di
Calibre con un `library_id` in piu'; per gli autori no, perche' una
scrittura sulla riga di un autore si vedrebbe in tutte le biblioteche che
lo hanno, anche in quelle dove chi scrive non ha alcun diritto.

**La regola per gli autori** (S6: «rinominare un autore che sta anche in
una biblioteca dove non puoi scrivere crea un autore nuovo per i soli tuoi
libri»): la porta e' aperta su UNA biblioteca e tocca solo i libri di
quella. Se l'autore ha libri solo qui si rinomina la sua riga; se ne ha
anche altrove, i libri di qui passano a un autore col nome nuovo (quello
che c'e' gia', o uno creato adesso) e la riga vecchia resta alle altre.

**I numeri dei libri** non passano da questi metodi: nessuno riceve o
restituisce un libro. Passano gli id delle colonne (`create_custom_column`),
che sono quelli del catalogo.

**Gli import di calibre/library.py stanno dentro i metodi**, non in cima:
con l'interruttore acceso quel modulo, finendo, importa questa porta; se
fosse questa porta a importarlo per prima (lo fanno le prove), l'import in
cima girerebbe a meta' di door.py e la classe non esisterebbe ancora.
"""

import json
import logging
from typing import Optional

from ..calibre.functions import author_to_author_sort
from .door_writes import _pulisci_cartelle_vuote, _rimetti_a_posto


def _calibre_library():
    """Il modulo della porta vecchia (vedi il docstring sugli import)."""
    from ..calibre import library
    return library


# Serie, tag ed editori: tabella dei nomi, tabella dei legami, colonna del
# legame. Gli autori hanno il loro ramo (sono globali), ma la stessa forma.
_ENTITA = {
    "autori": ("authors", "book_authors", "author_id"),
    "serie": ("series", "book_series", "series_id"),
    "tag": ("tags", "book_tags", "tag_id"),
    "editori": ("publishers", "book_publishers", "publisher_id"),
}

# **Le sole maiuscole di un autore condiviso** (S16, deciso il 02/12/2026).
# Un autore che ha libri anche in un'altra biblioteca non si rinomina: i
# libri di qui passano a una riga col nome nuovo (S6). Ma se il nome nuovo
# differisce dal vecchio SOLO per le maiuscole («Aa. Vv.» → «AA. VV.») la
# riga nuova non puo' esistere: il nome e' unico senza badare alle
# maiuscole. La correzione allora vale per tutte le biblioteche, ed e'
# permessa solo a chi puo' scrivere in ognuna di quelle dove l'autore ha
# libri (`scrivibili`, gli id che passa la rotta). Altrimenti non si applica
# e l'esito lo dice (`rifiutate`): la rotta risponde con un messaggio.


class DoorEntities:

    # ── Le colonne personalizzate ───────────────────────────────────────

    def create_custom_column(self, label: str, name: str, datatype: str, display: Optional[dict] = None) -> int:
        calibre = _calibre_library()
        if datatype not in calibre.CUSTOM_COLUMN_SQL_TYPE:
            raise ValueError(
                f"Unsupported column type: {datatype!r} (valid: {sorted(calibre.CUSTOM_COLUMN_SQL_TYPE)})"
            )
        lib_id = self.library_id
        with self._conn() as conn:
            if conn.execute("SELECT id FROM custom_columns WHERE library_id = ? AND label = ?",
                            (lib_id, label)).fetchone():
                raise ValueError(f"Custom column '{label}' already exists")
            # Nessuna tabella da creare: i valori di ogni colonna stanno in
            # `custom_values`, nella colonna del loro tipo.
            col_id = conn.execute(
                "INSERT INTO custom_columns (library_id, label, name, datatype, display) "
                "VALUES (?, ?, ?, ?, ?)",
                (lib_id, label, name, datatype, json.dumps(display or {})),
            ).lastrowid
            conn.commit()
        calibre.dimentica_lista_libri(self.db_path)
        return col_id

    def delete_custom_column(self, label: str) -> None:
        lib_id = self.library_id
        with self._conn() as conn:
            row = conn.execute("SELECT id FROM custom_columns WHERE library_id = ? AND label = ?",
                               (lib_id, label)).fetchone()
            if not row:
                return
            # I valori se ne andrebbero da soli (ON DELETE CASCADE), ma solo
            # con le chiavi esterne accese: si tolgono a mano, cosi' la
            # pulizia non dipende da come e' stata aperta la connessione.
            conn.execute("DELETE FROM custom_values WHERE column_id = ?", (row["id"],))
            conn.execute("DELETE FROM custom_columns WHERE id = ?", (row["id"],))
            conn.commit()
        _calibre_library().dimentica_lista_libri(self.db_path)

    # ── Le entita' ──────────────────────────────────────────────────────

    def pulisci_entita_orfane(self, tipo: str) -> dict:
        """
        Toglie le voci che non hanno piu' nessun libro (vedi il gemello in
        calibre/library.py per il perche').

        Per serie, tag ed editori «nessun libro» vuol dire nessun libro di
        questa biblioteca, perche' la voce e' di questa biblioteca. Un
        autore invece e' di tutte: e' orfano solo se non ha libri in
        NESSUNA biblioteca. Un autore senza libri qui ma con libri altrove
        non e' un residuo, e' l'autore di qualcun altro.
        """
        if tipo not in _ENTITA:
            raise ValueError(f"Unknown entity type: {tipo!r}")
        tabella, legame, chiave = _ENTITA[tipo]
        lib_id = self.library_id
        with self._conn() as conn:
            if tipo == "autori":
                orfane = conn.execute(
                    "SELECT id, name FROM authors v "
                    "WHERE NOT EXISTS (SELECT 1 FROM book_authors l WHERE l.author_id = v.id) "
                    "ORDER BY id").fetchall()
            else:
                orfane = conn.execute(
                    f"SELECT id, name FROM {tabella} v WHERE v.library_id = ? "
                    f"AND NOT EXISTS (SELECT 1 FROM {legame} l WHERE l.{chiave} = v.id) "
                    f"ORDER BY id", (lib_id,)).fetchall()
            for r in orfane:
                conn.execute(f"DELETE FROM {tabella} WHERE id = ?", (r["id"],))
            conn.commit()
        if orfane:
            logging.info("Cleaned up %d entries with no books from %s", len(orfane), tabella)
        _calibre_library().dimentica_lista_libri(self.db_path)
        return {"tolte": len(orfane), "nomi": [r["name"] for r in orfane[:50]]}

    def rinomina_entita(self, tipo: str, da: list, a: str, scrivibili=None) -> dict:
        """
        Scrive la grafia giusta NELLA tabella dell'entita' (il perche' e'
        nel gemello in calibre/library.py: il nome e' unico senza badare
        alle maiuscole, e riscrivere i libri non basta a cambiarlo).

        Per serie, tag ed editori e' lo stesso lavoro di Calibre dentro la
        biblioteca. Per gli autori vale la regola di S6 (vedi il docstring
        del modulo e `_rinomina_autore`).
        """
        if tipo not in _ENTITA:
            raise ValueError(f"Unknown entity type: {tipo!r}")
        tabella, legame, chiave = _ENTITA[tipo]
        a = (a or "").strip()
        if not a:
            return {"rinominate": 0, "unite": 0}
        lib_id = self.library_id
        esito = {"rinominate": 0, "unite": 0}
        spostamenti, traslochi = [], []
        with self._conn() as conn:
            try:
                for vecchio in da or []:
                    vecchio = (vecchio or "").strip()
                    if not vecchio or vecchio == a:
                        continue
                    if tipo == "autori":
                        self._rinomina_autore(conn, lib_id, vecchio, a, esito, scrivibili)
                        continue
                    # `COLLATE BINARY` sovrascrive il NOCASE della colonna: qui
                    # serve il confronto ESATTO, altrimenti si ritrova se' stessi.
                    riga = conn.execute(
                        f"SELECT id FROM {tabella} WHERE library_id = ? AND name = ? COLLATE BINARY",
                        (lib_id, vecchio)).fetchone()
                    if riga is None:
                        continue
                    gemella = conn.execute(
                        f"SELECT id FROM {tabella} WHERE library_id = ? AND name = ? COLLATE BINARY",
                        (lib_id, a)).fetchone()
                    if gemella is not None and gemella["id"] != riga["id"]:
                        # Due righe vere. OR IGNORE perche' un libro potrebbe
                        # averle entrambe (due tag): il doppione resta indietro
                        # e lo toglie la riga dopo.
                        conn.execute(f"UPDATE OR IGNORE {legame} SET {chiave} = ? WHERE {chiave} = ?",
                                     (gemella["id"], riga["id"]))
                        conn.execute(f"DELETE FROM {legame} WHERE {chiave} = ?", (riga["id"],))
                        conn.execute(f"DELETE FROM {tabella} WHERE id = ?", (riga["id"],))
                        esito["unite"] += 1
                        continue
                    if tipo == "serie":
                        # In Calibre l'ordinamento di una serie lo rifa' un
                        # trigger a ogni modifica del nome; qui lo si rifa' a
                        # mano, con la stessa funzione.
                        conn.execute("UPDATE series SET name = ?, sort = title_sort(?) WHERE id = ?",
                                     (a, a, riga["id"]))
                    else:
                        conn.execute(f"UPDATE {tabella} SET name = ? WHERE id = ?", (a, riga["id"]))
                    esito["rinominate"] += 1
                if tipo == "autori" and (esito["rinominate"] or esito["unite"]):
                    # Cartella e file seguono il nome nuovo (voce 3.11, 08/12/2026),
                    # come per la modifica di un libro singolo (`update_book`):
                    # fino a oggi i libri restavano nella cartella col nome vecchio
                    # finche' qualcuno non lanciava il comando dei percorsi fuori
                    # posto. Si prendono tutti i libri di QUESTA biblioteca che
                    # ora hanno un autore col nome nuovo: dopo un'unione, un
                    # rinomina o un autore nuovo (S6) sono proprio quelli toccati,
                    # e un libro gia' a posto `_porta_a_posto` lo lascia com'e'. I
                    # libri delle altre biblioteche non si toccano (S6), e nemmeno
                    # quelli di un rinomina rifiutato, che restano all'autore
                    # vecchio. Una cartella di arrivo occupata non sposta niente
                    # (lo dice `_porta_a_posto`), come altrove.
                    libri = [r[0] for r in conn.execute(  # anche-nel-cestino: come il rinomina, anche i libri nel cestino
                        "SELECT DISTINCT ba.book_id FROM book_authors ba "
                        "JOIN authors au ON au.id = ba.author_id JOIN books b ON b.id = ba.book_id "
                        "WHERE au.name = ? COLLATE BINARY AND b.library_id = ? ORDER BY ba.book_id",
                        (a, lib_id))]
                    spostati = 0
                    for book_id in libri:
                        mossa = self._porta_a_posto(conn, book_id)
                        spostamenti.extend(mossa["annulla"])
                        if mossa["mossa"]:
                            traslochi.append(mossa["mossa"])
                            spostati += 1
                        elif mossa["bloccato"]:
                            logging.warning("authors: book %s not moved after the rename to '%s': %s",
                                            book_id, a, mossa["bloccato"])
                    if spostati:
                        # Nel registro e non nell'esito: la risposta resta
                        # quella di sempre (la stessa forma della porta di
                        # Calibre, che le prove confrontano).
                        logging.info("authors: %d book folder(s) moved after the rename to '%s'", spostati, a)
                conn.commit()
            except Exception:
                _rimetti_a_posto(spostamenti)
                raise
        _pulisci_cartelle_vuote(traslochi, self.path)
        if esito["rinominate"] or esito["unite"]:
            logging.info(
                "%s: %d spellings fixed and %d rows merged into '%s'",
                tabella, esito["rinominate"], esito["unite"], a,
            )
        _calibre_library().dimentica_lista_libri(self.db_path)
        return esito

    @staticmethod
    def _rinomina_autore(conn, lib_id: int, vecchio: str, a: str, esito: dict, scrivibili=None) -> None:
        """
        Un autore, dalla porta di una biblioteca. Tre casi:

        1. **c'e' gia' un autore col nome nuovo**: i libri di QUESTA
           biblioteca passano a lui (un'unione); la riga vecchia se ne va
           solo se non ha piu' libri da nessuna parte;
        2. **l'autore ha libri solo qui**: si rinomina la riga, come in
           Calibre (e il suo ordinamento «Cognome, Nome» si rifa');
        3. **l'autore ha libri anche altrove**: si crea un autore col nome
           nuovo e gli passano i soli libri di qui. La riga vecchia resta
           com'e' per le altre biblioteche (S6).

        **La scheda di Wikipedia** (C4 di F3) segue la persona: nei casi 2
        e «sole maiuscole» la riga e' la stessa e la scheda non si muove;
        nel caso 3 l'autore nuovo ne riceve una copia; nel caso 1 l'autore
        che riceve i libri, se non ha una scheda, ne riceve una copia, e se
        la riga vecchia se ne va delle due schede resta la piu' completa
        (services/author_cards.py).

        Il «nome nuovo che c'e' gia'» si cerca SENZA badare alle maiuscole
        (escludendo la riga stessa): nel catalogo i nomi di tutte le
        biblioteche stanno in una tabella sola, e «mario rossi» di un'altra
        biblioteca impedisce di scrivere «Mario Rossi» qui. E' la stessa
        persona (S6), quindi i libri vanno a lui. In Calibre il caso non
        si dava che dentro la biblioteca, e li' finiva in un errore.
        """
        riga = conn.execute("SELECT id, link FROM authors WHERE name = ? COLLATE BINARY",
                            (vecchio,)).fetchone()
        if riga is None:
            return
        qui = [r["book_id"] for r in conn.execute(  # anche-nel-cestino: rinomina l'autore anche sui libri nel cestino
            "SELECT ba.book_id FROM book_authors ba JOIN books b ON b.id = ba.book_id "
            "WHERE ba.author_id = ? AND b.library_id = ?", (riga["id"], lib_id))]
        if not qui:
            # Non e' un autore di questa biblioteca: in Calibre la riga non
            # ci sarebbe stata, e la porta non tocca quelle degli altri.
            return
        altrove = conn.execute(  # anche-nel-cestino: rinomina l'autore anche sui libri nel cestino
            "SELECT 1 FROM book_authors ba JOIN books b ON b.id = ba.book_id "
            "WHERE ba.author_id = ? AND b.library_id != ? LIMIT 1", (riga["id"], lib_id)).fetchone()
        gemella = conn.execute("SELECT id FROM authors WHERE name = ? AND id != ?",
                               (a, riga["id"])).fetchone()

        if gemella is None and not altrove:
            conn.execute("UPDATE authors SET name = ?, sort = ? WHERE id = ?",
                         (a, author_to_author_sort(a), riga["id"]))
            esito["rinominate"] += 1
            return

        if gemella is None and vecchio.casefold() == a.casefold():
            sue = {r[0] for r in conn.execute(  # anche-nel-cestino: rinomina l'autore anche sui libri nel cestino
                "SELECT DISTINCT b.library_id FROM book_authors ba JOIN books b ON b.id = ba.book_id "
                "WHERE ba.author_id = ?", (riga["id"],))}
            if scrivibili is None or not sue <= set(scrivibili):
                logging.warning(
                    "authors: '%s' → '%s' not applied, the author has books in libraries "
                    "the requester cannot edit and the names differ only by case", vecchio, a)
                esito.setdefault("rifiutate", []).append(vecchio)
                return
            conn.execute("UPDATE authors SET name = ?, sort = ? WHERE id = ?",
                         (a, author_to_author_sort(a), riga["id"]))
            esito["rinominate"] += 1
            return

        from ..services import author_cards
        if gemella is None:
            # Il nuovo autore e' la stessa persona col nome corretto: tiene il
            # collegamento della riga da cui nasce, come la riga rinominata
            # in Calibre. E la sua scheda di Wikipedia (C4 di F3): la scheda
            # e' della persona, e la riga vecchia tiene la sua per le altre
            # biblioteche, quindi se ne fa una copia.
            destinazione = conn.execute(
                "INSERT INTO authors (name, sort, link) VALUES (?, ?, ?)",
                (a, author_to_author_sort(a), riga["link"])).lastrowid
            author_cards.copy_card(conn, riga["id"], destinazione)
        else:
            destinazione = gemella["id"]
            if altrove:
                # La riga vecchia resta alle altre biblioteche con la sua
                # scheda; quella col nome nuovo, se non ne ha, ne riceve una
                # copia (e' la stessa persona).
                author_cards.copy_card(conn, riga["id"], destinazione)
            else:
                # La riga vecchia sta per sparire: delle due schede ne resta
                # una, la piu' completa, sull'autore che resta.
                author_cards.merge_cards(conn, riga["id"], destinazione)

        segnaposti = ",".join("?" * len(qui))
        # La posizione resta quella che era: il libro tiene l'ordine dei suoi
        # autori. Un libro che li aveva gia' entrambi tiene quello che c'era
        # (OR IGNORE), e il legame doppio se ne va con la riga dopo.
        conn.execute(
            f"UPDATE OR IGNORE book_authors SET author_id = ? "
            f"WHERE author_id = ? AND book_id IN ({segnaposti})", (destinazione, riga["id"], *qui))
        conn.execute(f"DELETE FROM book_authors WHERE author_id = ? AND book_id IN ({segnaposti})",
                     (riga["id"], *qui))
        if gemella is None:
            esito["rinominate"] += 1
            return
        if not altrove:
            conn.execute("DELETE FROM authors WHERE id = ?", (riga["id"],))
        esito["unite"] += 1

    # ── Le letture per i servizi delle entita' e degli autori ───────────
    #
    # Prima i servizi (services/entita.py, services/author_stats_service.py,
    # api/authors.py) aprivano metadata.db da se'. Con la porta del catalogo
    # chiedono a lei: la SQL sul catalogo sta qui, in un posto solo, e
    # conosce la regola degli autori globali.

    def elenca_entita(self, tipo: str) -> list:
        """
        I valori di un tipo con quanti libri ciascuno, in questa
        biblioteca: la stessa risposta di `services.entita.elenca`.

        Per gli autori: quelli con almeno un libro qui. In Calibre c'erano
        anche gli autori rimasti senza libri (a zero); nel catalogo un
        autore senza libri non e' di nessuna biblioteca, e non compare.
        """
        if tipo not in _ENTITA:
            raise ValueError(f"Unknown entity type: {tipo!r}")
        tabella, legame, chiave = _ENTITA[tipo]
        lib_id = self.library_id
        with self._conn() as conn:
            if tipo == "autori":
                righe = conn.execute(
                    "SELECT a.id AS id, a.name AS valore, COUNT(ba.book_id) AS libri "
                    "FROM authors a JOIN book_authors ba ON ba.author_id = a.id "
                    "JOIN live_books b ON b.id = ba.book_id AND b.library_id = ? "
                    "GROUP BY a.id ORDER BY a.name COLLATE NOCASE", (lib_id,)).fetchall()
            else:
                righe = conn.execute(
                    f"SELECT v.id AS id, v.name AS valore, COUNT(l.book_id) AS libri "
                    f"FROM {tabella} v LEFT JOIN {legame} l ON l.{chiave} = v.id "
                    f"AND l.book_id IN (SELECT id FROM live_books) "
                    f"WHERE v.library_id = ? GROUP BY v.id ORDER BY v.name COLLATE NOCASE",
                    (lib_id,)).fetchall()
        return [{"id": r["id"], "valore": r["valore"], "libri": r["libri"]} for r in righe]

    def author_book_counts(self) -> dict:
        """Nome dell'autore → quanti libri ha in questa biblioteca."""
        return {v["valore"]: v["libri"] for v in self.elenca_entita("autori")}

    def author_page_totals(self) -> dict:
        """
        Nome dell'autore → somma delle pagine stimate dei suoi libri in
        questa biblioteca (la colonna `pages`); un libro senza valore conta
        zero. Stessa risposta del conto di author_stats_service sul
        metadata.db.
        """
        from ..calibre.connection import PAGE_COUNT_COLUMN_LABEL
        lib_id = self.library_id
        with self._conn() as conn:
            col = conn.execute("SELECT id FROM custom_columns WHERE library_id = ? AND label = ?",
                               (lib_id, PAGE_COUNT_COLUMN_LABEL)).fetchone()
            if not col:
                return {}
            righe = conn.execute(
                "SELECT a.name AS name, SUM(COALESCE(v.v_int, v.v_real)) AS total_pages "
                "FROM authors a JOIN book_authors ba ON ba.author_id = a.id "
                "JOIN live_books b ON b.id = ba.book_id AND b.library_id = ? "
                "LEFT JOIN custom_values v ON v.book_id = ba.book_id AND v.column_id = ? "
                "GROUP BY a.id", (lib_id, col["id"])).fetchall()
        return {r["name"]: r["total_pages"] or 0 for r in righe}
