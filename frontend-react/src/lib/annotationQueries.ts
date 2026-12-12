// Hook di lettura per la pagina Annotazioni — file separato da queries.ts
// (invece di aggiungerci gli hook) per evitare conflitti di merge con altre
// pagine in lavorazione in parallelo.
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import { collectAllPages } from './v1Pages'
import type { HighlightV1 } from '@/types/annotation'

/** Al piu' mille note per pagina (il massimo di `/api/v1/highlights`). */
const HIGHLIGHTS_PAGE_LIMIT = 1000

/** Tutte le note di chi guarda, attive o nel cestino, pagina dopo pagina. */
function tutteLeNote(trashed: boolean, bookId?: number): Promise<HighlightV1[]> {
  return collectAllPages<HighlightV1>(async (offset, limit) => {
    const { data, error } = await api.GET('/api/v1/highlights', {
      params: { query: { trashed, limit, offset, ...(bookId != null ? { book_id: bookId } : {}) } },
    })
    if (error) throw error
    return data
  }, HIGHLIGHTS_PAGE_LIMIT, (h) => h.id)
}

/**
 * Le note di chi guarda, attive E nel cestino, come le dava la rotta vecchia
 * (`GET /api/kolibre/annotations`): la pagina Note filtra e conta nel
 * browser (scheda attive/cestino, dispositivo, ricerca). `GET
 * /api/v1/highlights` le da' in due elenchi distinti (`trashed` falso o
 * vero), e qui si chiedono tutti e due. Con `bookId` solo quelle di un libro
 * (il filtro lo fa il server).
 */
export function useAnnotations(bookId?: number) {
  return useQuery({
    queryKey: ['annotations', bookId ?? null],
    queryFn: async (): Promise<HighlightV1[]> => {
      const [attive, cestinate] = await Promise.all([tutteLeNote(false, bookId), tutteLeNote(true, bookId)])
      return [...attive, ...cestinate]
    },
  })
}

// Serve per il filtro "Dispositivo" e per i nomi mostrati sui gruppi orfani.
// Di tutto il dispositivo questa pagina usa `id` e `name`: dal 05/11/2026 il
// tipo è però quello intero dello schema e non un ritaglio scritto a mano —
// restringere a due campi un dato che ne porta venti non protegge da niente
// e nasconde cosa c'è davvero nella risposta.
export function useAnnotationDevices() {
  return useQuery({
    queryKey: ['annotation-devices'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/devices')
      if (error) throw error
      return data.items
    },
  })
}
