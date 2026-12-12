-- Kolibre — KOReader plugin.
-- Copyright (C) 2026 Paolo Gotti. GNU AGPL-3.0-or-later; see the LICENSE and
-- NOTICE files next to this one.

--[[--
Le rotte del server che il plugin chiama, e le forme delle risposte di v1
tradotte in quelle che il plugin usa dentro.

**Da zero.** Il plugin parla col server di Kolibre per HTTP. Fino alla
1.0.14 usava le rotte «vecchie» (`/api/kolibre/devices/...`,
`/api/devices/me`, `/api/kolibre/books/...`, `/api/tools/...`); dalla
**1.1.0** (tappa 4 del piano API) usa solo quelle della nuova API, `/api/v1`:

  * il protocollo del lettore: `/api/v1/device-sync/...` (l'handshake, le
    conferme, la posizione, le note, il catalogo, i backup, ...), col solo
    token del lettore;
  * i file dei libri e le copertine: `/api/v1/books/{id}/...`; la foto
    dell'autore: `/api/v1/authors/{id}/photo/thumbnail`, sempre per id;
  * l'aggiornamento del plugin e le patch: `/api/v1/plugins/koreader/...`.

Le rotte vecchie restano montate sul server per i lettori col plugin 1.0.14
finche' non si aggiornano: questo plugin non le chiama piu', nessuna.

**Perche' un modulo.** Gli indirizzi stavano scritti a mano in una trentina
di punti di main.lua e dei moduli: qui ce n'e' uno per rotta, e il giorno
che una cambia si cambia qui. Accanto stanno le poche traduzioni delle
risposte di v1 nelle forme che il resto del plugin legge da sempre (un
libro del catalogo, una patch): la v1 ha chiavi in inglese e collezioni
nella busta `{items, pagination}`, e tradurle qui vuol dire non toccare le
viste che le mostrano.

Il modulo non sa niente di KOReader: si prova con `lua` e basta.
]]

local R = {}

--: Il protocollo del lettore.
R.SYNC = "/api/v1/device-sync"

--: L'aggiornamento del plugin e le patch (rotte pubbliche).
R.PLUGIN = "/api/v1/plugins/koreader"

local function codifica(testo)
    return (tostring(testo):gsub("[^%w%-%.%_%~]", function(c) return string.format("%%%02X", c:byte()) end))
end
R.codifica = codifica

--- Una rotta del protocollo del lettore: `R.sync("/handshake")`.
function R.sync(percorso)
    return R.SYNC .. percorso
end

-- ── I libri ──────────────────────────────────────────────────────────────

--- Il file di un libro in un formato (`GET /api/v1/books/{id}/download`).
--- Il token del lettore la apre, con la regola M3 (409
--- `device_sync_required` se il numero per questo lettore vuol dire un
--- altro libro).
function R.fileDelLibro(id, formato)
    return string.format("/api/v1/books/%s/download?format=%s", tostring(id), codifica(formato or ""))
end

--- La miniatura della copertina: SEMPRE la miniatura (400x600 al massimo),
--- mai la copertina piena (vedi kolibre_copertine.lua).
function R.copertina(id)
    return string.format("/api/v1/books/%s/cover/thumbnail", tostring(id))
end

-- ── Gli autori ───────────────────────────────────────────────────────────

--- La foto di un autore per la cartella `.folder.jpg`: la miniatura (200 px),
--- SEMPRE per id. L'id lo dice il server: nell'handshake (dentro
--- `folder_cover_url`), nel catalogo (`author_id` di ogni libro) e, per le
--- cartelle gia' sul lettore che hanno solo il nome, la rotta dei nomi qui
--- sotto. Un nome senza id non ha foto, e non si chiede niente.
function R.fotoDellAutore(id)
    return string.format("/api/v1/authors/%d/photo/thumbnail", tonumber(id))
end

--- Dai nomi agli id: `POST {names: [...]}` -> `{items: [{name, author_id}]}`,
--- `author_id` nil per un nome che il server non conosce (o che chi possiede
--- il lettore non vede). Al massimo `AUTORI_PER_CHIAMATA` nomi per volta.
R.AUTORI_DAI_NOMI = R.SYNC .. "/authors/resolve"
R.AUTORI_PER_CHIAMATA = 2000

-- ── L'aggiornamento ──────────────────────────────────────────────────────

R.VERSIONE_DEL_PLUGIN = R.PLUGIN .. "/version"
R.MANIFESTO_DEL_PLUGIN = R.PLUGIN .. "/manifest"
R.PATCH = R.PLUGIN .. "/patches"

--- Un file del plugin: ogni pezzo del percorso codificato a parte.
function R.fileDelPlugin(percorso)
    local fuori = R.PLUGIN .. "/files"
    for pezzo in tostring(percorso):gmatch("[^/]+") do
        fuori = fuori .. "/" .. codifica(pezzo)
    end
    return fuori
end

function R.fileDellaPatch(nome)
    return R.PATCH .. "/files/" .. codifica(nome)
end

-- ── Le forme delle risposte ──────────────────────────────────────────────

--- Gli elementi di una collezione di v1 (`{items, pagination}`), sempre una
--- lista: una risposta mancante o storta vale «nessuno».
function R.elementi(risposta)
    if type(risposta) == "table" and type(risposta.items) == "table" then
        return risposta.items
    end
    return {}
end

--- Quanti sono in tutto, secondo la busta di paginazione.
function R.totale(risposta)
    local p = type(risposta) == "table" and risposta.pagination or nil
    return type(p) == "table" and tonumber(p.total) or #R.elementi(risposta)
end

--- Un libro del catalogo nella forma che le viste leggono da sempre:
--- `id` e' il numero del libro (`book_id` in v1), `size` i byte;
--- `author_id` l'id dell'autore per la foto della cartella (nil per un
--- libro a piu' autori).
function R.libroDelCatalogo(b)
    if type(b) ~= "table" then return b end
    return {
        id = b.book_id,
        title = b.title, author = b.author, author_id = b.author_id, formats = b.formats,
        series = b.series, series_index = b.series_index, tags = b.tags,
        rating = b.rating, pubdate = b.pub_date, has_cover = b.has_cover,
        size = b.size_bytes, server_pages = b.server_pages,
    }
end

--- I libri di una risposta del catalogo, nella forma di `libroDelCatalogo`.
function R.libriDelCatalogo(risposta)
    local fuori = {}
    for _i, b in ipairs(R.elementi(risposta)) do
        table.insert(fuori, R.libroDelCatalogo(b))
    end
    return fuori
end

--- Una patch dell'elenco di v1 nella forma di sempre (`kolibre_patch.lua`,
--- le finestre dell'aggiornamento): i nomi in italiano erano quelli della
--- rotta vecchia.
function R.patchDelServer(p)
    if type(p) ~= "table" then return p end
    return {
        file = p.filename, nome = p.name, descrizione = p.description,
        versione = p.version, priorita = p.priority, dimensione = p.size_bytes,
        sha256 = p.sha256, novita = p.release_notes,
    }
end

--- L'elenco delle patch, o nil se la risposta non c'e' (server spento: chi
--- chiama distingue «nessuna patch» da «non so»).
function R.patchDelServerTutte(risposta)
    if type(risposta) ~= "table" or type(risposta.items) ~= "table" then return nil end
    local fuori = {}
    for _i, p in ipairs(risposta.items) do table.insert(fuori, R.patchDelServer(p)) end
    return fuori
end

return R
