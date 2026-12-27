// Funzioni di scrittura sul libro. Dalla tappa 3 del piano API (gruppo 1)
// passano da `/api/v1/books` (backend/app/api/books_v1.py e
// books_v1_actions.py): stessi gesti di prima, coi nomi e la busta degli
// errori di v1. Restano sulla rotta vecchia, perche' v1 non le ha ancora,
// due cose: l'eliminazione di un formato e la conversione che scarica il
// file senza aggiungerlo al libro (vedi i commenti sulle due funzioni).
//
// Il client `api` inietta l'header su ogni richiesta, mentre i percorsi che
// non passano da lui — l'URL di download aperto con window.open e il fetch
// grezzo della conversione — devono procurarsi il token da soli, vedi sotto.
import { testoDelServer } from './bustaErrori'
import { api, withBackendUrl } from './api'
import { authHeaders } from './auth'
import { indirizzoPerUnLink } from './linkConToken'
import type { Book, MetadataCandidate, TocEntry } from '@/types/library'
import { alreadyInTarget, type CopyResult } from './copyOutcome'
import { toV1BookFields } from './bookPatch'
import type { components } from '@/api/schema'

export type LibroMessoNelCestino = components['schemas']['BookTrashed']

/**
 * Cambia i campi mandati (PATCH: un campo omesso non si tocca, `null` lo
 * svuota). `fields` ha i nomi dei dialoghi (`author`, `pubdate`,
 * `#etichetta`...): la traduzione nei nomi di v1 sta in lib/bookPatch.ts.
 */
export async function updateBookMetadata(
  bookId: number,
  fields: Record<string, unknown>
): Promise<void> {
  const { error } = await api.PATCH('/api/v1/books/{book_id}', {
    params: { path: { book_id: bookId } },
    body: toV1BookFields(fields) as Record<string, unknown>,
  })
  if (error) throw error
}

// Gli stessi campi su molti libri, in UNA richiesta: il lavoro vive sul
// server (una transazione sola su metadata.db) invece di essere un ciclo di
// PUT nel browser, che su qualche centinaio di libri vuol dire altrettante
// richieste e un'operazione che muore se si cambia scheda.
export async function bulkUpdateBooksMetadata(
  ids: number[],
  changes: { fields?: Record<string, unknown>; tagsAdd?: string[]; tagsRemove?: string[] }
): Promise<number> {
  const { data, error } = await api.POST('/api/v1/books/bulk-update', {
    body: {
      book_ids: ids,
      fields: toV1BookFields(changes.fields ?? {}),
      tags_add: changes.tagsAdd ?? [],
      tags_remove: changes.tagsRemove ?? [],
    },
  })
  if (error) throw error
  return (data as components['schemas']['BulkUpdateResult'] | undefined)?.updated ?? 0
}

export async function deleteBook(bookId: number): Promise<LibroMessoNelCestino> {
  const { data, error } = await api.DELETE('/api/v1/books/{book_id}', {
    params: { path: { book_id: bookId } },
  })
  if (error) throw error
  return data as LibroMessoNelCestino
}

export async function deleteBookFormat(bookId: number, format: string): Promise<void> {
  const { error } = await api.DELETE('/api/v1/books/{book_id}/formats/{format}', {
    params: { path: { book_id: bookId, format } },
  })
  if (error) throw error
}

// Il percorso del file di un formato, senza credenziali: per il fetch del
// lettore, che manda l'intestazione.
export function downloadFormatPath(bookId: number, format?: string): string {
  const params = new URLSearchParams()
  if (format) params.set('format', format)
  const q = params.toString()
  return `/api/v1/books/${bookId}/download${q ? `?${q}` : ''}`
}

// L'indirizzo da aprire nel browser per «Scarica», col token di 5 minuti
// chiesto adesso (S5, passo P3: la sessione non va piu' nell'indirizzo).
export async function downloadFormatLink(bookId: number, format?: string): Promise<string> {
  return indirizzoPerUnLink(downloadFormatPath(bookId, format))
}

/** Come e' andata una delle fonti interrogate (`ok`, `error`, `quota`, `slow`). */
export type EsitoFonte = components['schemas']['MetadataSource']

/**
 * Cerca i metadati del libro nelle fonti esterne
 * (`POST /api/v1/books/{id}/metadata-candidates/fetch`).
 *
 * Il server tiene l'ultima ricerca del libro per 30 giorni senza utilizzo
 * (D6) e, se titolo e autore sono ancora quelli, la rimanda senza
 * interrogare le fonti (`cached`, con la data in `fetchedAt`). «Cerca di
 * nuovo» passa `refresh` e chiede una ricerca nuova.
 */
export async function cercaMetadatiOnline(
  bookId: number,
  refresh = false
): Promise<{ candidates: MetadataCandidate[]; fonti: EsitoFonte[]; cached: boolean; fetchedAt: string | null }> {
  const { data, error } = await api.POST('/api/v1/books/{book_id}/metadata-candidates/fetch', {
    params: { path: { book_id: bookId } },
    body: { refresh },
  })
  if (error) throw error
  const trovati = data as components['schemas']['MetadataCandidates']
  return {
    candidates: trovati.candidates,
    fonti: trovati.sources,
    cached: trovati.cached,
    fetchedAt: trovati.fetched_at ?? null,
  }
}

/** Solo i candidati, per chi non ha niente da fare con gli esiti delle fonti. */
export async function searchMetadataOnline(bookId: number): Promise<MetadataCandidate[]> {
  return (await cercaMetadatiOnline(bookId)).candidates
}

/** La copertina proposta dal comando «Scarica copertina»: solo
 *  un'anteprima, il server non ha salvato niente. */
export interface CoverPreview {
  found: boolean
  cover_url?: string | null
  source?: string | null
}

export async function findCoverByIsbn(bookId: number, isbn: string): Promise<CoverPreview> {
  const { data, error } = await api.GET('/api/v1/books/{book_id}/cover-candidates', {
    params: { path: { book_id: bookId }, query: { isbn } },
  })
  if (error) throw error
  const prima = (data as components['schemas']['CoverCandidates']).candidates[0]
  return prima ? { found: true, cover_url: prima.cover_url, source: prima.source } : { found: false, cover_url: null, source: null }
}

/**
 * I valori da applicare, coi nomi di v1 (`POST .../apply-metadata` senza
 * `candidate_id`: si applicano i valori scritti qui). Solo i valori non
 * vuoti; identificatori e tag si aggiungono a quelli che il libro ha.
 */
export type ApplyMetadataPayload = Omit<components['schemas']['ApplyMetadataRequest'], 'candidate_id' | 'fields'>

export async function applyOnlineMetadata(
  bookId: number,
  payload: ApplyMetadataPayload,
): Promise<components['schemas']['AppliedMetadata']> {
  const { data, error } = await api.POST('/api/v1/books/{book_id}/apply-metadata', {
    params: { path: { book_id: bookId } },
    body: payload,
  })
  if (error) throw error
  // Con una copertina: `cover_applied` dice se e' stata messa, e
  // `cover_error` perche' no (M8). Gli altri campi restano applicati.
  return data as components['schemas']['AppliedMetadata']
}

/**
 * La copertina da un file (M8): PUT multipart, con `cover_in_file` (la
 * casella «anche nel file EPUB», per questa volta) solo se accesa. Un
 * rifiuto (413 `cover_too_large`, 422 `image_too_many_pixels` o
 * `unsupported_image_format`, 422 `validation_error`) lascia la copertina
 * di prima: si rilancia la busta, e chi chiama legge il codice.
 */
export async function uploadBookCover(bookId: number, file: File, coverInFile: boolean): Promise<void> {
  const { error } = await api.PUT('/api/v1/books/{book_id}/cover', {
    params: { path: { book_id: bookId } },
    // @ts-expect-error openapi-fetch vuole il body JSON-shaped anche per multipart; il bodySerializer sotto lo trasforma davvero.
    body: { file },
    bodySerializer() {
      const form = new FormData()
      form.append('file', file)
      if (coverInFile) form.append('cover_in_file', 'true')
      return form
    },
  })
  if (error) throw error
}

export interface ConvertResult {
  addedAsFormat: boolean
  format?: string
  size?: number
  blob?: Blob
  filename?: string
}

export async function convertBookFormat(
  bookId: number,
  sourceFormat: string,
  targetFormat: string,
  addAsFormat: boolean
): Promise<ConvertResult> {
  if (addAsFormat) {
    const { data, error } = await api.POST('/api/v1/books/{book_id}/convert', {
      params: { path: { book_id: bookId } },
      body: { source_format: sourceFormat, target_format: targetFormat.toLowerCase() },
    })
    if (error) throw error
    const fatto = data as components['schemas']['ConvertedFormat']
    return { addedAsFormat: true, format: fatto.format, size: fatto.size_bytes }
  }

  // «Converti e scarica» (`/convert/file`): il file convertito torna come
  // risposta, il libro non cambia. Risposta binaria — il client
  // openapi-fetch tenterebbe di fare JSON.parse, quindi qui serve un fetch
  // grezzo, stesso baseUrl/URL del client tipizzato.
  const response = await fetch(withBackendUrl(`/api/v1/books/${bookId}/convert/file`), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
    body: JSON.stringify({ source_format: sourceFormat, target_format: targetFormat.toLowerCase() }),
  })
  if (!response.ok) {
    let detail = `Conversione fallita (${response.status})`
    try {
      // La busta degli errori di v1: `{"error": {"code", "message"}}`.
      const body = await response.json()
      detail = testoDelServer(body) ?? detail
    } catch {
      // risposta non JSON, mantieni il messaggio generico
    }
    throw new Error(detail)
  }
  const disposition = response.headers.get('Content-Disposition') ?? ''
  const match = /filename="?([^"]+)"?/.exec(disposition)
  const blob = await response.blob()
  return { addedAsFormat: false, blob, filename: match?.[1] }
}

/**
 * Copia (`deleteSource` falso) o sposta (vero) un libro in un'altra
 * biblioteca: `POST /api/v1/books/{id}/copy` o `/move`. Il libro sa da se'
 * in quale biblioteca sta: basta la biblioteca d'arrivo.
 */
export async function copyBookToLibrary(
  bookId: number,
  targetFolder: string,
  deleteSource: boolean
): Promise<CopyResult> {
  const corpo = { params: { path: { book_id: bookId } }, body: { target_library_slug: targetFolder } }
  const { data, error } = deleteSource
    ? await api.POST('/api/v1/books/{book_id}/move', corpo)
    : await api.POST('/api/v1/books/{book_id}/copy', corpo)
  if (error) {
    // Il libro c'è già nella destinazione (stesso file): non è un fallimento
    // ma un esito, e chi chiama lo dice in modo suo. Vedi lib/copyOutcome.ts.
    const skipped = alreadyInTarget(error)
    if (skipped) return skipped
    throw error
  }
  const fatto = data as components['schemas']['TransferredBook']
  return { status: 'copied', bookId: fatto.book_id, formats: fatto.formats }
}

// Chiede i tre campi che usa, non un `TocEntry` intero: chi salva passa le
// righe dell'editor, che portano anche un `_key` suo e non hanno motivo di
// somigliare in tutto alla voce che arriva dal server.
export async function saveBookToc(
  bookId: number,
  format: string,
  entries: { title: string; dest: string; level: number }[]
): Promise<void> {
  const { error } = await api.PUT('/api/v1/books/{book_id}/toc', {
    params: { path: { book_id: bookId } },
    body: {
      format: format as 'EPUB' | 'PDF',
      entries: entries.map(({ title, dest, level }) => ({ title, dest, level })),
    },
  })
  if (error) throw error
}

/** Un indice costruito dalla struttura del libro, da rivedere: non si salva. */
export async function generateBookToc(bookId: number, mode: 'major_headings' | 'all_headings' | 'files'): Promise<TocEntry[]> {
  const { data, error } = await api.POST('/api/v1/books/{book_id}/toc/generate-preview', {
    params: { path: { book_id: bookId }, query: { format: 'EPUB' } },
    body: { mode },
  })
  if (error) throw error
  return (data as components['schemas']['BookToc']).entries
}

export async function createTocAnchor(
  bookId: number,
  href: string,
  path: number[]
): Promise<string> {
  const { data, error } = await api.POST('/api/v1/books/{book_id}/toc/anchors', {
    params: { path: { book_id: bookId }, query: { format: 'EPUB' } },
    body: { href, path },
  })
  if (error) throw error
  return (data as components['schemas']['TocAnchor']).anchor_id
}

export function pickPreferredFormat(formats: string[]): string {
  const priority = ['EPUB', 'MOBI', 'PDF', 'AZW3', 'FB2', 'TXT']
  for (const p of priority) if (formats.includes(p)) return p
  return formats[0]
}

/**
 * La cartella della biblioteca di un libro: dal libro di v1 la dice sempre
 * (`library_slug`). Il giro al contrario di prima (cercare la biblioteca
 * dal nome mostrato) non serve piu'.
 */
export function resolveBookLibraryFolder(book: Pick<Book, 'library_slug'>): string {
  return book.library_slug
}

