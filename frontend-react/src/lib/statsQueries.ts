import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { components } from '@/api/schema'

// **Dal 12/12/2026 le statistiche si leggono da `/api/v1/stats/...`**
// (backend/app/api/stats_v1.py, tappa 3 del piano API, parte 3c), e i tipi
// sono quelli di v1 (`schemas_v1_stats.py`): chiavi inglesi, i giorni nei
// campi `*_day`, gli istanti nei campi `*_at`.
//
// **Dal 05/11/2026 questi tipi arrivano dallo schema** (allora `schemas_risposte.py`):
// prima erano scritti a mano sui campi reali di stats_service.py, perché il
// server non dichiarava la forma delle sue risposte. La differenza non è
// estetica: il tipo scritto a mano diceva `decade: string | null` e aveva
// ragione — il modello sul server, scritto nello stesso giorno, l'aveva
// dichiarata numero, e nessuna validazione se n'era accorta perché Pydantic
// converte. Lo ha trovato la prova che confronta i tipi dichiarati con
// quelli che arrivano davvero (`prove/forma_dichiarata_e_quella_vera.py`).

// Le sessioni, il riassunto e la linea del tempo (GET /api/v1/stats/summary,
// /sessions e /timeline) li leggeva solo la scheda Lettura vecchia: via con lei
// il 26/12/2026 (A7f). Le statistiche di lettura stanno in statisticheDalServer.ts.

// Le letture fuori biblioteca (N8): i libri letti sui lettori di chi guarda
// che Kolibre non riconosce, ricalcolati dal server a ogni richiesta dai
// depositi dei lettori (backend/app/services/foreign_readings.py). Una voce
// per impronta, con una riga per lettore. Non dipende dalla biblioteca: un
// libro estraneo non è in nessuna.
export type LetturaFuoriBiblioteca = components['schemas']['ForeignReading']

export function useForeignReadings() {
  return useQuery({
    queryKey: ['stats-foreign-readings'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/stats/foreign-readings')
      if (error) throw error
      return data
    },
  })
}

/**
 * I libri spuntati come letti, con l'anagrafica di chi li ha scritti.
 *
 * Senza `libraryFolder`, e non per dimenticanza: «quanti libri ho letto» non è
 * una proprietà di una cartella. Vedi stats_service.libri_letti per perché non
 * può venire dalle sessioni di lettura — una sessione sa quanto hai letto, non
 * se hai finito.
 */
export function useLibriLetti() {
  return useQuery({
    queryKey: ['stats-libri-letti'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/stats/completed-books', {})
      if (error) throw error
      return data
    },
  })
}
