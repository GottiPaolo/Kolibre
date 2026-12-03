// Le scritture della pagina Autori.
//
// Dal 05/11/2026 **nessuna asserzione**: tutti questi endpoint dichiarano la
// forma della loro risposta, quindi il tipo di `data` è già quello giusto.
// Erano nove `as unknown as` più un cast sullo stato del recupero.
import { api } from './api'
import { toast } from './toast'
import { t } from './i18n'
import type { AuthorDetail, AuthorImageResult, ScrapeJobStatus } from '@/types/author'
import { percorsoDellAutore } from './indirizzi'

/**
 * L'indirizzo della pagina di un autore, dal suo nome.
 *
 * **Perche' un giro dal server.** Dalla 2.0 la pagina di un autore sta a
 * `/autori/{id}` (decisione Q9 del 03/12/2026: un nome cambia, un id no, e
 * l'indirizzo e' anche quello che finisce negli appunti). L'elenco e la
 * scheda degli autori portano l'id (D7b), e da li' si va con `apriAutore`
 * senza chiedere niente. Ma i libri portano gli autori come NOMI (cosi' le
 * statistiche e la pagina delle entita'): per quelli l'id lo sa `GET
 * /api/kolibre/link/di-un-autore?nome=`, che risponde l'indirizzo gia'
 * composto. Un giro di rete per clic, solo quando si clicca.
 */
export async function percorsoDellAutorePerNome(nome: string): Promise<string | null> {
  const { data } = await api.GET('/api/kolibre/link/di-un-autore', {
    params: { query: { nome } },
  })
  return data?.percorso ?? null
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

/** Va alla pagina dell'autore che si chiama `nome`; se il server non lo
 *  trova (un autore che non ha libri visibili), lo dice invece di tacere. */
export async function apriAutorePerNome(
  navigate: (percorso: string, opzioni?: { replace?: boolean }) => void,
  nome: string,
  opzioni?: { replace?: boolean },
): Promise<void> {
  const percorso = await percorsoDellAutorePerNome(nome)
  if (percorso) navigate(percorso, opzioni)
  else toast.error(t('authors.detail.notFoundByName', { name: nome }))
}

/**
 * Correzione manuale dei dati di un autore. Accetta la biografia e
 * l'anagrafica (genere, nazionalita', nascita, morte, occupazione): un campo
 * assente non viene toccato, un campo presente e vuoto viene azzerato — ed e'
 * il modo per dire "questo riprendilo da Wikidata al prossimo giro".
 */
export async function updateAuthorFields(
  name: string,
  fields: Record<string, string | string[]>
): Promise<AuthorDetail> {
  const { data, error } = await api.PUT('/api/kolibre/authors/{name}', {
    params: { path: { name } },
    body: fields as never,
  })
  if (error) throw error
  return data
}

export async function updateAuthorBio(name: string, fields: { bio_it?: string; bio_en?: string }): Promise<AuthorDetail> {
  const { data, error } = await api.PUT('/api/kolibre/authors/{name}', {
    params: { path: { name } },
    body: fields,
  })
  if (error) throw error
  return data
}

export async function refreshAuthorFromWikipedia(name: string): Promise<AuthorDetail> {
  const { data, error } = await api.POST('/api/kolibre/authors/{name}/refresh', {
    params: { path: { name } },
  })
  if (error) throw error
  return data
}

export async function refreshAuthorFromWikipediaUrl(name: string, url: string): Promise<AuthorDetail> {
  // Lo scomparto lo sceglie il link stesso (de.wikipedia.org → tedesco):
  // dal 23/11/2026 il server ignora il vecchio target_lang.
  const { data, error } = await api.POST('/api/kolibre/authors/{name}/refresh-from-url', {
    params: { path: { name } },
    body: { url },
  })
  if (error) throw error
  return data
}

export async function searchAuthorImages(query: string): Promise<AuthorImageResult[]> {
  const { data, error } = await api.GET('/api/kolibre/authors/image-search', {
    params: { query: { q: query } },
  })
  if (error) throw error
  return data
}

export async function setAuthorPhotoFromUrl(name: string, url: string): Promise<AuthorDetail> {
  const { data, error } = await api.POST('/api/kolibre/authors/{name}/photo-from-url', {
    params: { path: { name } },
    body: { url },
  })
  if (error) throw error
  return data
}

export async function uploadAuthorPhoto(name: string, file: File): Promise<AuthorDetail> {
  const { data, error } = await api.POST('/api/kolibre/authors/{name}/photo', {
    params: { path: { name } },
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

export async function deleteAuthorPhoto(name: string): Promise<void> {
  const { error } = await api.DELETE('/api/kolibre/authors/{name}/photo', {
    params: { path: { name } },
  })
  if (error) throw error
}

export async function resetAuthorData(name: string): Promise<void> {
  const { error } = await api.DELETE('/api/kolibre/authors/{name}', {
    params: { path: { name } },
  })
  if (error) throw error
}

// --- Recupero Wikipedia di massa ---------------------------------------
//
// Il giro vive sul server (backend/app/services/author_scrape_job.py), non
// più come ciclo in questa pagina: sopravvive a cambio pagina, ricarica e
// chiusura del browser, e la guardia "ce n'è già uno in corso" sta in un
// posto che il rimontaggio di un componente non può azzerare.

export async function startScrapeMissingAuthors(force: boolean): Promise<'started' | 'nothing_to_do'> {
  const { data, error } = await api.POST('/api/kolibre/authors/scrape-missing', {
    params: { query: { force } },
  })
  if (error) throw error
  return data.status
}

export async function fetchScrapeAuthorsStatus(): Promise<ScrapeJobStatus> {
  const { data, error } = await api.GET('/api/kolibre/authors/scrape-status', {})
  if (error) throw error
  return data
}
