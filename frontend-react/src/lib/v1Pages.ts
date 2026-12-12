// Il giro delle pagine di una collezione di `/api/v1`.
//
// Ogni elenco di v1 risponde con la busta `{items, pagination}` e al massimo
// `limit` voci per volta (500 per i libri). Dove il sito ha bisogno
// dell'elenco INTERO — la biblioteca piccola, che si ordina e si filtra nel
// browser (decisione Q60), le posizioni di lettura, il cestino — le pagine
// si chiedono una dopo l'altra finche' il server dice che non ce ne sono
// altre (`has_more`).
//
// Funzione pura, senza il client: chi la usa le passa come chiedere una
// pagina. Cosi' la prova `prove/il_giro_delle_pagine.ts` la fa girare su
// pagine finte, senza un server.

export interface V1Pagination {
  total: number | null
  limit: number
  offset: number
  has_more: boolean
}

export interface V1Page<T> {
  items: T[]
  pagination: V1Pagination
}

/**
 * Tutte le voci, pagina dopo pagina.
 *
 * Due difese, perche' un elenco che cambia mentre lo si legge (un libro
 * aggiunto o tolto fra due pagine) non deve far girare il ciclo per sempre:
 *   - una pagina vuota chiude il giro anche se `has_more` dice di no;
 *   - `key`, se c'e', toglie i doppioni (un libro scivolato da una pagina
 *     alla successiva per un'eliminazione arriverebbe due volte).
 */
export async function collectAllPages<T>(
  fetchPage: (offset: number, limit: number) => Promise<V1Page<T>>,
  limit: number,
  key?: (item: T) => string | number
): Promise<T[]> {
  const tutte: T[] = []
  const viste = new Set<string | number>()
  let offset = 0
  for (;;) {
    const pagina = await fetchPage(offset, limit)
    for (const voce of pagina.items) {
      if (key) {
        const k = key(voce)
        if (viste.has(k)) continue
        viste.add(k)
      }
      tutte.push(voce)
    }
    if (!pagina.pagination.has_more || pagina.items.length === 0) return tutte
    offset += pagina.items.length
  }
}
