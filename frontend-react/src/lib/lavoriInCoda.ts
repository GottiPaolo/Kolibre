// I lavori della coda del server, letti dal sito (tappa 3 del piano API,
// gruppo 2).
//
// **Da zero.** I comandi che passano una biblioteca intera (scansione,
// pagine, impronte, allineamento, percorsi, qualità, indice di ricerca,
// importazione) non lavorano più dentro la richiesta: il server mette in
// coda un lavoro e risponde subito, 202, col lavoro (la forma di
// `GET /api/v1/jobs/{id}`). Il sito poi chiede a che punto è, finché non
// finisce, e lo può fermare (`POST /api/v1/jobs/{id}/cancel`).
//
// Se un lavoro uguale per la stessa biblioteca c'è già, il server non ne
// avvia un secondo: risponde 409 `job_already_running`. Nei dettagli c'è
// sempre che cosa (`kind`, `library_slug`) e, solo per chi quel lavoro lo
// può vedere, il suo `job_id`: allora il sito mostra l'avanzamento di
// quello invece di dire soltanto «c'è già».
//
// Qui solo funzioni pure, senza il client: la prova
// `prove/i_lavori_in_coda.ts` le carica dal sorgente (con bustaErrori.ts,
// l'unico import).
import { erroreV1 } from './bustaErrori'

/** I campi di un lavoro che il sito legge (il resto della forma sta nello schema). */
export interface LavoroLetto {
  id: number
  kind: string
  status: string
  cancel_requested: boolean
  progress_current: number | null
  progress_total: number | null
  progress_message: string | null
  result: unknown
  error_code: string | null
  error_message: string | null
}

/** Il 409 di un lavoro già in coda o in corso, letto. */
export interface LavoroGiaInCorso {
  /** Null se chi chiede non può vedere quel lavoro. */
  jobId: number | null
  kind: string | null
  librarySlug: string | null
}

/** Il 409 `job_already_running` di una rotta v1, o null se l'errore è un altro. */
export function lavoroGiaInCorso(err: unknown): LavoroGiaInCorso | null {
  const v1 = erroreV1(err)
  if (!v1 || v1.code !== 'job_already_running') return null
  const { job_id, kind, library_slug } = v1.details as { job_id?: unknown; kind?: unknown; library_slug?: unknown }
  return {
    jobId: typeof job_id === 'number' && Number.isInteger(job_id) ? job_id : null,
    kind: typeof kind === 'string' ? kind : null,
    librarySlug: typeof library_slug === 'string' ? library_slug : null,
  }
}

/** Gli stati dopo i quali un lavoro non cambia più. */
export const STATI_FINALI = ['succeeded', 'failed', 'cancelled'] as const

export function lavoroFinito(job: Pick<LavoroLetto, 'status'> | null | undefined): boolean {
  return !!job && (STATI_FINALI as readonly string[]).includes(job.status)
}

/** Si può ancora chiedere di fermarlo: non è finito e nessuno l'ha già chiesto. */
export function lavoroFermabile(job: Pick<LavoroLetto, 'status' | 'cancel_requested'> | null | undefined): boolean {
  return !!job && !lavoroFinito(job) && !job.cancel_requested && job.status !== 'cancelling'
}

/**
 * Quanto è avanti, da 0 a 100, o null se non si sa (il lavoro non ha ancora
 * detto quanti sono, o sono zero). Un lavoro riuscito è al 100 anche se non
 * ha mai scritto l'avanzamento.
 */
export function percentualeDelLavoro(
  job: Pick<LavoroLetto, 'status' | 'progress_current' | 'progress_total'> | null | undefined
): number | null {
  if (!job) return null
  if (job.status === 'succeeded') return 100
  const totale = job.progress_total ?? 0
  if (totale <= 0) return null
  const fatti = Math.max(0, Math.min(job.progress_current ?? 0, totale))
  return Math.round((fatti / totale) * 100)
}

/** Il risultato del lavoro come dizionario (quello che il gestore ha restituito), o {}. */
export function risultatoDelLavoro(job: Pick<LavoroLetto, 'result'> | null | undefined): Record<string, unknown> {
  const r = job?.result
  return r && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : {}
}
