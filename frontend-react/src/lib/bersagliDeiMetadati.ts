// A che cosa si applicano i metadati trovati online: un libro, o una voce
// in ingest (piano dei metadati, tappa M5, D7). I due dialoghi della scelta
// (MetadataSearchResultsDialog, MetadataComparisonDialog) parlano con un
// «bersaglio» e non sanno quale dei due e': la ricerca, i valori di adesso,
// l'applicazione e la copertina attuale cambiano, le regole no.
import { api } from './api'
import { bookCoverUrl } from './bookFields'
import type { Book, MetadataCandidate } from '@/types/library'
import type { components } from '@/api/schema'
import type { Campo } from './sceltaDeiMetadati'

export type EsitoDellaFonte = components['schemas']['MetadataSource']

export interface RisultatoDellaRicerca {
  candidates: MetadataCandidate[]
  fonti: EsitoDellaFonte[]
  cached: boolean
  fetchedAt: string | null
  confidence: 'sure' | 'doubtful'
}

export interface BersaglioDeiMetadati {
  /** Per la chiave di React e i titoli. */
  chiave: string
  /** Il libro, quando il bersaglio e' un libro (la casella della copertina
   *  nel file, tappa M7b); per una voce in ingest non c'e'. */
  bookId?: number
  titolo: string
  cerca: (refresh: boolean) => Promise<RisultatoDellaRicerca>
  valoriAttuali: () => Promise<Partial<Record<Campo, unknown>>>
  /** Torna i campi che aspettano l'importazione (solo per una voce). */
  applica: (corpo: Record<string, unknown>) => Promise<{ inAttesa: string[] }>
  copertinaAttuale: string | null
  /** Le copertine per l'ISBN del libro, quando le fonti ne hanno. */
  copertinePerIsbn?: () => Promise<{ cover_url: string; source?: string | null }[]>
  /** «Nessuno di questi» (solo per una voce in ingest, decisione 9 del
   *  23/12/2026): nessun candidato va bene, e la voce si importa coi dati
   *  del suo file. */
  nessuno?: () => Promise<void>
}

export function bersaglioDelLibro(book: Book): BersaglioDeiMetadati {
  return {
    chiave: `libro-${book.id}`,
    bookId: book.id,
    titolo: book.title,
    async cerca(refresh) {
      const { data, error } = await api.POST('/api/v1/books/{book_id}/metadata-candidates/fetch', {
        params: { path: { book_id: book.id } },
        body: { refresh },
      })
      if (error) throw error
      return {
        candidates: data.candidates,
        fonti: data.sources,
        cached: data.cached,
        fetchedAt: data.fetched_at ?? null,
        confidence: data.confidence,
      }
    },
    async valoriAttuali() {
      const { data, error } = await api.GET('/api/v1/books/{book_id}', { params: { path: { book_id: book.id } } })
      if (error) throw error
      return {
        title: data.title,
        subtitle: data.subtitle,
        authors: data.authors,
        contributors: data.contributors,
        publisher: data.publisher,
        collection: data.collection,
        collection_number: data.collection_number,
        pub_date: data.pub_date,
        first_published: data.first_published,
        language: data.languages?.[0] ?? null,
        original_title: data.original_title,
        original_language: data.original_language,
        identifiers: data.identifiers,
        description: data.description,
        tags: data.tags,
      }
    },
    async applica(corpo) {
      const { error } = await api.POST('/api/v1/books/{book_id}/apply-metadata', {
        params: { path: { book_id: book.id } },
        body: corpo as components['schemas']['ApplyMetadataRequest'],
      })
      if (error) throw error
      return { inAttesa: [] }
    },
    copertinaAttuale: book.has_cover ? bookCoverUrl(book) : null,
    async copertinePerIsbn() {
      const isbn = book.identifiers?.isbn
      if (!isbn) return []
      const { data, error } = await api.GET('/api/v1/books/{book_id}/cover-candidates', {
        params: { path: { book_id: book.id }, query: { isbn } },
      })
      if (error) return []
      return data.candidates.filter((c): c is { cover_url: string; source: string | null } => !!c.cover_url)
    },
  }
}

export type VoceDiIngest = components['schemas']['IngestItem']

export function bersaglioDellaVoce(voce: VoceDiIngest, copertina: string | null): BersaglioDeiMetadati {
  return {
    chiave: `voce-${voce.id}`,
    titolo: voce.title,
    async cerca(refresh) {
      const { data, error } = await api.POST('/api/v1/ingest/{ingest_id}/metadata-candidates/fetch', {
        params: { path: { ingest_id: voce.id } },
        body: { refresh },
      })
      if (error) throw error
      return {
        candidates: data.candidates,
        fonti: data.sources,
        cached: data.cached,
        fetchedAt: data.fetched_at ?? null,
        confidence: data.confidence,
      }
    },
    async valoriAttuali() {
      return {
        title: voce.title === voce.isbn ? null : voce.title,
        authors: voce.authors,
        description: voce.description,
        tags: voce.tags,
        language: voce.language,
        identifiers: voce.isbn ? { isbn: voce.isbn } : {},
      }
    },
    async applica(corpo) {
      const { data, error } = await api.POST('/api/v1/ingest/{ingest_id}/apply-metadata', {
        params: { path: { ingest_id: voce.id } },
        body: corpo as components['schemas']['ApplyMetadataRequest'],
      })
      if (error) throw error
      return { inAttesa: data.pending_fields }
    },
    async nessuno() {
      const { error } = await api.POST('/api/v1/ingest/{ingest_id}/metadata-candidates/dismiss', {
        params: { path: { ingest_id: voce.id } },
      })
      if (error) throw error
    },
    copertinaAttuale: copertina,
  }
}
