// Le regole pure degli autori in v1 (tappa 3 del piano API, parte 3b).
//
// **Da zero.** Dalla 2.0 la pagina di un autore sta a `/autori/{id}`, e dalla
// parte 3b anche l'API degli autori lo indica per id
// (`/api/v1/authors/{author_id}`). Ma i libri portano gli autori come NOMI
// (la tabella della Libreria, le statistiche, la pagina delle entita'): per
// andare dalla parola all'autore serve trovare il suo id. La rotta vecchia
// che lo faceva (`link/di-un-autore?nome=`) non ha un'equivalente in v1, che
// genera il link solo da un id; l'id si cerca allora nell'elenco degli
// autori (`GET /api/v1/authors`), che e' gia' quello giusto per i permessi:
// contiene solo gli autori con almeno un libro in una biblioteca che chi
// guarda puo' leggere, gli stessi per cui la rotta vecchia rispondeva.
//
// Qui anche il risultato del giro Wikipedia, letto dal lavoro della coda
// (`author.scrape_missing`): prima lo dava la rotta `scrape-status`.
//
// Niente import: la prova `prove/autori_e_note_v1.ts` carica questo file
// direttamente dal sorgente.

/** Il pezzo di un autore che serve a trovarne l'id. */
export interface AutoreConId {
  author_id: number
  name: string
}

/** Il confronto senza maiuscole e senza spazi ai lati, come `find_author`
 *  del server (services/author_cards.py): «dante alighieri» e' Dante. */
function chiaveDelNome(nome: string): string {
  return nome.trim().toLowerCase()
}

/**
 * L'id dell'autore che si chiama `nome`, o null. Prima la grafia identica
 * (se nel catalogo ci sono «AA. VV.» e «Aa. Vv.», chi clicca la prima va
 * alla prima), poi senza badare alle maiuscole e agli spazi ai lati.
 */
export function idDellAutorePerNome(autori: readonly AutoreConId[], nome: string): number | null {
  if (!nome.trim()) return null
  const esatto = autori.find((a) => a.name === nome)
  if (esatto) return esatto.author_id
  const chiave = chiaveDelNome(nome)
  const simile = autori.find((a) => chiaveDelNome(a.name) === chiave)
  return simile ? simile.author_id : null
}

/** Il resoconto del giro Wikipedia, come lo disegna la pagina Autori. */
export interface ResocontoDelGiro {
  /** Gli autori da provare (quelli che il server ha scelto). */
  total: number
  processed: number
  /** L'autore su cui sta lavorando adesso, o null. */
  current: string | null
  failed: string[]
  not_found: string[]
  no_image: string[]
  skipped: number
  stopped_early: boolean
  blocked_until: string | null
}

function elenco(x: unknown): string[] {
  return Array.isArray(x) ? x.filter((v): v is string => typeof v === 'string') : []
}

/**
 * Il resoconto da un lavoro `author.scrape_missing`: gli elenchi e il
 * contatore stanno nel `result` (il gestore lo riscrive a ogni autore,
 * services/author_scrape_job.py), quanti sono e quanti saltati nel
 * `payload` (`names`, `skipped`). Un lavoro appena messo in coda non ha
 * ancora un `result`: tutto a zero.
 */
export function resocontoDelGiro(job: {
  payload?: unknown
  result?: unknown
  progress_current?: number | null
  progress_total?: number | null
  progress_message?: string | null
}): ResocontoDelGiro {
  const p = (job.payload && typeof job.payload === 'object' ? job.payload : {}) as Record<string, unknown>
  const r = (job.result && typeof job.result === 'object' && !Array.isArray(job.result) ? job.result : {}) as Record<string, unknown>
  const nomi = elenco(p.names)
  const numero = (x: unknown) => (typeof x === 'number' && Number.isFinite(x) ? x : null)
  return {
    total: nomi.length || numero(job.progress_total) || 0,
    processed: numero(r.processed) ?? numero(job.progress_current) ?? 0,
    current: typeof r.current === 'string' ? r.current : null,
    failed: elenco(r.failed),
    not_found: elenco(r.not_found),
    no_image: elenco(r.no_image),
    skipped: numero(p.skipped) ?? 0,
    stopped_early: r.stopped_early === true,
    blocked_until: typeof r.blocked_until === 'string' ? r.blocked_until : null,
  }
}
