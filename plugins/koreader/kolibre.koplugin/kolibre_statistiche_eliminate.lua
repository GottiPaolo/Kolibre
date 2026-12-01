-- Kolibre — KOReader plugin.
-- Copyright (C) 2026 Paolo Gotti. GNU AGPL-3.0-or-later; see the LICENSE and
-- NOTICE files next to this one.

--[[--
Le statistiche dei libri eliminati dalla biblioteca, tolte dal lettore
(D3, Paolo 01/12/2026, plugin 1.0.8).

**Da zero.** KOReader tiene le statistiche di lettura in
`statistics.sqlite3`, in due tabelle: `book` (un libro per riga, con la sua
impronta `md5`) e `page_stat_data` (una riga per pagina letta, legata al
libro da `id_book`). Le tiene per sempre, anche dopo che il file del libro
e' stato cancellato. Quando un libro si elimina dalla biblioteca, il server
toglie le sue sessioni; ma il server conserva anche una copia di questo file
(il «deposito») e la rielabora a ogni giro, e senza questo modulo le righe
del libro eliminato tornerebbero come «Sessioni senza libro».

Il server manda nell'handshake `stats_purges`: per ogni libro eliminato le
sue impronte (tutte: dopo una sostituzione KOReader tiene nella `.sdr`
quella vecchia, e le statistiche vivono sotto quella). Qui:
  1. il libro aperto non si tocca: il plugin delle statistiche di KOReader
     tiene in memoria il suo `id` e ci scrive righe nuove, che finirebbero
     legate a un libro che non c'e' piu'. Si risponde «deferred» e il
     server lo rimanda alla Sync dopo (la stessa regola delle rimozioni);
  2. le altre: le stesse due DELETE che KOReader fa per «Reset statistics»
     (`ReaderStatistics:deleteBook`), per impronta invece che per id,
     dentro una transazione: o tutte o nessuna;
  3. «purged» col numero di righe tolte. Solo dopo questa risposta il server
     toglie le stesse righe dalla sua copia: se lo facesse prima, il conto
     delle righe non tornerebbe e il lettore ricaricherebbe il file intero,
     righe comprese.

Senza `statistics.sqlite3` (statistiche mai attivate) non c'e' niente da
togliere: «purged» con zero righe. Senza `lua-ljsqlite3` si risponde
«failed» e l'ordine resta sul server.

Il modulo non sa niente di UIManager: riceve gli ordini, il percorso del
file, l'impronta del libro aperto e la libreria sqlite, e cosi' si prova
con `luajit` e basta (`prove/le_statistiche_dei_libri_eliminati.lua`).
L'API di `lua-ljsqlite3` usata qui (`open`, `exec`, `prepare`, `bind`,
`step`, `reset`, `close`, `rowexec`) e' verificata su KOReader 2025.08 e
2026.03, ed e' la stessa che usa il plugin delle statistiche.
]]

local M = {}

--: Il nome che il server riconosce in `file_results`.
M.KIND = "stats_purge"

local function contiene(lista, valore)
    if not valore then return false end
    for _i, v in ipairs(lista or {}) do
        if v == valore then return true end
    end
    return false
end

local function esiste(lfs, percorso)
    return lfs.attributes(percorso, "mode") == "file"
end

-- Toglie le righe di queste impronte; torna quante righe di page_stat_data
-- sono uscite. Solleva un errore se qualcosa va storto (la transazione si
-- annulla da chi chiama).
local function togli(conn, hashes)
    local tolte = 0
    local aperte = {}
    local function prepara(sql)
        local st = conn:prepare(sql)
        table.insert(aperte, st)
        return st
    end
    local ok, err = pcall(function()
        local conta = prepara(
            "SELECT count(*) FROM page_stat_data WHERE id_book IN (SELECT id FROM book WHERE md5 = ?);")
        local righe = prepara(
            "DELETE FROM page_stat_data WHERE id_book IN (SELECT id FROM book WHERE md5 = ?);")
        local libri = prepara("DELETE FROM book WHERE md5 = ?;")
        for _i, h in ipairs(hashes) do
            if type(h) == "string" and h ~= "" then
                local r = conta:reset():bind(h):step()
                tolte = tolte + (tonumber(r and r[1]) or 0)
                righe:reset():bind(h):step()
                libri:reset():bind(h):step()
            end
        end
    end)
    -- Le istruzioni si chiudono sempre, anche dopo un errore: una lasciata
    -- aperta impedisce di chiudere il database.
    for _i, st in ipairs(aperte) do pcall(function() st:close() end) end
    if not ok then error(err, 0) end
    return tolte
end

--- Applica gli ordini. `ambiente` = {SQ3, lfs, db_path, open_md5, logger?}.
--- Torna la lista degli esiti da mettere in `file_results`.
function M.applica(ordini, ambiente)
    local esiti = {}
    if type(ordini) ~= "table" or #ordini == 0 then return esiti end
    local SQ3, lfs, db_path = ambiente.SQ3, ambiente.lfs, ambiente.db_path
    local presente = db_path and lfs and esiste(lfs, db_path)

    for _i, ordine in ipairs(ordini) do
        local esito = { kind = M.KIND, ids = ordine.ids or {} }
        local hashes = ordine.hashes or {}
        if contiene(hashes, ambiente.open_md5) then
            esito.result = "deferred"
        elseif not presente then
            esito.result = "purged"
            esito.rows = 0
        elseif not SQ3 then
            esito.result = "failed"
            esito.error = "lua-ljsqlite3 not available"
        else
            local conn
            local ok, err = pcall(function()
                conn = SQ3.open(db_path)
                conn:exec("BEGIN;")
                local tolte = togli(conn, hashes)
                conn:exec("COMMIT;")
                esito.rows = tolte
            end)
            if ok then
                esito.result = "purged"
            else
                if conn then pcall(function() conn:exec("ROLLBACK;") end) end
                esito.result = "failed"
                esito.error = tostring(err)
                esito.rows = nil
                if ambiente.logger then
                    ambiente.logger.warn("Kolibre: statistiche del libro eliminato non tolte:", tostring(err))
                end
            end
            if conn then pcall(function() conn:close() end) end
        end
        table.insert(esiti, esito)
    end
    return esiti
end

return M
