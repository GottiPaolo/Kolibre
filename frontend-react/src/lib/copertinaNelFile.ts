// La casella «Scrivi la copertina anche nel file EPUB» (piano dei metadati,
// M7b, corretta il 23/12/2026): vedi
// components/CasellaCopertinaNelFile.tsx.
//
// **Una domanda del momento, non un'impostazione del libro.** Come
// sostituire l'autore scaricato: vale per la copertina che si sta
// applicando e per quella volta sola. Qui non si legge e non si salva
// niente: la casella parte spenta a ogni apertura della finestra, e il suo
// valore viaggia nella richiesta che applica la copertina (`cover_in_file`
// di apply-metadata). Dal server si chiede solo se il libro ha un EPUB.
import { useEffect, useState } from 'react'
import { api } from './api'

export interface StatoCopertinaNelFile {
  /** Il libro ha un EPUB: solo allora la casella compare. */
  disponibile: boolean
  accesa: boolean
  setAccesa: (accesa: boolean) => void
}

export function useCopertinaNelFile(bookId: number | null): StatoCopertinaNelFile {
  const [disponibile, setDisponibile] = useState(false)
  const [accesa, setAccesa] = useState(false)
  useEffect(() => {
    // Spenta a ogni apertura, anche per lo stesso libro.
    setAccesa(false)
    if (bookId === null) return
    let annullato = false
    void api.GET('/api/v1/books/{book_id}', { params: { path: { book_id: bookId } } }).then(({ data }) => {
      if (annullato || !data) return
      setDisponibile((data.formats ?? []).some((f) => (f.format ?? '').toUpperCase() === 'EPUB'))
    })
    return () => {
      annullato = true
    }
  }, [bookId])
  return { disponibile, accesa, setAccesa }
}

/**
 * Il pezzo di corpo per apply-metadata: `cover_in_file` solo se la casella
 * è accesa e nella stessa richiesta c'è una copertina. Senza copertina il
 * server risponderebbe 422; qui la casella non si può nemmeno spuntare, e
 * questa funzione è la seconda cintura.
 */
export function copertinaNelFileNelCorpo(stato: StatoCopertinaNelFile, copertinaDaApplicare: boolean): { cover_in_file?: true } {
  return stato.disponibile && stato.accesa && copertinaDaApplicare ? { cover_in_file: true } : {}
}
