// Tutto un elenco di v1, una pagina dopo l'altra.
//
// **Da zero.** In v1 gli elenchi lunghi rispondono nella busta
// `{items, pagination: {total, limit, offset, has_more}}`, una pagina per
// volta (backend/app/api/v1_common.py). Le rotte vecchie davano l'elenco
// intero, e alcune pagine del sito lo vogliono ancora intero perché
// ordinano, filtrano e contano nel browser: le sessioni di lettura delle
// Statistiche, le parole del Vocabolario, i doppioni e i conflitti degli
// Interventi. Qui si chiedono le pagine finché il server dice che non ce ne
// sono altre (`has_more` falso), o finché una pagina torna vuota (un
// server che sbaglia il conto non fa girare il sito all'infinito).
//
// File senza client e senza React: la prova prove/statistiche_e_lettori_v1.ts
// lo carica dal sorgente.

export interface PaginaV1<T> {
  items: T[]
  pagination: { has_more: boolean }
}

/** Chiede le pagine a partire da `offset` 0 e le unisce. `chiedi` riceve
 *  l'offset della pagina (quanti elementi ci sono già). */
export async function tutteLePagine<T>(chiedi: (offset: number) => Promise<PaginaV1<T>>): Promise<T[]> {
  const tutti: T[] = []
  for (;;) {
    const pagina = await chiedi(tutti.length)
    tutti.push(...pagina.items)
    if (!pagina.pagination.has_more || pagina.items.length === 0) return tutti
  }
}
