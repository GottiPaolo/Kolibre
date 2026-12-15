// Quali colonne il server sa ordinare, e come tradurci i criteri della
// tabella nell'ordinamento di `GET /api/v1/books` (`sort=campo:asc,...`).
//
// **Quasi tutte** (Q61). Oltre ai campi del libro, il server ordina per
// avanzamento di lettura (`reading_progress`, di chi guarda), per qualita'
// (`quality_score`) e per ogni colonna personalizzata (`custom:<etichetta>`,
// catalog/book_list.py). Restano fuori tag, formati, identificatori e lo
// stato sui dispositivi: per quelli ordinare la sola pagina visibile
// sembrerebbe ordinato e non lo sarebbe, quindi si dice
// (`sortNonSupportato`).
//
// **Su piu' colonne** (decisione Q60). La rotta vecchia ordinava su una
// colonna sola, la prima della lista che sapeva ordinare. v1 prende una
// lista intera (`author:asc,series:asc,title:asc`), quindi ora la tabella
// impaginata segue tutti i criteri che il server conosce, nello stesso
// ordine in cui li segue la tabella non impaginata: quelli che il server non
// conosce si saltano.
//
// Funzioni pure: le prove `prove/l_ordine_del_server.ts` e
// `prove/ordinare_per_lettura_qualita_e_colonne.ts`.
import type { SortCriterion } from './sort'

/** Colonna della tabella → campo di ordinamento di v1 (catalog/book_list.py). */
export const SERVER_SORT_FIELDS: Record<string, string> = {
  title: 'title',
  author: 'author',
  series: 'series',
  series_index: 'series_index',
  date_added: 'created_at',
  pubdate: 'pub_date',
  last_modified: 'updated_at',
  rating: 'rating',
  size: 'size',
  // «Letto» e' per persona (6.9): il server lo ordina con i libri letti di
  // chi guarda.
  '#letto': 'read',
  // Q61: l'avanzamento di lettura (per persona, come «Letto») e la qualita'.
  progress: 'reading_progress',
  qualita: 'quality_score',
}

/**
 * Il campo di v1 per una colonna della tabella, o null se il server non la
 * sa ordinare. Le colonne personalizzate (`#etichetta`) diventano
 * `custom:etichetta`: e' il server a sapere quali sono campi veri (le
 * pagine) e quali valori di una colonna.
 */
export function serverSortField(colonna: string): string | null {
  if (colonna in SERVER_SORT_FIELDS) return SERVER_SORT_FIELDS[colonna]
  if (colonna.startsWith('#') && colonna.length > 1) return `custom:${colonna.slice(1)}`
  return null
}

/** L'ordine di quando nessun criterio si puo' mandare: i piu' recenti prima. */
export const DEFAULT_SERVER_SORT = 'created_at:desc'

/** L'ordinamento di v1 per questi criteri: tutti quelli che il server sa applicare, in ordine. */
export function serverSortKey(criteri: SortCriterion[]): string {
  const pezzi = criteri
    .filter((c) => serverSortField(c.key) !== null)
    .map((c) => `${serverSortField(c.key)}:${c.order === 'asc' ? 'asc' : 'desc'}`)
  return pezzi.length ? pezzi.join(',') : DEFAULT_SERVER_SORT
}

/** Vero se l'utente ha chiesto un ordinamento che in questa modalita' non si puo' fare. */
export function sortNonSupportato(criteri: SortCriterion[]): string | null {
  const primo = criteri[0]
  if (!primo || serverSortField(primo.key) !== null) return null
  return primo.key
}
