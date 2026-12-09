-- Kolibre — KOReader plugin.
-- Copyright (C) 2026 Paolo Gotti. GNU AGPL-3.0-or-later; see the LICENSE and
-- NOTICE files next to this one.

--[[--
Il libro che cambia nome sul server, applicato al manifesto del lettore
(`moves`, F2, 30/11/2026).

Fino alla 1.0.12 qui c'erano anche la sostituzione di un file tenendo la sua
`.sdr` («sovrascrivi», `replaces`) e l'invio del file al server quando lo
chiedeva (`file_requests`). Sono state tolte nella 1.0.13 («un'impronta
sola», 08/12/2026): sostituire il file tenendo la `.sdr` lasciava a KOReader
l'impronta vecchia, cioe' due impronte per lo stesso libro. Un file cambiato
sul server ora resta un'informazione; per riaverlo sul lettore c'e' solo
«elimina e reinvia», che prima di togliere il libro ne manda note e
posizione (`KolibreSync._mandaPrimaDiTogliere`).

────────────────────────────────────────────────────────────────────────
IL LIBRO CHE CAMBIA NOME (`moves`)
────────────────────────────────────────────────────────────────────────

Sul server il libro e' passato a un altro (biblioteca, id) — «Copia ed
elimina» verso un'altra biblioteca, o l'accorpamento di due doppioni — e il
file di arrivo e' lo stesso della copia sul lettore. Il server lo dice con
`{from, to}`: la voce del manifesto `from` diventa `to`, con titolo e autore
nuovi. Il FILE RESTA DOV'E', e la `.sdr` non si tocca. Niente scende dalla
rete, quindi anche il libro aperto si rinomina: il suo file non cambia.
L'impronta che torna nell'esito e' misurata sul file
(`KolibreManifest.misura`), mai ricordata.

Se la voce `from` non c'e': se c'e' gia' `to` (un ack andato perso, il
trasloco e' gia' fatto) → «moved»; se c'e' una voce col percorso del
server (`local_path`, per esempio una voce `hash:` della migrazione) si
rinomina quella; altrimenti «failed», e il server torna alla rimozione.

────────────────────────────────────────────────────────────────────────
GLI ESITI
────────────────────────────────────────────────────────────────────────

Tornano al server nella stessa `/sync/ack` delle rimozioni, in una lista a
parte, `file_results` (vedi `KolibreSync._sendAck`): un server che non la
conosce la ignora tutta, invece di contarne le voci come scartate.
]]

local lfs = require("libs/libkoreader-lfs")
local logger = require("logger")
local util = require("util")

local KolibreManifest = require("kolibre_manifest")

local FileUpdates = {}

--: Le capacita' che il lettore dichiara nell'handshake (`capabilities`).
--  Dalla 1.0.13 non ci sono piu' `replace_keep_sidecar` e `send_file`: il
--  server non manda piu' `replaces` ne' `file_requests`.
FileUpdates.CAPABILITIES = { "move_identity", "move_batch" }

-- L'identita' di un lato del trasloco, ripulita: nil se manca un pezzo.
local function moveSide(side)
    if type(side) ~= "table" or side.library == nil or side.calibre_book_id == nil then return nil end
    return {
        library = side.library,
        calibre_book_id = side.calibre_book_id,
        format = tostring(side.format or ""):upper(),
    }
end

--- Tutti i traslochi, IN DUE PASSI. Torna (acks, quanti fatti).
--
-- **Perche' due passi** (03/12/2026, Kolibre 2.0, cambio dell'id dei
-- libri). Applicati uno alla volta, due traslochi che si scambiano i nomi
-- si bloccano: A va sul nome di B mentre B c'e' ancora, e il primo viene
-- rifiutato («the new identity is already in the manifest»). Con il cambio
-- dell'id succede davvero: sulla copia dei dati veri 32 copie del Kindle
-- su 178 vanno su un nome che, in quel momento, e' di un'altra copia, con
-- catene fino a 3 (e fino a 5 su un altro lettore). Quindi:
--   1. si risolve ogni trasloco sul manifesto COM'E' ADESSO (la voce di
--      partenza, il ripiego per percorso, l'ack perso);
--   2. un nome di arrivo occupato va bene solo se la voce che lo occupa
--      parte anche lei in questo giro: si liberera';
--   3. si scrivono tutti insieme: prima le voci nuove, poi si tolgono le
--      chiavi di partenza che nessuno riusa. Con il manifesto vero e' una
--      scrittura sola (`applyRenames`), quindi niente buchi se KOReader si
--      chiude in mezzo.
-- L'ordine dei traslochi nella lista non conta piu', e anche i cicli
-- (A→B, B→A) si risolvono. Gli ack tornano nell'ordine della lista.
function FileUpdates.applyMoves(self, moves)
    local acks, piani = {}, {}
    local partenze = {}   -- chiave di partenza -> indice del piano
    local arrivi = {}     -- chiave di arrivo -> indice del piano

    -- 1. Si risolve ogni trasloco, senza scrivere niente.
    for idx, item in ipairs(moves or {}) do
        local ok, esito = pcall(function()
            local from, to = moveSide(item and item["from"]), moveSide(item and item.to)
            local ack = { kind = "move", book_id = item and item.book_id, ["from"] = from, to = to }
            if not from or not to then return { ack = ack, errore = "incomplete identity" } end
            local from_key = KolibreManifest.bookKey(from.library, from.calibre_book_id, from.format)
            local to_key = KolibreManifest.bookKey(to.library, to.calibre_book_id, to.format)
            local entry, key = self.manifest:get(from_key), from_key
            -- Il ripiego per percorso (una voce `hash:` della migrazione) vale
            -- solo se la chiave di arrivo non c'e': se c'e', e' l'ack perso.
            if not entry and not self.manifest:get(to_key) and type(item.local_path) == "string"
                    and item.local_path ~= "" and type(self.manifest.findByPath) == "function" then
                entry, key = self.manifest:findByPath(item.local_path)
                key = entry and key or from_key
            end
            return { ack = ack, item = item, to = to, from_key = from_key, to_key = to_key,
                     entry = entry, key = key }
        end)
        if not ok then
            esito = { ack = { kind = "move", book_id = item and item.book_id, ["from"] = item and item["from"],
                              to = item and item.to }, errore = tostring(esito) }
        end
        piani[idx] = esito
        if esito.entry then
            if partenze[esito.key] then
                esito.errore = "the same entry moves twice"
                esito.entry = nil
            else
                partenze[esito.key] = idx
            end
        end
    end

    -- 2. Le collisioni, guardando il giro intero. Un nome di arrivo
    -- occupato va bene solo se chi lo occupa parte anche lui, e riesce:
    -- se il suo trasloco cade, cade anche questo (altrimenti la sua voce
    -- sarebbe sovrascritta). Si ripete finche' niente cambia piu'.
    for _idx, piano in ipairs(piani) do
        if not piano.errore then
            local gia = self.manifest:get(piano.to_key)
            if not piano.entry then
                if gia and not partenze[piano.to_key] then
                    piano.gia_fatto = gia   -- l'ack del giro prima non e' arrivato
                else
                    piano.errore = "not in the manifest"
                end
            elseif arrivi[piano.to_key] then
                piano.errore = "two entries move to the same identity"
            else
                arrivi[piano.to_key] = true
            end
        end
    end
    local cambiato = true
    while cambiato do
        cambiato = false
        for _idx, piano in ipairs(piani) do
            if not piano.errore and piano.entry and piano.to_key ~= piano.key then
                local gia = self.manifest:get(piano.to_key)
                if gia and gia.path ~= piano.entry.path then
                    local chi = partenze[piano.to_key]
                    if not chi then
                        piano.errore = "the new identity is already in the manifest"
                        cambiato = true
                    elseif piani[chi].errore then
                        piano.errore = "the new identity is held by an entry that cannot move"
                        cambiato = true
                    end
                end
            end
        end
    end

    -- 3. Si scrive tutto insieme.
    local nuove, da_togliere = {}, {}
    for _idx, piano in ipairs(piani) do
        if not piano.errore and piano.entry then
            local moved = {}
            for k, v in pairs(piano.entry) do moved[k] = v end
            moved.library = piano.to.library
            moved.calibre_book_id = piano.to.calibre_book_id
            moved.format = piano.to.format ~= "" and piano.to.format or moved.format
            if type(piano.item.title) == "string" and piano.item.title ~= "" then moved.title = piano.item.title end
            if type(piano.item.author) == "string" and piano.item.author ~= "" then moved.author = piano.item.author end
            -- L'impronta che torna nell'ack si MISURA sul file (1.0.13): la
            -- voce ricordata era la strada da cui un'impronta vecchia tornava
            -- al server (il 01/12/2026, 130 copie di un Kindle).
            KolibreManifest.misura(moved, lfs, util.partialMD5)
            nuove[piano.to_key] = moved
            piano.moved = moved
        end
    end
    for key, _idx in pairs(partenze) do
        if not nuove[key] and not (piani[partenze[key]] or {}).errore then
            table.insert(da_togliere, key)
        end
    end
    local scritto, errore_di_scrittura = true, nil
    if next(nuove) ~= nil then
        scritto, errore_di_scrittura = pcall(function()
            if type(self.manifest.applyRenames) == "function" then
                self.manifest:applyRenames(nuove, da_togliere)
            else
                for key, voce in pairs(nuove) do self.manifest:set(key, voce, true) end
                for _i, key in ipairs(da_togliere) do self.manifest:remove(key) end
            end
        end)
    end

    local fatti = 0
    for _idx, piano in ipairs(piani) do
        local ack = piano.ack
        if piano.errore or (piano.moved and not scritto) then
            ack.result = "failed"
            ack.error = piano.errore or tostring(errore_di_scrittura)
            logger.warn("Kolibre: trasloco non riuscito per", tostring(piano.item and piano.item.title), ack.error)
        else
            local voce = piano.moved or piano.gia_fatto
            if piano.gia_fatto and select(2, KolibreManifest.misura(voce, lfs, util.partialMD5)) then
                pcall(function() self.manifest:salvaLeVoci() end)
            end
            ack.result = "moved"
            ack.path = voce.path
            -- Misurata (qui sopra o al primo passo); nil se il file manca o e'
            -- vuoto, e allora il server tiene quella che sapeva.
            ack.hash = KolibreManifest.misura(voce, lfs, util.partialMD5)
            fatti = fatti + 1
        end
        table.insert(acks, ack)
    end
    return acks, fatti
end

return FileUpdates
