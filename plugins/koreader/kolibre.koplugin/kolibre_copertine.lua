--[[--
Dove sta la copertina di un libro sul dispositivo, e come ci arriva.

**Perche' questo modulo esiste.** Dal 15/11/2026 le copertine servono a DUE
viste: il catalogo (`kolibre_catalog.lua`, che le mostra in una griglia da
quando esiste) e la vista libreria (`kolibre_ui_libreria.lua`, che fino a
ieri mostrava un riquadro grigio col titolo). Due viste che scaricano la
stessa immagine in due posti diversi vorrebbe dire, su un Kindle, il doppio
dei giri di rete e il doppio dello spazio per vedere la stessa cosa. Qui
dentro c'e' **una sola** regola su dove sta il file, e le due viste la
chiedono invece di saperla.

**La cartella e' quella che il catalogo usava gia'** — `cache/kolibre_covers_v2`
— e il nome del file e' lo stesso di prima. Non e' pigrizia: cambiarli
avrebbe buttato via tutte le copertine che sui dispositivi in uso ci sono
gia', facendole riscaricare una per una.

────────────────────────────────────────────────────────────────────────
LA CHIAVE: L'ID DEL LIBRO, SENZA IL FORMATO
────────────────────────────────────────────────────────────────────────

Nel manifesto un libro e' identificato da **due** cose — `id:FORMATO`
(plugin 1.1.0) — perche' lo stesso libro in EPUB e in PDF sono due file
diversi, con due impronte diverse e due posizioni di lettura diverse.

La copertina no: e' **una** cosa, l'id del libro. Il motivo non e' una
scelta nostra, e' come e' fatto il server: la rotta e'
`/api/v1/books/{id}/cover/thumbnail` e non prende nessun formato — c'e'
UNA copertina per libro, non una per formato. Mettere il formato nella
chiave vorrebbe dire tenere due copie identiche della stessa immagine e
scaricarla due volte.

**Fino alla 1.0.14 nel nome c'era anche la biblioteca** (`<biblioteca>_<id>.jpg`):
con Calibre gli id ripartivano da 1 in ogni biblioteca. In Kolibre 2.0 l'id
del libro e' unico su tutto il server, e dalla 1.1.0 il manifesto non sa
piu' la biblioteca: il file e' `v1-<id>.jpg`. I nomi vecchi non possono
coincidere coi nuovi (hanno sempre un `_`); la conversione delle chiavi
rinomina quelli dei libri sul lettore (`kolibre_conversione.lua`), gli altri
li pota il tempo.

────────────────────────────────────────────────────────────────────────
]]

local lfs = require("libs/libkoreader-lfs")
local util = require("util")
local Rotte = require("kolibre_rotte")

local KolibreCopertine = {}

--: Il tetto ai byte di una copertina. La rotta delle miniature il server la
--  ridimensiona a 400x600 al massimo, quindi un file piu' grosso di questo
--  non e' una copertina: e' una risposta d'errore, o un file troncato a
--  meta' da una connessione caduta. Scaricarlo e darlo da decodificare a un
--  Kindle e' il difetto che aveva fatto chiudere il catalogo prima della
--  v0.6.2.
KolibreCopertine.MAX_BYTE = 2 * 1024 * 1024

--: Quante copertine si tengono in cache, e a quante si scende quando si
--  pota. Due numeri e non uno: potare fino al tetto esatto vorrebbe dire
--  ripotare al download successivo, e una potatura e' una camminata della
--  cartella.
KolibreCopertine.MAX_IN_CACHE = 600
KolibreCopertine.DOPO_LA_POTATURA = 500

--: Quante se ne scaricano a ogni sincronizzazione. Venti e' la misura
--  chiesta il 15/11, ed e' anche quella giusta: una copertina
--  ridimensionata sono decine di KB, venti sono un paio di MB e qualche
--  secondo — mentre centocinquanta libri tutti insieme sarebbero una
--  sincronizzazione che sembra piantata. Le altre arrivano alla prossima.
KolibreCopertine.PER_SINCRONIZZAZIONE = 20

--- La cartella delle copertine. `nil` se non si riesce a crearla.
--
-- `DataStorage` si passa come argomento e non si richiede qui dentro: e' la
-- stessa strada di `kolibre_percorsi.lua`, e serve a poter provare questo
-- modulo senza avviare KOReader.
function KolibreCopertine.cartella(DataStorage)
    if type(DataStorage) ~= "table" or type(DataStorage.getDataDir) ~= "function" then
        return nil
    end
    local dati = DataStorage:getDataDir()
    if type(dati) ~= "string" or dati == "" then return nil end
    return dati .. "/cache/kolibre_covers_v2"
end

--- Il pezzo di nome che identifica una biblioteca, ripulito: il nome
--- VECCHIO delle copertine (fino alla 1.0.14, `<biblioteca>_<id>.jpg`). Dalla
--- 1.1.0 lo usa solo la conversione delle chiavi, per ritrovarle.
--
-- **Ripulito contro che cosa.** Il nome della biblioteca arriva dal server,
-- e un nome puo' contenere qualunque cosa: uno spazio, un accento, una
-- barra. Una barra dentro un nome di file non e' un carattere: e' un pezzo
-- di percorso, e `Varie/../../qualcosa_5.jpg` scriverebbe fuori dalla
-- cartella della cache. Qui dentro passano solo lettere, cifre, trattino,
-- punto e sottolineatura; tutto il resto diventa un sottolineatura.
--
-- Il punto resta ammesso (ci sono nomi di biblioteca che ce l'hanno) e non
-- e' un buco: un nome fatto di soli punti diventa un PREFISSO del nome del
-- file, non un pezzo di percorso, perche' la barra non sopravvive.
local function chiaveBiblioteca(biblioteca)
    return (tostring(biblioteca or ""):gsub("[^%w%-%._]", "_"))
end
KolibreCopertine.chiaveBiblioteca = chiaveBiblioteca

--- Il percorso della copertina di un libro (l'id del libro in Kolibre).
--- `nil` se la cartella non c'e', o se l'id non e' un numero.
--
-- Crea la cartella se manca: chi chiama vuole un posto dove scrivere, o un
-- posto dove guardare, e in entrambi i casi una cartella che non esiste e'
-- un `nil`, non un errore.
function KolibreCopertine.percorso(cartella, id)
    if type(cartella) ~= "string" or cartella == "" then return nil end
    id = tonumber(id)
    if not id then return nil end
    if not util.makePath(cartella) then return nil end
    return cartella .. "/v1-" .. string.format("%d", id) .. ".jpg"
end

--- Il percorso SE il file c'e' davvero, altrimenti `nil`.
--
-- E' la domanda che fa una vista mentre disegna, e deve costare poco:
-- `lfs.attributes` e niente altro. **Mai** un giro di rete da qui — una
-- vista che scarica mentre disegna e' uno schermo fermo.
function KolibreCopertine.inCache(cartella, id)
    local percorso = KolibreCopertine.percorso(cartella, id)
    if percorso and lfs.attributes(percorso, "mode") == "file" then
        return percorso
    end
    return nil
end

--- La copertina di una voce del manifesto, se c'e'.
--
-- Comoda perche' e' quello che hanno in mano le viste: una voce con
-- `book_id`. Le voci nate da un accoppiamento per impronta (`hash:<...>`)
-- quel campo non l'hanno — il server non ha ancora detto a quale libro
-- corrispondono — e per loro la risposta e' `nil`, cioe' il riquadro col
-- titolo.
function KolibreCopertine.perVoce(cartella, voce)
    if type(voce) ~= "table" then return nil end
    if type(voce.book_id) ~= "number" then return nil end
    return KolibreCopertine.inCache(cartella, voce.book_id)
end

--- L'indirizzo da cui si scarica. SEMPRE la miniatura, mai la rotta piena.
--
-- `/cover` consegna la copertina come sta in Calibre: 1000-2500 px sul lato
-- lungo, cioe' alcuni MB e una decodifica che su un Kindle si vede. La
-- rotta delle miniature la ridimensiona sul server a 400x600 — il lavoro lo
-- fa la macchina che ha corrente e processore.
--
-- **Solo l'id, senza `?library=`** (Kolibre 2.0, plugin 1.0.12, Q8 (b)).
-- Dal cambio dell'id dei libri il numero del manifesto e' l'id di Kolibre,
-- unico su tutto il server. Dal plugin 1.1.0 la rotta v1
-- (`/api/v1/books/{id}/cover/thumbnail`, kolibre_rotte.lua), che il token
-- del lettore apre.
function KolibreCopertine.indirizzo(id)
    return Rotte.copertina(id)
end

--- Le copertine che mancano, per le voci passate, al massimo `quante`.
--
-- Torna un elenco di `{chiave, id, percorso}` pronti da scaricare.
-- **Non scarica**: separare «chi manca» da «scaricalo» e' quello che rende
-- provabile la prima meta' senza una rete.
--
-- Salta le voci senza id, quelle che la copertina ce l'hanno gia' e quelle
-- che hanno gia' fallito (`falliti`, una tabella chiave->true tenuta da chi
-- chiama): un libro senza copertina sul server non ce l'ha, e richiederla a
-- ogni sincronizzazione per sempre e' un giro di rete buttato ogni volta.
function KolibreCopertine.daScaricare(cartella, voci, quante, falliti)
    local coda = {}
    if type(cartella) ~= "string" or cartella == "" then return coda end
    quante = quante or KolibreCopertine.PER_SINCRONIZZAZIONE
    falliti = falliti or {}
    -- Ordine stabile: `pairs` su una tabella Lua non ha un ordine, e senza
    -- questo le prime venti sarebbero venti a caso diverse ogni volta — con
    -- il risultato che la ventunesima non arriva mai. Ordinate per chiave,
    -- le venti di oggi sono le prime venti e domani si riparte da li'.
    local chiavi = {}
    for chiave in pairs(voci or {}) do table.insert(chiavi, chiave) end
    table.sort(chiavi)
    for _i, chiave in ipairs(chiavi) do
        if #coda >= quante then break end
        local voce = voci[chiave]
        if type(voce) == "table" and type(voce.book_id) == "number" and not falliti[chiave] then
            local percorso = KolibreCopertine.percorso(cartella, voce.book_id)
            if percorso and lfs.attributes(percorso, "mode") ~= "file" then
                table.insert(coda, {
                    chiave = chiave,
                    id = voce.book_id,
                    percorso = percorso,
                })
            end
        end
    end
    return coda
end

--- I percorsi delle copertine che la potatura non deve toccare.
--
-- Prende le voci del manifesto — cioe' i libri che stanno DAVVERO sul
-- dispositivo — e torna `{[percorso] = true}`.
--
-- Non guarda se il file c'e' davvero: un percorso di troppo in questa
-- tabella non costa niente (la potatura lo cerca, non lo trova e tira
-- avanti), mentre chiedere al disco per ogni voce del manifesto sarebbe una
-- camminata in piu' per nulla.
--
-- Le voci senza `book_id` — quelle nate da un accoppiamento per impronta,
-- che il server non ha ancora riconosciuto — non hanno una copertina in
-- cache, perche' la chiave della copertina e' l'id del libro: per loro non
-- c'e' niente da proteggere.
function KolibreCopertine.daProteggere(cartella, voci)
    local protetti = {}
    if type(cartella) ~= "string" or cartella == "" then return protetti end
    for _chiave, voce in pairs(voci or {}) do
        if type(voce) == "table" and type(voce.book_id) == "number" then
            local percorso = KolibreCopertine.percorso(cartella, voce.book_id)
            if percorso then protetti[percorso] = true end
        end
    end
    return protetti
end

--- Butta le copertine piu' vecchie quando sono troppe, saltando le protette.
--
-- Una passata sola, dalla piu' vecchia: non e' un sistema di scadenze ed e'
-- voluto. Le copertine sono roba che si riscarica in un secondo, e il
-- lavoro di tenere conti precisi costerebbe piu' di quello che fa risparmiare.
--
-- **`protetti`: i file che non si buttano mai**, nella forma che torna
-- `daProteggere`. Senza di lei la potatura guarda solo l'orologio, e
-- l'orologio non sa la differenza fra la copertina di un libro che il lettore ha
-- in mano e quella di un libro guardato di sfuggita nel catalogo: una
-- passeggiata in una biblioteca grossa buttava le prime, e la vista libreria
-- le riscaricava alla sincronizzazione dopo — all'infinito, a giro di rete
-- ogni volta. Alzare il tetto da 300 a 600 (il 15/11/2026) era la toppa che
-- fermava il giro; **questa e' la regola**, ed e' quella che era "in lista"
-- nel commento in testa a `kolibre_catalog.lua`.
--
-- `protetti` e' facoltativa, e chi non la passa ha la potatura di prima: un
-- chiamante che non sa niente del manifesto non deve rompersi. Ma i due
-- chiamanti veri la passano tutti e due, ed e' il punto.
--
-- **Il tetto si conta su TUTTI i file, protetti compresi**, perche' quel
-- numero misura lo spazio occupato e non quello liberabile. Quindi se i
-- protetti da soli superano il tetto non si butta niente — e va bene cosi':
-- una cache piu' grande del previsto e' un prezzo in spazio, pagato una
-- volta, mentre buttare la copertina di un libro che e' sul dispositivo e'
-- un giro di rete a ogni sincronizzazione, per sempre.
function KolibreCopertine.pota(cartella, protetti)
    if type(cartella) ~= "string" or cartella == "" then return 0 end
    protetti = type(protetti) == "table" and protetti or {}
    local ok, iteratore, oggetto = pcall(lfs.dir, cartella)
    if not ok or not iteratore then return 0 end
    local quanti, potabili = 0, {}
    for voce in iteratore, oggetto do
        if voce ~= "." and voce ~= ".." then
            local pieno = cartella .. "/" .. voce
            local quando = lfs.attributes(pieno, "modification")
            if quando then
                quanti = quanti + 1
                if not protetti[pieno] then
                    table.insert(potabili, { percorso = pieno, quando = quando })
                end
            end
        end
    end
    if quanti <= KolibreCopertine.MAX_IN_CACHE then return 0 end
    table.sort(potabili, function(a, b) return a.quando < b.quando end)
    local buttati = 0
    for i = 1, math.min(#potabili, quanti - KolibreCopertine.DOPO_LA_POTATURA) do
        if os.remove(potabili[i].percorso) then buttati = buttati + 1 end
    end
    return buttati
end

--: Dove il lettore ricorda l'ultima numerazione dei libri vista dal server.
KolibreCopertine.CHIAVE_EPOCA = "kolibre_ids_epoch"

--- Svuota la cache se il server dice che la numerazione dei libri e' cambiata.
--
-- **Perche'** (03/12/2026, Kolibre 2.0). Le copertine stanno in cache per
-- numero del libro, e non solo quelle dei libri sul lettore: anche
-- quelle di ogni libro sfogliato nel catalogo. Quando il server cambia la
-- numerazione (il cambio dell'id della 2.0, o un ritorno indietro), lo
-- stesso numero indica un altro libro, e la cache mostrerebbe la copertina
-- sbagliata senza nessun errore. I `moves[]` rinominano solo le voci del
-- manifesto, non la cache.
--
-- **Come.** Il server manda `ids_epoch` nella risposta dell'handshake e del
-- catalogo. Il lettore lo confronta con quello che ha visto l'ultima volta:
-- se e' diverso, toglie tutte le copertine e ricorda il valore nuovo. Un
-- server che il campo non lo manda vale «nessuna epoca» (stringa vuota):
-- cosi' un server di prima non svuota niente, e un ritorno da un server che
-- lo mandava a uno che non lo manda svuota una volta, come deve. Le
-- copertine si riscaricano quando servono, come quelle che mancano.
--
-- `impostazioni` e' `G_reader_settings` (passato per poterlo provare senza
-- KOReader). Torna quante copertine ha tolto, o nil se non ha svuotato.
function KolibreCopertine.allineaEpoca(cartella, impostazioni, epoca)
    if type(impostazioni) ~= "table" then return nil end
    local nuova = epoca == nil and "" or tostring(epoca)
    local vista = impostazioni:readSetting(KolibreCopertine.CHIAVE_EPOCA) or ""
    if nuova == vista then return nil end
    local tolte = 0
    if type(cartella) == "string" and cartella ~= "" then
        local ok, iteratore, oggetto = pcall(lfs.dir, cartella)
        if ok then
            for nome in iteratore, oggetto do
                if nome:match("%.jpg$") and os.remove(cartella .. "/" .. nome) then
                    tolte = tolte + 1
                end
            end
        end
    end
    impostazioni:saveSetting(KolibreCopertine.CHIAVE_EPOCA, nuova)
    return tolte
end

return KolibreCopertine
