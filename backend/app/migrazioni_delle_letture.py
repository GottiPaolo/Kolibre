"""
Le migrazioni 43 e 44 delle statistiche (tappa T1, dicembre 2026).

**Da zero.** Fino alla T1 le letture misurate in caratteri stavano in
`letture_di_pagina`: solo pagine e note, solo dal plugin KOReader (formato 1),
legate al lettore con una cascata, cosi' che eliminare un lettore portava via
le sue letture. Dalla T1 le righe stanno in `righe_di_lettura`, legate a una
**fonte** (`fonti_di_lettura`) che sopravvive al lettore (Q78), con un numero
di riga per la conferma (formato 2) e una tabella per le righe rifiutate.
Vedi models.FonteDiLettura e models.RigaDiLettura.

- **43:** le quattro tabelle nuove (le crea gia' `create_all` all'avvio; qui
  si controlla che ci siano) e una fonte per ogni lettore che non l'ha.
- **44:** la copia di `letture_di_pagina` in `righe_di_lettura`, riga per
  riga, poi via `letture_di_pagina`.

Tutte e due **idempotenti** (rifatte, non fanno niente) e con **la copia di
app.db prima di scrivere**, solo se c'e' qualcosa da scrivere. Su un database
nuovo non fanno niente: `letture_di_pagina` non nasce piu', e i lettori non
ci sono ancora.
"""

import os
from datetime import datetime

from . import database
from .logging_utils import log_message

#: Le tabelle nuove della T1, nell'ordine in cui si creano (le chiavi
#: esterne puntano all'indietro).
TABELLE_NUOVE = ("fonti_di_lettura", "righe_di_lettura", "righe_rifiutate", "mappe_dei_caratteri")

#: Gli stati di `letture_di_pagina` e quelli nuovi. `libro_assente` torna in
#: coda (NULL): la conversione lo riclassifica in `book_missing` o
#: `not_epub` (6.4), che prima erano uno stato solo.
STATI = {"exact": "exact", "senza_testo": "no_text", "failed": "failed", "libro_assente": None}


def _ce_la_tabella(conn, nome: str) -> bool:
    return conn.exec_driver_sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (nome,)).first() is not None


def _crea_le_tabelle() -> list:
    """Le tabelle nuove che mancano (create_all le ha gia' fatte all'avvio:
    questa e' la cintura per chi chiama la migrazione da solo)."""
    from . import models
    with database.engine.connect() as conn:
        mancanti = [t for t in TABELLE_NUOVE if not _ce_la_tabella(conn, t)]
    if mancanti:
        tabelle = [models.Base.metadata.tables[t] for t in mancanti]
        models.Base.metadata.create_all(bind=database.engine, tables=tabelle)
    return mancanti


def _lettori_senza_fonte(conn) -> list:
    return conn.exec_driver_sql(
        "SELECT d.id, d.user_id, d.name FROM devices d "
        "WHERE NOT EXISTS (SELECT 1 FROM fonti_di_lettura f WHERE f.device_id = d.id) "
        "ORDER BY d.id").fetchall()


def _inserisci_le_fonti(conn, lettori) -> int:
    adesso = datetime.utcnow().isoformat(sep=" ")
    for device_id, user_id, nome in lettori:
        conn.exec_driver_sql(
            "INSERT INTO fonti_di_lettura (user_id, device_id, tipo, nome, ultimo_n, created_at) "
            "VALUES (?, ?, 'device', ?, 0, ?)", (user_id, device_id, nome, adesso))
    return len(lettori)


def una_fonte_per_lettore() -> dict:
    """
    Migrazione 43: le tabelle delle righe di lettura, e una fonte per ogni
    lettore che c'e'.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-delle-fonti-di-lettura-<data>/`, solo se c'e' un lettore
    senza fonte. **Idempotente:** la seconda volta ogni lettore ha la sua
    fonte e non si fa niente, nemmeno la copia.
    """
    from .migrations import _copia_dell_app_db

    rapporto = {"tables_created": _crea_le_tabelle(), "sources_added": 0, "copy_before": None}
    with database.engine.connect() as conn:
        lettori = _lettori_senza_fonte(conn)
    if not lettori:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-delle-fonti-di-lettura-"))
    with database.engine.begin() as conn:
        # Si rilegge dentro la transazione: e' l'elenco che conta.
        rapporto["sources_added"] = _inserisci_le_fonti(conn, _lettori_senza_fonte(conn))
    log_message("info", "system", f"Migration 43 (reading sources): {rapporto}")
    return rapporto


def mancante_dal() -> dict:
    """
    Migrazione 45: la colonna `righe_di_lettura.mancante_dal`, da quando una
    riga e' `book_missing`, per il tetto del ritento (pm, 21/12/2026: ogni
    giorno per 30 giorni, poi ogni settimana, stop a 180 giorni; vedi
    letture_service.ritenta_fallite).

    Le righe gia' `book_missing` prendono come data il loro ultimo tentativo
    (`convertita_il`): e' la data piu' vecchia che si sa.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-di-mancante-dal-<data>/`, solo se manca la colonna o c'e'
    una riga da datare. **Idempotente:** la seconda volta non c'e' niente da
    fare, nemmeno la copia. Su un database nuovo la colonna nasce da
    create_all.
    """
    from .migrations import _copia_dell_app_db

    rapporto = {"added": False, "dated": 0, "copy_before": None}
    with database.engine.connect() as conn:
        if not _ce_la_tabella(conn, "righe_di_lettura"):
            return rapporto
        colonne = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(righe_di_lettura)")}
        manca = "mancante_dal" not in colonne
        da_datare = 0 if manca else conn.exec_driver_sql(
            "SELECT COUNT(*) FROM righe_di_lettura "
            "WHERE stato_conversione = 'book_missing' AND mancante_dal IS NULL").scalar()
    if not manca and not da_datare:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-di-mancante-dal-"))
    with database.engine.begin() as conn:
        if manca:
            conn.exec_driver_sql("ALTER TABLE righe_di_lettura ADD COLUMN mancante_dal DATETIME")
            rapporto["added"] = True
        rapporto["dated"] = conn.exec_driver_sql(
            "UPDATE righe_di_lettura SET mancante_dal = COALESCE(convertita_il, ricevuta_il) "
            "WHERE stato_conversione = 'book_missing' AND mancante_dal IS NULL").rowcount
    log_message("info", "system", f"Migration 45 (mancante_dal): {rapporto}")
    return rapporto


def lo_storico_di_koreader() -> dict:
    """
    Migrazione 47 (statistiche T3): lo storico di KOReader delle copie
    `statistics.sqlite3` entra in `righe_di_lettura`, con `origine =
    koreader_import`, solo prima del primo giorno del plugin di ogni fonte.
    Le regole stanno in services/import_koreader.py.

    **Un file che non si legge non ferma il server** (pm, 21/12/2026): la
    fonte si salta, e il rapporto e il registro lo dicono. La migrazione
    solleva solo se i conti di un file letto non tornano.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-dello-storico-di-koreader-<data>/`, solo se c'e' qualcosa
    da importare (lo si conta prima, a vuoto). **Idempotente:** rifatta, ogni
    riga e' gia' presente e non si scrive niente, nemmeno la copia.
    """
    from sqlalchemy.orm import Session
    from .migrations import _copia_dell_app_db
    from .services import import_koreader

    rapporto = {"imported": 0, "copy_before": None, "seconds": None, "skipped": [], "sources": [], "pairs": []}
    with database.engine.connect() as conn:
        if not _ce_la_tabella(conn, "fonti_di_lettura"):
            return rapporto
    contata = Session(bind=database.engine)
    try:
        a_vuoto = import_koreader.importa(contata, scrivi=False)
    finally:
        contata.close()
    rapporto["skipped"] = a_vuoto["skipped"]
    rapporto["pairs"] = a_vuoto["pairs"]
    if not sum(r["imported"] for r in a_vuoto["sources"]):
        rapporto["seconds"] = a_vuoto["seconds"]
        if rapporto["skipped"]:
            log_message("info", "system", f"Migration 47 (KOReader history): nothing to import; {rapporto}")
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-dello-storico-di-koreader-"))
    with database.engine.begin() as conn:
        sessione = Session(bind=conn)
        esito = import_koreader.importa(sessione, scrivi=True)
        sessione.flush()
    rapporto["imported"] = sum(r["imported"] for r in esito["sources"])
    rapporto["seconds"] = esito["seconds"]
    rapporto["skipped"] = esito["skipped"]
    rapporto["pairs"] = esito["pairs"]
    rapporto["sources"] = [
        {k: r[k] for k in ("source", "device", "before_plugin", "imported", "already_there",
                           "duplicates_of", "outside_library", "same_moment", "skipped")}
        for r in esito["sources"]]
    log_message("info", "system", f"Migration 47 (KOReader history imported): {rapporto}")
    return rapporto


def il_token_del_browser() -> dict:
    """
    Migrazione 48 (statistiche T4): la colonna `fonti_di_lettura.token_id`,
    il token del browser di una fonte `web`, con la chiave esterna in SET
    NULL e un indice unico (una fonte per browser).

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-del-token-del-browser-<data>/`, solo se la colonna manca.
    **Idempotente:** con la colonna gia' presente non fa niente (e su un
    database nuovo nasce da create_all).
    """
    from .migrations import _copia_dell_app_db

    rapporto = {"added": False, "copy_before": None}
    with database.engine.connect() as conn:
        if not _ce_la_tabella(conn, "fonti_di_lettura"):
            return rapporto
        colonne = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(fonti_di_lettura)")}
    if "token_id" in colonne:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-del-token-del-browser-"))
    with database.engine.begin() as conn:
        conn.exec_driver_sql(
            "ALTER TABLE fonti_di_lettura ADD COLUMN token_id INTEGER "
            "REFERENCES token_applicazione (id) ON DELETE SET NULL")
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_fonti_di_lettura_token ON fonti_di_lettura (token_id)")
        rapporto["added"] = True
    log_message("info", "system", f"Migration 48 (browser token on reading sources): {rapporto}")
    return rapporto


#: Le note del formato 1 da sistemare: il bersaglio sta ancora in `fine`,
#: o hanno un `carattere_fine` calcolato da li'.
_NOTE_DA_SISTEMARE = ("tipo = 'note' AND formato = 1 AND (fine IS NOT NULL OR carattere_fine IS NOT NULL)")


def _impronta_dei_valori(conn, sql: str) -> tuple:
    """(quanti, hash) dei valori non vuoti di una query, ordinati: due
    insiemi di valori uguali danno la stessa coppia."""
    import hashlib
    valori = sorted(str(r[0]) for r in conn.exec_driver_sql(sql) if r[0] is not None)
    h = hashlib.sha256()
    for v in valori:
        h.update(v.encode("utf-8"))
        h.update(b"\0")
    return len(valori), h.hexdigest()


def _le_altre_righe(conn) -> tuple:
    """L'impronta delle righe che non sono note del formato 1: la 46 non le
    deve toccare."""
    return _impronta_dei_valori(
        conn, "SELECT id || '|' || COALESCE(fine, '') || '|' || COALESCE(carattere_fine, '') || '|' "
              "|| COALESCE(bersaglio, '') FROM righe_di_lettura WHERE NOT (tipo = 'note' AND formato = 1)")


def il_bersaglio_della_nota() -> dict:
    """
    Migrazione 46: la colonna `righe_di_lettura.bersaglio`, dove sta la nota
    a cui porta il richiamo (formato 2, campo `target` delle righe `note`),
    e il bersaglio delle note del formato 1 spostato li'.

    **Perche'.** Nel formato 1 la riga di una nota portava il bersaglio in
    `xp_fine`, e la 44 l'ha copiato in `fine`: per le note `fine` non era la
    fine di una posizione, e la conversione ne ricavava un `carattere_fine`
    che non vuol dire niente. Qui, per le sole note del formato 1, `fine`
    passa in `bersaglio`, e `fine` e `carattere_fine` si svuotano. Le altre
    righe non si toccano.

    **La verifica e' dentro la transazione** (pm, 21/12/2026): stesse note
    prima e dopo; tanti `bersaglio` non vuoti dopo quanti `fine` non vuoti
    prima, con lo stesso hash dei valori ordinati; le altre righe identiche.
    Se non torna, la migrazione solleva e il server non parte.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-del-bersaglio-<data>/`, solo se c'e' qualcosa da fare.
    **Idempotente:** rifatta, non trova niente. Su un database nuovo la
    colonna nasce da create_all e non ci sono note da sistemare.
    """
    from .migrations import _copia_dell_app_db

    rapporto = {"added": False, "moved": 0, "copy_before": None}
    with database.engine.connect() as conn:
        if not _ce_la_tabella(conn, "righe_di_lettura"):
            return rapporto
        colonne = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(righe_di_lettura)")}
        manca = "bersaglio" not in colonne
        da_sistemare = conn.exec_driver_sql(
            f"SELECT COUNT(*) FROM righe_di_lettura WHERE {_NOTE_DA_SISTEMARE}").scalar()
    if not manca and not da_sistemare:
        return rapporto
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-del-bersaglio-"))
    with database.engine.begin() as conn:
        if manca:
            conn.exec_driver_sql("ALTER TABLE righe_di_lettura ADD COLUMN bersaglio VARCHAR")
            rapporto["added"] = True
        note_prima = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM righe_di_lettura WHERE tipo = 'note' AND formato = 1").scalar()
        fine_prima = _impronta_dei_valori(
            conn, "SELECT fine FROM righe_di_lettura WHERE tipo = 'note' AND formato = 1")
        bersagli_gia = _impronta_dei_valori(
            conn, "SELECT bersaglio FROM righe_di_lettura WHERE tipo = 'note' AND formato = 1")
        altre_prima = _le_altre_righe(conn)
        rapporto["moved"] = conn.exec_driver_sql(
            f"UPDATE righe_di_lettura SET bersaglio = COALESCE(fine, bersaglio), fine = NULL, "
            f"carattere_fine = NULL WHERE {_NOTE_DA_SISTEMARE}").rowcount
        note_dopo = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM righe_di_lettura WHERE tipo = 'note' AND formato = 1").scalar()
        bersagli_dopo = _impronta_dei_valori(
            conn, "SELECT bersaglio FROM righe_di_lettura WHERE tipo = 'note' AND formato = 1")
        rimaste = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM righe_di_lettura WHERE tipo = 'note' AND formato = 1 "
            "AND (fine IS NOT NULL OR carattere_fine IS NOT NULL)").scalar()
        altre_dopo = _le_altre_righe(conn)
        # Prima di questa migrazione nessuna nota del formato 1 aveva un
        # bersaglio: i bersagli dopo sono esattamente le fini di prima.
        atteso = fine_prima if bersagli_gia[0] == 0 else None
        if (note_dopo != note_prima or rimaste or altre_dopo != altre_prima
                or (atteso is not None and bersagli_dopo != atteso)):
            raise RuntimeError(
                f"Migration 46: the move does not match: notes {note_prima} -> {note_dopo}, "
                f"targets {fine_prima[0]} -> {bersagli_dopo[0]}, left {rimaste}, "
                f"other rows {'same' if altre_dopo == altre_prima else 'CHANGED'}")
        rapporto["notes"] = note_dopo
        rapporto["targets"] = bersagli_dopo[0]
    log_message("info", "system", f"Migration 46 (note target): {rapporto}")
    return rapporto


def _conteggi_vecchi(conn) -> dict:
    """I numeri di `letture_di_pagina` da confrontare con quelli copiati.
    `states` e' il conteggio per stato GIA' tradotto con STATI (uno stato
    che STATI non conosce resta col suo nome, e la verifica lo vede)."""
    r = conn.exec_driver_sql(
        "SELECT COUNT(*), COALESCE(SUM(durata), 0), "
        "SUM(book_id IS NULL), SUM(impronta IS NULL) FROM letture_di_pagina").first()
    stati: dict = {}
    for stato, quante in conn.exec_driver_sql(
            "SELECT stato_conversione, COUNT(*) FROM letture_di_pagina GROUP BY 1"):
        nuovo = STATI.get(stato, stato) if stato is not None else None
        stati[str(nuovo)] = stati.get(str(nuovo), 0) + quante
    return {"rows": r[0], "duration": r[1], "without_book": r[2] or 0, "without_fingerprint": r[3] or 0,
            "states": stati}


def _conteggi_copiati(conn) -> dict:
    r = conn.exec_driver_sql(
        "SELECT COUNT(*), COALESCE(SUM(durata), 0), "
        "SUM(book_id IS NULL), SUM(impronta IS NULL) FROM righe_di_lettura "
        "WHERE origine = 'plugin' AND formato = 1").first()
    stati = {str(s): q for s, q in conn.exec_driver_sql(
        "SELECT stato_conversione, COUNT(*) FROM righe_di_lettura "
        "WHERE origine = 'plugin' AND formato = 1 GROUP BY 1")}
    return {"rows": r[0], "duration": r[1], "without_book": r[2] or 0, "without_fingerprint": r[3] or 0,
            "states": stati}


def copia_le_letture_di_pagina() -> dict:
    """
    Migrazione 44: le righe di `letture_di_pagina` in `righe_di_lettura`,
    poi via la tabella vecchia.

    Ogni riga si copia con `origine = 'plugin'`, `formato = 1` e `n` vuoto,
    nella fonte del suo lettore; `p`/`n` diventano `page`/`note`, gli
    xpointer `inizio`/`fine` con `tipo_indirizzo = 'xpointer'`. Le righe
    senza libro si copiano col libro vuoto (Q97 (a), 16/12/2026). Gli stati
    si traducono (vedi STATI); `libro_assente` torna in coda.

    **La verifica e' dentro la transazione:** se il numero di righe, la
    somma delle durate, le righe senza libro, quelle senza impronta, o il
    conteggio per stato (tradotto: prima N `senza_testo`, dopo N `no_text`;
    `libro_assente` si somma alle righe in coda) non tornano, la migrazione solleva, niente si scrive, e il server non parte.

    **Prima di scrivere**, una copia di app.db in
    `DATA_DIR/prima-delle-righe-di-lettura-<data>/`. **Idempotente:** senza
    `letture_di_pagina` non c'e' niente da fare, nemmeno la copia.
    """
    from .migrations import _copia_dell_app_db

    rapporto = {"copied": 0, "requeued": 0, "copy_before": None, "before": None}
    with database.engine.connect() as conn:
        if not _ce_la_tabella(conn, "letture_di_pagina"):
            return rapporto
    _crea_le_tabelle()
    rapporto["copy_before"] = os.path.basename(_copia_dell_app_db("prima-delle-righe-di-lettura-"))
    with database.engine.begin() as conn:
        prima = _conteggi_vecchi(conn)
        rapporto["before"] = prima
        # Ogni lettore con righe ha la sua fonte (la 43 l'ha fatta; questa
        # e' la cintura per un lettore nato fra la 43 e la 44).
        _inserisci_le_fonti(conn, _lettori_senza_fonte(conn))
        # La copia e il DROP stanno nella stessa transazione: con la tabella
        # vecchia ancora li', la nuova non puo' avere righe di formato 1.
        gia = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM righe_di_lettura WHERE origine = 'plugin' AND formato = 1").scalar()
        if gia:
            raise RuntimeError(f"Migration 44: {gia} format-1 rows already in righe_di_lettura")
        conn.exec_driver_sql(
            "INSERT OR IGNORE INTO righe_di_lettura ("
            " fonte_id, user_id, n, sessione, tipo, istante, durata, book_id, impronta,"
            " inizio, fine, tipo_indirizzo, caratteri_dal_lettore, pagina, pagine,"
            " origine, formato, carattere_inizio, carattere_fine, caratteri_del_libro,"
            " stato_conversione, convertita_il, scarto_orologio, ricevuta_il) "
            "SELECT f.id, l.user_id, NULL, NULL,"
            " CASE l.genere WHEN 'p' THEN 'page' WHEN 'n' THEN 'note' ELSE l.genere END,"
            " l.istante, l.durata, l.book_id, l.impronta,"
            " l.xp_inizio, l.xp_fine, CASE WHEN l.xp_inizio IS NULL THEN NULL ELSE 'xpointer' END,"
            " l.caratteri_dal_dispositivo, l.pagina, l.totale_pagine,"
            " 'plugin', 1, l.carattere_inizio, l.carattere_fine, l.caratteri_del_libro,"
            " CASE l.stato_conversione WHEN 'exact' THEN 'exact' WHEN 'senza_testo' THEN 'no_text'"
            "  WHEN 'failed' THEN 'failed' ELSE NULL END,"
            " CASE WHEN l.stato_conversione = 'libro_assente' THEN NULL ELSE l.convertita_il END,"
            " NULL, l.created_at "
            "FROM letture_di_pagina l JOIN fonti_di_lettura f ON f.device_id = l.device_id "
            "ORDER BY l.id")
        dopo = _conteggi_copiati(conn)
        rapporto["copied"] = dopo["rows"]
        if dopo != prima:
            raise RuntimeError(f"Migration 44: the copy does not match: before {prima}, after {dopo}")
        rapporto["requeued"] = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM letture_di_pagina WHERE stato_conversione = 'libro_assente'").scalar()
        # Il primo giorno del plugin per ogni fonte: le righe di KOReader
        # prima di quel giorno verranno dalle sue statistiche (T3).
        conn.exec_driver_sql(
            "UPDATE fonti_di_lettura SET primo_giorno_plugin = ("
            " SELECT MIN(r.istante) FROM righe_di_lettura r"
            " WHERE r.fonte_id = fonti_di_lettura.id AND r.origine = 'plugin') "
            "WHERE primo_giorno_plugin IS NULL")
        conn.exec_driver_sql("DROP TABLE letture_di_pagina")
    log_message("info", "system", f"Migration 44 (reading rows copied): {rapporto}")
    return rapporto
