-- Kolibre — KOReader plugin.
-- Copyright (C) 2026 Paolo Gotti. GNU AGPL-3.0-or-later; see the LICENSE and
-- NOTICE files next to this one.

--[[--
La conversione delle chiavi del manifesto, una volta sola (plugin 1.1.0,
tappa 4 del piano API, strada A).

**Da zero.** Il plugin tiene un manifesto dei libri che Kolibre gli ha
consegnato (`kolibre_manifest.lua`). Fino alla 1.0.14 ogni voce si chiama
`"<biblioteca>:<numero>:<FORMATO>"`; per le copie arrivate prima della
migrazione 30 del server il numero puo' non essere l'id del libro (era il
numero di Calibre della 1.x). Le rotte v1 del server parlano solo con
`"<book_id>:<FORMATO>"`, l'id del libro in Kolibre: una richiesta v1 con le
chiavi vecchie riceve il 409 `key_conversion_required`. Prima del primo
handshake v1, quindi, il manifesto si converte, chiedendo la tabella al
server, che sa a quale libro porta ogni nome vecchio:

  1. `POST /api/v1/device-sync/key-conversion` con TUTTE le voci (anche le
     `hash:` della vecchia migrazione, e i libri eliminati da qui che il
     server non sa ancora, `rimozioni_in_coda`): per ognuna la chiave nuova
     (`converted`) o perche' non c'e' (`unresolved`). Il server non scrive
     niente;
  2. il manifesto nuovo si scrive in un file NUOVO
     (`kolibre_manifest_v1.lua`), con `conversione_confermata = false`;
     il vecchio non si tocca;
  3. `POST .../key-conversion/ack` con le coppie applicate;
  4. solo dopo il 200 dell'ack: `conversione_confermata = true`, e da quel
     momento il plugin usa il file nuovo.

**I tre vincoli** (pm, 12/12/2026), ciascuno con la sua prova e il suo
sabotaggio in `prove/la_conversione_delle_chiavi.lua`:

  1. **Una conversione non fa mai cancellare un file sul lettore.** Le voci
     non convertite (`unknown_book`, `not_visible`, `duplicate_target`)
     restano nel manifesto vecchio e NON vanno nel nuovo: nessuna parte del
     plugin le vede piu', quindi non si mandano mai come `missing_books`,
     non ricevono rimozioni, e i loro file non si toccano. Si scrivono nel
     registro del plugin (chiave e motivo) e nel manifesto nuovo, alla voce
     `chiavi_non_convertite`, per chi dovra' riconciliarle. L'ack le
     riporta al server (`unresolved`: chiave, motivo, percorso, impronta),
     che le mostra nella scheda Inventario del lettore: solo un elenco, che
     non decide niente.
  2. **Il manifesto vecchio resta finche' arriva il 200 dell'ack.** Un file
     nuovo senza conferma non vale: al riavvio si rilegge il vecchio, e la
     conversione dopo butta il file a meta' e riparte da capo. Un ack che
     non arriva (rete, 5xx) butta il file nuovo subito. Il file vecchio non
     si cancella mai.
  3. **La strada B resta possibile.** La conversione sta tutta qui e nel
     commit della chiave nuova; togliendo quel commit il plugin torna a
     parlare v1 con le chiavi vecchie (le rotte v1 sono nel commit prima).

Le voci che nel manifesto vecchio hanno gia' la forma nuova (`book_id`:
un libro preso dal catalogo dopo l'aggiornamento e prima della prima Sync)
passano come sono, senza chiedere niente al server.

Il modulo riceve da fuori l'API, `lfs`, `partialMD5`, il registro e
LuaSettings: si prova con il luajit di KOReader senza rete.
]]

local KolibreManifest = require("kolibre_manifest")
local Rotte = require("kolibre_rotte")

local C = {}

--: I tre motivi del server per cui una voce non si converte.
C.MOTIVI = { unknown_book = true, not_visible = true, duplicate_target = true }

--- La chiave vecchia di una voce, `"<biblioteca>:<numero>:<FORMATO>"`.
function C.chiaveVecchia(library, calibre_book_id, format)
    return string.format("%s:%s:%s",
        tostring(library), tostring(calibre_book_id), tostring(format or ""):upper())
end

local function copia(t)
    local fuori = {}
    for k, v in pairs(t) do fuori[k] = v end
    return fuori
end

--- Le voci da mandare al server, e da dove vengono.
---
--- `books` e' il manifesto vecchio, `coda` la coda dei libri eliminati da
--- qui (`rimozioni_in_coda`, kolibre_rimozioni.lua). L'impronta si MISURA
--- (`misura`, la regola di sempre) su una COPIA della voce: il manifesto
--- vecchio resta com'e', anche in memoria.
---
--- Torna (entries, origini, gia_nuove): `entries` il corpo della richiesta,
--- `origini[chiave]` = `{dal = "manifesto"|"coda", voce = ...}`,
--- `gia_nuove` le voci del manifesto che hanno gia' `book_id`.
function C.daMandare(books, coda, misura)
    local entries, origini, gia_nuove = {}, {}, {}
    local chiavi = {}
    for chiave in pairs(books or {}) do table.insert(chiavi, chiave) end
    table.sort(chiavi)
    for _i, chiave in ipairs(chiavi) do
        local voce = books[chiave]
        if type(voce) == "table" then
            if type(voce.book_id) == "number" then
                gia_nuove[chiave] = voce
            else
                local misurata = copia(voce)
                local impronta = misura and misura(misurata) or nil
                table.insert(entries, {
                    key = chiave, library = voce.library, calibre_book_id = tonumber(voce.calibre_book_id),
                    format = voce.format, hash = impronta or voce.hash, path = voce.path,
                })
                origini[chiave] = { dal = "manifesto", voce = voce, impronta = impronta or voce.hash }
            end
        end
    end
    for _i, voce in ipairs(coda or {}) do
        if type(voce) == "table" and voce.library and voce.calibre_book_id ~= nil then
            local chiave = C.chiaveVecchia(voce.library, voce.calibre_book_id, voce.format)
            if not origini[chiave] then
                table.insert(entries, {
                    key = chiave, library = voce.library, calibre_book_id = tonumber(voce.calibre_book_id),
                    format = voce.format, hash = voce.hash, path = voce.path,
                })
                origini[chiave] = { dal = "coda", voce = voce, impronta = voce.hash }
            end
        end
    end
    return entries, origini, gia_nuove
end

--- Il manifesto nuovo dalla risposta del server.
---
--- Torna (books_nuovi, coda_nuova, coppie, non_convertite):
---   * `books_nuovi`: le voci convertite sotto la chiave `to`, coi campi
---     `book_id` e `format` al posto di `library`/`calibre_book_id` (il
---     resto — percorso, impronta, pagine, titolo, autore — com'era), piu'
---     quelle che erano gia' nuove;
---   * `coda_nuova`: la coda dei libri eliminati da qui, con `book_id` per
---     quelli convertiti, per sola impronta gli altri (e via chi non ha
---     nemmeno quella: senza identita' il server non saprebbe che cosa
---     togliere);
---   * `coppie`: `{from, to}` di tutte le voci applicate, per l'ack;
---   * `non_convertite`: `{chiave, motivo, path, hash, dal}`, per il
---     registro e per l'ack (`C.daRiportare`); `hash` e' l'impronta che
---     la tabella ha ricevuto (misurata, o quella del manifesto).
--- Una voce che il server non nomina (risposta storta) vale non convertita
--- (`missing_from_answer`): mai nel manifesto nuovo per errore.
function C.costruisci(books, coda, risposta, origini, gia_nuove)
    local nuovi, coppie, non_convertite = {}, {}, {}
    local per_chiave = {}
    for _i, c in ipairs(type(risposta) == "table" and risposta.converted or {}) do
        if type(c) == "table" and type(c["from"]) == "string" then per_chiave[c["from"]] = c end
    end
    local motivo_di = {}
    for _i, u in ipairs(type(risposta) == "table" and risposta.unresolved or {}) do
        if type(u) == "table" and type(u["from"]) == "string" then motivo_di[u["from"]] = u.reason end
    end
    for chiave, voce in pairs(gia_nuove or {}) do nuovi[chiave] = voce end

    local chiavi = {}
    for chiave in pairs(origini or {}) do table.insert(chiavi, chiave) end
    table.sort(chiavi)
    local coda_convertita = {}
    for _i, chiave in ipairs(chiavi) do
        local origine = origini[chiave]
        local c = per_chiave[chiave]
        local ok = c and type(c.book_id) == "number" and type(c.to) == "string"
            and c.to == KolibreManifest.bookKey(c.book_id, c.format)
        if ok and origine.dal == "manifesto" and nuovi[c.to] ~= nil then
            -- Due voci verso la stessa chiave nuova: il server non lo fa
            -- (`duplicate_target`), ma se lo facesse la seconda resta fuori.
            ok = false
            motivo_di[chiave] = "duplicate_target"
        end
        if ok then
            table.insert(coppie, { ["from"] = chiave, to = c.to })
            if origine.dal == "manifesto" then
                local nuova = copia(origine.voce)
                nuova.library, nuova.calibre_book_id = nil, nil
                nuova.book_id, nuova.format = c.book_id, tostring(c.format):upper()
                nuovi[c.to] = nuova
            else
                coda_convertita[origine.voce] = c
            end
        else
            table.insert(non_convertite, {
                chiave = chiave,
                motivo = motivo_di[chiave] or "missing_from_answer",
                path = origine.voce.path,
                hash = origine.impronta,
                dal = origine.dal,
            })
        end
    end

    local coda_nuova = {}
    for _i, voce in ipairs(coda or {}) do
        if type(voce) == "table" then
            local c = coda_convertita[voce]
            if c then
                table.insert(coda_nuova, { book_id = c.book_id, format = tostring(c.format):upper(),
                    hash = voce.hash, path = voce.path, quando = voce.quando })
            elseif type(voce.book_id) == "number" then
                table.insert(coda_nuova, voce)
            elseif voce.hash then
                table.insert(coda_nuova, { hash = voce.hash, format = voce.format, path = voce.path,
                    quando = voce.quando })
            end
        end
    end
    return nuovi, coda_nuova, coppie, non_convertite
end

--- La copertina in cache col nome vecchio (`<biblioteca>_<numero>.jpg`)
--- prende il nome nuovo (`v1-<id>.jpg`) solo se il numero vecchio della
--- voce e' proprio l'id nuovo del libro: solo allora quel file e' la
--- copertina di quel libro (scaricata per quell'id). Le copie del lettore 5
--- (numero di Calibre della 1.x) non si rinominano: il loro file e' la
--- copertina di un ALTRO libro. Le altre restano dove sono: le pota il
--- tempo, e la vista riscarica quella giusta. Torna quante ne ha rinominate.
function C.rinominaLeCopertine(cartella, books_vecchi, coppie)
    if type(cartella) ~= "string" or cartella == "" then return 0 end
    local KolibreCopertine = require("kolibre_copertine")
    local fatte = 0
    for _i, coppia in ipairs(coppie or {}) do
        local voce = books_vecchi[coppia["from"]]
        local id = tonumber((coppia.to or ""):match("^(%d+):"))
        if type(voce) == "table" and voce.library and id and tonumber(voce.calibre_book_id) == id then
            local vecchio = cartella .. "/" .. KolibreCopertine.chiaveBiblioteca(voce.library) .. "_" .. id .. ".jpg"
            local f = io.open(vecchio, "rb")
            if f then
                f:close()
                local destinazione = KolibreCopertine.percorso(cartella, id)
                if destinazione and os.rename(vecchio, destinazione) then fatte = fatte + 1 end
            end
        end
    end
    return fatte
end

--- Le voci non convertite da riportare al server nell'ack (`unresolved`,
--- 12/12/2026): il server le ricorda e la scheda Inventario del lettore
--- sul sito le mostra. Solo quelle del MANIFESTO, cioe' le copie che sono
--- ancora sul lettore: quelle della coda sono libri gia' tolti da qui.
--- Per ognuna: la chiave vecchia (`from`), il motivo ricevuto, percorso e
--- impronta se ci sono. Un campo oltre i tetti del server (percorso 4096,
--- impronta 128, motivo 64 caratteri) resta fuori: l'ack intero non deve
--- mai cadere per un campo che serve solo a mostrare.
function C.daRiportare(non_convertite)
    local fuori = {}
    for _i, n in ipairs(non_convertite or {}) do
        if n.dal == "manifesto" and type(n.chiave) == "string" then
            local voce = { ["from"] = n.chiave }
            if type(n.motivo) == "string" and #n.motivo <= 64 then voce.reason = n.motivo end
            if type(n.path) == "string" and #n.path <= 4096 then voce.path = n.path end
            if type(n.hash) == "string" and #n.hash <= 128 then voce.hash = n.hash end
            table.insert(fuori, voce)
        end
    end
    return fuori
end

--- Un elenco che il JSON di KOReader scriva `[]` anche vuoto: luajson
--- scrive una tabella vuota come `{}`, che il server rifiuta (422).
--- Torna (elenco, si_puo_mandare): senza `json.util.InitArray` (controllo,
--- non certezza: non e' un'API del plugin) un elenco vuoto non si manda.
function C.comeElenco(t)
    local ok, json_util = pcall(require, "json.util")
    if ok and type(json_util) == "table" and type(json_util.InitArray) == "function" then
        return json_util.InitArray(t), true
    end
    return t, #t > 0
end

local function togliIlFile(percorso)
    os.remove(percorso)
    os.remove(percorso .. ".old")
end

--- La conversione intera. `manifest` e' l'istanza di KolibreManifest (col
--- file vecchio), `api` quella di KolibreApi. `opts`:
---   * `LuaSettings`, `misura` (function(voce) -> impronta), `registro`
---     (function(...) per il log), `copertine` (la cartella della cache);
---   * `dopo_la_scrittura` (solo per le prove): chiamata col file nuovo
---     scritto e prima dell'ack — una prova ci simula lo spegnimento.
--- Torna (true, riassunto) o (nil, errore, messaggio, codice). Gia'
--- convertito: (true, {gia = true}).
function C.esegui(manifest, api, opts)
    opts = opts or {}
    local registro = opts.registro or function() end
    if manifest:convertito() then return true, { gia = true } end
    local LuaSettings = opts.LuaSettings or require("luasettings")
    local _vecchio, nuovo = KolibreManifest.percorsi()

    -- Un file nuovo senza conferma e' una conversione interrotta: si butta.
    togliIlFile(nuovo)

    local books = manifest:all()
    local coda = manifest:getMeta("rimozioni_in_coda")
    if type(coda) ~= "table" then coda = {} end
    local entries, origini, gia_nuove = C.daMandare(books, coda, opts.misura)

    local risposta, err, messaggio, codice = api:request("POST", Rotte.sync("/key-conversion"), { entries = entries })
    if not risposta then
        registro("Kolibre: key conversion: the server did not answer the table:", tostring(err), tostring(messaggio))
        return nil, err, messaggio, codice
    end
    local nuovi, coda_nuova, coppie, non_convertite = C.costruisci(books, coda, risposta, origini, gia_nuove)
    for _i, n in ipairs(non_convertite) do
        registro("Kolibre: key not converted, kept on the device:", n.chiave, n.motivo, tostring(n.path))
    end

    -- Il file nuovo: tutto quello che il vecchio sapeva (le code, le date,
    -- le impronte delle note mandate, ...), con le voci e la coda nuove.
    local settings = LuaSettings:open(nuovo)
    for chiave, valore in pairs(manifest.settings.data or {}) do
        settings:saveSetting(chiave, valore)
    end
    settings:saveSetting("books", nuovi)
    settings:saveSetting("rimozioni_in_coda", coda_nuova)
    settings:saveSetting("chiavi_non_convertite", non_convertite)
    -- Il primo handshake v1 manda il manifesto intero (il server ha
    -- dimenticato quello vecchio con l'ack): niente token, manifesto sporco.
    settings:delSetting("library_token")
    settings:saveSetting("dirty", true)
    settings:saveSetting("conversione_confermata", false)
    settings:flush()

    if opts.dopo_la_scrittura then opts.dopo_la_scrittura(nuovo) end

    -- L'ack porta anche le voci lasciate com'erano (`unresolved`): l'elenco
    -- intero, che sul server prende il posto di quello di prima. Solo da
    -- mostrare: non cambia niente qui, e non toglie niente sul lettore.
    local corpo_ack = { converted = coppie }
    local riportate, si_manda = C.comeElenco(C.daRiportare(non_convertite))
    if si_manda then corpo_ack.unresolved = riportate end
    local esito, err_ack, messaggio_ack, codice_ack = api:request("POST", Rotte.sync("/key-conversion/ack"),
        corpo_ack)
    if not esito then
        -- Senza ack il server non ha cambiato niente: si butta il file
        -- nuovo, e la Sync dopo rifa' tutto da capo.
        togliIlFile(nuovo)
        registro("Kolibre: key conversion: no answer to the ack, will start again:", tostring(err_ack))
        return nil, err_ack, messaggio_ack, codice_ack
    end

    settings:saveSetting("conversione_confermata", true)
    settings:saveSetting("conversione_il", os.time())
    settings:flush()
    manifest:usa(settings)

    local copertine = 0
    if opts.copertine then
        local ok, n = pcall(C.rinominaLeCopertine, opts.copertine, books, coppie)
        copertine = ok and n or 0
    end
    local riassunto = {
        convertite = #coppie, non_convertite = #non_convertite,
        applicate = tonumber(esito.applied) or 0, saltate = tonumber(esito.skipped) or 0,
        copertine = copertine,
    }
    registro("Kolibre: manifest converted to the v1 keys:", riassunto.convertite, "converted,",
        riassunto.non_convertite, "kept as they were;", riassunto.applicate, "applied by the server,",
        riassunto.saltate, "skipped")
    return true, riassunto
end

return C
