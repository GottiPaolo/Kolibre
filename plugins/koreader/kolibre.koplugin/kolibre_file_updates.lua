-- Kolibre — KOReader plugin.
-- Copyright (C) 2026 Paolo Gotti. GNU AGPL-3.0-or-later; see the LICENSE and
-- NOTICE files next to this one.

--[[--
Il file di un libro sostituito sul lettore senza perdere la lettura, e il
file di un libro mandato al server quando lo chiede (plugin 1.0.6, piano
«metadati nel file EPUB», 30/11/2026).

**Da zero.** Il server sta per riscrivere i file EPUB quando cambiano i
metadati: cambia solo l'OPF (titolo, autori, serie...), i capitoli restano
identici. La copia sul lettore allora non e' piu' uguale a quella del
server. Fino alla 1.0.5 l'unico modo di sostituire un file era
`_deleteManagedBook` piu' un download, e `_deleteManagedBook` toglie anche
la `.sdr`: la cartella in cui KOReader tiene posizione, note, statistiche e
l'impronta del libro (`partial_md5_checksum`). Cioe' perdeva la lettura.

**Che cosa si e' visto su KOReader vero** (prova
`le_note_dopo_una_riscrittura`, 15/15 su 2025.08 e 2026.03): se il file si
sostituisce al suo posto e la `.sdr` resta, KOReader continua a leggere
l'impronta VECCHIA dalla `.sdr` (readerui.lua la calcola solo quando manca),
quindi statistiche e sync proseguono; e le note restano valide perche' i
capitoli sono gli stessi.

────────────────────────────────────────────────────────────────────────
A. LA SOSTITUZIONE (`replaces` nella risposta all'handshake)
────────────────────────────────────────────────────────────────────────

Per ogni voce:
  1. il libro aperto non si tocca (la regola F3: un libro aperto durante la
     Sync non si tocca mai) → «deferred», e il server la riproporra';
  2. il file nuovo scende in `<percorso>.part`, con il download di sempre
     (`api:downloadTo`, che a sua volta scrive su un parziale e rinomina);
  3. l'impronta del `.part` deve essere quella annunciata
     (`expected_hash`), altrimenti il `.part` si butta → «failed»;
  4. se il libro deve cambiare posto, si sposta come fa il riordino
     (`kolibre_riordino.sposta`: rename e `DocSettings.updateLocation`,
     cosi' la `.sdr` viene dietro);
  5. il `.part` si rinomina sopra il file vecchio;
  6. la `.sdr` NON si tocca, e `partial_md5_checksum` non si azzera mai;
  7. il manifesto prende il percorso e l'impronta nuovi;
  8. le cache di KOReader che descrivono il file si dimenticano di lui;
  9. → «replaced», con l'impronta misurata e il percorso finale.

**Perche' non `_deleteManagedBook`.** E' la funzione delle rimozioni vere, e
la sua prima cosa dopo il file e' `DocSettings.updateLocation(path)` senza
percorso nuovo: per KOReader vuol dire «il libro e' stato cancellato,
cancella anche i suoi metadati». Qui non si chiama mai.

**Il caso «hash».** Con l'impostazione di KOReader «metadati in una
cartella per impronta» (`document_metadata_folder = "hash"`) la `.sdr` sta
in `docsettings_hash/ab/abcd....sdr`, e il nome e' l'impronta del CONTENUTO
del file: cambiando il contenuto, KOReader la cercherebbe sotto l'impronta
nuova e non la troverebbe piu'. Per quel solo caso la cartella si rinomina
sull'impronta nuova (il contenuto resta quello). Limite noto: KOReader
ricorda in memoria l'impronta di ogni percorso gia' guardato
(`doc_hash_cache` in docsettings.lua, mai svuotata), quindi fino al
riavvio di KOReader potrebbe cercare la `.sdr` sotto il nome vecchio.

**Dove va il libro** (punto 4). Il percorso lo decide il plugin con le sue
regole, come per un libro nuovo (`books_dir/<Autore>/<Titolo>.<ext>`), e
solo se il titolo o l'autore sono cambiati rispetto al manifesto: un libro
il cui nome non si ricalcola piu' uguale per convenzioni vecchie resta
dov'e', come nel riordino (88 libri su 211 sul Kindle di Paolo). Il
`new_path` del server si usa solo quando il plugin non ha di che calcolare
(manca il titolo nella voce), e solo se sta dentro la cartella dei libri.

────────────────────────────────────────────────────────────────────────
B. IL FILE CHIESTO DAL SERVER (`file_requests`)
────────────────────────────────────────────────────────────────────────

Il server vuole la copia del lettore cosi' com'e', per confrontarla da se':
il lettore non calcola niente, carica il file grezzo
(`api:uploadFile`, che lo legge dal disco a pezzi). Al massimo
`MAX_FILE_REQUESTS` per Sync; il libro aperto si rimanda, il file che non
c'e' si dice.

────────────────────────────────────────────────────────────────────────
C. IL LIBRO CHE CAMBIA NOME (`moves`, F2, 30/11/2026)
────────────────────────────────────────────────────────────────────────

Sul server il libro e' passato a un altro (biblioteca, id) — «Copia ed
elimina» verso un'altra biblioteca, o l'accorpamento di due doppioni — e il
file di arrivo e' lo stesso della copia sul lettore (stessa impronta, o
stessi capitoli). Il server lo dice con `{from, to}`: la voce del manifesto
`from` diventa `to`, con titolo e autore nuovi. Il FILE RESTA DOV'E', e la
`.sdr` non si tocca (decisione di Paolo: la strada piu' semplice; il file
cambia posto, se deve, alla prossima sovrascrittura). Niente scende dalla
rete, quindi anche il libro aperto si rinomina: il suo file non cambia.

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
local KolibreRiordino = require("kolibre_riordino")

local FileUpdates = {}

--: Le capacita' che il lettore dichiara nell'handshake (`capabilities`):
--  il server manda `replaces` e `file_requests` solo a chi le ha.
FileUpdates.CAPABILITIES = { "replace_keep_sidecar", "send_file", "move_identity" }

--: Quanti file si mandano al massimo in una Sync: sono libri interi, e su
--  un WiFi lento di un Kindle dieci sono gia' qualche minuto.
FileUpdates.MAX_FILE_REQUESTS = 10

local function isFile(path)
    return type(path) == "string" and lfs.attributes(path, "mode") == "file"
end

local function parentDir(path)
    return path:match("^(.*)/[^/]+$")
end

local function openDocumentPath(self)
    return self.ui and self.ui.document and self.ui.document.file or nil
end

-- Il percorso del libro sul lettore: prima il manifesto, poi quello che dice
-- il server (stesso ordine di `_applyDeletions`).
local function resolveLocalPath(self, item)
    local key = KolibreManifest.bookKey(item.library, item.calibre_book_id, item.format)
    local entry = self.manifest:get(key)
    local path = (entry and entry.path) or item.local_path
    return path, key, entry
end

-- Il percorso che il libro deve avere dopo la sostituzione. Vedi «Dove va il
-- libro» in testa.
function FileUpdates.targetPath(self, item, current_path, entry, sanitize)
    local books_dir = self.books_dir
    local ext = current_path:match("%.([%w]+)$")
    -- Si calcola solo se il manifesto sa titolo e autore di prima: senza,
    -- non si sa se sono cambiati, e ricalcolare sposterebbe anche i libri
    -- col nome di una convenzione vecchia.
    if entry and type(entry.title) == "string" and type(item.title) == "string"
            and item.title ~= "" and ext then
        local old_author = entry.author
        local new_author = item.author
        if new_author == nil then new_author = old_author end
        if entry.title == item.title and (old_author or "") == (new_author or "") then
            return current_path
        end
        local dir = books_dir
        if (self.folder_layout or "author") == "author" and type(new_author) == "string" and new_author ~= "" then
            dir = books_dir .. "/" .. sanitize(new_author)
        end
        return dir .. "/" .. sanitize(item.title) .. "." .. ext:lower()
    end
    -- Ripiego: il percorso del server, purche' dentro la cartella dei libri.
    local server_path = item.new_path
    if type(server_path) == "string" and type(books_dir) == "string"
            and server_path:sub(1, #books_dir + 1) == books_dir .. "/"
            and not server_path:find("/%.%./") then
        return server_path
    end
    return current_path
end

-- La `.sdr` nella cartella «hash», se e' li' che KOReader la trova.
local function hashSidecarDir(DocSettings, path)
    local ok, sidecar, location = pcall(function() return DocSettings:findSidecarFile(path) end)
    if ok and location == "hash" and sidecar then
        return parentDir(sidecar)
    end
    return nil
end

-- Le cache che descrivono il file per percorso: la lista dei libri di
-- KOReader (BookList, dalla 2025.08) e le copertine/metadati di CoverBrowser
-- (bookinfo, chiave cartella+nome del file: NON si accorge da se' che il file
-- e' cambiato, verificato su 2025.08). `package.loaded` e non `require`: se
-- CoverBrowser e' spento non lo si carica per questo.
function FileUpdates.forgetCachedInfo(path)
    pcall(function() require("ui/widget/booklist").resetBookInfoCache(path) end)
    local bim = package.loaded["bookinfomanager"]
    if type(bim) == "table" and type(bim.deleteBookInfo) == "function" then
        pcall(function() bim:deleteBookInfo(path) end)
    end
end

--- Gli attrezzi di KOReader che servono a `replaceOne` (gli stessi che il
--- riordino riceve in `k`), presi veri. `sanitize` e' quella del plugin.
function FileUpdates.kit(sanitize)
    local function opt(name)
        local ok, mod = pcall(require, name)
        return ok and mod or nil
    end
    return {
        lfs = lfs, makePath = util.makePath, DocSettings = require("docsettings"),
        ReadHistory = opt("readhistory"), ReadCollection = opt("readcollection"),
        preferita = G_reader_settings and G_reader_settings:readSetting("document_metadata_folder", "doc") or "doc",
        sanitize = sanitize,
    }
end

--- Sostituisce UN libro. Torna la voce di ack.
function FileUpdates.replaceOne(self, item, k)
    local ack = {
        kind = "replace",
        book_id = item.book_id,
        library = item.library,
        calibre_book_id = item.calibre_book_id,
        format = item.format,
    }
    local function fail(err)
        ack.result = "failed"
        ack.error = tostring(err)
        logger.warn("Kolibre: sostituzione non riuscita per", tostring(item.title or item.calibre_book_id), ack.error)
        return ack
    end

    local current, key, entry = resolveLocalPath(self, item)
    if not isFile(current) then return fail("local file missing") end
    local target = FileUpdates.targetPath(self, item, current, entry, k.sanitize)

    -- 1. Il libro aperto non si tocca.
    local open = openDocumentPath(self)
    if open and (open == current or open == target) then
        ack.result = "deferred"
        return ack
    end

    if type(item.expected_hash) ~= "string" or item.expected_hash == "" then
        return fail("no expected hash")
    end
    if type(item.download_url) ~= "string" or item.download_url == "" then
        return fail("no download url")
    end
    if target ~= current and lfs.attributes(target, "mode") then
        return fail("destination exists")
    end

    -- 2. Il file nuovo accanto al vecchio.
    local part = current .. ".part"
    local ok_dl, dl_err = self.api:downloadTo(item.download_url, part)
    if not ok_dl or not isFile(part) then
        os.remove(part)
        return fail(dl_err or "download failed")
    end

    -- 3. L'impronta annunciata.
    local measured = util.partialMD5(part)
    if measured ~= item.expected_hash then
        os.remove(part)
        return fail("hash mismatch: expected " .. tostring(item.expected_hash) .. ", got " .. tostring(measured))
    end

    -- La `.sdr` per impronta va cercata PRIMA di cambiare il contenuto.
    local hash_sdr = hashSidecarDir(k.DocSettings, current)

    -- 4. Il trasloco, con la `.sdr` dietro.
    local final = current
    if target ~= current then
        local ok_mv, mv_err = KolibreRiordino.sposta(current, target, k)
        if not ok_mv then
            os.remove(part)
            return fail("move failed: " .. tostring(mv_err))
        end
        final = target
        if entry then
            entry.path = final
            self.manifest:set(key, entry, true)
        end
        FileUpdates.forgetCachedInfo(current)
    end

    -- 5. Il file nuovo al posto del vecchio. La `.sdr` resta com'e' (6).
    local ok_rn, rn_err = os.rename(part, final)
    if not ok_rn then
        os.remove(part)
        return fail("rename failed: " .. tostring(rn_err))
    end
    -- La cartella vecchia si toglie se e' rimasta senza libri: dopo il
    -- rename, perche' fino a li' c'era dentro il `.part`.
    if final ~= current and type(self._cleanupBookDir) == "function" then
        pcall(function() self:_cleanupBookDir(current) end)
    end

    if hash_sdr then
        local new_sdr = hash_sdr:gsub("/%x%x/%x+%.sdr$",
            "/" .. measured:sub(1, 2) .. "/" .. measured .. ".sdr")
        if new_sdr ~= hash_sdr and not lfs.attributes(new_sdr, "mode") then
            k.makePath(parentDir(new_sdr))
            os.rename(hash_sdr, new_sdr)
        end
    end

    -- 7. Il manifesto.
    local final_hash = util.partialMD5(final) or measured
    if entry then
        entry.path = final
        entry.hash = final_hash
        if type(item.title) == "string" and item.title ~= "" then entry.title = item.title end
        if type(item.author) == "string" and item.author ~= "" then entry.author = item.author end
        self.manifest:set(key, entry, true)
    else
        -- Un file che il plugin non conosceva: e' il «sovrascrivi» di una
        -- voce «da rivedere», che prima passava dal download e cosi' entrava
        -- nel manifesto. Ci entra anche qui, con la stessa forma di una
        -- consegna; il file resta dov'era (la scelta piu' semplice, come
        -- per il trasloco e l'accorpamento).
        self.manifest:set(key, {
            path = final,
            hash = final_hash,
            title = item.title,
            author = item.author,
            library = item.library,
            calibre_book_id = item.calibre_book_id,
            format = (item.format or ""):upper(),
            downloaded_at = os.time(),
        }, true)
    end

    -- 8. Le cache.
    FileUpdates.forgetCachedInfo(final)

    ack.result = "replaced"
    ack.hash = final_hash
    ack.path = final
    return ack
end

--- Fase 2.5 bis: tutte le sostituzioni. Torna (acks, quante sostituite).
function FileUpdates.applyReplaces(self, replaces, k)
    local acks, replaced = {}, 0
    for _idx, item in ipairs(replaces or {}) do
        local ok, ack = pcall(FileUpdates.replaceOne, self, item, k)
        if not ok then
            ack = { kind = "replace", book_id = item.book_id, library = item.library,
                    calibre_book_id = item.calibre_book_id, format = item.format,
                    result = "failed", error = tostring(ack) }
            os.remove((item.local_path or "") .. ".part")
        end
        if ack.result == "replaced" then replaced = replaced + 1 end
        table.insert(acks, ack)
    end
    return acks, replaced
end

-- L'identita' di un lato del trasloco, ripulita: nil se manca un pezzo.
local function moveSide(side)
    if type(side) ~= "table" or side.library == nil or side.calibre_book_id == nil then return nil end
    return {
        library = side.library,
        calibre_book_id = side.calibre_book_id,
        format = tostring(side.format or ""):upper(),
    }
end

--- Rinomina UNA voce del manifesto. Torna la voce di ack.
function FileUpdates.moveOne(self, item)
    local from, to = moveSide(item and item["from"]), moveSide(item and item.to)
    local ack = { kind = "move", book_id = item and item.book_id, ["from"] = from, to = to }
    local function fail(err)
        ack.result = "failed"
        ack.error = tostring(err)
        logger.warn("Kolibre: trasloco non riuscito per", tostring(item and item.title), ack.error)
        return ack
    end
    if not from or not to then return fail("incomplete identity") end

    local from_key = KolibreManifest.bookKey(from.library, from.calibre_book_id, from.format)
    local to_key = KolibreManifest.bookKey(to.library, to.calibre_book_id, to.format)
    local entry = self.manifest:get(from_key)
    local key = from_key
    if not entry then
        local gia = self.manifest:get(to_key)
        if gia then
            -- Gia' fatto (l'ack del giro prima non e' arrivato).
            ack.result = "moved"
            ack.path = gia.path
            ack.hash = gia.hash
            return ack
        end
        if type(item.local_path) == "string" and item.local_path ~= ""
                and type(self.manifest.findByPath) == "function" then
            entry, key = self.manifest:findByPath(item.local_path)
        end
        if not entry then return fail("not in the manifest") end
    end
    local other = self.manifest:get(to_key)
    if other and other ~= entry and other.path ~= entry.path then
        return fail("the new identity is already in the manifest")
    end

    -- Una copia della voce, non la stessa tabella: il manifesto la salva per
    -- chiave, e la vecchia si toglie solo dopo che la nuova e' scritta (se
    -- KOReader si chiude in mezzo resta un doppione, mai un buco).
    local moved = {}
    for k, v in pairs(entry) do moved[k] = v end
    moved.library = to.library
    moved.calibre_book_id = to.calibre_book_id
    moved.format = to.format ~= "" and to.format or moved.format
    if type(item.title) == "string" and item.title ~= "" then moved.title = item.title end
    if type(item.author) == "string" and item.author ~= "" then moved.author = item.author end
    self.manifest:set(to_key, moved, true)
    if key ~= to_key then self.manifest:remove(key) end

    ack.result = "moved"
    ack.path = moved.path
    ack.hash = moved.hash
    return ack
end

--- Tutti i traslochi. Torna (acks, quanti fatti).
function FileUpdates.applyMoves(self, moves)
    local acks, moved = {}, 0
    for _idx, item in ipairs(moves or {}) do
        local ok, ack = pcall(FileUpdates.moveOne, self, item)
        if not ok then
            ack = { kind = "move", book_id = item and item.book_id, ["from"] = item and item["from"],
                    to = item and item.to, result = "failed", error = tostring(ack) }
        end
        if ack.result == "moved" then moved = moved + 1 end
        table.insert(acks, ack)
    end
    return acks, moved
end

--- I file chiesti dal server. Torna gli ack. Le voci oltre il tetto non
--- hanno ack: restano in attesa sul server e tornano alla Sync dopo.
function FileUpdates.answerFileRequests(self, requests)
    local acks, attempted = {}, 0
    local open = openDocumentPath(self)
    for _idx, item in ipairs(requests or {}) do
        if attempted >= FileUpdates.MAX_FILE_REQUESTS then break end
        local ack = { kind = "file_request", request_id = item.request_id }
        local path = resolveLocalPath(self, item)
        if open and (open == path or open == item.local_path) then
            ack.result = "deferred"
        elseif not isFile(path) then
            ack.result = "missing"
        elseif type(item.upload_url) ~= "string" or item.upload_url == "" then
            ack.result = "failed"
            ack.error = "no upload url"
        else
            attempted = attempted + 1
            local ok, err = self.api:uploadFile(item.upload_url, path)
            if ok then
                ack.result = "sent"
            else
                ack.result = "failed"
                ack.error = tostring(err or "upload failed")
            end
        end
        table.insert(acks, ack)
    end
    return acks
end

return FileUpdates
