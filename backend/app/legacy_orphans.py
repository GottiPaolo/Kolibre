"""
Le righe orfane della 1.x, tolte (o sciolte) prima del catalogo della 2.0.

**Da zero.** Nella 1.x le chiavi esterne di app.db erano dichiarate
(`ondelete="CASCADE"`, `"SET NULL"`) ma SQLite non le applicava: il
`PRAGMA foreign_keys` non si accendeva. E cancellare un utente, un lettore
o una biblioteca puliva a mano solo alcune tabelle figlie:
  * `delete_user` cancellava, con la cascata dell'ORM, i lettori (con la
    loro `sync_queue`), le note e le sessioni di lettura, e basta;
  * `delete_device` puliva `sync_queue`, `device_books` e
    `device_sync_history`, e basta;
  * `delete_library` non toccava `library_permissions`.
Le altre righe restavano, con un numero che non punta a niente.

**Perche' fermano la 2.0.** La verifica della migrazione 24
(`catalog/import_calibre.verify`) conta TUTTE le violazioni delle chiavi
esterne di app.db, e con una sola il catalogo non diventa quello vivo:
l'avvio si ferma. Un impianto della 1.x in cui si era cancellato un utente
o una biblioteca condivisa non partiva piu' (trovato il 14/12/2026).

**Che cosa si fa, regola per regola** (classificazione approvata il
14/12/2026, condizioni di pm). Sono tutte e 45 le chiavi esterne della 1.7.0:
  * si TOLGONO le righe che senza il padre non vogliono dire niente: i dati
    di una persona cancellata (la cancellazione era la scelta di chi l'ha
    fatta), lo stato tecnico di un lettore cancellato, i permessi su una
    biblioteca cancellata, le biografie di una scheda che non c'e' piu';
  * si mette a NULL il riferimento quando la riga vale anche senza: una
    biblioteca senza proprietario resta una biblioteca, un libro in sala
    d'attesa resta li', una nota o una posizione di lettura restano della
    persona anche senza il lettore, e lo stato delle note consegnate a
    Obsidian resta (toglierlo le farebbe riconsegnare).

**Le righe di un lettore cancellato che sono dati di una persona viva**,
con la colonna del lettore NOT NULL (`letture_di_pagina`,
`vocabulary_entries`, `orphan_highlights`, `orphan_reading_sessions`): non
si possono sciogliere, e si tolgono anche loro. E' una perdita vera
(pagine lette, parole, note in attesa), decisa a ragion veduta (Q77,
14/12/2026): l'alternativa era un lettore segnaposto per persona.

Si chiama dentro la transazione della migrazione 24, DOPO la sua copia di
app.db e PRIMA dell'importazione. Ogni regola vale solo se la tabella e le
colonne ci sono: un impianto che non le ha mai avute non ha niente da fare.
"""

#: (tabella, colonna, tabella padre, azione). Tutti i padri si cercano per `id`.
RULES = (
    # A. Figli di un utente cancellato.
    ("book_reading_coverage", "user_id", "users", "delete"),
    ("clienti_di_appunti", "user_id", "users", "delete"),
    ("decisioni_di_appunti", "user_id", "users", "delete"),
    ("decisioni_di_nota", "user_id", "users", "delete"),
    ("devices", "user_id", "users", "delete"),
    ("highlights", "user_id", "users", "delete"),
    ("inviti_accoppiamento", "user_id", "users", "delete"),
    ("letture_di_pagina", "user_id", "users", "delete"),
    ("library_permissions", "user_id", "users", "delete"),
    ("orphan_highlights", "user_id", "users", "delete"),
    ("orphan_reading_sessions", "user_id", "users", "delete"),
    ("preferenze_utente", "user_id", "users", "delete"),
    ("reading_positions", "user_id", "users", "delete"),
    ("reading_sessions", "user_id", "users", "delete"),
    ("saved_charts", "user_id", "users", "delete"),
    ("stats_cache", "user_id", "users", "delete"),
    ("suggerimenti_rifiutati", "user_id", "users", "delete"),
    ("token_applicazione", "user_id", "users", "delete"),
    ("vocabulary_entries", "user_id", "users", "delete"),
    ("web_vocabulary_entries", "user_id", "users", "delete"),
    ("libraries", "owner_id", "users", "null"),
    ("ingested_books", "user_id", "users", "null"),
    ("stats_hash_discards", "discarded_by_user_id", "users", "null"),
    ("stats_hash_pairings", "paired_by_user_id", "users", "null"),
    # B1. Lo stato tecnico di un lettore cancellato.
    ("device_books", "device_id", "devices", "delete"),
    ("device_conflicts", "device_id", "devices", "delete"),
    ("device_file_requests", "device_id", "devices", "delete"),
    ("device_flagged_books", "device_id", "devices", "delete"),
    ("device_restore_requests", "source_device_id", "devices", "delete"),
    ("device_restore_requests", "target_device_id", "devices", "delete"),
    ("device_stats_purges", "device_id", "devices", "delete"),
    ("device_sync_history", "device_id", "devices", "delete"),
    ("file_sul_dispositivo", "device_id", "devices", "delete"),
    ("sync_queue", "device_id", "devices", "delete"),
    # B3. Pagine lette, vocabolario, note e sessioni in attesa di un libro,
    # di un lettore cancellato mentre la persona c'e' ancora. La colonna del
    # lettore e' NOT NULL, quindi non si possono sciogliere: si tolgono
    # (Q77, 14/12/2026).
    ("letture_di_pagina", "device_id", "devices", "delete"),
    ("vocabulary_entries", "device_id", "devices", "delete"),
    ("orphan_highlights", "device_id", "devices", "delete"),
    ("orphan_reading_sessions", "device_id", "devices", "delete"),
    # B2. Note e posizioni restano della persona, senza il lettore.
    ("highlights", "device_id", "devices", "null"),
    ("reading_positions", "device_id", "devices", "null"),
    # C. I permessi su una biblioteca cancellata.
    ("library_permissions", "library_id", "libraries", "delete"),
    # D. Lo stato delle note consegnate resta, senza il token.
    ("clienti_di_appunti", "token_id", "token_applicazione", "null"),
    # I figli di un cliente tolto dalla regola A: senza il cliente non
    # vogliono dire niente.
    ("blocchi_di_appunti", "cliente_id", "clienti_di_appunti", "delete"),
    ("note_consegnate", "cliente_id", "clienti_di_appunti", "delete"),
    # E. Le biografie di una scheda d'autore che non c'e' piu'.
    ("author_bios", "author_metadata_id", "author_metadata", "delete"),
)

#: Togliere un lettore (regola A) fa nascere orfani suoi (regole B), e
#: togliere un cliente quelli dei suoi blocchi: si ripassa finche' non cambia
#: niente. Tre giri bastano (utente → lettore o cliente → figli); il tetto
#: e' una cintura.
MAX_PASSES = 5


def _columns(conn, table: str) -> set:
    return {r[1] for r in conn.exec_driver_sql(f"PRAGMA table_info('{table}')").fetchall()}


def clean(conn) -> dict:
    """
    Applica le regole su `conn` (una connessione dentro una transazione).
    Torna {"tabella.colonna": {"deleted": n} o {"nulled": n}} solo per le
    regole che hanno fatto qualcosa: conti, mai id ne' nomi.
    """
    esistono = {}
    conti: dict = {}
    for _giro in range(MAX_PASSES):
        cambiate = 0
        for table, column, parent, action in RULES:
            for t in (table, parent):
                if t not in esistono:
                    esistono[t] = _columns(conn, t)
            if column not in esistono[table] or "id" not in esistono[parent]:
                continue
            orfana = (f'"{column}" IS NOT NULL AND "{column}" NOT IN (SELECT id FROM "{parent}")')
            if action == "delete":
                n = conn.exec_driver_sql(f'DELETE FROM "{table}" WHERE {orfana}').rowcount
                chiave = "deleted"
            else:
                n = conn.exec_driver_sql(f'UPDATE "{table}" SET "{column}" = NULL WHERE {orfana}').rowcount
                chiave = "nulled"
            if n:
                cambiate += n
                voce = conti.setdefault(f"{table}.{column}", {})
                voce[chiave] = voce.get(chiave, 0) + n
        if not cambiate:
            break
    return conti


def describe(conti: dict) -> str:
    """La riga del registro: il conto per tabella, senza id ne' nomi."""
    if not conti:
        return ""
    pezzi = [f"{k} {azione} {n}" for k, v in sorted(conti.items()) for azione, n in sorted(v.items())]
    return "Orphan rows left by 1.x cleaned before the catalog import: " + ", ".join(pezzi) + "."
