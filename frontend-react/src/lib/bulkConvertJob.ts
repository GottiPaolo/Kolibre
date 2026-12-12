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
export type BulkConvertJob = components['schemas']['BulkConvertStatus']

export const BULK_CONVERT_JOB_KEY = ['bulk-convert-job'] as const

export function useBulkConvertJob() {
  return useQuery({
    queryKey: BULK_CONVERT_JOB_KEY,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/books/bulk-convert')
      if (error) throw error
      return data as BulkConvertJob
    },
    // Ogni secondo solo mentre lavora. A riposo nessun giro periodico: il
    // primo caricamento (e il ritorno sulla scheda) basta a ritrovare un
    // lavoro avviato prima di chiudere il browser, e chi lo avvia da qui
    // invalida la chiave.
    refetchInterval: (q) => ((q.state.data as BulkConvertJob | undefined)?.running ? 1000 : false),
  })
}

/**
 * Fa partire il giro: `POST /api/v1/books/bulk-convert` risponde subito,
 * 202, col lavoro della coda. Torna l'id del lavoro e quanti libri (un id
 * ripetuto conta una volta, come sul server). Lo stato libro per libro e'
 * `GET /api/v1/books/bulk-convert`; si ferma come ogni lavoro della coda,
 * con `POST /api/v1/jobs/{id}/cancel`.
 */
export async function startBulkConvertJob(bookIds: number[], targetFormat: string): Promise<{ job_id: number; total: number }> {
  const { data, error } = await api.POST('/api/v1/books/bulk-convert', {
    body: { book_ids: bookIds, target_format: targetFormat },
  })
  if (error) throw error
  const { job } = data as components['schemas']['JobAccepted']
  return { job_id: job.id, total: new Set(bookIds).size }
}

export async function stopBulkConvertJob(jobId: number): Promise<void> {
  const { error } = await api.POST('/api/v1/jobs/{job_id}/cancel', { params: { path: { job_id: jobId } } })
  if (error) throw error
}

// Il giro appena avviato da questa scheda: il riepilogo finale gli spetta
// anche se finisce prima che l'indicatore l'abbia mai visto girare (un giro
// di due libri già tutti nel formato dura un istante).
let expectedSummary: number | null = null

export function expectSummaryFor(jobId: number): void {
  expectedSummary = jobId
}

export function isExpectedSummary(jobId: number | null | undefined): boolean {
  return !!jobId && expectedSummary === jobId
}

export function clearExpectedSummary(): void {
  expectedSummary = null
}
