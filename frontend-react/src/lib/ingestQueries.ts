import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { components } from '@/api/schema'
import type { IngestedBook } from '@/types/ingest'
import { collectAllPages } from './v1Pages'
import type { JobAccepted } from './jobQueries'

// Le voci in attesa, da `/api/v1/ingest` (tappa 3 del piano API, gruppo 2).
//
// Stessa chiave sia qui sia in ingestActions.ts (invalidazione dopo
// upload/import) — se in futuro la sidebar vuole un badge col conteggio
// staging, questa stessa hook condivide già la cache.
export const INGEST_QUERY_KEY = ['ingest'] as const

/** Il massimo che `GET /api/v1/ingest` da' in una pagina. */
const INGEST_PAGE_MAX = 500

// Finché una voce da ISBN è «in ricerca» (il server sta chiedendo metadati e
// copertina in sottofondo, 24/11/2026) l'elenco si rilegge da solo: la voce
// si completa sotto gli occhi, senza ricaricare la pagina.
function inRicerca(voci: IngestedBook[] | undefined): boolean {
  return !!voci?.some((i) => i.lookup_in_progress)
}

/** Tutte le voci in attesa, pagina dopo pagina. */
export async function tutteLeVociInAttesa(): Promise<IngestedBook[]> {
  return collectAllPages<IngestedBook>(async (offset, limit) => {
    const { data, error } = await api.GET('/api/v1/ingest', { params: { query: { offset, limit } } })
    if (error) throw error
    return data
  }, INGEST_PAGE_MAX, (v) => v.id)
}

// `GET /api/v1/ingest` fa anche da poll-on-request lato backend
// (_scan_ingest_folder) per i file già presenti nella cartella prima che la
// sorveglianza partisse.
export function useIngestBooks(abilitata = true) {
  return useQuery({
    queryKey: INGEST_QUERY_KEY,
    queryFn: tutteLeVociInAttesa,
    enabled: abilitata,
    refetchInterval: (q) => (inRicerca(q.state.data as IngestedBook[] | undefined) ? 2000 : false),
  })
}

// ── Tante cose da rivedere ────────────────────────────────────────────────
//
// Ogni voce in Ingest e' una scheda con copertina, metadati e quattro
// comandi: qualche centinaio e la pagina e' gia' pesante, e chi svuota una
// cartella di arretrati ne ha migliaia. Oltre la soglia (Impostazioni ▸
// Sistema) si chiede una pagina per volta.

/** Se l'elenco delle voci in attesa va servito a pagine, e con che misura. */
export type IngestPaginationInfo = components['schemas']['IngestPaginationHint']

export function useIngestPagination() {
  return useQuery({
    queryKey: ['ingest-pagination'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/ingest/pagination-hint')
      if (error) throw error
      return data
    },
  })
}

/** Una pagina di voci in attesa, nella busta di v1. */
export type IngestPage = components['schemas']['IngestPage']

export function useIngestPage(opts: { offset: number; limit: number }, abilitata: boolean) {
  return useQuery({
    queryKey: ['ingest-page', opts.offset, opts.limit],
    queryFn: async (): Promise<IngestPage> => {
      const { data, error } = await api.GET('/api/v1/ingest', { params: { query: opts } })
      if (error) throw error
      return data
    },
    enabled: abilitata,
    refetchInterval: (q) => (inRicerca((q.state.data as IngestPage | undefined)?.items) ? 2000 : false),
    placeholderData: (precedente) => precedente,
  })
}

// ── Importazione in blocco: un lavoro della coda ──────────────────────────
//
// Vive sul server: chiudere il browser non lo ferma, e si ritrova da
// qualunque pagina. Si avvia con `POST /api/v1/ingest/bulk-import` (202, il
// lavoro `ingest.bulk_import`); l'avanzamento, l'arresto e il risultato
// (`imported`, `failed` voce per voce) sono quelli di `/api/v1/jobs`.

export const INGEST_BULK_IMPORT_KIND = 'ingest.bulk_import'

export async function startIngestImportJob(body: {
  ingest_ids?: number[]
  library_slug: string
  item_library_slugs?: Record<string, string>
}): Promise<JobAccepted> {
  const { data, error } = await api.POST('/api/v1/ingest/bulk-import', {
    // Le chiavi delle eccezioni sono id di voce: nello schema sono numeri,
    // in JSON viaggiano comunque come testo.
    body: body as components['schemas']['BulkImportRequest'],
  })
  if (error) throw error
  return data as JobAccepted
}

/** Un'importazione fallita, voce per voce, dal risultato del lavoro. */
export interface ImportazioneFallita {
  id: number
  title: string | null
  error: string
}

// ── Forse ce l'hai già ────────────────────────────────────────────────────
//
// Quali file in attesa somigliano a qualcosa che nella biblioteca di
// destinazione c'è già. **Avvisa, non blocca**: un doppione vero e
// un'edizione diversa dello stesso titolo si somigliano esattamente allo
// stesso modo, e da qui non si possono distinguere — il sistema può dire
// "questo credo di averlo già", decidere tocca a chi guarda.
//
// `reason`: `exact_file` (lo stesso file), `same_isbn`, `similar_metadata`.
export type IngestDuplicato = components['schemas']['IngestDuplicateMatch']

export function useIngestDuplicati(libraryFolder: string | undefined, abilitata = true) {
  return useQuery({
    queryKey: ['ingest-duplicati', libraryFolder],
    queryFn: async (): Promise<Record<string, IngestDuplicato[]>> => {
      const { data, error } = await api.GET('/api/v1/ingest/duplicates', {
        params: { query: { library_slug: libraryFolder! } },
      })
      if (error) throw error
      return Object.fromEntries(data.items.map((v) => [String(v.ingest_id), v.matches]))
    },
    enabled: abilitata && !!libraryFolder,
  })
}
