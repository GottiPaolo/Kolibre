// Le scritture della pagina Autori, sulle rotte v1 (`/api/v1/authors`,
// tappa 3 del piano API, parte 3b): l'autore si indica col suo id
// (`authors.id`), non piu' col nome. Gli errori arrivano nella busta di v1
// (`{error: {code, message, details}}`) e si leggono con lib/messaggiErrore.
import { api } from './api'
import { toast } from './toast'
import { t } from './i18n'
import type { AuthorDetail, AuthorImageResult, AuthorSummary } from '@/types/author'
import { percorsoDellAutore } from './indirizzi'
import { collectAllPages } from './v1Pages'
import { idDellAutorePerNome } from './autoriV1'
import type { JobAccepted } from './jobQueries'

/** Tutti gli autori che chi guarda vede (o di una biblioteca), pagina dopo pagina. */
export function fetchAllAuthors(library?: string | null): Promise<AuthorSummary[]> {
  return collectAllPages<AuthorSummary>(async (offset, limit) => {
    const { data, error } = await api.GET('/api/v1/authors', {
      params: { query: { ...(library ? { library_slug: library } : {}), limit, offset } },
    })
    if (error) throw error
    return data
  }, 5000, (a) => a.author_id)
}

/**
 * L'id dell'autore che si chiama `nome`, o null se chi guarda non lo vede.
 *
 * **Perche' un giro dal server.** Dalla 2.0 la pagina di un autore sta a
 * `/autori/{id}` (decisione Q9 del 03/12/2026: un nome cambia, un id no, e
 * l'indirizzo e' anche quello che finisce negli appunti). L'elenco e la
 * scheda degli autori portano l'id, e da li' si va con `apriAutore` senza
 * chiedere niente. Ma i libri portano gli autori come NOMI: per quelli l'id
 * si chiede all'elenco v1 col filtro `name=` (lib/autoriV1.ts dice perche'
 * l'elenco e non un link).
 */
export async function idDellAutore(nome: string): Promise<number | null> {
  if (!nome.trim()) return null
  // `name=` (dalla parte 3c): il server tiene l'autore con quel nome senza
  // badare alle maiuscole, e manda zero o un elemento invece dell'elenco.
  const { data, error } = await api.GET('/api/v1/authors', { params: { query: { name: nome, limit: 5 } } })
  if (error) throw error
  return idDellAutorePerNome(data.items, nome)
}

/** Va alla pagina di un autore: diritto a `/autori/{id}` quando l'id c'e'
 *  (l'elenco e la scheda degli autori lo portano), per nome solo quando
 *  manca. */
export function apriAutore(
  navigate: (percorso: string, opzioni?: { replace?: boolean }) => void,
  autore: { id?: number | null; name: string },
  opzioni?: { replace?: boolean },
): void {
  if (autore.id != null) navigate(percorsoDellAutore(autore.id), opzioni)
  else void apriAutorePerNome(navigate, autore.name, opzioni)
}

/** Va alla pagina dell'autore che si chiama `nome`; se non lo trova (un
 *  autore che non ha libri visibili), lo dice invece di tacere. */
export async function apriAutorePerNome(
  navigate: (percorso: string, opzioni?: { replace?: boolean }) => void,
  nome: string,
  opzioni?: { replace?: boolean },
): Promise<void> {
  let id: number | null = null
  try {
    id = await idDellAutore(nome)
  } catch {
    id = null
  }
  if (id != null) navigate(percorsoDellAutore(id), opzioni)
  else toast.error(t('authors.detail.notFoundByName', { name: nome }))
}

/**
 * Correzione manuale dei dati di un autore (`PATCH`). Accetta la biografia e
 * l'anagrafica (genere, nazionalita', nascita, morte, occupazione): un campo
 * assente non viene toccato, un campo presente e vuoto viene azzerato — ed e'
 * il modo per dire "questo riprendilo da Wikidata al prossimo giro".
 */
export async function updateAuthorFields(
  authorId: number,
  fields: Record<string, string | string[]>
): Promise<AuthorDetail> {
  const { data, error } = await api.PATCH('/api/v1/authors/{author_id}', {
    params: { path: { author_id: authorId } },
    body: fields as never,
  })
  if (error) throw error
  return data
}

export async function updateAuthorBio(authorId: number, fields: { bio_it?: string; bio_en?: string }): Promise<AuthorDetail> {
  const { data, error } = await api.PATCH('/api/v1/authors/{author_id}', {
    params: { path: { author_id: authorId } },
    body: fields,
  })
  if (error) throw error
  return data
}

export async function refreshAuthorFromWikipedia(authorId: number): Promise<AuthorDetail> {
  const { data, error } = await api.POST('/api/v1/authors/{author_id}/refresh-wikipedia', {
    params: { path: { author_id: authorId } },
  })
  if (error) throw error
  return data
}

export async function refreshAuthorFromWikipediaUrl(authorId: number, url: string): Promise<AuthorDetail> {
  // Lo scomparto lo sceglie il link stesso (de.wikipedia.org → tedesco).
  const { data, error } = await api.POST('/api/v1/authors/{author_id}/refresh-from-url', {
    params: { path: { author_id: authorId } },
    body: { url },
  })
  if (error) throw error
  return data
}

export async function searchAuthorImages(query: string): Promise<AuthorImageResult[]> {
  const { data, error } = await api.GET('/api/v1/authors/image-search', {
    params: { query: { q: query } },
  })
  if (error) throw error
  return data.items
}

export async function setAuthorPhotoFromUrl(authorId: number, url: string): Promise<AuthorDetail> {
  const { data, error } = await api.POST('/api/v1/authors/{author_id}/photo-from-url', {
    params: { path: { author_id: authorId } },
    body: { url },
  })
  if (error) throw error
  return data
}

export async function uploadAuthorPhoto(authorId: number, file: File): Promise<AuthorDetail> {
  const { data, error } = await api.PUT('/api/v1/authors/{author_id}/photo', {
    params: { path: { author_id: authorId } },
    // @ts-expect-error openapi-fetch vuole il body JSON-shaped anche per multipart; il bodySerializer sotto lo trasforma davvero.
    body: { file },
    bodySerializer() {
      const form = new FormData()
      form.append('file', file)
      return form
    },
  })
  if (error) throw error
  return data
}

export async function deleteAuthorPhoto(authorId: number): Promise<void> {
  const { error } = await api.DELETE('/api/v1/authors/{author_id}/photo', {
    params: { path: { author_id: authorId } },
  })
  if (error) throw error
}

/** Azzera la scheda (biografie, indirizzi, anagrafica, foto); l'autore e i
 *  suoi libri restano. */
export async function resetAuthorData(authorId: number): Promise<void> {
  const { error } = await api.DELETE('/api/v1/authors/{author_id}/metadata', {
    params: { path: { author_id: authorId } },
  })
  if (error) throw error
}

// --- Recupero Wikipedia di massa ---------------------------------------
//
// Il giro vive sul server: e' il lavoro `author.scrape_missing` della coda
// (corsia `network`). Si avvia con un 202 e si segue in `/api/v1/jobs`
// (components/LavoroInCoda.tsx); il resoconto lo legge lib/autoriV1.ts.

export const AUTHOR_SCRAPE_KIND = 'author.scrape_missing'

/**
 * Avvia il giro: l'id del lavoro da seguire, o `'nothing_to_do'` se il
 * server non ha trovato nessuno da provare (risponde 200, senza lavoro).
 * Il 409 `job_already_running` si solleva: lo legge `avviaUnLavoro`.
 */
export async function startScrapeMissingAuthors(force: boolean): Promise<number | 'nothing_to_do'> {
  const { data, error } = await api.POST('/api/v1/authors/scrape-missing', {
    body: { force },
  })
  if (error) throw error
  if ('job' in data) return (data as JobAccepted).job.id
  return 'nothing_to_do'
}
