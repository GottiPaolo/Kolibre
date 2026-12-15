--[[--
Le connessioni https del plugin, verificate (1.2.0, piano della sicurezza, S4).

**Da zero.** KOReader ha `ssl.https` (LuaSec 1.3.2, la stessa nelle release
v2026.03 e v2026.07.2), ma di serie NON verifica niente (`verify = "none"`
in common/ssl/https.lua): cifra, ma non sa con chi parla. E anche chiedendo
la verifica (`verify = "peer"`), LuaSec controlla solo che la catena del
certificato arrivi a un'autorita' fidata, NON che il certificato sia per il
nome che si e' chiamato: un certificato valido per un altro dominio, che
chiunque puo' farsi dare gratis, passerebbe. Verificato il 14/12/2026 sul
KOReader di sviluppo e nei sorgenti dei due tag.

Qui quindi:
  1. la verifica della catena, con l'elenco di autorita' di Mozilla che il
     plugin porta con se' (`certs/cacert.pem`, da certifi: KOReader non ne
     ha uno, e quello del sistema del lettore non e' affidabile);
  2. il controllo del nome, scritto qui (`nomeValido`), contro i nomi
     `dNSName` del certificato; il CN solo se di quei nomi non ce n'e'
     nessuno; l'asterisco solo come primo pezzo intero, per un pezzo solo;
  3. se qualcosa non va, la connessione si chiude PRIMA di mandare una
     sola riga di HTTP: il token non parte. L'errore dice quale dei tre:
     `tls_authority`, `tls_name`, `tls_date` (vedi `diagnosi`).

Si usa passando `create = KolibreHttps.create()` a `socket.http.request`
per gli indirizzi `https://` (e `redirect = false`: un rimando verso http
toglierebbe la verifica). I tempi restano quelli di `socketutil`, perche'
il socket nasce da `socket.tcp`, che socketutil rimpiazza.
]]

local socket = require("socket")

local KolibreHttps = {}

KolibreHttps.OPZIONI = { "all", "no_sslv2", "no_sslv3", "no_tlsv1" }

--- Dove sta l'elenco delle autorita': accanto a questo file, in certs/.
function KolibreHttps.cafilePredefinito()
    local sorgente = debug.getinfo(1, "S").source or ""
    local cartella = sorgente:match("^@(.*)/[^/]*$") or "."
    return cartella .. "/certs/cacert.pem"
end

local function e_un_ip(host)
    return host:match("^%d+%.%d+%.%d+%.%d+$") ~= nil or host:find(":", 1, true) ~= nil
end

--- Un nome del certificato contro il nome chiamato, gia' in minuscolo.
--- L'asterisco vale solo se e' TUTTO il primo pezzo («*.casa.example»), per
--- un pezzo solo, e se dopo restano almeno due pezzi (mai «*.example»).
local function corrisponde(modello, host)
    if modello == host then return true end
    if modello:sub(1, 2) ~= "*." then return false end
    local resto = modello:sub(3)
    if resto:find("*", 1, true) or not resto:find(".", 1, true) then return false end
    local primo, dopo = host:match("^([^.]+)%.(.+)$")
    return primo ~= nil and dopo == resto
end

--- Pura: il certificato con questi nomi vale per `host`?
--- `nomi` = { dns = {...}, ip = {...}, cn = "..." }. Senza maiuscole.
function KolibreHttps.nomeValido(host, nomi)
    if type(host) ~= "string" or host == "" or type(nomi) ~= "table" then return false end
    host = host:lower():gsub("%.$", "")
    if e_un_ip(host) then
        for _, ip in ipairs(nomi.ip or {}) do
            if tostring(ip):lower() == host then return true end
        end
        return false
    end
    local dns = nomi.dns or {}
    if #dns > 0 then
        for _, nome in ipairs(dns) do
            if corrisponde(tostring(nome):lower(), host) then return true end
        end
        return false
    end
    -- Il CN solo quando il certificato non ha nessun dNSName.
    return type(nomi.cn) == "string" and corrisponde(nomi.cn:lower(), host)
end

--- I nomi di un certificato LuaSec: { dns = {...}, ip = {...}, cn = ... }.
function KolibreHttps.nomiDelCertificato(cert)
    local nomi = { dns = {}, ip = {}, cn = nil }
    local ok, ext = pcall(function() return cert:extensions() end)
    if ok and type(ext) == "table" then
        local san = ext["2.5.29.17"]
        if type(san) == "table" then
            for _, n in ipairs(san.dNSName or {}) do table.insert(nomi.dns, n) end
            for _, n in ipairs(san.iPAddress or {}) do table.insert(nomi.ip, n) end
        end
    end
    local ok2, soggetto = pcall(function() return cert:subject() end)
    if ok2 and type(soggetto) == "table" then
        for _, voce in ipairs(soggetto) do
            if voce.name == "commonName" then nomi.cn = voce.value end
        end
    end
    return nomi
end

--- Perche' una verifica e' fallita: "tls_date" se l'orologio del lettore e'
--- fuori dalle date del certificato, altrimenti "tls_authority". Fa una
--- seconda stretta di mano SENZA verifica solo per leggere le date: niente
--- HTTP, niente token, poi chiude.
function KolibreHttps.diagnosi(host, port, adesso)
    local ssl = require("ssl")
    local s = socket.tcp()
    s:settimeout(10)
    if not s:connect(host, port) then s:close(); return "tls_authority" end
    local c = ssl.wrap(s, { mode = "client", protocol = "any", options = KolibreHttps.OPZIONI, verify = "none" })
    if not c then s:close(); return "tls_authority" end
    c:sni(host)
    c:settimeout(10)
    local esito = "tls_authority"
    if c:dohandshake() then
        local cert = c:getpeercertificate()
        if cert and cert.validat and not cert:validat(adesso or os.time()) then
            esito = "tls_date"
        end
    end
    c:close()
    return esito
end

--- La funzione `create` per socket.http: una connessione verificata.
--- `opts.cafile` (le prove ne passano uno loro), `opts.adesso` (l'ora,
--- per le prove della data).
function KolibreHttps.create(opts)
    opts = opts or {}
    local cafile = opts.cafile or KolibreHttps.cafilePredefinito()
    return function()
        local ssl = require("ssl")
        local conn = {}
        conn.sock = socket.try(socket.tcp())
        function conn:settimeout(...)
            return self.sock:settimeout(...)
        end
        -- LuaSocket chiude la connessione quando `connect` fallisce: deve
        -- esserci anche prima della stretta di mano.
        function conn:close()
            return self.sock:close()
        end
        function conn:connect(host, port)
            local ok, err = self.sock:connect(host, port)
            if not ok then return nil, err end
            local tempi = { self.sock:gettimeout() }
            local c, errore = ssl.wrap(self.sock, {
                mode = "client", protocol = "any", options = KolibreHttps.OPZIONI,
                verify = "peer", cafile = cafile,
            })
            if not c then return nil, "tls_setup: " .. tostring(errore) end
            self.sock = c
            c:sni(host)
            if tempi[1] then c:settimeout(tempi[1]) end
            local fatto, perche = c:dohandshake()
            if not fatto then
                c:close()
                if tostring(perche):find("certificate verify failed", 1, true) then
                    return nil, KolibreHttps.diagnosi(host, port, opts.adesso)
                end
                return nil, "tls_handshake: " .. tostring(perche)
            end
            local cert = c:getpeercertificate()
            if not cert or not KolibreHttps.nomeValido(host, KolibreHttps.nomiDelCertificato(cert)) then
                c:close()
                return nil, "tls_name"
            end
            -- Come LuaSec: i metodi del socket cifrato, sul nostro oggetto.
            local mt = getmetatable(c).__index
            for nome, metodo in pairs(mt) do
                if type(metodo) == "function" and nome ~= "settimeout" and nome ~= "connect" then
                    conn[nome] = function(me, ...) return metodo(me.sock, ...) end
                end
            end
            return 1
        end
        return conn
    end
end

--- Un errore di questo modulo, detto per chi legge il registro.
KolibreHttps.SPIEGAZIONI = {
    tls_authority = "the server certificate is not signed by a known authority",
    tls_name = "the server certificate is for another name",
    tls_date = "the server certificate is outside its dates: check the reader's clock",
}

return KolibreHttps
