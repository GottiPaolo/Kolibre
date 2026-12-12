// Posizione di lettura — condiviso tra il reader EPUB e quello PDF (Fase 9).
// Stessa tabella ReadingPosition "ultima posizione universale" già usata da
// KOSync (dispositivi) e dal bulk /books/reading-progress della Libreria.
// Dalla tappa 3 del piano API passa da `/api/v1/books/{id}/reading-position`
// (`progress` da 0 a 1, il nome di v1 per la vecchia `percentage`): `cfi`
// torna valorizzato solo se l'ULTIMA scrittura è arrivata da un web reader
// (altrimenti è nullo) — chi legge deve sempre saper ripiegare su `progress`
// quando `cfi` è null. Il reader PDF non ha alcun concetto di CFI: manda
// sempre e solo `progress`. Senza nessuna posizione il server risponde tutto
// nullo (non un 404).
import { api } from './api'

export interface ReadingPosition {
  progress: number
  cfi: string | null
}

export async function getReadingPosition(bookId: number): Promise<ReadingPosition | null> {
  const { data, error } = await api.GET('/api/v1/books/{book_id}/reading-position', {
    params: { path: { book_id: bookId } },
  })
  if (error) throw error
  if (!data || data.progress == null) return null
  return { progress: data.progress, cfi: data.cfi ?? null }
}

export async function putReadingPosition(
  bookId: number,
  position: ReadingPosition,
  opts?: { keepalive?: boolean }
): Promise<void> {
  const { error } = await api.PUT('/api/v1/books/{book_id}/reading-position', {
    params: { path: { book_id: bookId } },
    // Il server vuole `progress` fra 0 e 1: il reader può arrivare a un
    // soffio oltre per un arrotondamento, e un 422 perderebbe la posizione.
    body: { progress: Math.min(1, Math.max(0, position.progress)), cfi: position.cfi },
    ...(opts?.keepalive ? { keepalive: true } : {}),
  })
  if (error) throw error
}
