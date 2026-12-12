--[[--
Persistent manifest of the books Kolibre itself delivered to this device.

**La chiave nuova (plugin 1.1.0, tappa 4 del piano API, strada A).** Fino
alla 1.0.14 una voce si chiamava `"<biblioteca>:<numero>:<FORMATO>"`, coi
campi `library` e `calibre_book_id`, e il file era `kolibre_manifest.lua`.
Dalla 1.1.0 una voce si chiama `"<book_id>:<FORMATO>"` (l'id del libro in
Kolibre, unico in tutte le biblioteche), coi campi `book_id` e `format`, e
il manifesto vive in un file NUOVO, `kolibre_manifest_v1.lua`, accanto al
vecchio. Il passaggio lo fa UNA volta `kolibre_conversione.lua`, chiedendo
la tabella al server; il file vecchio non si tocca mai, e il nuovo vale
solo quando porta `conversione_confermata = true` (scritto dopo il 200
dell'ack del server). Finche' non c'e', il plugin legge il vecchio: le sue
voci non hanno `book_id`, e `identita` le dice senza identita' (si parla
col server per impronta) — nessuna chiave vecchia parte mai verso v1.

Il testo qui sotto, fino a «v0.5.0», racconta la storia della chiave
vecchia: le forme sono cambiate, le ragioni no.

Why this exists: Kolibre only manages the books IT delivered (server queue or
on-device catalog browser) — everything else on the device is invisible to it.
Before this manifest, the only way to tell the server "here's what I hold" was
a full filesystem walk of the books dir with a partial-MD5 hash per file on
EVERY sync, which is slow on e-ink hardware and conflates Kolibre-managed
books with books the user side-loaded. The manifest gives each managed book a
stable identity ("<library>:<calibre_book_id>:<FORMAT>") independent of its
hash, so a normal sync only needs a cheap lfs existence check per entry, and
the expensive partialMD5 runs at most once per book (backfilled lazily, then
cached here).

Storage: a dedicated LuaSettings file next to KOReader's own settings
(DataStorage:getSettingsDir() .. "/kolibre_manifest.lua") — same mechanism as
G_reader_settings, separate file so it survives plugin reinstalls and never
bloats settings.reader.lua.

Entry value shape (1.1.0): {path, hash (partialMD5, may be nil until
backfilled), title, author, book_id, format, downloaded_at, pages,
server_pages}. Fino alla 1.0.14 `library` e `calibre_book_id` al posto di
`book_id`.

`pages` e `server_pages` sono due numeri diversi e non vanno confusi.
`pages` e' il conteggio di KOReader, che dipende da come legge chi legge:
carattere, corpo, margini, orientamento. Cambi il font e cambia.
`server_pages` e' la stima del server, ricavata dal testo del libro e uguale
su ogni dispositivo: e' l'unica con cui si possono confrontare due libri fra
loro, ed e' quella che da' la lunghezza alla barra nella UI di Kolibre. Se la
barra usasse `pages` cambierebbe lunghezza dopo la prima apertura del libro.
book_id/format are duplicated from the key on purpose: the missing_books
report needs them as separate fields, and the key stays a plain label.

Migration compromise (v0.2.0 -> v0.3.0): the first v2 sync finds an empty
manifest, does the one-time legacy filesystem scan, and reports those hashes
in managed_books. The /sync response does NOT echo back which of them the
server adopted (and the device can't know library/calibre_book_id on its
own), so scan-adopted entries are stored under the alternative key
"hash:<partialMD5>" with only {path, hash, format}. These entries exist ONLY
to avoid re-scanning on later syncs and to resolve delete requests by path;
"real" "<library>:<id>:<FORMAT>" entries are born from downloads, where the
server-provided identity is known. Deletes never need the key anyway: the
server sends book_id + expected_path with each remove.

The loaded instance is a process-wide singleton: a koplugin is
re-instantiated for every FileManager/Reader context, and two instances each
holding their own cached copy of the same file would silently clobber each
other's writes.

v0.5.0: two extra tables, "annotation_dirty_paths"/"position_dirty_paths" —
an offline queue of "which books might have unpushed annotation/position
changes", populated cheaply by main.lua's onCloseDocument/onSuspend/
onPageUpdate hooks rather than by scanning books_dir. Deliberately keyed by
absolute file path (not the "<library>:<id>:<FORMAT>" manifest key), so it
also works for a book Kolibre doesn't manage yet (side-loaded, still
readable/annotatable). Deliberately independent of the `dirty` flag above —
that one is scoped to managed_books/download-delete reconciliation only.
]]

local DataStorage = require("datastorage")
local LuaSettings = require("luasettings")

local KolibreManifest = {}
KolibreManifest.__index = KolibreManifest

local _instance = nil

--- I due file: il manifesto della 1.0.14 (chiavi vecchie) e quello della
--- 1.1.0 (chiavi nuove), accanto.
function KolibreManifest.percorsi()
    local cartella = DataStorage:getSettingsDir()
    return cartella .. "/kolibre_manifest.lua", cartella .. "/kolibre_manifest_v1.lua"
end

--- Il manifesto nuovo, se la conversione e' confermata; altrimenti nil.
--- (LuaSettings ripiega da se' sulla copia `.old`: un file nuovo scritto a
--- meta' vale quello di prima, che non e' confermato o lo e' gia'.)
function KolibreManifest.apriIlNuovo()
    local _vecchio, nuovo = KolibreManifest.percorsi()
    local settings = LuaSettings:open(nuovo)
    if settings:readSetting("conversione_confermata") == true
            and type(settings:readSetting("books")) == "table" then
        return settings
    end
    return nil
end

function KolibreManifest.load()
    if _instance then return _instance end
    local settings = KolibreManifest.apriIlNuovo()
    if not settings then
        local vecchio = KolibreManifest.percorsi()
        settings = LuaSettings:open(vecchio)
        if type(settings:readSetting("books")) ~= "table" then
            settings:saveSetting("books", {})
            settings:flush()
        end
    end
    _instance = setmetatable({ settings = settings }, KolibreManifest)
    return _instance
end

--- Le prove simulano un riavvio di KOReader: la prossima `load` rilegge i
--- file.
function KolibreManifest._dimentica()
    _instance = nil
end

--- Il manifesto parla con le chiavi nuove? (La conversione e' confermata.)
function KolibreManifest:convertito()
    return self.settings:readSetting("conversione_confermata") == true
end

--- Da adesso il manifesto e' questo file (la conversione appena
--- confermata). Si cambia il file DENTRO l'unica istanza: le due istanze
--- del plugin la condividono, e vedono il nuovo insieme.
function KolibreManifest:usa(settings)
    self.settings = settings
end

-- Canonical key for a server-identified book: `"<book_id>:<FORMATO>"`.
function KolibreManifest.bookKey(book_id, format)
    return string.format("%s:%s", tostring(book_id), tostring(format or ""):upper())
end

--- L'identita' di una voce da mandare al server (`{book_id, format}`), o
--- nil: le voci `hash:` della vecchia migrazione non ce l'hanno, e
--- nemmeno quelle del manifesto vecchio prima della conversione (che hanno
--- `library`/`calibre_book_id`: in v1 varrebbero un 409). Senza identita'
--- si parla col server per impronta.
function KolibreManifest.identita(voce)
    if type(voce) ~= "table" or type(voce.book_id) ~= "number" then return nil end
    return { book_id = voce.book_id, format = voce.format }
end

function KolibreManifest.haIdentita(voce)
    return KolibreManifest.identita(voce) ~= nil
end

function KolibreManifest:get(key)
    return self.settings:readSetting("books")[key]
end

-- `no_dirty` skips marking the manifest dirty for changes the server already
-- knows about through another channel (download acks, /pages reports, lazy
-- hash backfills) — a dirty manifest forces the next sync to re-send the full
-- managed_books list, which those changes don't require.
function KolibreManifest:set(key, tbl, no_dirty)
    local books = self.settings:readSetting("books")
    books[key] = tbl
    self.settings:saveSetting("books", books)
    if not no_dirty then
        self.settings:saveSetting("dirty", true)
    end
    self.settings:flush()
end

function KolibreManifest:remove(key)
    local books = self.settings:readSetting("books")
    if books[key] == nil then return end
    books[key] = nil
    self.settings:saveSetting("books", books)
    self.settings:saveSetting("dirty", true)
    self.settings:flush()
end

-- Tanti cambi di nome in una scrittura sola (i `moves[]` in due passi,
-- kolibre_file_updates.lua): `nuove` = {chiave = voce}, `vecchie` = elenco
-- di chiavi da togliere. Prima le voci nuove, poi via le vecchie, in
-- memoria, e un solo flush: uno stato intermedio (una catena a meta') non
-- arriva mai su disco. Il flush di KOReader (LuaSettings) non e' atomico,
-- ma prima di riscrivere tiene la copia `.old` del file.
function KolibreManifest:applyRenames(nuove, vecchie)
    local books = self.settings:readSetting("books")
    for key, voce in pairs(nuove or {}) do books[key] = voce end
    for _i, key in ipairs(vecchie or {}) do
        if (nuove or {})[key] == nil then books[key] = nil end
    end
    self.settings:saveSetting("books", books)
    self.settings:saveSetting("dirty", true)
    self.settings:flush()
end

-- Dal percorso di un file alla sua voce: la ricerca inversa.
--
-- L'elenco e' indicizzato per (biblioteca, id, formato), ma chi legge un libro
-- ha in mano un percorso. Serviva gia' in un punto (il conteggio pagine del
-- libro aperto) come ciclo scritto a mano; dal 06/10/2026 serve ovunque,
-- perche' e' cosi' che si ricava **l'identita' del libro da mandare al
-- server** insieme ad annotazioni e posizione di lettura, invece della sola
-- impronta del file. Torna (voce, chiave) oppure nil.
function KolibreManifest:findByPath(path)
    if not path then return nil end
    for key, entry in pairs(self:all()) do
        if entry.path == path then return entry, key end
    end
    return nil
end

function KolibreManifest:all()
    return self.settings:readSetting("books")
end

-- Salva le voci cambiate in memoria (per esempio da `misura`), con un solo
-- flush e senza segnare il manifesto «sporco»: chi chiama decide se il
-- server deve riavere l'elenco intero.
function KolibreManifest:salvaLeVoci()
    self.settings:saveSetting("books", self.settings:readSetting("books"))
    self.settings:flush()
end

--- L'impronta di una voce, MISURATA sul file («un'impronta sola», 08/12/2026).
--
-- **Da zero.** Fino alla 1.0.12 l'impronta di una voce si scriveva al
-- download e poi si ricordava soltanto, e da qui partiva verso il server
-- (l'elenco dei libri a ogni Sync, gli esiti dei traslochi, le pagine). Se il
-- file cambiava sotto, il manifesto continuava a dire quella vecchia: un
-- Kindle ne aveva 130 così, e il server le prendeva per vere. Adesso
-- un'impronta che parte e' sempre misurata. Per non ricalcolarla a ogni Sync
-- si tiene accanto la dimensione e la data di modifica del file in cui e'
-- stata misurata (`hash_size`, `hash_mtime`): se una delle due cambia, o
-- mancano (voci di prima della 1.0.13), si rimisura.
--
-- **Un file vuoto (0 byte) e' un libro che non c'e'.** Sul Kindle ne sono
-- comparsi 14, con la data del loro download: per il lettore non si aprono,
-- e il server deve saperlo invece di crederli consegnati.
--
-- Funzione pura sulla voce (la cambia, non la salva: lo fa chi chiama), con
-- `lfs` e `partialMD5` passati da fuori, cosi' si prova con luajit e basta.
-- Torna (impronta o nil, cambiata): nil se il file manca o e' vuoto;
-- `cambiata` e' vero se la voce e' stata aggiornata e va salvata.
function KolibreManifest.misura(entry, lfs_, partialMD5)
    if type(entry) ~= "table" or type(entry.path) ~= "string" then return nil, false end
    local attr = lfs_.attributes(entry.path)
    if type(attr) ~= "table" or attr.mode ~= "file" or (attr.size or 0) == 0 then
        return nil, false
    end
    if entry.hash and entry.hash_size == attr.size and entry.hash_mtime == attr.modification then
        return entry.hash, false
    end
    local misurata = partialMD5(entry.path)
    if not misurata then return nil, false end
    local cambiata = misurata ~= entry.hash
        or entry.hash_size ~= attr.size or entry.hash_mtime ~= attr.modification
    entry.hash, entry.hash_size, entry.hash_mtime = misurata, attr.size, attr.modification
    return misurata, cambiata
end

function KolibreManifest:count()
    local n = 0
    for _k in pairs(self.settings:readSetting("books")) do n = n + 1 end
    return n
end

-- Le stime del server per i libri che il lettore ha gia', come arrivano in
-- `server_pages` nella risposta della sincronizzazione: {chiave = numero}.
--
-- **Perche' serve, visto che la stima viaggia gia' con la consegna.** Perche'
-- la consegna riguarda i libri che partono adesso. Tutti quelli gia'
-- scaricati — su un Kindle vero erano trecento — sono arrivati prima che
-- quel campo esistesse, e senza questo passaggio resterebbero per sempre
-- senza barra: l'unico modo per dargliela sarebbe cancellarli e riscaricarli.
--
-- Scrive solo voci che esistono gia' (una chiave sconosciuta si ignora: non
-- si inventa un libro che il dispositivo non ha) e solo quando il numero
-- cambia davvero, perche' ogni scrittura e' un `flush` su disco e qui si
-- passa su trecento voci a ogni giro. Non sporca il manifesto: il server
-- questa informazione ce l'ha gia', e' lui che l'ha mandata.
function KolibreManifest:applicaStimeDelServer(mappa)
    if type(mappa) ~= "table" then return 0 end
    local books = self.settings:readSetting("books")
    local cambiate = 0
    for chiave, stima in pairs(mappa) do
        local voce = books[chiave]
        if voce and type(stima) == "number" and voce.server_pages ~= stima then
            voce.server_pages = stima
            cambiate = cambiate + 1
        end
    end
    if cambiate > 0 then
        self.settings:saveSetting("books", books)
        self.settings:flush()
    end
    return cambiate
end

--- Le date di consegna che il server manda a ogni sincronizzazione.
--
-- **Perche' la data della consegna la tiene il server** (17/11/2026). Il
-- campo `downloaded_at` di una voce dice quando QUESTO plugin ha scritto la
-- riga, che non e' sempre quando il libro e' arrivato: si scrive anche
-- quando il libro sul dispositivo c'era gia' e Kolibre lo riconosce
-- (`_linkHashMatch`), e la vecchia migrazione ne adottava in blocco decine
-- tutte nello stesso secondo. Il pannello «ultimi invii» ordinava con
-- quella, e in un blocco l'ordine non significava piu' niente — misurato
-- su un Mac: 25 libri su 29 in due soli istanti.
--
-- `consegnato_il` e' invece il `synced_at` del server, cioe' quando la
-- consegna e' riuscita davvero. Si scrive accanto a `downloaded_at` e non
-- al suo posto: sono due fatti diversi, e il secondo serve ancora a sapere
-- da quando questo dispositivo ha il file.
--
-- Non sporca il manifesto (`no_dirty`): e' un dato che arriva dal server,
-- quindi rimandarglielo indietro non servirebbe a niente.
function KolibreManifest:applicaConsegneDelServer(mappa)
    if type(mappa) ~= "table" then return 0 end
    local books = self.settings:readSetting("books")
    local cambiate = 0
    for chiave, quando in pairs(mappa) do
        local voce = books[chiave]
        if voce and type(quando) == "number" and voce.consegnato_il ~= quando then
            voce.consegnato_il = quando
            cambiate = cambiate + 1
        end
    end
    if cambiate > 0 then
        self.settings:saveSetting("books", books)
        self.settings:flush()
    end
    return cambiate
end

-- ── library_token: the server's cheap change-detection token ──
-- Cached from every /sync response; sent back on the next handshake so the
-- server can grant a "light" sync (no managed_books reconciliation).

function KolibreManifest:saveToken(t)
    self.settings:saveSetting("library_token", t)
    self.settings:flush()
end

function KolibreManifest:getToken()
    return self.settings:readSetting("library_token")
end

-- ── dirty flag: "has the manifest changed since the last full managed_books
-- report the server accepted?" — persisted, so it survives a KOReader restart
-- between a local change and the next sync. ──

function KolibreManifest:isDirty()
    return self.settings:readSetting("dirty") and true or false
end

function KolibreManifest:markClean()
    self.settings:saveSetting("dirty", false)
    self.settings:flush()
end

-- ── misc scalar metadata (delete_policy from the last /sync response,
-- last_sync_at, migration_done, ...) ──

function KolibreManifest:setMeta(key, value)
    self.settings:saveSetting(key, value)
    self.settings:flush()
end

function KolibreManifest:getMeta(key)
    return self.settings:readSetting(key)
end

-- ── offline dirty queues: annotations/positions with unpushed local changes
-- (see header comment) — a small private helper shared by both tables so
-- the four public functions per table stay one-liners. ──

local function _dirtySet(self, setting_key)
    local set = self.settings:readSetting(setting_key)
    if type(set) ~= "table" then set = {} end
    return set
end

local function _markDirty(self, setting_key, path)
    if not path then return end
    local set = _dirtySet(self, setting_key)
    set[path] = true
    self.settings:saveSetting(setting_key, set)
    self.settings:flush()
end

local function _dirtyPaths(self, setting_key)
    local set = _dirtySet(self, setting_key)
    local paths = {}
    for path in pairs(set) do table.insert(paths, path) end
    return paths
end

local function _clearDirty(self, setting_key, path)
    local set = _dirtySet(self, setting_key)
    if set[path] == nil then return end
    set[path] = nil
    self.settings:saveSetting(setting_key, set)
    self.settings:flush()
end

local function _clearAllDirty(self, setting_key)
    self.settings:saveSetting(setting_key, {})
    self.settings:flush()
end

function KolibreManifest:markAnnotationsDirty(path) _markDirty(self, "annotation_dirty_paths", path) end
function KolibreManifest:annotationDirtyPaths() return _dirtyPaths(self, "annotation_dirty_paths") end
function KolibreManifest:clearAnnotationDirty(path) _clearDirty(self, "annotation_dirty_paths", path) end
function KolibreManifest:clearAllAnnotationDirty() _clearAllDirty(self, "annotation_dirty_paths") end

-- ── impronta delle annotazioni gia' inviate, per file ──
--
-- Chiudere un libro lo mette in coda, e finora la coda rispediva OGNI VOLTA
-- tutte le sue annotazioni: un libro con 246 note ne rimandava 246, che il
-- server riscriveva identiche a se stesse. Tenendo da parte un'impronta di
-- quello che e' stato mandato l'ultima volta, un libro chiuso e riaperto
-- senza toccare le note non costa piu' niente — ne' rete, ne' lavoro sul
-- server, ne' batteria qui.
--
-- Vive nel manifest e non sul server di proposito: e' una memoria di cosa
-- ho gia' spedito io, non uno stato condiviso da concordare in due.

function KolibreManifest:annotationsDigest(path)
    local d = self.settings:readSetting("annotation_digests")
    return type(d) == "table" and d[path] or nil
end

function KolibreManifest:setAnnotationsDigest(path, digest)
    if not path then return end
    local d = self.settings:readSetting("annotation_digests")
    if type(d) ~= "table" then d = {} end
    if digest == nil then d[path] = nil else d[path] = digest end
    self.settings:saveSetting("annotation_digests", d)
    self.settings:flush()
end

function KolibreManifest:markPositionDirty(path) _markDirty(self, "position_dirty_paths", path) end
function KolibreManifest:positionDirtyPaths() return _dirtyPaths(self, "position_dirty_paths") end
function KolibreManifest:clearPositionDirty(path) _clearDirty(self, "position_dirty_paths", path) end
function KolibreManifest:clearAllPositionDirty() _clearAllDirty(self, "position_dirty_paths") end

-- Quante volte di fila l'invio della posizione di questo file e' fallito
-- (23/11/2026: prima restava in coda e si ritentava in silenzio PER
-- SEMPRE). Il contatore vive DENTRO lo stesso insieme: il valore della
-- chiave passa da `true` (mai fallito, e il formato storico) al numero dei
-- fallimenti consecutivi — _dirtyPaths legge solo le chiavi, quindi i due
-- formati convivono. markPositionDirty rimette `true`: un libro riaperto
-- o riletto riparte da zero tentativi.
function KolibreManifest:positionPushFailed(path)
    if not path then return 0 end
    local set = _dirtySet(self, "position_dirty_paths")
    if set[path] == nil then return 0 end
    local falliti = (type(set[path]) == "number" and set[path] or 0) + 1
    set[path] = falliti
    self.settings:saveSetting("position_dirty_paths", set)
    self.settings:flush()
    return falliti
end

return KolibreManifest
