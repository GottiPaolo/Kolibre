import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { components } from '@/api/schema'

/**
 * «Converti formato» per più libri: il giro vive SUL SERVER
 * (backend/app/services/bulk_convert_job.py), come l'importazione in blocco
 * di Ingest. Chiudere la pagina non lo ferma; riaprendola lo si ritrova.
 *
 * Lo stato ha la forma comune dei lavori in sottofondo
 * (services/background_jobs.py): tipo, chi l'ha avviato, inizio/fine,
 * totale/fatti/riusciti/falliti/saltati, libro corrente, errori e saltati col
 * motivo, interrotto sì/no. È la forma che un futuro pannello dei lavori
 * leggerà per tutti.
 */
export type BulkConvertJob = components['schemas']['StatoConversioneInBlocco']

export const BULK_CONVERT_JOB_KEY = ['bulk-convert-job'] as const

export function useBulkConvertJob() {
  return useQuery({
    queryKey: BULK_CONVERT_JOB_KEY,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/kolibre/books/convert-job')
      if (error) throw error
      return data
    },
    // Ogni secondo solo mentre lavora. A riposo nessun giro periodico: il
    // primo caricamento (e il ritorno sulla scheda) basta a ritrovare un
    // lavoro avviato prima di chiudere il browser, e chi lo avvia da qui
    // invalida la chiave.
    refetchInterval: (q) => ((q.state.data as BulkConvertJob | undefined)?.running ? 1000 : false),
  })
}

export async function startBulkConvertJob(library: string, bookIds: number[], targetFormat: string) {
  const { data, error } = await api.POST('/api/kolibre/books/convert-job', {
    params: { query: { library } },
    body: { book_ids: bookIds, target_format: targetFormat },
  })
  if (error) throw error
  return data
}

export async function stopBulkConvertJob(): Promise<void> {
  const { error } = await api.POST('/api/kolibre/books/convert-job/stop', {})
  if (error) throw error
}

// Il giro appena avviato da questa scheda: il riepilogo finale gli spetta
// anche se finisce prima che l'indicatore l'abbia mai visto girare (un giro
// di due libri già tutti nel formato dura un istante).
let expectedSummary: string | null = null

export function expectSummaryFor(jobId: string): void {
  expectedSummary = jobId
}

export function isExpectedSummary(jobId: string | null | undefined): boolean {
  return !!jobId && expectedSummary === jobId
}

export function clearExpectedSummary(): void {
  expectedSummary = null
}
