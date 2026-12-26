// Scrittura per Statistiche, separata da statsQueries.ts (lettura) — stessa
// convenzione già in uso per Annotazioni (annotationQueries.ts/
// annotationActions.ts).
//
// Le letture fuori biblioteca (N8, F3 blocchi C3 e C6): prendono il posto
// dell'accoppiamento e dello scarto delle sessioni orfane, che con N2 non
// ci sono più. Vedi backend/app/services/foreign_readings.py; le rotte sono
// quelle di v1 (`/api/v1/stats/foreign-readings/...`), con `file_hash`.
import { api } from './api'
import type { components } from '@/api/schema'

export type LetturaAttribuita = components['schemas']['ForeignReadingAssigned']

// «Questo è il libro X»: l'impronta del file diventa un'impronta storica del
// libro, le righe di lettura di quel file prendono il libro (A7i) e il server
// rilegge subito i depositi dei lettori della persona.
// Vale per tutti i lettori: da lì in poi quel file è quel libro.
export async function assignForeignReading(fileHash: string, bookId: number): Promise<LetturaAttribuita> {
  const { data, error } = await api.POST('/api/v1/stats/foreign-readings/assign', {
    body: { file_hash: fileHash, book_id: bookId },
  })
  if (error) throw error
  return data
}

// «Nascondi» e «Rimetti»: una scelta della persona, la sola cosa della
// pagina che il server ricorda.
export async function hideForeignReading(fileHash: string): Promise<void> {
  const { error } = await api.POST('/api/v1/stats/foreign-readings/hide', { body: { file_hash: fileHash } })
  if (error) throw error
}

export async function unhideForeignReading(fileHash: string): Promise<void> {
  const { error } = await api.POST('/api/v1/stats/foreign-readings/unhide', { body: { file_hash: fileHash } })
  if (error) throw error
}
