// Il client dei lavori della coda: `GET /api/v1/jobs/{id}` e
// `POST /api/v1/jobs/{id}/cancel`. Le regole (finito, fermabile,
// percentuale, il 409 di un lavoro già in corso) stanno in lavoriInCoda.ts.
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { components } from '@/api/schema'
import { lavoroFinito } from './lavoriInCoda'

export type Job = components['schemas']['Lavoro']
export type JobAccepted = components['schemas']['JobAccepted']

export function jobKey(jobId: number | null | undefined) {
  return ['job', jobId ?? null] as const
}

/**
 * Un lavoro, riletto ogni secondo finché non finisce. Finito, non si rilegge
 * più: non cambia.
 */
export function useJob(jobId: number | null | undefined) {
  return useQuery({
    queryKey: jobKey(jobId),
    enabled: jobId != null,
    queryFn: async (): Promise<Job> => {
      const { data, error } = await api.GET('/api/v1/jobs/{job_id}', { params: { path: { job_id: jobId! } } })
      if (error) throw error
      return data as Job
    },
    refetchInterval: (q) => (lavoroFinito(q.state.data as Job | undefined) ? false : 1000),
  })
}

/**
 * L'ultimo lavoro di un tipo che chi guarda vede (in corso o finito), o
 * null: per ritrovare un lavoro avviato prima di chiudere la pagina, e il
 * risultato dell'ultimo giro. Si rilegge ogni secondo mentre lavora, ogni
 * quindici a riposo (per accorgersi di un lavoro avviato da un'altra scheda).
 */
export function useUltimoLavoro(kind: string) {
  return useQuery({
    queryKey: ['ultimo-lavoro', kind],
    queryFn: async (): Promise<Job | null> => {
      const { data, error } = await api.GET('/api/v1/jobs', { params: { query: { kind, limit: 1 } } })
      if (error) throw error
      return (data.items[0] as Job | undefined) ?? null
    },
    refetchInterval: (q) => {
      const job = q.state.data as Job | null | undefined
      return job && !lavoroFinito(job) ? 1000 : 15000
    },
  })
}

/** Gli stati di un lavoro non ancora finito (services/jobs.ACTIVE). */
const STATI_ATTIVI = 'scheduled,queued,running,cancelling'

/**
 * I lavori non finiti di una biblioteca (`GET /api/v1/jobs?library_slug=`):
 * tornando sulla pagina si ritrova il lavoro avviato prima, che intanto ha
 * continuato. Si rilegge ogni cinque secondi, per accorgersi anche di un
 * lavoro avviato da un'altra scheda.
 */
export function useLavoriAttiviDellaBiblioteca(slug: string | null | undefined) {
  return useQuery({
    queryKey: ['lavori-attivi', slug ?? null],
    enabled: !!slug,
    queryFn: async (): Promise<Job[]> => {
      const { data, error } = await api.GET('/api/v1/jobs', {
        params: { query: { library_slug: slug!, status: STATI_ATTIVI, limit: 50 } },
      })
      if (error) throw error
      return data.items as Job[]
    },
    refetchInterval: 5000,
  })
}

export async function cancelJob(jobId: number): Promise<Job> {
  const { data, error } = await api.POST('/api/v1/jobs/{job_id}/cancel', { params: { path: { job_id: jobId } } })
  if (error) throw error
  return data as Job
}
