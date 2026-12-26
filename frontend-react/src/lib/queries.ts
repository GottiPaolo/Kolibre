import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type {
  Book,
  BookDetail,
  CustomColumn,
  Library,
  ReadingProgressEntry,
  TocDestinations,
  TocResponse,
} from '@/types/library'
import type { components } from '@/api/schema'
import { collectAllPages } from './v1Pages'
import { fetchAllAuthors } from './authorActions'
import { useImpostazioniDelServer } from './impostazioniDelServer'
import { altreLetture, evidenziazioniDelLibro, fontiDiLettura, impostazioniDelleStatistiche, righeDelLibro } from './statisticheDalServer'
import { riassuntoDelLibro } from './riassuntiDelleLetture'

type BookPage = components['schemas']['BookPage']

// staleTime: Infinity — the library list only ever changes via an explicit
// user action (create/import/edit/delete a library), and every one of those
// call sites already invalidates ['libraries'] itself (CreateLibraryDialog,
// LibraryEditDialog, LibrariesTab, ImportLibraryDialog, ImportTab,
// BulkOperationsTab). Read on nearly every page via the sidebar/Layout, so avoiding
// a background refetch on every mount/window-focus (React Query's default)
// removes a network round trip from the critical path with no staleness
// risk, same reasoning as useConvertInfo below.
export function useLibraries() {
  return useQuery({
    queryKey: ['libraries'],
    queryFn: async () => {
      // L'elenco intero in una busta sola (`/api/v1/libraries` non pagina).
      const { data, error } = await api.GET('/api/v1/libraries')
      if (error) throw error
      return data.items as Library[]
    },
    staleTime: Infinity,
  })
}

// ── I libri: `/api/v1/books` (tappa 3 del piano API) ─────────────────────
//
// Il massimo che `GET /api/v1/books` da' in una pagina. Per l'elenco intero
// (sotto) le pagine si chiedono una dopo l'altra: vedi lib/v1Pages.ts.
export const BOOKS_PAGE_LIMIT = 500

/** Tutti i libri di una biblioteca, a pagine da 500 (lib/v1Pages.ts). */
export async function fetchAllBooks(libraryFolder: string): Promise<Book[]> {
  // Per id, e non per data: un libro aggiunto mentre si gira finisce in
  // fondo e non sposta le pagine gia' lette. L'ordine che si vede lo decide
  // comunque la tabella, nel browser.
  return collectAllPages<Book>(async (offset, limit) => {
    const { data, error } = await api.GET('/api/v1/books', {
      params: { query: { library_slug: libraryFolder, sort: 'id:asc', limit, offset } },
    })
    if (error) throw error
    return data as BookPage
  }, BOOKS_PAGE_LIMIT, (b) => b.id)
}

// Fattorizzata (non solo useBooks) perché useBookLookup.ts deve interrogare
// più librerie in parallelo con esattamente la stessa queryKey/queryFn, per
// condividere la cache invece di duplicare la fetch.
export function booksQueryOptions(libraryFolder: string | undefined, abilitata = true) {
  return {
    queryKey: ['books', libraryFolder],
    queryFn: () => fetchAllBooks(libraryFolder!),
    enabled: !!libraryFolder && abilitata,
  }
}

// L'elenco COMPLETO: filtro e ordinamento restano client-side. È quello che
// serve alle pagine che ragionano sull'intera biblioteca (Statistiche,
// Serie, i selettori di libro) e alla pagina Libreria finché i libri sono
// pochi (il modo «elenco intero» della decisione Q60). Oltre una certa
// taglia non regge — 9,4 secondi e 66 MB misurati su 100.000 libri — e la
// pagina Libreria passa a useBooksPage qui sotto. `abilitata=false` serve
// proprio a quello: non scaricare l'intera biblioteca quando si sta per
// chiederne una pagina.
export function useBooks(libraryFolder: string | undefined, abilitata = true) {
  return useQuery(booksQueryOptions(libraryFolder, abilitata))
}

/**
 * Un libro col dettaglio (la descrizione, gia' ripulita): l'elenco di v1
 * non la porta, perche' da sola pesa piu' di tutto il resto. La chiave sta
 * sotto `['book-detail']`, che le modifiche invalidano insieme a `['books']`.
 */
export function useBookDetail(bookId: number | undefined) {
  return useQuery({
    queryKey: ['book-detail', bookId],
    queryFn: async (): Promise<BookDetail> => {
      const { data, error } = await api.GET('/api/v1/books/{book_id}', {
        params: { path: { book_id: bookId! } },
      })
      if (error) throw error
      return data as BookDetail
    },
    enabled: bookId != null,
  })
}

// ── Biblioteche grandi ───────────────────────────────────────────────────

export interface LibraryPaginationInfo {
  total: number
  paginated: boolean
  page_size: number
  mode: 'auto' | 'always' | 'never'
  threshold: number
}

/** Se per questa biblioteca si impagina. Conta con un COUNT(*), non legge i libri. */
export function useLibraryPagination(libraryFolder: string | undefined) {
  return useQuery({
    queryKey: ['books-pagination', libraryFolder],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/books/pagination-hint', {
        params: { query: { library_slug: libraryFolder! } },
      })
      if (error) throw error
      return data as LibraryPaginationInfo
    },
    enabled: !!libraryFolder,
  })
}

// Dallo schema: la forma e' quella che il server dichiara, non una copia a
// mano che invecchia da sola.
export type BooksPage = BookPage

/**
 * Una pagina di libri, già filtrata e ordinata dal server. `sort` è la
 * lista di v1 (`author:asc,title:asc`, anche `custom:etichetta:desc`): la
 * costruisce pages/Library/serverPaging.ts dai criteri della tabella.
 */
export function useBooksPage(
  libraryFolder: string | undefined,
  opts: { offset: number; limit: number; sort: string; q: string },
  abilitata: boolean
) {
  return useQuery({
    queryKey: ['books-page', libraryFolder, opts.offset, opts.limit, opts.sort, opts.q],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/books', {
        params: {
          query: {
            library_slug: libraryFolder!,
            offset: opts.offset,
            limit: opts.limit,
            sort: opts.sort,
            q: opts.q,
          },
        },
      })
      if (error) throw error
      return data as BookPage
    },
    enabled: !!libraryFolder && abilitata,
    // Tenere la pagina precedente mentre arriva la prossima evita che la
    // tabella sfarfalli a vuoto ad ogni cambio pagina o lettera digitata.
    placeholderData: (precedente: BooksPage | undefined) => precedente,
  })
}

/** Il massimo che `GET /api/v1/books/reading-progress` da' in una pagina. */
const READING_PROGRESS_LIMIT = 5000

// Un solo giro per libreria per la colonna "Avanzamento" della tabella
// Libreria, invece di un giro per libro visibile (a pagine da 5000, che per
// quasi tutte le biblioteche e' una sola).
export function useReadingProgress(libraryFolder: string | undefined) {
  return useQuery({
    queryKey: ['reading-progress', libraryFolder],
    queryFn: () =>
      collectAllPages<ReadingProgressEntry>(async (offset, limit) => {
        const { data, error } = await api.GET('/api/v1/books/reading-progress', {
          params: { query: { library_slug: libraryFolder!, limit, offset } },
        })
        if (error) throw error
        return data as components['schemas']['ReadingProgressPage']
      }, READING_PROGRESS_LIMIT, (p) => p.book_id),
    enabled: !!libraryFolder,
  })
}

// staleTime: Infinity — same reasoning as useLibraries above: only changes
// via explicit create/delete/repair in LibraryEditDialog, which already
// invalidates ['custom-columns', folderName] itself on every one of those
// paths (invalidateColumns(), called after every mutation in that file).
export function useCustomColumns(libraryFolder: string | undefined) {
  return useQuery({
    queryKey: ['custom-columns', libraryFolder],
    queryFn: async () => {
      // Tutte in una busta sola: la rotta non pagina.
      const { data, error } = await api.GET('/api/v1/libraries/{library_slug}/custom-columns', {
        params: { path: { library_slug: libraryFolder! } },
      })
      if (error) throw error
      return data.items as CustomColumn[]
    },
    enabled: !!libraryFolder,
    staleTime: Infinity,
  })
}

/**
 * Il riassunto delle letture di un libro per la sua scheda (A7c): dalle
 * righe di lettura, con le impostazioni delle statistiche della persona,
 * e quante evidenziazioni ha. I conti in lib/riassuntiDelleLetture.ts.
 */
export function useRiassuntoDelLibro(libraryFolder: string | undefined, bookId: number | undefined) {
  return useQuery({
    queryKey: ['book-reading-summary', libraryFolder, bookId],
    queryFn: async () => {
      const [righe, fonti, impostazioni, evidenziazioni] = await Promise.all([
        righeDelLibro(bookId!), fontiDiLettura(), impostazioniDelleStatistiche(), evidenziazioniDelLibro(bookId!),
      ])
      const altrove = await altreLetture(bookId!, righe)
      return {
        riassunto: riassuntoDelLibro(righe, fonti, impostazioni, altrove),
        evidenziazioni: evidenziazioni.length,
      }
    },
    enabled: !!libraryFolder && !!bookId,
  })
}

/**
 * La descrizione GREZZA del libro, per l'editor dei metadati: si modifica
 * l'HTML originale, non quello ripulito che `GET /api/v1/books/{id}`
 * manda (e che, salvato, perderebbe quello che la pulizia ha tolto).
 * (`/api/v1/books/{id}/description/raw`).
 */
export function useBookDescription(libraryFolder: string | undefined, bookId: number | undefined) {
  return useQuery({
    queryKey: ['book-description', libraryFolder, bookId],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/books/{book_id}/description/raw', {
        params: { path: { book_id: bookId! } },
      })
      if (error) throw error
      return (data as components['schemas']['RawDescription']).html
    },
    enabled: !!libraryFolder && !!bookId,
  })
}

export function useConvertInfo() {
  return useQuery({
    queryKey: ['convert-info'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/books/convert-info')
      if (error) throw error
      return data as components['schemas']['ConvertInfo']
    },
    staleTime: Infinity,
  })
}

export function useBookToc(libraryFolder: string | undefined, bookId: number | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ['book-toc', libraryFolder, bookId],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/books/{book_id}/toc', {
        params: { path: { book_id: bookId! } },
      })
      if (error) throw error
      return data as TocResponse
    },
    enabled: !!libraryFolder && !!bookId && enabled,
  })
}

export function useTocDestinations(
  libraryFolder: string | undefined,
  bookId: number | undefined,
  format: string | undefined,
  enabled: boolean
) {
  return useQuery({
    queryKey: ['toc-destinations', libraryFolder, bookId, format],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/books/{book_id}/toc/destinations', {
        params: { path: { book_id: bookId! }, query: { format: format as 'EPUB' | 'PDF' } },
      })
      if (error) throw error
      return data as TocDestinations
    },
    enabled: !!libraryFolder && !!bookId && !!format && enabled,
  })
}

/** L'HTML grezzo di un file dell'EPUB (v1 lo manda dentro un JSON, in `html`). */
export async function fetchTocDestinationContent(
  bookId: number,
  href: string,
  format: 'EPUB'
): Promise<string> {
  const { data, error } = await api.GET('/api/v1/books/{book_id}/toc/destination-preview', {
    params: { path: { book_id: bookId }, query: { href, format } },
  })
  if (error) throw error
  return (data as components['schemas']['TocDestinationPreview']).html
}

// Autori: `/api/v1/authors` (tappa 3 del piano API, parte 3b). Un autore
// si indica col suo id (`authors.id` del catalogo), non piu' col nome.
// `library` (lo slug) restringe l'elenco agli autori di quella biblioteca —
// vedi lib/authorsScope.ts per dove viene scelto e perché la scelta deve
// valere anche nella scheda del singolo autore.
//
// L'elenco serve INTERO (la pagina Autori cerca, ordina e impagina nel
// browser): v1 lo manda a pagine, e lib/authorActions.fetchAllAuthors le
// chiede tutte.
export function useAuthors(library?: string | null) {
  return useQuery({
    queryKey: ['authors', library ?? null],
    queryFn: () => fetchAllAuthors(library),
  })
}

export function useAuthorDetail(authorId: number | null | undefined) {
  return useQuery({
    queryKey: ['author', authorId ?? null],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/authors/{author_id}', {
        params: { path: { author_id: authorId! } },
      })
      if (error) throw error
      return data
    },
    enabled: authorId != null,
  })
}

// Senza biblioteca: i libri di un autore sono **sempre tutti**, e il server
// li manda ordinati e col nome della biblioteca di ognuno (08/11/2026). Il
// parametro c'era e la pagina gli passava l'ambito scelto nell'elenco: vedi
// get_author_books per il perche' sia stato togliato invece che reso
// facoltativo.
export function useAuthorBooks(authorId: number | null | undefined) {
  return useQuery({
    queryKey: ['author-books', authorId ?? null],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/authors/{author_id}/books', {
        params: { path: { author_id: authorId! } },
      })
      if (error) throw error
      return data.items
    },
    enabled: authorId != null,
  })
}

/** Soglia oltre cui la pagina Autori si divide in pagine: dalla tappa 3 del
 * piano API e' `pagination.authors` delle impostazioni del server, dalla
 * stessa query condivisa (lib/impostazioniDelServer.ts). */
export function useAuthorsPagination() {
  const query = useImpostazioniDelServer()
  return { data: query.data?.pagination.authors }
}

// ── I valori veri del Navigatore ──────────────────────────────────────────
//
// Il Navigatore costruiva il suo albero dai libri CARICATI: sopra la soglia
// di impaginazione erano duecento, e l'albero elencava i valori di quella
// pagina spacciandoli per quelli della biblioteca — una voce "Autore" con
// dodici nomi su quattromila. Qui arrivano quelli veri, contati da SQLite
// (`GET /api/v1/books/field-values`).
//
// La query fa parte della chiave: i valori si restringono insieme ai libri,
// che è quello che ci si aspetta da un navigatore a faccette.
export type ValoreCampo = components['schemas']['FieldValue']

export function useValoriDeiCampi(libraryFolder: string | undefined, q: string, abilitata: boolean) {
  return useQuery({
    queryKey: ['valori-campi', libraryFolder, q],
    enabled: abilitata && !!libraryFolder,
    queryFn: async (): Promise<Record<string, ValoreCampo[]>> => {
      const { data, error } = await api.GET('/api/v1/books/field-values', {
        params: { query: { library_slug: libraryFolder!, q } },
      })
      if (error) throw error
      return (data as components['schemas']['FieldValues']).fields
    },
  })
}

// ── Il cestino dei libri (Kolibre 2.0) ───────────────────────────────────

export type LibroNelCestino = components['schemas']['TrashedBook']

/** I libri nel cestino che chi guarda vede; `library` (la cartella) per una
 *  biblioteca sola, `null` per tutte. Vedi pages/Trash/TrashPage.tsx. Tutti,
 *  a pagine da 500 (lib/v1Pages.ts). */
export function useCestinoDeiLibri(library: string | null, abilitata = true) {
  return useQuery({
    queryKey: ['book-trash', library],
    queryFn: (): Promise<LibroNelCestino[]> =>
      collectAllPages<LibroNelCestino>(async (offset, limit) => {
        const { data, error } = await api.GET('/api/v1/books/trash', {
          params: { query: { ...(library ? { library_slug: library } : {}), limit, offset } },
        })
        if (error) throw error
        return data as components['schemas']['TrashPage']
      }, BOOKS_PAGE_LIMIT, (l) => l.book_id),
    enabled: abilitata,
  })
}

/**
 * Quanti libri nel cestino, in tutte le biblioteche che chi guarda vede: la
 * barra laterale mostra la voce del cestino solo se non e' zero (vedi
 * `voceDelCestinoVisibile` in lib/cestinoDeiLibri.ts).
 *
 * **Leggera**, perche' la barra c'e' su ogni pagina: una rotta che conta in
 * una query (`/books/trash/count`), non l'elenco. Niente giri a tempo: la
 * chiave sta sotto `['book-trash']`, che eliminare, ripristinare e svuotare
 * gia' invalidano, quindi il conto si aggiorna dopo quei gesti e basta. Il
 * terzo pezzo della chiave la tiene distinta dall'elenco di tutte le
 * biblioteche (`['book-trash', null]`).
 */
export function useQuantiNelCestino() {
  return useQuery({
    queryKey: ['book-trash', null, 'count'],
    queryFn: async (): Promise<number> => {
      const { data, error } = await api.GET('/api/v1/books/trash/count', {})
      if (error) throw error
      return (data as components['schemas']['TrashCount']).count
    },
    retry: false,
  })
}
