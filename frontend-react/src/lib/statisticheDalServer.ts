// Quello che le pagine delle statistiche chiedono al server (fase di
// analisi, A3): le righe di lettura di un libro, le fonti, le impostazioni
// «Statistiche» e la storia dei «finito». I conti si fanno poi nel frontend
// (lib/statisticheDelLibro.ts).
import { api } from './api'
import { daServer, type ImpostazioniStatistiche } from './impostazioniStatistiche'
import type { FinitoMinimo, FonteDiLetturaMinima, LetturaAltrove, RigaDiLettura } from './statisticheDelLibro'

/** Le righe per pagina della lettura leggera (GET /api/v1/readings/compact,
 * A6): il tetto del server è 20.000. */
const PER_PAGINA = 20000
/** Un tetto alle pagine, perché un cursore sbagliato non giri per sempre. */
const MASSIMO_DI_PAGINE = 500

/** Le righe, nella lettura leggera: i soli campi dei conti, a pagine grandi. */
async function righe(bookId?: number, da?: string, a?: string): Promise<RigaDiLettura[]> {
  const tutte: RigaDiLettura[] = []
  let cursore: string | undefined
  for (let i = 0; i < MASSIMO_DI_PAGINE; i++) {
    const { data, error } = await api.GET('/api/v1/readings/compact', {
      params: {
        query: {
          limit: PER_PAGINA,
          ...(bookId != null ? { book_id: bookId } : {}),
          ...(da ? { from: da } : {}),
          ...(a ? { to: a } : {}),
          ...(cursore ? { cursor: cursore } : {}),
        },
      },
    })
    if (error || !data) throw new Error('reading rows not read')
    for (const r of data.items) tutte.push(r)
    if (!data.next_cursor) return tutte
    cursore = data.next_cursor
  }
  return tutte
}

/** Le righe di un libro. */
export function righeDelLibro(bookId: number): Promise<RigaDiLettura[]> {
  return righe(bookId)
}

/**
 * Le letture di ALTRI libri degli stessi lettori, nel periodo delle righe
 * senza numero di sessione di questo libro (A7k): servono a chiudere una
 * sessione al cambio di libro (lib/statisticheDelLibro.ts). Senza righe
 * senza numero non serve niente e non si chiede niente.
 */
export async function altreLetture(bookId: number, delLibro: RigaDiLettura[]): Promise<LetturaAltrove[]> {
  const senzaNumero = delLibro.filter((r) => r.session == null && (r.type === 'page' || r.type === 'note'))
  if (!senzaNumero.length) return []
  const tempi = senzaNumero.map((r) => Date.parse(r.at)).filter((t) => !Number.isNaN(t))
  if (!tempi.length) return []
  const fonti = new Set(senzaNumero.map((r) => r.source_id))
  const da = new Date(Math.min(...tempi)).toISOString()
  const a = new Date(Math.max(...tempi) + 1000).toISOString()
  return (await righe(undefined, da, a))
    .filter((r) => r.book_id !== bookId && fonti.has(r.source_id) && (r.type === 'page' || r.type === 'note'))
    .map((r) => ({ source_id: r.source_id, at: r.at }))
}

/** Tutte le righe della persona, di ogni libro (la pagina principale, A6). */
export function righeDellaPersona(): Promise<RigaDiLettura[]> {
  return righe()
}

export async function fontiDiLettura(): Promise<FonteDiLetturaMinima[]> {
  const { data, error } = await api.GET('/api/v1/readings/sources')
  if (error || !data) throw new Error('reading sources not read')
  return data.items
}

export async function impostazioniDelleStatistiche(): Promise<ImpostazioniStatistiche> {
  const { data, error } = await api.GET('/api/v1/users/me/preferences')
  if (error || !data) throw new Error('preferences not read')
  return daServer(data.statistics)
}

export async function finitiDelLibro(bookId: number): Promise<FinitoMinimo[]> {
  const { data, error } = await api.GET('/api/v1/readings/finished', { params: { query: { book_id: bookId } } })
  if (error || !data) throw new Error('finished history not read')
  return data.items
}

/** L'indice dell'EPUB in caratteri (A2): lo stato e le voci. */
export async function indiceInCaratteri(bookId: number) {
  const { data, error } = await api.GET('/api/v1/books/{book_id}/toc/characters', {
    params: { path: { book_id: bookId } },
  })
  if (error || !data) throw new Error('toc in characters not read')
  return data
}

/** Le evidenziazioni attive di un libro, coi loro caratteri (A2), tutte. */
export async function evidenziazioniDelLibro(bookId: number) {
  const tutte: { id: number; char_start: number | null; char_end: number | null; book_chars: number | null }[] = []
  for (let offset = 0, giri = 0; giri < 200; giri++) {
    const { data, error } = await api.GET('/api/v1/highlights', {
      params: { query: { book_id: bookId, limit: 1000, offset } },
    })
    if (error || !data) throw new Error('highlights not read')
    for (const h of data.items) tutte.push({ id: h.id, char_start: h.char_start, char_end: h.char_end, book_chars: h.book_chars })
    if (!data.pagination?.has_more) return tutte
    offset += data.items.length
  }
  return tutte
}

/** Tutti i «finito» della persona (la pagina principale, A6). */
export async function finitiDellaPersona(): Promise<{ book_id: number; day: string }[]> {
  const { data, error } = await api.GET('/api/v1/readings/finished')
  if (error || !data) throw new Error('finished history not read')
  return data.items
}

/** I caratteri per pagina di Kolibre (impostazione del server, le «pagine standard»). */
export async function caratteriPerPagina(): Promise<number> {
  const { data, error } = await api.GET('/api/v1/settings')
  if (error || !data) throw new Error('settings not read')
  return data.reading.page_count.chars_per_page
}

/** Il tetto del server agli id di una richiesta di titoli (MASSIMO_TITOLI). */
const TITOLI_PER_RICHIESTA = 500

/** Titolo, biblioteca, autori (nell'ordine del libro) e pagine dei libri letti: una
 * richiesta ogni 500 libri (POST /api/v1/books/titles), non una per libro. I
 * libri che non si possono leggere restano fuori. */
export async function titoliDeiLibri(
  ids: number[]
): Promise<Map<number, { title: string; library: string; authors: { author_id: number; name: string }[]; pages: number | null }>> {
  const fuori = new Map<number, { title: string; library: string; authors: { author_id: number; name: string }[]; pages: number | null }>()
  for (let i = 0; i < ids.length; i += TITOLI_PER_RICHIESTA) {
    const { data, error } = await api.POST('/api/v1/books/titles', { body: { book_ids: ids.slice(i, i + TITOLI_PER_RICHIESTA) } })
    if (error || !data) throw new Error('book titles not read')
    for (const b of data.books) fuori.set(b.book_id, { title: b.title, library: b.library_slug, authors: b.authors, pages: b.page_count ?? null })
  }
  return fuori
}
