--[[--
Le righe di lettura dei formati 2 e 3 (statistiche T2, dicembre 2026).

**Il formato 3** (plugin 1.3.2, 23/12/2026) ha gli stessi campi del 2;
cambia la durata di una riga `page`. Nel 2 la pagina restava aperta sotto
il popup di una nota, e la sua durata comprendeva il tempo della nota, che
la riga `note` ripeteva. Dal 3 la pagina si ferma quando si apre la prima
nota e riparte quando si chiude l'ultima. Un cambio di pagina, una
sospensione o la chiusura del libro chiudono anche le note ancora aperte:
un popup che non dice di essersi chiuso non lascia la pagina ferma. Le
righe del 2 rimaste nel file si leggono ancora e partono col loro numero
di formato, in invii separati (Kolibre:_uploadRighe).

**Che cosa cambia dal formato 1** (kolibre_letture.lua, che resta solo per
finire di mandare le righe vecchie):

- **Ogni riga ha un numero**, `n`, che cresce sempre e non si riusa. Il
  server conferma per numero («ho tutto fino a N») e il lettore cancella
  solo cio' che e' confermato. Nel formato 1 si cancellava per tempo, e una
  riga che il server aveva rifiutato andava persa.
- **Il contatore sta nelle impostazioni del plugin**, non nel file: un file
  potato non lo azzera. Prima di ogni invio il lettore chiede al server
  l'ultimo numero confermato (`last_n`) e riparte da `max(locale, last_n)`:
  un plugin reinstallato o un KOReader azzerato non ripartono da 1 (D3).
- **Le sessioni**: `open` quando il libro si apre, `close` quando si chiude,
  `suspend` e `resume` col lettore. Ogni `open` e ogni `resume` aprono una
  sessione nuova, con un secondo contatore.
- **La nota alla sospensione si chiude**: prima la sua durata comprendeva
  il sonno del lettore.
- **La fine della nota** (D4): la release vera (v2026.03) non ha un'API che
  dia l'xpointer della fine di un nodo. Si usa la strada (b) dichiarata:
  `start` e' il richiamo nel testo, `end` resta vuoto, `chars` sono i
  caratteri del popup, e `target` dice QUALE nota (dove sta: il bersaglio
  del link), come faceva `xp_fine` nel formato 1.
- **PDF e fumetti**: una riga `page` con pagina, pagine e durata, senza
  indirizzi (non hanno `getPageXPointer`).
- **I libri che Kolibre non ha mandato non scrivono niente** (Q95 (b)):
  senza una voce col libro nel manifesto non si apre la registrazione.

**Il file** e' un TSV, il numero del formato in testa a ogni riga, poi i
campi di CAMPI. Si scrive in aggiunta: una riga scritta resta anche se la
batteria finisce un istante dopo. **Batteria morta**: si perde solo la
pagina aperta, che vive in memoria; la sessione finisce con la sua ultima
riga scritta. Niente scritture periodiche sulla flash.

**Il limite** e' 50 MB. Oltre, si tengono le righe piu' nuove e si scrive
una riga `lost`: `start` e `end` sono il primo e l'ultimo numero perso,
`chars` quante righe. Il server non conosce il tipo `lost`: la rifiuta e la
conserva col motivo (`unknown_type`), che e' proprio la traccia che serve.

Il modulo non usa `lfs`: le sue prove girano anche fuori da KOReader.
]]

local KolibreRighe = {}

--: Il formato delle righe nuove.
KolibreRighe.VERSIONE_FORMATO = 3

--: I formati che si rileggono dal file: le righe del 2 scritte prima
--: dell'aggiornamento restano da mandare.
local FORMATI_LETTI = { [2] = true, [3] = true }

KolibreRighe.APERTURA = "open"
KolibreRighe.CHIUSURA = "close"
KolibreRighe.SOSPENSIONE = "suspend"
KolibreRighe.RIPRESA = "resume"
KolibreRighe.PAGINA = "page"
KolibreRighe.NOTA = "note"
KolibreRighe.PERSE = "lost"

local TIPI = {
    open = true, close = true, suspend = true, resume = true, page = true, note = true, lost = true,
}

--: Quante righe in un invio: lo stesso limite del server.
KolibreRighe.MAX_RIGHE_PER_INVIO = 2000

--: Il limite del file. Oltre, si tengono le righe piu' nuove (vedi _taglia).
KolibreRighe.LIMITE_FILE = 50 * 1024 * 1024

--: Le chiavi dei due contatori nelle impostazioni del plugin.
KolibreRighe.CHIAVE_N = "kolibre_righe_ultimo_n"
KolibreRighe.CHIAVE_SESSIONE = "kolibre_righe_sessione"

--: I campi, in ordine: e' il formato del file. Sono gli stessi nomi del
--: server (docs/api/device-sync.md, «Reading rows», formato 2).
local CAMPI = {
    "n", "session", "type", "at", "duration", "book_id", "fingerprint",
    "start", "end", "address_type", "chars", "page", "pages", "target",
}
KolibreRighe.CAMPI = CAMPI

local NUMERI = { n = true, session = true, at = true, duration = true, book_id = true,
                 chars = true, page = true, pages = true }

local function vuoto(v)
    return v == nil or v == ""
end

-- ── Contare i caratteri (come kolibre_letture) ──────────────────────────

function KolibreRighe.contaCaratteri(testo)
    if type(testo) ~= "string" then return 0 end
    local _, n = testo:gsub("[^\128-\191]", "")
    return n
end

function KolibreRighe.caratteriDiHtml(html)
    if type(html) ~= "string" then return nil end
    local senza = html:gsub("<[^>]*>", " ")
    senza = senza:gsub("\194\173", "")
    senza = senza:gsub("%s+", " ")
    senza = senza:gsub("^%s+", ""):gsub("%s+$", "")
    return KolibreRighe.contaCaratteri(senza)
end

-- ── Una riga: scriverla e rileggerla ────────────────────────────────────

--- Da tabella a riga di file. Torna nil se manca l'indispensabile.
function KolibreRighe.formatta(r)
    if type(r) ~= "table" or not TIPI[r.type] then return nil end
    if type(r.n) ~= "number" or type(r.at) ~= "number" then return nil end
    local pezzi = { tostring(r.formato or KolibreRighe.VERSIONE_FORMATO) }
    for _i, nome in ipairs(CAMPI) do
        local v = r[nome]
        if v == nil then
            v = ""
        elseif type(v) == "number" then
            v = string.format("%d", v)
        else
            v = tostring(v)
            if v:find("[\t\n\r]") then return nil end
        end
        pezzi[#pezzi + 1] = v
    end
    return table.concat(pezzi, "\t")
end

--- Da riga di file a tabella. Torna nil per una riga che non si capisce
--- (anche una del formato 1).
function KolibreRighe.analizza(linea)
    if type(linea) ~= "string" or linea == "" then return nil end
    local pezzi, inizio = {}, 1
    while true do
        local taglio = linea:find("\t", inizio, true)
        if not taglio then
            pezzi[#pezzi + 1] = linea:sub(inizio)
            break
        end
        pezzi[#pezzi + 1] = linea:sub(inizio, taglio - 1)
        inizio = taglio + 1
    end
    local formato = tonumber(pezzi[1])
    if not FORMATI_LETTI[formato] then return nil end
    if #pezzi ~= #CAMPI + 1 then return nil end
    local r = { formato = formato }
    for indice, nome in ipairs(CAMPI) do
        local v = pezzi[indice + 1]
        if v ~= "" then
            if NUMERI[nome] then v = tonumber(v) end
            r[nome] = v
        end
    end
    if not TIPI[r.type] or type(r.n) ~= "number" or type(r.at) ~= "number" then return nil end
    return r
end

--- La riga come va al server: un oggetto coi soli campi che ci sono.
function KolibreRighe.oggetto(r)
    local o = {}
    for _i, nome in ipairs(CAMPI) do
        if r[nome] ~= nil then o[nome] = r[nome] end
    end
    return o
end

-- ── La misura di una pagina ─────────────────────────────────────────────

--- Dove comincia e finisce una pagina, e quanti caratteri ha. Per un
--- documento senza `getPageXPointer` (PDF, fumetti) torna una tabella
--- vuota: la riga avra' solo pagina, pagine e durata. Niente solleva.
function KolibreRighe.misuraPagina(doc, pagina, totale)
    if type(doc) ~= "table" or type(doc.getPageXPointer) ~= "function" then
        return {}
    end
    local ok, xp0 = pcall(doc.getPageXPointer, doc, pagina)
    if not ok or vuoto(xp0) then return {} end
    local misura = { start = xp0, address_type = "xpointer" }
    if type(totale) == "number" and pagina + 1 > totale then return misura end
    local ok1, xp1 = pcall(doc.getPageXPointer, doc, pagina + 1)
    if not ok1 or vuoto(xp1) then return misura end
    misura["end"] = xp1
    if type(doc.getTextFromXPointers) == "function" then
        local okt, testo = pcall(doc.getTextFromXPointers, doc, xp0, xp1)
        if okt and type(testo) == "string" then misura.chars = KolibreRighe.contaCaratteri(testo) end
    end
    return misura
end

-- ── Il registratore ─────────────────────────────────────────────────────

--- `opts.percorso` e' il file delle righe; `opts.contatori` sa leggere e
--- scrivere i due contatori (`get(chiave)`, `set(chiave, valore)`): nel
--- plugin sono le impostazioni di KOReader, nelle prove una tabella.
--- `opts.adesso` e' iniettabile per le prove.
function KolibreRighe.new(opts)
    local o = opts or {}
    local self = {
        percorso = o.percorso,
        contatori = o.contatori,
        adesso = o.adesso or os.time,
        limite = o.limite or KolibreRighe.LIMITE_FILE,
        libro = nil,
        aperta = nil,
        note = {},
        sessione = nil,
    }
    return setmetatable(self, { __index = KolibreRighe })
end

function KolibreRighe:_leggi(chiave)
    local v = tonumber(self.contatori and self.contatori.get(chiave)) or 0
    if chiave == KolibreRighe.CHIAVE_N then
        -- **Il numero piu' alto fra il contatore e il file.** Le impostazioni
        -- di KOReader si salvano su disco solo al flush: dopo uno spegnimento
        -- brusco il contatore puo' essere rimasto indietro rispetto alle
        -- righe gia' scritte, e il numero dopo sarebbe un doppione che il
        -- server scarta. Il file invece e' scritto riga per riga.
        if self._massimo_nel_file == nil then self._massimo_nel_file = self:_massimoNelFile() end
        if self._massimo_nel_file > v then v = self._massimo_nel_file end
    end
    return v
end

--- Il numero piu' alto fra le righe del file (0 se non ce ne sono).
function KolibreRighe:_massimoNelFile()
    local massimo = 0
    local f = self.percorso and io.open(self.percorso, "r")
    if not f then return 0 end
    for linea in f:lines() do
        local r = KolibreRighe.analizza(linea)
        if r and r.n > massimo then massimo = r.n end
    end
    f:close()
    return massimo
end

function KolibreRighe:_prossimo(chiave)
    local v = self:_leggi(chiave) + 1
    if self.contatori then self.contatori.set(chiave, v) end
    return v
end

--- Il numero confermato dal server: il prossimo numero sara' piu' grande.
--- Un contatore locale piu' avanti non si tocca.
function KolibreRighe:allinea(last_n)
    local n = tonumber(last_n)
    if n and n > self:_leggi(KolibreRighe.CHIAVE_N) and self.contatori then
        self.contatori.set(KolibreRighe.CHIAVE_N, n)
    end
end

function KolibreRighe:_dimensione()
    local f = self.percorso and io.open(self.percorso, "r")
    if not f then return 0 end
    local d = f:seek("end")
    f:close()
    return d or 0
end

function KolibreRighe:_aggiungi(linea)
    local f = io.open(self.percorso, "a")
    if not f then return false end
    f:write(linea, "\n")
    f:close()
    return true
end

--- Scrive una riga, col suo numero. Il numero si prende solo se la riga si
--- puo' formattare: un numero preso e non scritto lascerebbe un buco, e il
--- server fermerebbe la conferma li' per sempre.
function KolibreRighe:_scrivi(r)
    if not self.percorso then return false end
    r.n = self:_leggi(KolibreRighe.CHIAVE_N) + 1
    local linea = KolibreRighe.formatta(r)
    if not linea then return false end
    if not self:_aggiungi(linea) then return false end
    self._massimo_nel_file = r.n
    if self.contatori then self.contatori.set(KolibreRighe.CHIAVE_N, r.n) end
    if self:_dimensione() > self.limite then self:_taglia() end
    return true
end

--- Una riga di sessione (open, close, suspend, resume): durata 0.
function KolibreRighe:_evento(tipo)
    if not self.libro then return false end
    return self:_scrivi({
        session = self.sessione, type = tipo, at = self.adesso(), duration = 0,
        book_id = self.libro.book_id, fingerprint = self.libro.impronta,
    })
end

--- Il libro si apre. Senza una voce del manifesto con l'id del libro, il
--- libro non e' di Kolibre e non si registra niente (Q95 (b)).
function KolibreRighe:apriLibro(doc, voce)
    -- Quello che era rimasto aperto da un processo finito male si butta:
    -- la sua durata sarebbe inventata (vedi kolibre_letture, apriLibro).
    self.aperta = nil
    self.note = {}
    self.libro = nil
    local book_id = voce and tonumber(voce.book_id) or nil
    if not book_id then return false end
    local totale = nil
    if type(doc) == "table" and type(doc.getPageCount) == "function" then
        local ok, n = pcall(doc.getPageCount, doc)
        if ok then totale = tonumber(n) end
    end
    self.libro = { book_id = book_id, impronta = voce.hash, pagine = totale }
    self.sessione = self:_prossimo(KolibreRighe.CHIAVE_SESSIONE)
    return self:_evento(KolibreRighe.APERTURA)
end

--- La pagina e' cambiata: si chiude quella di prima e si apre questa.
function KolibreRighe:segnaPagina(doc, pagina)
    if not self.libro or type(pagina) ~= "number" or pagina < 1 then return false end
    if self.aperta and self.aperta.page == pagina then return false end
    -- Le note ancora aperte si chiudono qui (formato 3): un popup che non
    -- ha detto di essersi chiuso non deve tenere ferma la pagina nuova.
    while #self.note > 0 do self:chiudiNota(nil) end
    self:chiudiLaPagina()
    local misura = KolibreRighe.misuraPagina(doc, pagina, self.libro.pagine)
    self.aperta = {
        at = self.adesso(), page = pagina, start = misura.start, ["end"] = misura["end"],
        address_type = misura.address_type, chars = misura.chars,
    }
    return true
end

--- La pausa della pagina (formato 3): parte alla prima nota aperta e
--- finisce all'ultima chiusa; i secondi si sommano in `a.pausa`.
function KolibreRighe:_riprendiLaPagina()
    local a = self.aperta
    if not a or not a.ferma_dal then return end
    local d = self.adesso() - a.ferma_dal
    if d > 0 then a.pausa = (a.pausa or 0) + d end
    a.ferma_dal = nil
end

function KolibreRighe:chiudiLaPagina()
    local a = self.aperta
    if not a or not self.libro then return false end
    -- Una pausa ancora aperta finisce adesso: le note di solito sono gia'
    -- chiuse (sospendi, chiudiLibro, segnaPagina), questa e' la rete.
    self:_riprendiLaPagina()
    self.aperta = nil
    local durata = self.adesso() - a.at
    if durata < 0 then return false end
    durata = durata - (a.pausa or 0)
    if durata < 0 then durata = 0 end
    return self:_scrivi({
        session = self.sessione, type = KolibreRighe.PAGINA, at = a.at, duration = durata,
        book_id = self.libro.book_id, fingerprint = self.libro.impronta,
        start = a.start, ["end"] = a["end"], address_type = a.address_type, chars = a.chars,
        page = a.page, pages = self.libro.pagine,
    })
end

--- Il popup di una nota si apre. `xp_sorgente` e' il richiamo nel testo,
--- `xp_bersaglio` dove sta la nota.
function KolibreRighe:apriNota(xp_sorgente, xp_bersaglio)
    if not self.libro then return false end
    if #self.note == 0 and self.aperta and not self.aperta.ferma_dal then
        self.aperta.ferma_dal = self.adesso()
    end
    self.note[#self.note + 1] = {
        at = self.adesso(), start = xp_sorgente, target = xp_bersaglio,
        page = self.aperta and self.aperta.page or nil,
    }
    return true
end

--- Il popup si chiude: si scrive l'ultima nota aperta.
function KolibreRighe:chiudiNota(html)
    local n = table.remove(self.note)
    if not n or not self.libro then return false end
    if #self.note == 0 then self:_riprendiLaPagina() end
    local durata = self.adesso() - n.at
    if durata < 0 then return false end
    return self:_scrivi({
        session = self.sessione, type = KolibreRighe.NOTA, at = n.at, duration = durata,
        book_id = self.libro.book_id, fingerprint = self.libro.impronta,
        start = n.start, address_type = n.start and "xpointer" or nil, target = n.target,
        chars = KolibreRighe.caratteriDiHtml(html), page = n.page, pages = self.libro.pagine,
    })
end

--- Il lettore va in sospensione: si chiudono le note e la pagina, con la
--- durata fino a qui (il sonno non conta), e si scrive `suspend`.
function KolibreRighe:sospendi()
    if not self.libro then return false end
    while #self.note > 0 do self:chiudiNota(nil) end
    self:chiudiLaPagina()
    return self:_evento(KolibreRighe.SOSPENSIONE)
end

--- Il lettore si risveglia col libro aperto: sessione nuova, `resume`, e
--- la pagina su cui si e' fermi si riapre.
function KolibreRighe:riprendi(doc, pagina)
    if not self.libro then return false end
    self.sessione = self:_prossimo(KolibreRighe.CHIAVE_SESSIONE)
    self:_evento(KolibreRighe.RIPRESA)
    if pagina then self:segnaPagina(doc, pagina) end
    return true
end

--- Il libro si chiude: note, pagina, `close`.
function KolibreRighe:chiudiLibro()
    if not self.libro then return false end
    while #self.note > 0 do self:chiudiNota(nil) end
    self:chiudiLaPagina()
    self:_evento(KolibreRighe.CHIUSURA)
    self.libro = nil
    return true
end

-- ── Il file ─────────────────────────────────────────────────────────────

--- Le righe del file, in ordine; `max` limita quante. Torna anche quante
--- righe non si leggono (una riga troncata da una batteria finita non
--- blocca le altre).
function KolibreRighe:righe(max)
    local righe, saltate = {}, 0
    local f = self.percorso and io.open(self.percorso, "r")
    if not f then return righe, saltate end
    for linea in f:lines() do
        if max and #righe >= max then break end
        local r = KolibreRighe.analizza(linea)
        if r then
            righe[#righe + 1] = r
        elseif linea ~= "" then
            saltate = saltate + 1
        end
    end
    f:close()
    return righe, saltate
end

function KolibreRighe:quante()
    local n = 0
    local f = self.percorso and io.open(self.percorso, "r")
    if not f then return 0 end
    for linea in f:lines() do
        if KolibreRighe.analizza(linea) then n = n + 1 end
    end
    f:close()
    return n
end

--- Riscrive il file con le linee date, passando da un file `.nuovo` e una
--- rinomina: se la rinomina non riesce resta il vecchio, che ha tutto.
function KolibreRighe:_riscrivi(linee)
    local nuovo = self.percorso .. ".nuovo"
    local g = io.open(nuovo, "w")
    if not g then return false end
    for _i, linea in ipairs(linee) do g:write(linea, "\n") end
    g:close()
    if not os.rename(nuovo, self.percorso) then
        os.remove(nuovo)
        return false
    end
    return true
end

--- Toglie le righe confermate dal server (`n <= confermato`). Le linee che
--- non si leggono non si toccano. Torna quante ne ha tolte.
function KolibreRighe:pota(confermato)
    local soglia = tonumber(confermato)
    if not soglia or not self.percorso then return 0 end
    local f = io.open(self.percorso, "r")
    if not f then return 0 end
    local tenute, tolte = {}, 0
    for linea in f:lines() do
        local r = KolibreRighe.analizza(linea)
        if r and r.n <= soglia then
            tolte = tolte + 1
        elseif linea ~= "" then
            tenute[#tenute + 1] = linea
        end
    end
    f:close()
    if tolte == 0 then return 0 end
    if not self:_riscrivi(tenute) then return 0 end
    return tolte
end

--- Il file ha passato il limite: si tengono le righe piu' nuove che stanno
--- in meta' del limite, e si scrive una riga `lost` con quante righe si sono
--- perse e fra quali numeri.
function KolibreRighe:_taglia()
    local f = io.open(self.percorso, "r")
    if not f then return false end
    local linee = {}
    for linea in f:lines() do
        if linea ~= "" then linee[#linee + 1] = linea end
    end
    f:close()
    local tenute, peso = {}, 0
    for i = #linee, 1, -1 do
        peso = peso + #linee[i] + 1
        if peso > self.limite / 2 then break end
        table.insert(tenute, 1, linee[i])
    end
    local tagliate = #linee - #tenute
    if tagliate <= 0 then return false end
    -- Le righe perse, e fra quali numeri. Una riga `lost` di un taglio di
    -- prima che finisce anch'essa tagliata porta il suo conto e il suo
    -- intervallo in quella nuova: senza, un secondo taglio cancellerebbe la
    -- traccia del primo.
    local perse, primo, ultimo = 0, nil, nil
    local function intervallo(a, b)
        if a then primo = primo and math.min(primo, a) or a end
        if b then ultimo = ultimo and math.max(ultimo, b) or b end
    end
    for i = 1, tagliate do
        local r = KolibreRighe.analizza(linee[i])
        if r and r.type == KolibreRighe.PERSE then
            perse = perse + (tonumber(r.chars) or 0)
            intervallo(tonumber(r.start), tonumber(r["end"]))
        else
            perse = perse + 1
            if r then intervallo(r.n, r.n) end
        end
    end
    if not self:_riscrivi(tenute) then return false end
    -- La riga `lost` si scrive senza passare da _scrivi: non deve poter
    -- far ripartire un altro taglio.
    local n = self:_leggi(KolibreRighe.CHIAVE_N) + 1
    local linea = KolibreRighe.formatta({
        n = n, type = KolibreRighe.PERSE, at = self.adesso(), duration = 0,
        start = primo and tostring(primo) or nil, ["end"] = ultimo and tostring(ultimo) or nil, chars = perse,
    })
    if linea and self:_aggiungi(linea) then
        self._massimo_nel_file = n
        if self.contatori then self.contatori.set(KolibreRighe.CHIAVE_N, n) end
    end
    return true
end

return KolibreRighe
