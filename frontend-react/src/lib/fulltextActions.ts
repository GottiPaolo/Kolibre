// Ricerca full-text — porting di FulltextSearchModal.vue (frontend/src/
// App.vue, righe ~3858-3880). File separato da queries.ts per lo stesso
// motivo di annotationQueries.ts/deviceQueries.ts: evitare conflitti di
// merge con altre pagine in lavorazione in parallelo.
//
// Dalla tappa 3 del piano API (gruppo 2) la ricerca e lo stato passano da
// `/api/v1`: `GET /api/v1/fulltext/search` e
// `GET /api/v1/libraries/{slug}/fulltext/status`.
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { components } from '@/api/schema'
import type { FulltextSearchResult } from '@/types/library'

/** I libri trovati in una biblioteca, i più pertinenti per primi (al massimo `limit`). */
export async function searchFulltext(
  libraryFolder: string,
  query: string,
  limit = 40
): Promise<FulltextSearchResult[]> {
  const { data, error } = await api.GET('/api/v1/fulltext/search', {
    params: { query: { q: query, library_slug: libraryFolder, limit } },
  })
  if (error) throw error
  return data.items
}

/**
 * Lo stato dell'indice, **dallo schema** e non riscritto a mano: quanti libri
 * ha l'indice (`indexed_books_count`) su quanti (`total_books`), quanto pesa
 * e il suo tetto, l'ultima indicizzazione (`progress`) e il lavoro in corso
 * (`active_job_id`).
 */
export type FulltextStatus = components['schemas']['FulltextStatus']

// Senza, la ricerca full-text puo' coprire meta' biblioteca senza dirlo:
// l'indicizzazione si ferma al tetto configurato (10 GB in un'installazione
// reale, ~1,6 MB a libro) e i libri rimasti fuori semplicemente non
// compaiono fra i risultati — che e' indistinguibile da "quella parola non
// c'e'".
export function useFulltextStatus(libraryFolder: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ['fulltext-status', libraryFolder],
    enabled: enabled && !!libraryFolder,
    queryFn: async (): Promise<FulltextStatus> => {
      const { data, error } = await api.GET('/api/v1/libraries/{library_slug}/fulltext/status', {
        params: { path: { library_slug: libraryFolder! } },
      })
      if (error) throw error
      return data
    },
  })
}
