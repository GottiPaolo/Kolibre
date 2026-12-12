-- Kolibre — KOReader plugin.
-- Copyright (C) 2026 Paolo Gotti. GNU AGPL-3.0-or-later; see the LICENSE and
-- NOTICE files next to this one.

--[[--
Il protocollo di sincronizzazione v2: il carico, gli ack, la chiusura.

**Trasloco, non riscrittura** (20/11/2026, revisione A2). Questi corpi
vivevano in main.lua — ~7.500 righe, ~170 metodi — e sono stati SPOSTATI qui
con i loro commenti, che portano date e decisioni. I metodi restano
raggiungibili sul plugin con gli stessi nomi: main.lua tiene una delega per
ciascuno (`function Kolibre:X(...) return KolibreSync.X(self, ...) end`),
quindi i chiamanti — menu', automazioni, gli altri moduli — non sono cambiati.
`self`, qui dentro, e' sempre l'istanza del plugin.

Qui dentro stanno:
  * la camminata della cartella dei libri (`_scanLocalBooks`) con la sua
    cache di sessione — vedi sotto;
  * la cassetta degli attrezzi del layout su disco (sanitizeFilename,
    doveScrivere, ensureDir, cartellaScrivibile, urlEncode), esportata
    perche' la usano anche main.lua e gli altri moduli: UNA definizione,
    non tre copie che divergono;
  * fase 0 del sync (`_buildSyncPayload`, `_diskUsage`, `_patchInstallate`),
    gli ack (`_sendAck`), le rimozioni (`_applyDeletions`), la conferma dei
    download e l'orchestrazione intera (`_syncNowRun`, `syncNow`,
    `syncBooksOnly`) fino alla POST /sync/finish.

────────────────────────────────────────────────────────────────────────
LA CAMMINATA SI FA UNA VOLTA PER SESSIONE (E6, 20/11/2026)
────────────────────────────────────────────────────────────────────────

Il difetto e' documentato nel docstring di `FileSulDispositivo`
(backend/app/models.py): la camminata della cartella si faceva in quattro
posti — inizializza libreria, spinta di tutte le annotazioni, carico della
sincronizzazione, calcolo dell'avanzamento — e OGNI volta il risultato si
buttava. Dentro un momento di automazione due azioni (push_pos_all e
pull_pos_all insieme) rifacevano la stessa camminata due volte di fila, con
un partialMD5 per file, su e-ink.

Adesso chi apre una sessione (`apriSessioneScansione`, chiamata da
`_runAutomationMoment` in main.lua) dichiara: «da qui alla chiusura, la
cartella e' una sola». La prima camminata si fa davvero e resta in
`self._scansione_di_sessione`; le successive la riusano. E' un cambiamento
di PRESTAZIONI, non di logica: fra le due camminate risparmiate nessuno
tocca l'insieme dei file dei libri (le posizioni scrivono sidecar, non
libri), quindi tutti i consumatori vedono lo stesso insieme di prima.
Fuori sessione niente cambia: ogni chiamata cammina, come sempre.
]]

local ConfirmBox  = require("ui/widget/confirmbox")
local InfoMessage = require("ui/widget/infomessage")
local UIManager   = require("ui/uimanager")
local lfs         = require("libs/libkoreader-lfs")
local logger      = require("logger")
local util        = require("util")
local sha2        = require("ffi/sha2")
local t           = require("kolibre_lingua").t
local KolibreFinestre = require("kolibre_finestre")
local KolibreManifest = require("kolibre_manifest")
local KolibrePercorsi = require("kolibre_percorsi")
-- Le rotte v1 (plugin 1.1.0): vedi la testa di quel file.
local Rotte = require("kolibre_rotte")
-- La conversione delle chiavi del manifesto, una volta sola prima del primo
-- handshake v1 (plugin 1.1.0, strada A): vedi la testa di quel file.
local KolibreConversione = require("kolibre_conversione")

local KolibreRimozioni = require("kolibre_rimozioni")
-- La sostituzione del file tenendo la `.sdr`, e i file chiesti dal server
-- (plugin 1.0.6): vedi la testa di quel file.
local KolibreFileUpdates = require("kolibre_file_updates")
-- Le statistiche dei libri eliminati dalla biblioteca (plugin 1.0.8, D3):
-- vedi la testa di quel file.
local KolibreStatisticheEliminate = require("kolibre_statistiche_eliminate")

local KolibreSync = {}

-- **Sotto il salvaschermo** (24/11/2026, punto c della Sync alla
-- sospensione). Sul Kindle il salvaschermo viene messo in coda e subito dopo
-- KOReader manda `Suspend`: la nostra Sync gira li' dentro, e da quando
-- `onSuspend` forza il disegno del salvaschermo PRIMA di cominciare, tutto
-- quello che la Sync mostra finirebbe sopra di lui: la barra, il riepilogo,
-- gli avvisi dei libri in sospeso. Finche' questo e' acceso la Sync e' muta.
-- Sta nel modulo e non su `self`: del plugin esistono due istanze.
KolibreSync._screensaver_up = false

function KolibreSync.setScreensaverUp(on)
    KolibreSync._screensaver_up = on and true or false
end

function KolibreSync.screensaverUp()
    return KolibreSync._screensaver_up
end

-- La versione dichiarata del plugin vive in main.lua (la legge anche il
-- server: backend/app/api/tools.py) e main.lua la consegna qui all'avvio.
local VERSION = nil
function KolibreSync.impostaVersione(v) VERSION = v end

-- Specchio di library_scanner.EBOOK_EXTENSIONS sul server (lista indicativa
-- del 23/11/2026): fb2 esce, md entra. Decide quali file locali del
-- lettore vengono riconosciuti e riportati al server.
KolibreSync.EBOOK_EXTENSIONS = { epub = true, pdf = true, mobi = true, azw3 = true, txt = true, md = true }
local EBOOK_EXTENSIONS = KolibreSync.EBOOK_EXTENSIONS

-- ── Local library scan ──

-- Walks self.books_dir (one level of subfolders, matching a typical
-- Author/Title layout, plus files directly in the root) and returns a flat
-- list of {path, format, hash}. Uses KOReader's own util.partialMD5, the
-- exact same hash the server computes server-side for the same file.
-- on_progress(count), if given, is called every few files so the caller can
-- keep the UI honest — this walk can take minutes on a device with many
-- books, and gives no other sign of life.
function KolibreSync._scanLocalBooks(self, on_progress)
    -- E6: dentro una sessione la prima camminata vale per tutte.
    local sessione = self._scansione_di_sessione
    if sessione and sessione.risultato then
        return sessione.risultato
    end
    local found = {}
    local scanned = 0

    local function scanDir(dir, depth)
        local ok, iter, dir_obj = pcall(lfs.dir, dir)
        if not ok or not iter then return end
        for entry in iter, dir_obj do
            -- "._Foo.epub" is an AppleDouble resource-fork stub Finder
            -- writes alongside every real file when copying to the device
            -- over USB — zero-byte, not a book, but has an ebook extension
            -- and used to get flagged as an unmatched "no_candidate" like a
            -- real missing book (confirmed: ~43% of one real device's
            -- flagged list was exactly this, not an actual matching gap).
            if entry ~= "." and entry ~= ".." and entry:sub(1, 2) ~= "._" then
                local full_path = dir .. "/" .. entry
                local mode = lfs.attributes(full_path, "mode")
                if mode == "directory" and depth < 2 then
                    scanDir(full_path, depth + 1)
                elseif mode == "file" then
                    local ext = entry:match("%.([%a%d]+)$")
                    if ext and EBOOK_EXTENSIONS[ext:lower()] then
                        local hash = util.partialMD5(full_path)
                        if hash then
                            table.insert(found, { path = full_path, format = ext:upper(), hash = hash })
                        end
                        scanned = scanned + 1
                        if on_progress and scanned % 15 == 0 then
                            on_progress(scanned)
                        end
                    end
                end
            end
        end
    end

    scanDir(self.books_dir, 0)
    if sessione then
        sessione.risultato = found
    end
    return found
end

-- ── La sessione di scansione (E6) ──
--
-- Vedi la testa del file. `apri` non cammina: segna solo che da adesso il
-- primo risultato va tenuto. `chiudi` butta la cache, cosi' un'azione fuori
-- sessione (un «Verifica libreria» a mano dieci minuti dopo) ricammina.
function KolibreSync.apriSessioneScansione(self)
    self._scansione_di_sessione = { risultato = nil }
end

function KolibreSync.chiudiSessioneScansione(self)
    self._scansione_di_sessione = nil
end

-- ── On-device book layout ──
--
-- Purely a filesystem convention on the device's own storage — unrelated to
-- the server-side Calibre library, which the server always keeps in its own
-- one-folder-per-book layout. The server tells us which layout to use (and
-- whether to drop a per-author .folder.jpg) via the sync handshake's
-- `settings`, itself set from the device's own settings in the web UI.

local function sanitizeFilename(name)
    if not name or name == "" then return "Sconosciuto" end
    return (name:gsub('[\\/:%*%?"<>|]', "_"))
end

-- Dove scrivere un libro che sta arrivando, e la cartella da creare.
--
-- **Il manifesto ha l'ultima parola.** Se dice che quel libro c'e' gia' e il
-- file e' davvero la', si scrive sopra quello: il percorso calcolato dai
-- metadati serve solo per un libro che il dispositivo non ha. Senza questo
-- controllo bastava che i metadati — o la convenzione del nome — fossero
-- cambiati perche' il file nuovo nascesse ACCANTO al vecchio: due copie dello
-- stesso libro, e nessuno dei due programmi se ne accorgeva. Misurato su
-- un Kindle vero il 05/11/2026: 88 libri su 211 avevano un percorso che non
-- si ricalcolava piu' uguale, e 21 erano gia' in doppia copia.
--
-- La decisione vive in `kolibre_percorsi.lua` perche' la' si puo' provare
-- senza KOReader (la prova «una_sola_copia_del_libro»); qui resta solo il
-- guardare il disco e il creare la cartella.
local function esisteIlFile(percorso)
    return lfs.attributes(percorso, "mode") == "file"
end

local function doveScrivere(manifest, chiave, calcolato, fallback_dir)
    local dove, motivo = KolibrePercorsi.doveMettere(
        manifest:get(chiave), calcolato, esisteIlFile)
    if motivo == "gia_presente" and dove ~= calcolato then
        -- L'unico modo di accorgersi dal registro di un dispositivo che un
        -- libro e' stato riscritto al suo posto invece di essere raddoppiato.
        logger.info("Kolibre: riscrivo", dove, "invece di aggiungere", calcolato)
    end
    return dove, KolibrePercorsi.cartellaDi(dove) or fallback_dir
end

-- lfs.mkdir isn't recursive; build the path one segment at a time.
-- **Era scritta in casa, e sbagliava i percorsi relativi.** Ricomponeva il
-- percorso segmento per segmento mettendo una barra davanti a ognuno, quindi
-- `./dict/kolibre-it` diventava `/./dict/kolibre-it`: creava alla RADICE del
-- filesystem una cartella che poi nessuno apriva, perche' chi scriveva il
-- file usava il percorso relativo. Su un Kindle, dove KOReader dice che i
-- suoi dati stanno in `"."` (vedi `kolibre_percorsi.cartellaDeiDati`), era il
-- caso normale e non un caso limite — ed e' il difetto dei dizionari
-- dell'08/11/2026, riprodotto sul KOReader vero.
--
-- Adesso la fa KOReader. `util.makePath` c'e' in tutte le versioni guardate
-- ed e' gia' una dipendenza del plugin (`kolibre_catalog.lua` la usa da
-- sempre per la cache delle copertine, ed e' il motivo per cui quella
-- cartella non ha mai avuto questo problema). Una funzione in meno scritta
-- da noi e' una classe di difetti in meno: ogni cartella creata da qui passa
-- da una funzione che i percorsi relativi li regge.
local function ensureDir(path)
    if type(path) ~= "string" or path == "" then return false end
    if lfs.attributes(path, "mode") == "directory" then return true end
    return util.makePath(path) and lfs.attributes(path, "mode") == "directory"
end

--- La cartella c'e': ma ci possiamo SCRIVERE?
--
-- Sono due domande diverse e il 15/11/2026 ce l'ha insegnato un
-- aggiornamento fallito sul KOReader di sviluppo con «Permission denied» su
-- un file che nessuno aveva chiesto di vedere
-- (`risorse/icona-cronologia.png.kolibre-new.kolibre-parziale`). La cartella
-- `risorse/` esisteva — l'avevo creata io da fuori dal contenitore — ma
-- apparteneva a un altro utente e non dava la scrittura a KOReader. Quindi
-- `ensureDir` diceva «c'e'» e andava tutto avanti fino a sbattere contro un
-- messaggio che non spiegava niente.
--
-- Il modo portatile di chiederlo in Lua e' provarci: non esiste un «posso
-- scrivere qui» che valga su Kindle, Kobo, Android e desktop insieme. Si
-- crea un file minuscolo e lo si toglie subito.
local function cartellaScrivibile(path)
    local prova = path .. "/.kolibre-prova-scrittura"
    local f = io.open(prova, "w")
    if not f then return false end
    f:close()
    os.remove(prova)
    return true
end

local function urlEncode(str)
    return (str:gsub("[^%w%-%.%_%~]", function(c) return string.format("%%%02X", c:byte()) end))
end

-- Gli attrezzi del layout, esportati: li usano anche main.lua (download dal
-- catalogo, dizionari, copertine) e i moduli dell'aggiornamento e
-- dell'accoppiamento. Una definizione sola.
KolibreSync.sanitizeFilename = sanitizeFilename
KolibreSync.esisteIlFile = esisteIlFile
KolibreSync.doveScrivere = doveScrivere
KolibreSync.ensureDir = ensureDir
KolibreSync.cartellaScrivibile = cartellaScrivibile
KolibreSync.urlEncode = urlEncode

-- ── Sync (protocol v2) ──
--
-- Session-based, server-driven. Dal plugin 1.1.0 sulle rotte v1
-- (backend/app/api/device_sync_v1_session.py; le vecchie
-- `/api/kolibre/devices/sync...` restano per i lettori 1.0.14). Flow per sync:
--   fase 0: payload from the manifest (existence check per entry, MD5 only
--           when missing from the manifest; managed_books omitted entirely
--           when the manifest is clean and a cached library_token exists),
--   fase 1: POST /api/v1/device-sync/handshake (409 `sync_session_open` =
--           another session running),
--   fase 2: downloads + batched POST .../ack,
--   fase 3: deletions per server policy + .../ack,
--   fase 4: page counts from statistics.sqlite3 -> POST .../pages,
--   fase 5: POST .../finish, then annotations.
-- Fasi 4-5 run inside the fase-3 continuation because the 'ask' policy shows
-- an async ConfirmBox — nothing after it may run until the user answers.

local ACK_BATCH_SIZE = 5

-- `file_results` (1.0.6): gli esiti delle sostituzioni e dei file chiesti
-- dal server (`kolibre_file_updates.lua`), ognuno col suo `kind`. Stanno in
-- una lista a parte e solo quando ce ne sono: il corpo di sempre non cambia,
-- e un server che non conosce la lista la ignora intera.
function KolibreSync._sendAck(self, session_id, downloads, deletions, file_results)
    if #(downloads or {}) == 0 and #(deletions or {}) == 0 and #(file_results or {}) == 0 then return end
    local body = {
        session_id = session_id,
        downloads = downloads or {},
        deletions = deletions or {},
    }
    if file_results and #file_results > 0 then body.file_results = file_results end
    local result, err = self.api:request("POST", Rotte.sync("/ack"), body)
    if not result then
        -- Non-fatal: the local action already happened; an unacked download
        -- just gets re-offered (and re-acked) at a later handshake.
        logger.warn("Kolibre: ack fallito:", err)
    end
end

-- Fase 0. Returns payload, missing_keys (manifest entries whose file is gone,
-- removed from the manifest once the handshake response implicitly acks the
-- report), migration_items (scan results to adopt into the manifest, or nil).
-- Quanto spazio c'e' sul volume che ospita i libri.
--
-- La scheda del dispositivo su Kolibre ha sempre detto "non riportato dal
-- dispositivo", e diceva il vero: il campo storage_used esisteva sul modello
-- dal primo giorno e nessuno l'ha mai riempito. Si misura il volume di
-- books_dir e non quello di sistema, perche' la domanda vera e' "ci sta un
-- altro libro?".
--
-- Difensivo di proposito: util.diskUsage passa da ffiUtil.df, che su una
-- piattaforma disattenta puo' non esserci o non rispondere. Se non torna
-- niente si manda niente, e il server continua a dire "non riportato" —
-- meglio di un numero inventato.
function KolibreSync._diskUsage(self)
    if type(util.diskUsage) ~= "function" then return nil end
    local ok, info = pcall(util.diskUsage, self.books_dir)
    if not ok or type(info) ~= "table" or not info.total or info.total <= 0 then
        return nil
    end
    return info
end

-- Le userpatch che questo lettore ha nella sua cartella, per la scheda del
-- dispositivo sul web: nome del file e impronta del contenuto.
--
-- L'impronta e non la versione dichiarata, perche' una patch modificata senza
-- cambiarle nome ne' numero — il caso normale mentre la si sviluppa — deve
-- risultare «da aggiornare», e solo l'impronta lo dice.
--
-- Si leggono solo i file che KOReader eseguirebbe davvero (il nome comincia
-- con la cifra della priorita' e un trattino): elencare un file che non parte
-- farebbe dire al server «installata» di una cosa che non gira.
--
-- Torna sempre una lista, anche vuota: "nessuna patch" e' un'informazione.
-- E' il server a distinguerla da "non riportato", che per lui e' l'assenza
-- del campo.
function KolibreSync._patchInstallate(self)
    local elenco = {}
    local cartella = self:_cartellaDellePatch()
    if not cartella or lfs.attributes(cartella, "mode") ~= "directory" then
        return elenco
    end
    for nome_file in lfs.dir(cartella) do
        if nome_file:match("^%d%d*%-.*%.lua$") then
            local contenuto = util.readFromFile(cartella .. "/" .. nome_file, "rb")
            if contenuto then
                table.insert(elenco, { file = nome_file, sha256 = sha2.sha256(contenuto) })
            end
        end
    end
    return elenco
end

-- Le capacita' dichiarate nell'handshake: quelle di `kolibre_file_updates`
-- (1.0.6) e `stats_purge` (1.0.8, D3): il server manda `stats_purges` solo a
-- chi la dichiara.
function KolibreSync.capacita()
    local elenco = {}
    for _i, c in ipairs(KolibreFileUpdates.CAPABILITIES) do table.insert(elenco, c) end
    table.insert(elenco, KolibreStatisticheEliminate.KIND)
    return elenco
end

-- Toglie dal `statistics.sqlite3` di questo lettore le righe dei libri
-- eliminati dalla biblioteca (`stats_purges` dell'handshake) e manda gli
-- esiti al server. Il libro aperto si rimanda: il plugin delle statistiche
-- di KOReader ne usa l'impronta `partial_md5_checksum` della sua `.sdr`.
function KolibreSync._togliStatisticheEliminate(self, session_id, ordini)
    if type(ordini) ~= "table" or #ordini == 0 then return 0 end
    local ok_sq, SQ3 = pcall(require, "lua-ljsqlite3/init")
    local DataStorage = require("datastorage")
    local open_md5 = nil
    if self.ui and self.ui.document and self.ui.doc_settings then
        open_md5 = self.ui.doc_settings:readSetting("partial_md5_checksum")
    end
    local esiti = KolibreStatisticheEliminate.applica(ordini, {
        SQ3 = ok_sq and SQ3 or nil,
        lfs = lfs,
        db_path = DataStorage:getSettingsDir() .. "/statistics.sqlite3",
        open_md5 = open_md5,
        logger = logger,
    })
    self:_sendAck(session_id, nil, nil, esiti)
    local tolti = 0
    for _i, e in ipairs(esiti) do
        if e.result == "purged" then tolti = tolti + 1 end
    end
    return tolti
end

-- Questo avvio di KOReader (1.0.9, 01/12/2026). Il server tiene una Sync
-- aperta per lettore; se KOReader si riavvia a meta' Sync quella sessione
-- non si chiude piu', e il server rifiutava le Sync successive per dieci
-- minuti («another sync is already running»). Con un identificativo diverso
-- a ogni avvio il server riconosce la sessione del KOReader di prima e la
-- chiude da se'.
math.randomseed(os.time())
local RUN_ID = string.format("%d-%06d", os.time(), math.random(0, 999999))
KolibreSync.RUN_ID = RUN_ID

function KolibreSync._buildSyncPayload(self, trigger, allow_migration)
    local payload = {
        protocol = 2,
        plugin_version = VERSION,
        trigger = trigger,
        run_id = RUN_ID,
        library_token = self.manifest:getToken(),
        -- Che cosa sa fare questo lettore (1.0.6; dalla 1.0.13 senza
        -- sostituzioni ne' invio di file).
        capabilities = KolibreSync.capacita(),
    }

    -- Dentro pcall: leggere una cartella puo' fallire (permessi, filesystem
    -- smontato), e una sincronizzazione non deve fermarsi per un'informazione
    -- di contorno.
    local ok_patch, patch = pcall(function() return self:_patchInstallate() end)
    payload.patches = ok_patch and patch or {}

    local disco = self:_diskUsage()
    if disco then
        payload.storage_total = math.floor(disco.total)
        payload.storage_used = math.floor(disco.used or (disco.total - (disco.available or 0)))
        payload.storage_available = math.floor(disco.available or 0)
    end

    local books = self.manifest:all()

    -- Soft migration from v0.2.0 (empty manifest, never migrated): do the
    -- legacy full filesystem scan ONCE and report those hashes so the server
    -- adopts whatever it can resolve. See kolibre_manifest.lua's header for
    -- why the adopted entries get "hash:<hash>" keys. Only runs when the
    -- caller has explicit consent (allow_migration) — this walk can be slow
    -- and must never fire silently off the back of a routine "Sincronizza".
    local migration_items = nil
    if allow_migration and next(books) == nil and not self.manifest:getMeta("migration_done") then
        migration_items = self:_scanLocalBooks(function(count)
            self:_showProgress(t("koreader.sync.migration_scanning", { count = count }))
        end)
        self:_closeProgress()
        local managed = {}
        for _idx, b in ipairs(migration_items) do
            table.insert(managed, { hash = b.hash, format = b.format, path = b.path })
        end
        payload.managed_books = managed
        return payload, {}, migration_items
    end

    -- Il giro su ogni voce del manifesto: l'impronta si MISURA sul file
    -- (`KolibreManifest.misura`, 1.0.13), non si ricorda. Costa un
    -- `lfs.attributes` per voce; il partialMD5 solo per i file cambiati di
    -- dimensione o di data, e una volta per tutte le voci di prima della
    -- 1.0.13. Un file che manca, o vuoto, e' un libro che non c'e': va nei
    -- `missing_books`, e il server lo mostra come tolto dal lettore.
    local missing_keys, missing_report = {}, {}
    local impronte_cambiate, da_salvare = 0, false
    for key, entry in pairs(books) do
        local prima = entry.hash
        local misurata, cambiata = KolibreManifest.misura(entry, lfs, util.partialMD5)
        if not misurata then
            table.insert(missing_keys, key)
            local identita = KolibreManifest.identita(entry)
            if identita then
                table.insert(missing_report, {
                    book_id = identita.book_id,
                    format = identita.format,
                    -- 1.0.14 (Q37): era un file vuoto, tolto qui da
                    -- `_togliIFileVuoti`. Il server lo rimette in coda di
                    -- consegna invece di contarlo tolto dal lettore; un
                    -- server di prima ignora il campo.
                    reason = entry.vuoto_tolto and "empty" or nil,
                })
            end
            -- "hash:*" migration entries have no server identity to report;
            -- they just get dropped from the manifest after the handshake.
        elseif cambiata then
            da_salvare = true
            if misurata ~= prima then
                impronte_cambiate = impronte_cambiate + 1
                logger.info("Kolibre: impronta misurata diversa da quella ricordata per", entry.path)
            end
        end
    end
    if da_salvare then self.manifest:salvaLeVoci() end

    -- managed_books can be omitted (=> server may grant a light sync) only
    -- when we hold a token AND nothing changed locally. A non-empty missing
    -- report forces a full payload too: the server ignores missing_books on
    -- a light sync (it requires managed_books to be absent AND processes
    -- missing only on the non-light path). Un'impronta misurata diversa da
    -- quella ricordata pure: il server deve saperla.
    local need_managed = self.manifest:isDirty()
        or self.manifest:getToken() == nil
        or #missing_keys > 0
        or impronte_cambiate > 0
    if need_managed then
        local managed = {}
        local manca = {}
        for _i, key in ipairs(missing_keys) do manca[key] = true end
        for key, entry in pairs(books) do
            if not manca[key] and entry.hash then
                -- L'identita' c'e' sempre, qui: queste voci sono per
                -- definizione libri che Kolibre ha consegnato. L'impronta,
                -- appena misurata qui sopra, si manda lo stesso.
                -- Senza identita' (una voce `hash:` della vecchia
                -- migrazione) si manda la sola impronta: il server la
                -- accetta cosi'.
                local identita = KolibreManifest.identita(entry)
                table.insert(managed, {
                    hash = entry.hash,
                    book_id = identita and identita.book_id or nil,
                    format = entry.format,
                    path = entry.path,
                    pages = entry.pages,
                })
            end
        end
        payload.managed_books = managed
    end
    if #missing_report > 0 then
        payload.missing_books = missing_report
    end
    return payload, missing_keys, nil
end

-- ────────────────────────────────────────────────────────────────────────
-- PRIMA LE NOTE, POI IL LIBRO (Q12, Kolibre 2.0, plugin 1.0.12)
-- ────────────────────────────────────────────────────────────────────────
--
-- **Il difetto.** Fino alla 1.0.11 la Sync toglieva i libri (Fase 3) PRIMA
-- di mandare note e posizioni (Fase 6), e `_deleteManagedBook` toglie anche
-- la `.sdr` (`DocSettings.updateLocation`). Una nota presa sul lettore, e il
-- libro eliminato dal sito prima della Sync, volevano dire una nota persa in
-- silenzio: alla Fase 6 il file non c'era piu', e la nota con lui.
--
-- **La regola** (piano del cambio dell'id, 8.10, decisione di Paolo del
-- 03/12/2026). Per ogni libro che sta per essere tolto, nella Sync e nel
-- controllo veloce («Check for new books»), prima si mandano le note che il
-- server non ha ancora e la posizione in coda di QUEL libro. Poi:
--   * arrivate (HTTP 200), o niente da mandare → il libro si toglie come
--     sempre;
--   * la rete non risponde → il libro resta, file e `.sdr`, e la rimozione
--     resta in sospeso sul server (nessun ack): si conta fra le «rimandate»
--     e si riprova alla Sync dopo;
--   * il server RIFIUTA (4xx/5xx) → le note si scrivono in
--     `kolibre-note-salvate.txt` nella cartella dei dati di KOReader, e il
--     libro si toglie nella stessa Sync. Un rifiuto non e' un guasto che
--     passa: rimandare vorrebbe dire rimandare per sempre.
--
-- Le prove, ciascuna col suo sabotaggio: prove/le_note_prima_della_rimozione.lua.

KolibreSync.FILE_NOTE_SALVATE = "kolibre-note-salvate.txt"

--- Scrive in coda al file delle note salvate le note di un libro che il
--- server ha rifiutato. Torna true (e il percorso del file) se l'ha scritto.
---
--- In inglese, come tutto quello che il plugin mostra (kolibre_lingua.lua):
--- e' un file che la persona apre sul lettore o dal computer.
function KolibreSync.salvaLeNote(titolo, percorso_libro, note, codice, cartella)
    -- `datastorage` si chiede qui e non in testa: le prove che girano con
    -- `lua` senza KOReader caricano questo modulo, e non ce l'hanno.
    local file = (cartella or require("datastorage"):getDataDir()) .. "/" .. KolibreSync.FILE_NOTE_SALVATE
    local f = io.open(file, "a")
    if not f then return false, file end
    local righe = {
        "==== " .. tostring(titolo or percorso_libro or "?") .. " ====",
        "Saved by Kolibre on " .. os.date("%Y-%m-%d %H:%M")
            .. ", before removing the book from this device: the server did not accept these notes (HTTP "
            .. tostring(codice) .. ").",
        "File: " .. tostring(percorso_libro or "?"),
        "",
    }
    for _i, n in ipairs(note) do
        if n.chapter and n.chapter ~= "" then table.insert(righe, "Chapter: " .. tostring(n.chapter)) end
        if n.datetime then table.insert(righe, "Date: " .. tostring(n.datetime)) end
        if n.page then table.insert(righe, "Page: " .. tostring(n.page)) end
        table.insert(righe, "Text: " .. tostring(n.text or ""))
        if n.comment and n.comment ~= "" then table.insert(righe, "Comment: " .. tostring(n.comment)) end
        table.insert(righe, "")
    end
    table.insert(righe, "")
    local ok = f:write(table.concat(righe, "\n"))
    f:close()
    return ok and true or false, file
end

--- Manda note e posizione di UN libro prima di toglierlo. Torna:
---   "inviato" — arrivate, o niente da mandare: si toglie;
---   "rete"    — la rete non c'era: NON si toglie, si riprova dopo;
---   "rifiuto" — il server ha rifiutato le note: sono nel file delle note
---               salvate, e si toglie;
---   "posizione" — il server ha rifiutato la posizione: NON si toglie, si
---               riprova alla Sync dopo (1.0.13: prima si toglieva lo
---               stesso, e la posizione restava solo nel log).
--- `d` e' la voce di `_applyDeletions`: `{path, title, ...}`.
function KolibreSync._mandaPrimaDiTogliere(self, d)
    local path = d.path
    -- Le note: tutte quelle del sidecar, se sono diverse dall'ultimo invio
    -- riuscito (la stessa impronta di `_pushQueuedAnnotations`). Non si
    -- guarda solo la coda: una nota presa senza che il libro sia stato
    -- chiuso non ci e' ancora entrata, e questa e' l'ultima occasione.
    local hash = util.partialMD5(path)
    local note = self:_extractAnnotationsFromFile(path, hash)
    local rifiutate = nil
    if #note > 0 then
        local impronta = self:_annotationsDigest(note)
        if impronta ~= self.manifest:annotationsDigest(path) then
            local result, _sent, _total, err = self:_postAnnotationsBatched(note, false, "")
            if result then
                self.manifest:clearAnnotationDirty(path)
                self.manifest:setAnnotationsDigest(path, impronta)
            elseif type(err) == "number" then
                rifiutate = err
            else
                logger.warn("Kolibre: note di", path, "non mandate, rete:", tostring(err))
                return "rete"
            end
        end
    end
    -- La posizione. La garanzia di «elimina e reinvia» (decisione del
    -- 08/12/2026) e' che il server abbia tutto prima che il libro sparisca:
    -- quindi anche un rifiuto ferma la rimozione (fino alla 1.0.12 no). La
    -- rete che manca ferma il giro; un rifiuto ferma solo questo libro.
    local ok_pos, err_pos = self:_mandaLaPosizioneDi(path)
    if not ok_pos and type(err_pos) ~= "number" then
        logger.warn("Kolibre: posizione di", path, "non mandata, rete:", tostring(err_pos))
        return "rete"
    end
    if rifiutate then
        local scritto, file = KolibreSync.salvaLeNote(d.title, path, note, rifiutate)
        if not scritto then
            -- Il file non si scrive (disco pieno, permessi): togliere il
            -- libro perderebbe le note. Si rimanda, e lo si dice nel log.
            logger.warn("Kolibre: impossibile scrivere", file, "- la rimozione di", path, "si rimanda")
            return "rete"
        end
        logger.warn("Kolibre: il server ha rifiutato le note di", path, rifiutate, "- salvate in", file)
        -- Scritte una volta: se il libro resta (la posizione rifiutata, qui
        -- sotto), alla Sync dopo le stesse note non si riscrivono nel file.
        self.manifest:setAnnotationsDigest(path, self:_annotationsDigest(note))
    end
    if not ok_pos then
        logger.warn("Kolibre: il server ha rifiutato la posizione di", path, err_pos, "- il libro resta")
        return "posizione"
    end
    if rifiutate then return "rifiuto" end
    return "inviato"
end

-- ────────────────────────────────────────────────────────────────────────
-- I FILE VUOTI SI TOLGONO E TORNANO (Q37, plugin 1.0.14)
-- ────────────────────────────────────────────────────────────────────────
--
-- **Da zero.** Su un Kindle vero sono comparsi 14 libri da 0 byte, con la
-- data del loro download: il lettore non li apre. Dalla 1.0.13 un file
-- vuoto vale come mancante e il server lo sa, ma il file restava li', con
-- la sua `.sdr`, e il libro non tornava.
--
-- **La regola** (Q33 e Q37, approvate): prima della Sync, per ogni
-- libro di Kolibre il cui file e' vuoto:
--   1. si mandano note e posizione, come prima di ogni rimozione
--      (`_mandaPrimaDiTogliere`, con le stesse risposte);
--   2. solo se sono arrivate, o il server le ha rifiutate e sono state
--      salvate nel file delle note, si toglie il file con la sua `.sdr`;
--   3. la voce del manifesto resta, segnata `vuoto_tolto`: la Sync la manda
--      fra i mancanti con `reason = "empty"`, e il server la rimette in coda
--      di consegna. Il libro torna nella stessa Sync.
-- La rete che manca ferma tutto e si riprova alla volta dopo; un rifiuto
-- della posizione ferma solo quel libro, che resta.
--
-- Torna quanti file ha tolto. Le prove: prove/i_file_vuoti_tornano.lua.
function KolibreSync._togliIFileVuoti(self)
    local tolti, da_salvare = 0, false
    for _key, entry in pairs(self.manifest:all()) do
        local attr = type(entry.path) == "string" and lfs.attributes(entry.path) or nil
        if type(attr) == "table" and attr.mode == "file" and (attr.size or 0) == 0
                and KolibreManifest.haIdentita(entry) and not entry.vuoto_tolto then
            local esito = self:_mandaPrimaDiTogliere({ path = entry.path, title = entry.title })
            if esito == "rete" then break end
            if esito == "inviato" or esito == "rifiuto" then
                local ok, err = self:_deleteManagedBook(entry.path, { keep_manifest_entry = true })
                if ok then
                    entry.vuoto_tolto = true
                    da_salvare = true
                    tolti = tolti + 1
                    logger.warn("Kolibre: empty book file removed, the server will send it again:", entry.path)
                else
                    logger.warn("Kolibre: empty book file not removed:", entry.path, tostring(err))
                end
            end
        end
    end
    if da_salvare then self.manifest:salvaLeVoci() end
    return tolti
end

-- Fase 3. Applies removes[] according to the server-driven policy and acks
-- each with result 'deleted' | 'missing' | 'declined' | 'error'. Async by
-- design: the 'ask' policy on a manual sync shows ONE cumulative ConfirmBox,
-- so the rest of the sync continues in on_done(deleted, deferred, errors)
-- ("deferred" counts both user-declined and postponed-to-manual removals).
function KolibreSync._applyDeletions(self, session_id, removes, policy, interactive, on_done)
    if #removes == 0 then
        on_done(0, 0, 0)
        return
    end

    -- **Solo le voci del manifesto** (plugin 1.1.0, la seconda difesa della
    -- conversione delle chiavi): una rimozione si applica solo se la sua
    -- chiave `"<book_id>:<FORMATO>"` e' nel manifesto, e il file e' quello
    -- della voce. Mai `expected_path`, il percorso che il server ricorda:
    -- una copia rimasta col nome vecchio (non convertita) non e' nel
    -- manifesto, e il suo file non si tocca. Una chiave che il manifesto
    -- non ha si conferma «missing» (qui, con quel nome, non c'e').
    -- Le rimozioni FORZATE (il libro e' stato eliminato dalla biblioteca:
    -- `forced` dal server, 26/11/2026) vanno in una lista a parte: si
    -- applicano subito, qualunque sia la regola del dispositivo, senza
    -- conferma e anche nella Sync automatica. Le altre seguono la regola come
    -- sempre.
    local acks, to_delete, forzate = {}, {}, {}
    for _idx, item in ipairs(removes) do
        local key = KolibreManifest.bookKey(item.book_id, item.format)
        local entry = self.manifest:get(key)
        local path = entry and entry.path
        if path and lfs.attributes(path, "mode") == "file" then
            table.insert(item.forced and forzate or to_delete, {
                copy_id = item.copy_id,
                key = key,
                path = path,
                title = item.title or entry.title or path:match("([^/]+)$"),
            })
        else
            -- Gia' andato, o mai qui con questo nome: lo stato voluto c'e'.
            if entry then self.manifest:remove(key) end
            if not entry then
                logger.info("Kolibre: removal of a key not in the manifest, nothing touched:", key)
            end
            table.insert(acks, { copy_id = item.copy_id, result = "missing" })
        end
    end

    -- Prima di togliere un libro se ne mandano note e posizione (Q12, vedi
    -- `_mandaPrimaDiTogliere` qui sopra). Un libro la cui rete e' caduta
    -- resta: niente ack, la rimozione resta in sospeso sul server, e si
    -- conta fra le rimandate. Caduta la rete una volta, gli altri libri del
    -- giro non la ritentano: ogni tentativo costerebbe il timeout pieno.
    local rete_caduta = false
    local note_salvate = 0
    local function togli(elenco)
        local deleted, errors, rimandate = 0, 0, 0
        local total = #elenco
        for idx, d in ipairs(elenco) do
            if total > 1 and not KolibreSync.screensaverUp() then
                self:_showProgress(t("koreader.sync.removing_progress", { done = idx, total = total }))
            end
            local esito = rete_caduta and "rete" or self:_mandaPrimaDiTogliere(d)
            if esito == "rete" or esito == "posizione" then
                if esito == "rete" then rete_caduta = true end
                rimandate = rimandate + 1
            else
                if esito == "rifiuto" then note_salvate = note_salvate + 1 end
                local ok, err = self:_deleteManagedBook(d.path, { manifest_key = d.key })
                if ok then
                    deleted = deleted + 1
                    table.insert(acks, { copy_id = d.copy_id, result = "deleted" })
                else
                    errors = errors + 1
                    logger.warn("Kolibre: rimozione fallita per", d.path, err)
                    table.insert(acks, { copy_id = d.copy_id, result = "error", error = tostring(err) })
                end
            end
        end
        self:_closeProgress()
        return deleted, errors, rimandate
    end

    -- Prima le forzate. Si contano nel totale del giro, cosi' la vista si
    -- rilegge e il riepilogo le dice come le altre.
    local tolte_forzate, errori_forzate, rimandate_forzate = 0, 0, 0
    if #forzate > 0 then
        tolte_forzate, errori_forzate, rimandate_forzate = togli(forzate)
        if tolte_forzate > 0 and not KolibreSync.screensaverUp() then
            UIManager:show(InfoMessage:new{
                text = t("koreader.sync.removed_deleted_from_library", { count = tolte_forzate }),
                timeout = 4,
            })
        end
    end

    local function finishWith(deleted, deferred, errors)
        self:_sendAck(session_id, nil, acks)
        if note_salvate > 0 and not KolibreSync.screensaverUp() then
            UIManager:show(InfoMessage:new{
                text = t("koreader.sync.notes_saved_locally", {
                    count = note_salvate, file = KolibreSync.FILE_NOTE_SALVATE,
                }),
            })
        end
        on_done(deleted + tolte_forzate, deferred + rimandate_forzate, errors + errori_forzate)
    end

    local function executeAll()
        local deleted, errors, rimandate = togli(to_delete)
        finishWith(deleted, rimandate, errors)
    end

    if #to_delete == 0 then
        finishWith(0, 0, 0)
    elseif policy == "auto" then
        executeAll()
    elseif interactive then
        -- policy 'ask' on a manual sync: ONE cumulative confirmation for the
        -- whole batch — never one dialog per book.
        local titles = {}
        for _idx, d in ipairs(to_delete) do
            table.insert(titles, "• " .. tostring(d.title))
        end
        UIManager:show(ConfirmBox:new{
            text = t("koreader.sync.removal_confirm", { count = #to_delete, list = KolibreFinestre.elenco(titles) }),
            ok_text = t("koreader.common.remove"),
            cancel_text = t("koreader.common.not_now"),
            ok_callback = executeAll,
            cancel_callback = function()
                for _idx, d in ipairs(to_delete) do
                    table.insert(acks, { copy_id = d.copy_id, result = "declined" })
                end
                finishWith(0, #to_delete, 0)
            end,
        })
    else
        -- policy 'ask' on an automatic sync: never interrupt reading with a
        -- modal. No ack at all for these (they stay pending server-side and
        -- will be offered again), just a discreet heads-up.
        -- Nota: il testo quotava ancora "Sincronizza ora", il nome del menù
        -- prima della v0.5.0 — corretto in traduzione al nome attuale,
        -- "Sincronizza tutto" (vedi anche koreader.sync.downloads_pending,
        -- che già citava il nome giusto).
        -- Sotto il salvaschermo niente: restano in sospeso e l'avviso lo da'
        -- la Sync del risveglio.
        if not KolibreSync.screensaverUp() then
            UIManager:show(InfoMessage:new{
                text = t("koreader.sync.removal_pending", { count = #to_delete }),
                timeout = 5,
            })
        end
        finishWith(0, #to_delete, 0)
    end
end

-- interactive defaults to true so a bare self:syncNow() keeps behaving like
-- the menu entry; automatic callers pass (false, "auto_open"/"auto_resume")
-- so the server's history records what fired the sync.
-- Solo i libri: scarica quelli nuovi, applica le rimozioni, e basta.
--
-- Scelto il 28/09/2026 come comportamento predefinito all'avvio.
-- La ragione e' che le due meta' di una sincronizzazione hanno urgenze
-- diverse: sapere che e' arrivato un libro nuovo serve **adesso**, quando
-- accendi il lettore e vuoi vedere cosa c'e' da leggere; mandare annotazioni,
-- posizioni, conteggi e backup puo' benissimo aspettare la chiusura di un
-- libro — e' li' che quei dati nascono, ed e' li' che "Sincronizza tutto"
-- gia' scatta per impostazione predefinita.
--
-- Non e' un sync diverso: e' lo stesso, fermato prima. Handshake, download,
-- azioni in sospeso, rimozioni, chiusura della sessione — e si salta la coda
-- delle pagine, delle note, delle posizioni e il backup, che sono le fasi
-- lente (il backup da solo caricava dodici file, e le statistiche erano 659
-- KB prima di diventare incrementali).
function KolibreSync.syncBooksOnly(self, interactive, trigger)
    if interactive == nil then interactive = true end
    if not self:_requireReachable(interactive) then return end
    -- allow_migration sempre falso: la scansione iniziale dei libri gia'
    -- presenti puo' durare minuti, e questo e' il comando "veloce" — quella
    -- resta legata a "Sincronizza tutto", che la chiede esplicitamente.
    self:_syncNowRun(interactive, trigger or (interactive and "manual_libri" or "auto_libri"), false, true)
end

function KolibreSync.syncNow(self, interactive, trigger)
    if interactive == nil then interactive = true end
    trigger = trigger or (interactive and "manual" or "auto")
    if not self:_requireReachable(interactive) then return end

    -- First-ever sync (empty manifest, migration never run): recognizing
    -- books already on the device means a full local scan, which can take
    -- minutes on a device with many books (see _scanLocalBooks). That must
    -- never fire as a surprise off a routine "Sincronizza ora", and never at
    -- all off an unattended automatic trigger — ask once, explicitly.
    if interactive and next(self.manifest:all()) == nil and not self.manifest:getMeta("migration_done") then
        UIManager:show(ConfirmBox:new{
            text = t("koreader.sync.first_sync_confirm"),
            ok_text = t("koreader.common.continue"),
            cancel_text = t("koreader.sync.skip_for_now"),
            ok_callback = function() self:_syncNowRun(interactive, trigger, true) end,
            cancel_callback = function() self:_syncNowRun(interactive, trigger, false) end,
        })
        return
    end

    self:_syncNowRun(interactive, trigger, false)
end

-- allow_migration: the one-time local scan has explicit consent (or isn't
-- needed at all) — see syncNow above for why this can never be silent.
-- Number of labeled steps shown on the "Sincronizza tutto" progress bar —
-- see _showProgressBar's own comment for why this mirrors that earlier
-- project's syncAll() bar exactly. Kept as one flat sequence (handshake, download,
-- pending actions, removals, page counts, notes/positions/backup) even
-- though the real work is callback-chained rather than a plain for-loop,
-- so each phase just calls _showProgressBar(i, SYNC_STEP_COUNT, label)
-- as it starts.
local SYNC_STEP_COUNT = 6

-- solo_libri: si fermano le fasi 4 e 6 (conteggio pagine, note/posizioni/
-- backup). Vedi syncBooksOnly per il perche'.
function KolibreSync._syncNowRun(self, interactive, trigger, allow_migration, solo_libri)
    -- Quanti passi mostra la barra: quattro nel controllo veloce, che si
    -- ferma dopo le rimozioni. Con il totale fisso a sei sembrerebbe
    -- interrotta a due terzi ogni volta.
    local passi = solo_libri and 4 or SYNC_STEP_COUNT

    -- Una sincronizzazione automatica mostra una barra di avanzamento sopra
    -- la pagina che stai leggendo. Spegnendo il popup (Impostazioni) quelle
    -- automatiche diventano mute; quelle chieste a mano rispondono sempre,
    -- perche' un comando che non dice niente sembra rotto. Il muto e' una
    -- chiusura locale a questa chiamata, non un campo di self: cosi' non puo'
    -- restare acceso per sbaglio e zittire qualcos'altro piu' tardi.
    local muto = (not interactive)
        and (KolibreSync.screensaverUp() or not self:_popupDiSincronizzazione())
    local function barra(current, total, label)
        if muto then return end
        self:_showProgressBar(current, total, label)
    end

    if interactive then
        UIManager:show(InfoMessage:new{
            text = solo_libri and t("koreader.sync.checking_new_books")
                              or t("koreader.sync.in_progress"),
            timeout = 1,
        })
    end

    -- Cronometro per fase. Il server ha sempre avuto la colonna detail_json e
    -- non ci scriveva nessuno: di una sincronizzazione lenta non si poteva
    -- sapere DOVE fosse andato il tempo, e ottimizzare senza quel dato vuol
    -- dire tirare a indovinare (provato: due ipotesi su tre erano sbagliate).
    -- os.time() e non os.clock(): quest'ultimo misura tempo di CPU, mentre
    -- qui quasi tutta l'attesa e' rete e disco. La granularita' del secondo
    -- basta per capire quale fase pesa.
    local phases = {}
    local phase_started = os.time()
    local function markPhase(name)
        local now = os.time()
        phases[name] = (phases[name] or 0) + (now - phase_started)
        phase_started = now
    end

    -- Fase -1: la conversione delle chiavi del manifesto, una volta sola
    -- (plugin 1.1.0, `kolibre_conversione.lua`). Prima di tutto il resto:
    -- l'handshake v1 col manifesto vecchio riceverebbe il 409
    -- `key_conversion_required`. Se non riesce, la Sync si ferma qui e la
    -- prossima la riprova da capo: il manifesto vecchio e' intatto.
    if not self.manifest:convertito() then
        barra(1, passi, t("koreader.sync.phase_handshake"))
        local DataStorage = require("datastorage")
        local KolibreCopertine = require("kolibre_copertine")
        local ok_conv, err_conv, messaggio_conv = KolibreConversione.esegui(self.manifest, self.api, {
            misura = function(voce) return (KolibreManifest.misura(voce, lfs, util.partialMD5)) end,
            registro = function(...) logger.warn(...) end,
            copertine = KolibreCopertine.cartella(DataStorage),
        })
        if not ok_conv then
            self:_closeProgress()
            if interactive then
                UIManager:show(InfoMessage:new{
                    text = t("koreader.sync.conversion_failed", { error = tostring(messaggio_conv or err_conv) }),
                })
            end
            return
        end
    end

    -- Fase 0, prima: i file vuoti (Q37, 1.0.14). Prima del payload, cosi'
    -- partono gia' fra i mancanti con il loro motivo. Sotto pcall: un guasto
    -- qui non deve fermare la Sync.
    local ok_vuoti, err_vuoti = pcall(function() return self:_togliIFileVuoti() end)
    if not ok_vuoti then logger.warn("Kolibre: empty-file check failed:", tostring(err_vuoti)) end

    -- Fase 0
    local payload, missing_keys, migration_items = self:_buildSyncPayload(trigger, allow_migration)
    markPhase("preparazione")

    -- Fase 0.5: i libri eliminati da qui che il server non sa ancora
    -- (`kolibre_rimozioni.lua`). PRIMA dell'handshake, perche' e' la sua
    -- risposta a portare i libri da consegnare: se il server non sa ancora
    -- che un libro l'abbiamo eliminato, ce lo rimanda.
    KolibreRimozioni.consegna(self.manifest, self.api, function(msg) logger.warn(msg) end)

    -- Fase 1: handshake
    barra(1, passi, t("koreader.sync.phase_handshake"))
    local result, err, messaggio, codice = self.api:request("POST", Rotte.sync("/handshake"), payload)
    if not result then
        self:_closeProgress()
        -- 426 (`plugin_too_old`): il server rifiuta un plugin troppo vecchio
        -- e scrive nel messaggio che cosa fare (aggiornare, riavviare, rifare
        -- la Sync). Quel testo vale piu' del numero: si mostra lui.
        if err == 426 and messaggio then err = messaggio end
        -- Un 409 e' «un'altra Sync e' aperta» (`sync_session_open`); un
        -- altro codice 409 si mostra col suo testo.
        if err == 409 and codice and codice ~= "sync_session_open" then err = messaggio or codice end
        if err == 409 then
            if interactive then
                UIManager:show(InfoMessage:new{
                    text = t("koreader.sync.already_running"),
                })
            end
        elseif interactive then
            UIManager:show(InfoMessage:new{ text = t("koreader.sync.failed", { error = tostring(err) }) })
        end
        return
    end
    local session_id = result.session_id
    if not session_id then
        self:_closeProgress()
        -- We sent protocol=2; a session-less response means a pre-v2 server.
        if interactive then
            UIManager:show(InfoMessage:new{ text = t("koreader.sync.protocol_unsupported") })
        end
        return
    end
    -- Prima di qualunque copertina: se il server ha cambiato la numerazione
    -- dei libri, la cache si svuota (kolibre_copertine.lua, allineaEpoca).
    if type(self._allineaEpocaDegliId) == "function" then self:_allineaEpocaDegliId(result) end

    local settings = result.settings or {}
    self.folder_layout = settings.folder_layout or "author" -- cached for the catalog browser's direct downloads too
    local write_folder_cover = settings.write_folder_cover
    if write_folder_cover == nil then write_folder_cover = true end
    self.write_folder_cover = write_folder_cover -- cached for _backfillAuthorFolderCovers, which runs outside a sync handshake
    local policy = settings.delete_policy or "ask"
    self.manifest:setMeta("delete_policy", policy) -- for the Info dialog
    if result.library_token then
        self.manifest:saveToken(result.library_token)
    end
    -- Il primo aggancio riuscito, ricordato per sempre: e' l'unica cosa che
    -- il logo della UI dice, e va saputa senza toccare la rete. Un controllo
    -- verso un server spento blocca il lettore per tre secondi, quindi
    -- disegnare la barra non puo' permettersi di chiedere "ci sei?".
    if not self.manifest:getMeta("mai_agganciato") then
        self.manifest:setMeta("mai_agganciato", true)
    end
    self:_rememberRestoreRequest(result.restore_request)
    -- Le stime del server per i libri che il lettore ha gia'. Si applicano
    -- prima dei download: un libro che arriva in questo giro la sua stima ce
    -- l'ha gia' nella consegna, e riscriverla dopo sarebbe un giro a vuoto.
    self.manifest:applicaStimeDelServer(result.server_pages)
    -- Le date di consegna vere, che il plugin da solo non sa: vedi
    -- `KolibreManifest:applicaConsegneDelServer`.
    self.manifest:applicaConsegneDelServer(result.delivered_at)

    -- The handshake response is the implicit ack of our missing_books report:
    -- those entries can now leave the manifest.
    for _idx, key in ipairs(missing_keys) do
        self.manifest:remove(key)
    end
    -- Migration: adopt the one-time scan results under "hash:*" keys (see
    -- kolibre_manifest.lua header) and never scan again.
    if migration_items then
        for _idx, b in ipairs(migration_items) do
            if b.hash then
                self.manifest:set("hash:" .. b.hash, {
                    path = b.path, hash = b.hash, format = b.format,
                    downloaded_at = os.time(),
                }, true)
            end
        end
        self.manifest:setMeta("migration_done", true)
    end

    -- Fase 2.5-5 continuation, called either after Fase 2's downloads ran
    -- (downloaded/failed from the real loop) or after the user/automation
    -- declined/deferred them (0, 0, no acks sent — same "stays pending
    -- server-side, re-offered next sync" convention _applyDeletions' own
    -- 'ask'-on-automatic branch already uses).
    local function afterDownloads(downloaded, failed)
        -- Fase 2.5: le azioni in sospeso. Fino alla 1.0.14 qui si
        -- applicavano le `file_actions[]` decise dal sito sui «da rivedere»;
        -- la v1 non le manda piu' (ritirate con `device_flagged_books`,
        -- tappa 4.1), e restano i soli traslochi.
        barra(3, passi, t("koreader.sync.phase_pending_actions"))

        -- Prima i traslochi (F2): solo il manifesto cambia, file e `.sdr`
        -- restano dove sono. Dalla 1.0.13 non ci sono piu' le sostituzioni
        -- (`replaces`) ne' i file chiesti dal server (`file_requests`).
        local file_results, moved = {}, 0
        if #(result.moves or {}) > 0 then
            file_results, moved = KolibreFileUpdates.applyMoves(self, result.moves)
        end
        -- Un libro rinominato cambia titolo e autore nella vista di Kolibre:
        -- la rilettura qui sotto lo conta.
        local replaced = moved
        self:_sendAck(session_id, nil, nil, file_results)

        -- I dizionari chiesti dal portale, nella stessa fase delle altre cose
        -- messe in coda da la': sono decine di megabyte, quindi solo nella
        -- sincronizzazione completa e non nel controllo veloce dei libri. La
        -- conferma parte solo a download riuscito e verificato: altrimenti la
        -- voce resta in coda sul server e al prossimo giro si riprova, senza
        -- che nessuno debba accorgersene.
        if not solo_libri then
            for _idx, lang in ipairs(result.dictionaries or {}) do
                if self:downloadDictionary(lang, false, muto) then
                    self.api:request("POST", Rotte.sync("/dictionaries/ack"), { language = lang })
                end
            end
        end

        -- Fase 3 (async: continuation carries fasi 4-5 + summary)
        markPhase("download")
        barra(4, passi, t("koreader.sync.phase_removals"))
        self:_applyDeletions(session_id, result.removes or {}, policy, interactive, function(deleted, deferred, delete_errors)
            -- Le statistiche dei libri eliminati (D3, 1.0.8): DOPO le
            -- rimozioni e PRIMA delle statistiche in salita, cosi' il conto
            -- delle righe che il lettore dichiara e' gia' quello senza. Dentro
            -- pcall: un extra non deve poter fermare una sincronizzazione.
            local ok_purge, err_purge = pcall(function()
                self:_togliStatisticheEliminate(session_id, result.stats_purges)
            end)
            if not ok_purge then
                logger.warn("Kolibre: statistiche dei libri eliminati:", tostring(err_purge))
            end
            -- Fase 4: page counts
            markPhase("rimozioni")
            local pages_sent = 0
            if not solo_libri then
                barra(5, passi, t("koreader.sync.phase_pages"))
                pages_sent = self:_reportPages()
            end

            -- "Pusha al server annotazioni, posizioni di lettura, statistiche
            -- di lettura (backup in generale)" — the three other things
            -- "Sincronizza tutto" is meant to cover. Since v0.5.14
            -- (explicit decision, reversing v0.5.5): always the cheap
            -- queue-only push here, regardless of trigger — a full
            -- books_dir rescan on every manual tap made "Sincronizza tutto"
            -- itself slow and unpredictable. A book highlighted before this
            -- device's dirty-queue existed, or paired after already being
            -- highlighted, now needs the standalone "Pusha tutte le
            -- annotazioni" menu entry (pushAllAnnotationsFull) — that's the
            -- ONLY place the exhaustive rescan runs anymore.
            markPhase("pagine")
            if not solo_libri then
                barra(6, passi, t("koreader.sync.phase_notes_positions_backup"))
                self:_pushQueuedAnnotations(false)
                self:_pushQueuedPositions(false)
                if self.ui.document then self:pushProgress(false) end
                markPhase("note_posizioni")
                -- Il backup e' cronometrato a parte apposta: e' la fase che
                -- caricava dodici file a OGNI sync, ed e' quella su cui vogliamo
                -- vedere l'effetto del "non mandare cio' che non e' cambiato".
                local up, skip = self:backupNow(false)
                markPhase("backup")
                phases.backup_caricati = up or 0
                phases.backup_saltati = skip or 0
                if self._ultime_righe_statistiche then
                    phases.statistiche_righe = self._ultime_righe_statistiche
                end
                -- Le foto degli autori che mancano (piano del 24/11/2026):
                -- vedi `_fotoDegliAutoriMancanti`. Dentro un pcall: una foto
                -- che non scende non deve chiudere male una sincronizzazione.
                local ok_foto, foto = pcall(function() return self:_fotoDegliAutoriMancanti() end)
                if ok_foto and foto then phases.foto_autori = foto.downloaded end
                markPhase("foto_autori")
            end

            -- Fase 5: close the session
            self.api:request("POST", Rotte.sync("/finish"),
                { session_id = session_id, phases = phases })
            self.manifest:setMeta("last_sync_at", os.time())
            -- Everything worth reporting has been reported (managed_books and/or
            -- acks): from here on the manifest is in sync with the server.
            self.manifest:markClean()
            self:_closeProgress()

            -- **La vista si rifa' da se'** (17/11/2026: dopo una sync
            -- che consegna o toglie libri «la vista si deve ricaricare da
            -- sola, cosi' compaiono o spariscono gli autori»). Prima del
            -- riepilogo, non dopo: il riepilogo e' una finestra che aspetta un
            -- tocco, e dietro quel tocco si deve trovare l'elenco giusto.
            --
            -- La condizione e' «e' cambiato qualcosa sul disco»: i download,
            -- le cancellazioni, e le azioni messe in coda dal sito (che
            -- cancellano o riscrivono un file). Una sincronizzazione che non
            -- ha spostato nessun libro non ha niente da far rileggere.
            if downloaded > 0 or deleted > 0 or replaced > 0 then
                pcall(function() self:ricaricaLeViste() end)
            end

            -- Le copertine: dopo la fine, in rinvii, senza far aspettare il
            -- riepilogo. Sotto `pcall` perche' sono un extra, e un extra non
            -- deve poter rovinare una sincronizzazione andata bene.
            pcall(function() self:scaricaLeCopertine() end)

            -- Stay silent on a no-op background sync; anything that actually
            -- happened — or any interactive call — is worth a summary.
            if (interactive or downloaded > 0 or deleted > 0 or failed > 0
                    or deferred > 0 or delete_errors > 0) and not muto then
                -- Il riepilogo dice solo quello che e' stato fatto davvero:
                -- con il controllo veloce, parlare di conteggi pagine
                -- inviati (sempre zero) farebbe sembrare rotta una fase che
                -- e' stata saltata apposta.
                local testo
                if solo_libri then
                    testo = t("koreader.sync.summary_books_only", {
                        downloaded = downloaded, deleted = deleted, deferred = deferred,
                        errors = failed + delete_errors,
                    })
                else
                    testo = t("koreader.sync.summary_full", {
                        downloaded = downloaded, deleted = deleted, deferred = deferred,
                        pages = pages_sent, errors = failed + delete_errors,
                    })
                end
                UIManager:show(InfoMessage:new{ text = testo })
            end
        end)
    end

    -- Fase 2: downloads (layout/naming/.folder.jpg identical to v0.2.0) —
    -- gated on confirmation first (see _confirmDownloads): unlike removes[]
    -- (queued by a human on the web UI already), a plain "server decides,
    -- device applies silently" download used to just happen; the user now
    -- explicitly wants a chance to say no, same as deletions already allow.
    local function runDownloads(sends)
        local downloaded, failed = 0, 0
        local folder_covers_done = {}
        local pending_acks = {}
        local total_sends = #sends
        for idx, item in ipairs(sends) do
            if total_sends > 1 then
                barra(idx, total_sends, item.title or t("koreader.common.download"))
            else
                barra(2, passi, t("koreader.sync.phase_download_books"))
            end
            local ext = (item.format or "EPUB"):lower()
            local title = sanitizeFilename(item.title or string.format("libro_%d", item.book_id))
            local filename = string.format("%s.%s", title, ext)

            local dir_calcolata = self.books_dir
            if self.folder_layout == "author" and item.author and item.author ~= "" then
                dir_calcolata = self.books_dir .. "/" .. sanitizeFilename(item.author)
            end
            -- Il percorso si decide **prima** di creare la cartella: se il
            -- libro c'e' gia' altrove si scrive la', e creare anche la
            -- cartella calcolata lascerebbe sul dispositivo una cartella
            -- d'autore vuota per ogni libro riscritto al suo vecchio posto.
            local chiave = KolibreManifest.bookKey(item.book_id, item.format)
            local local_path, target_dir = doveScrivere(
                self.manifest, chiave, dir_calcolata .. "/" .. filename, self.books_dir)
            ensureDir(target_dir)

            if write_folder_cover and item.folder_cover_url and target_dir ~= self.books_dir
                    and not folder_covers_done[target_dir] then
                folder_covers_done[target_dir] = true
                local cover_path = target_dir .. "/.folder.jpg"
                if not lfs.attributes(cover_path, "mode") then
                    self.api:downloadTo(item.folder_cover_url, cover_path)
                end
            end

            local ok, dl_err = self.api:downloadTo(item.download_url, local_path)
            if ok then
                downloaded = downloaded + 1
                -- no_dirty: the ack below already tells the server about this
                -- book — no need to force a full managed_books report next sync.
                -- **L'impronta si MISURA, non si ricopia.** Fino al
                -- 06/10/2026 qui si scriveva `hash = item.delivery_hash`,
                -- cioe' il numero che il server aveva appena detto —
                -- un'etichetta ricopiata, non una misura. Se l'etichetta era
                -- sbagliata (succede: 130 impronte archiviate su 8247 non
                -- descrivevano il loro file) il dispositivo la faceva propria
                -- e nessuno dei due si accorgeva di niente, finche' una nota
                -- non diventava orfana. Il percorso di scaricamento dal
                -- catalogo lo faceva gia' bene: ora anche questo.
                local misurata = util.partialMD5(local_path) or item.delivery_hash
                self.manifest:set(chiave, {
                    path = local_path,
                    hash = misurata,
                    title = item.title,
                    author = item.author,
                    book_id = item.book_id,
                    format = (item.format or ""):upper(),
                    downloaded_at = os.time(),
                    -- La stima del server, che NON e' `pages`: vedi
                    -- l'intestazione di kolibre_manifest.lua. E' lei che da'
                    -- la lunghezza alla barra nella UI.
                    server_pages = item.server_pages,
                }, true)
                -- L'impronta misurata torna al server nell'ack: e' lui che
                -- deve registrare che cosa ha consegnato DAVVERO.
                table.insert(pending_acks, { copy_id = item.copy_id, ok = true, path = local_path, hash = misurata })
            else
                failed = failed + 1
                logger.warn("Kolibre: download fallito per il libro", item.book_id, dl_err)
                -- ok=false ack, keep going: one bad download must not abort the batch.
                table.insert(pending_acks, { copy_id = item.copy_id, ok = false, error = tostring(dl_err) })
            end
            if #pending_acks >= ACK_BATCH_SIZE then
                self:_sendAck(session_id, pending_acks, nil)
                pending_acks = {}
            end
        end
        self:_sendAck(session_id, pending_acks, nil)
        self:_closeProgress()
        afterDownloads(downloaded, failed)
    end

    -- Un libro eliminato da qui non torna, nemmeno se la sua richiesta al
    -- server non e' ancora partita (vedi la Fase 0.5).
    local da_scaricare, tolti = KolibreRimozioni.togliDaiDaScaricare(self.manifest, result.sends or {})
    if tolti > 0 then
        logger.info("Kolibre: non riscarico", tolti, "libri eliminati da questo lettore")
    end
    self:_confirmDownloads(da_scaricare, interactive,
        function() runDownloads(da_scaricare) end,
        function() afterDownloads(0, 0) end)
end

-- Speculative to _applyDeletions (§ below), but simpler: downloads have no
-- server-driven policy (no 'auto'/'never' equivalent for sends[] today) — a
-- non-empty batch always asks, interactively or with a discreet deferred
-- heads-up, never silently applied.
function KolibreSync._confirmDownloads(self, sends, interactive, on_proceed, on_skip)
    if #sends == 0 then
        on_proceed()
        return
    end
    if interactive then
        local titles = {}
        for _idx, item in ipairs(sends) do
            table.insert(titles, "• " .. tostring(item.title or item.book_id))
        end
        UIManager:show(ConfirmBox:new{
            text = t("koreader.sync.downloads_confirm", { count = #sends, list = KolibreFinestre.elenco(titles) }),
            ok_text = t("koreader.common.download_verb"),
            cancel_text = t("koreader.common.not_now"),
            ok_callback = on_proceed,
            cancel_callback = on_skip,
        })
    else
        -- Same "never interrupt reading with a modal" rule _applyDeletions'
        -- own automatic branch follows: a discreet heads-up, no ack sent, the
        -- books stay pending and are re-offered on the next sync.
        if not KolibreSync.screensaverUp() then
            UIManager:show(InfoMessage:new{
                text = t("koreader.sync.downloads_pending", { count = #sends }),
                timeout = 5,
            })
        end
        on_skip()
    end
end

return KolibreSync
