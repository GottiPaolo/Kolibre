// Quali colonne il server sa ordinare, e come tradurci i criteri della
// tabella nell'ordinamento di `GET /api/v1/books` (`sort=campo:asc,...`).
//
// Non sono tutte, ma sono quelle che la tabella ordinava gia' in modalita'
// impaginata con la rotta vecchia. Avanzamento di lettura, qualita' e
// stato del dispositivo vivevano fuori dal catalogo, e ordinare la sola
// pagina visibile per quelle sembrerebbe ordinato e non lo sarebbe: meglio
// dirlo (`sortNonSupportato`).
//
// **Su piu' colonne** (decisione Q60). La rotta vecchia ordinava su una
// colonna sola, la prima della lista che sapeva ordinare. v1 prende una
// lista intera (`author:asc,series:asc,title:asc`), quindi ora la tabella
// impaginata segue tutti i criteri che il server conosce, nello stesso
// ordine in cui li segue la tabella non impaginata: quelli che il server non
// conosce si saltano.
//
// Funzioni pure: la prova `prove/l_ordine_del_server.ts`.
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
}

/** L'ordine di quando nessun criterio si puo' mandare: i piu' recenti prima. */
export const DEFAULT_SERVER_SORT = 'created_at:desc'

/** L'ordinamento di v1 per questi criteri: tutti quelli che il server sa applicare, in ordine. */
export function serverSortKey(criteri: SortCriterion[]): string {
  const pezzi = criteri
    .filter((c) => c.key in SERVER_SORT_FIELDS)
    .map((c) => `${SERVER_SORT_FIELDS[c.key]}:${c.order === 'asc' ? 'asc' : 'desc'}`)
  return pezzi.length ? pezzi.join(',') : DEFAULT_SERVER_SORT
}

/** Vero se l'utente ha chiesto un ordinamento che in questa modalita' non si puo' fare. */
export function sortNonSupportato(criteri: SortCriterion[]): string | null {
  const primo = criteri[0]
  if (!primo || primo.key in SERVER_SORT_FIELDS) return null
  return primo.key
}
