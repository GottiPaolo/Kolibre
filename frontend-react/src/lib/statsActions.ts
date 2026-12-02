// Scrittura per Statistiche, separata da statsQueries.ts (lettura) — stessa
// convenzione già in uso per Annotazioni (annotationQueries.ts/
// annotationActions.ts) e per il chart builder (chartBuilderActions.ts).
//
// Le letture fuori biblioteca (N8, F3 blocchi C3 e C6): prendono il posto
// dell'accoppiamento e dello scarto delle sessioni orfane, che con N2 non
// ci sono più. Vedi backend/app/services/foreign_readings.py.
import { api } from './api'
import type { components } from '@/api/schema'

export type LetturaAttribuita = components['schemas']['LetturaAttribuita']

// «Questo è il libro X»: l'impronta del file diventa un'impronta storica del
// libro, e il server rilegge subito i depositi dei lettori della persona.
// Vale per tutti i lettori: da lì in poi quel file è quel libro.
export async function assignForeignReading(md5: string, library: string, calibreBookId: number): Promise<LetturaAttribuita> {
  const { data, error } = await api.POST('/api/kolibre/stats/foreign-readings/assign', {
    body: { md5, library, calibre_book_id: calibreBookId },
  })
  if (error) throw error
  return data
}

// «Nascondi» e «Rimetti»: una scelta della persona, la sola cosa della
// pagina che il server ricorda.
export async function hideForeignReading(md5: string): Promise<void> {
  const { error } = await api.POST('/api/kolibre/stats/foreign-readings/hide', { body: { md5 } })
  if (error) throw error
}

export async function unhideForeignReading(md5: string): Promise<void> {
  const { error } = await api.POST('/api/kolibre/stats/foreign-readings/unhide', { body: { md5 } })
  if (error) throw error
}
