// Le azioni della pagina Ingest, da `/api/v1/ingest` (tappa 3 del piano API,
// gruppo 2; backend/app/api/ingest_v1.py). upload e file richiedono auth
// (header Authorization O ?token=): il client `api` inietta l'header su
// ogni richiesta, e il file aperto dal browser porta il token in query.
import { api, withBackendUrl } from './api'
import { ensureAuthToken } from './auth'
import type { components } from '@/api/schema'
import type { IngestedBook, IngestUploadResult } from '@/types/ingest'

export type IngestUploadResponse = IngestUploadResult

// Multipart con più file sotto lo stesso campo 'files' — stesso pattern di
// uploadAuthorPhoto in authorActions.ts (bodySerializer forza il body reale
// a FormData; openapi-fetch vuole comunque un body "JSON-shaped" a livello
// di tipi, da cui il cast qui sotto).
export async function uploadIngestFiles(files: File[]): Promise<IngestUploadResponse> {
  const { data, error } = await api.POST('/api/v1/ingest/upload', {
    // @ts-expect-error vedi commento sopra — il vero body arriva da bodySerializer
    body: { files },
    bodySerializer() {
      const form = new FormData()
      files.forEach((file) => form.append('files', file))
      return form
    },
  })
  if (error) throw error
  return data
}

/**
 * Le correzioni ai metadati di una voce prima di importarla
 * (`PATCH /api/v1/ingest/{id}`): un campo omesso non si tocca, uno a `null`
 * (o `[]`) si svuota. Torna la voce corretta. Prima le correzioni restavano
 * nel browser e partivano con l'importazione; ora si salvano subito sul
 * server, e l'importazione usa i metadati che la voce ha.
 */
export type IngestItemUpdate = components['schemas']['IngestItemUpdate']

export async function updateIngestItem(id: number, patch: IngestItemUpdate): Promise<IngestedBook> {
  const { data, error } = await api.PATCH('/api/v1/ingest/{ingest_id}', {
    params: { path: { ingest_id: id } },
    body: patch,
  })
  if (error) throw error
  return data
}

// Il server prende la voce (in attesa -> in importazione) prima di muovere
// il file: un 409 `ingest_item_not_pending` vuol dire che è già in
// importazione o non più disponibile (doppio click, o importata da
// un'altra richiesta).
export async function importIngestBook(id: number, librarySlug: string): Promise<{ book_id: number }> {
  const { data, error } = await api.POST('/api/v1/ingest/{ingest_id}/import', {
    params: { path: { ingest_id: id } },
    body: { library_slug: librarySlug },
  })
  if (error) throw error
  return data
}

// "Scarta": elimina il file sorgente E la voce — irreversibile, va
// confermato dal chiamante prima di invocarlo.
export async function discardIngestItem(id: number): Promise<void> {
  const { error } = await api.DELETE('/api/v1/ingest/{ingest_id}', {
    params: { path: { ingest_id: id } },
  })
  if (error) throw error
}

/** Scarta piu' voci in una richiesta: ognuna per conto suo, e quelle che non
 * si sono potute scartare tornano in `failed` col motivo. */
export type IngestBulkDeleteResult = components['schemas']['BulkDeleteResult']

export async function discardIngestItems(ids: number[]): Promise<IngestBulkDeleteResult> {
  const { data, error } = await api.POST('/api/v1/ingest/bulk-delete', { body: { ingest_ids: ids } })
  if (error) throw error
  return data
}

// URL diretto al file grezzo in attesa, per l'apertura in una nuova scheda o
// lo scaricamento. Serve il token in query perché window.open() non può
// impostare un header Authorization.
export async function ingestFileUrl(id: number): Promise<string> {
  const token = await ensureAuthToken()
  const query = token ? `?token=${encodeURIComponent(token)}` : ''
  return withBackendUrl(`/api/v1/ingest/${id}/file${query}`)
}
