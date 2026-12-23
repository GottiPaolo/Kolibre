// Lo stato della casella «Scrivi la copertina anche nel file EPUB» (tappa
// M7b): vedi components/CasellaCopertinaNelFile.tsx.
import { useEffect, useState } from 'react'
import { api } from './api'

export interface StatoCopertinaNelFile {
  /** Il libro ha un EPUB: solo allora la casella compare. */
  disponibile: boolean
  accesa: boolean
  setAccesa: (accesa: boolean) => void
  /** Salva la casella, se e' cambiata. */
  salva: () => Promise<void>
}

export function useCopertinaNelFile(bookId: number | null): StatoCopertinaNelFile {
  const [iniziale, setIniziale] = useState<boolean | null>(null)
  const [disponibile, setDisponibile] = useState(false)
  const [accesa, setAccesa] = useState(false)
  useEffect(() => {
    if (bookId === null) return
    let annullato = false
    void api.GET('/api/v1/books/{book_id}', { params: { path: { book_id: bookId } } }).then(({ data }) => {
      if (annullato || !data) return
      setDisponibile((data.formats ?? []).some((f) => (f.format ?? '').toUpperCase() === 'EPUB'))
      setIniziale(Boolean(data.cover_in_file))
      setAccesa(Boolean(data.cover_in_file))
    })
    return () => {
      annullato = true
    }
  }, [bookId])
  async function salva() {
    if (bookId === null || iniziale === null || accesa === iniziale) return
    const { error } = await api.PATCH('/api/v1/books/{book_id}', {
      params: { path: { book_id: bookId } },
      body: { cover_in_file: accesa } as Record<string, unknown>,
    })
    if (error) throw error
    setIniziale(accesa)
  }
  return { disponibile, accesa, setAccesa, salva }
}
