import { useEffect, useMemo, useRef } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { useLibraries, useBooks } from '@/lib/queries'
import { compareBooks } from '@/pages/Library/sort'
import { decidiIndirizzoDelLibro, percorsoDelLibro } from '@/lib/indirizzi'
import type { components } from '@/api/schema'

type Risolto = components['schemas']['ResolvedLink']

// La pagina di un libro sta a `/{biblioteca}/{id}` (Kolibre 2.0): l'id e'
// `books.id`, unico in tutto Kolibre, e la biblioteca e' la cartella.
//
// Il libro si cerca nell'elenco della biblioteca dell'indirizzo (lo stesso
// che usa la Libreria, e la cache e' condivisa): serve comunque per «libro
// precedente / successivo». Il dettaglio singolo (`GET /api/v1/books/{id}`)
// lo chiede la pagina solo per la descrizione. Se li' non c'e' — la biblioteca
// nell'indirizzo non e' la sua, o non esiste — decide il server:
// `GET /api/v1/links/resolve` dice in quale biblioteca sta quell'id, se
// chi guarda puo' vederlo, e l'indirizzo giusto. La pagina allora sostituisce
// l'indirizzo (`replace`), e la ricerca riparte con la biblioteca giusta.
// La regola sta in lib/indirizzi.ts (`decidiIndirizzoDelLibro`), provata da
// prove/indirizzi_dei_libri.ts.
export function useBookLookup(cartellaNellIndirizzo: string, bookId: number) {
  const location = useLocation()
  const navigate = useNavigate()
  const { data: libraries } = useLibraries()

  const bibliotecaNota = !!libraries?.some((l) => l.slug === cartellaNellIndirizzo)
  const booksQuery = useBooks(bibliotecaNota ? cartellaNellIndirizzo : undefined)
  const books = booksQuery.data
  const book = books?.find((b) => b.id === bookId) ?? null

  // Si chiede al server solo quando l'elenco della biblioteca dell'indirizzo
  // ha risposto senza il libro, o quando quella biblioteca non c'e'.
  const elencoPronto = !!libraries && (!bibliotecaNota || booksQuery.isSuccess || booksQuery.isError)
  const daChiedere = elencoPronto && !book && Number.isFinite(bookId)
  const risolviQuery = useQuery({
    queryKey: ['link-risolvi', cartellaNellIndirizzo, bookId],
    queryFn: async (): Promise<Risolto | null> => {
      const { data, error } = await api.GET('/api/v1/links/resolve', {
        params: { query: { path: percorsoDelLibro(cartellaNellIndirizzo, bookId) } },
      })
      // Un 400 vuol dire «non e' un nostro indirizzo»: per questa pagina e'
      // un libro che non c'e'.
      if (error || !data) return null
      return data
    },
    enabled: daChiedere,
    staleTime: 0,
  })

  const decisione = !elencoPronto
    ? ({ azione: 'chiedi' } as const)
    : decidiIndirizzoDelLibro({
        cartellaNellIndirizzo,
        id: bookId,
        trovatoNellaBibliotecaDellIndirizzo: !!book,
        // Una rete che cade vale «non trovato»: meglio una pagina che lo
        // dice che una che carica per sempre.
        risolto: risolviQuery.isSuccess || risolviQuery.isError
          ? (risolviQuery.data ?? { found: false, reason: null })
          : undefined,
      })

  const percorsoGiusto = decisione.azione === 'sostituisci' ? decisione.percorso : null
  useEffect(() => {
    if (!percorsoGiusto) return
    // `replace`: correggere l'indirizzo non e' un passo della navigazione, e
    // non deve mettersi fra il libro e il tasto «indietro».
    navigate(percorsoGiusto, { replace: true, state: location.state })
  }, [percorsoGiusto, navigate, location.state])

  // Il server dice che il libro e' proprio in questa biblioteca, ma
  // l'elenco in cache non lo ha: e' un elenco vecchio (un libro appena
  // ripristinato dal cestino, o importato da un'altra scheda). Si rilegge.
  // Una volta sola per libro: se anche l'elenco riletto non lo ha, la
  // pagina dice che non lo trova invece di rileggere all'infinito.
  const giaRiletto = useRef<string | null>(null)
  const chiave = `${cartellaNellIndirizzo}/${bookId}`
  const elencoVecchio = decisione.azione === 'mostra' && !book && bibliotecaNota && !booksQuery.isFetching
  useEffect(() => {
    if (!elencoVecchio || giaRiletto.current === chiave) return
    giaRiletto.current = chiave
    void booksQuery.refetch()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [elencoVecchio, chiave])

  // Stesso ordinamento di default della Libreria (data di aggiunta,
  // discendente) — il prev/next qui non ha visibilità sul filtro/ordinamento
  // che l'utente aveva eventualmente impostato sulla pagina Libreria: è una
  // semplificazione deliberata, la navigazione è sempre sull'elenco
  // completo della libreria d'origine del libro.
  const orderedBooks = useMemo(() => {
    const data = books ?? []
    return [...data].sort((a, b) => compareBooks(a, b, [{ key: 'date_added', order: 'desc' }]))
  }, [books])
  const index = book ? orderedBooks.findIndex((b) => b.id === bookId) : -1

  return {
    book,
    libraryFolder: book ? cartellaNellIndirizzo : undefined,
    isLoading: decisione.azione === 'chiedi' || decisione.azione === 'sostituisci'
      || (decisione.azione === 'mostra' && !book && booksQuery.isFetching),
    notFound: decisione.azione === 'sparito',
    /** La risposta del server quando il libro non c'e': motivo e ripiego. */
    risolto: decisione.azione === 'sparito' ? (risolviQuery.data ?? null) : null,
    hasPrev: index > 0,
    hasNext: index !== -1 && index < orderedBooks.length - 1,
    prevId: index > 0 ? orderedBooks[index - 1].id : null,
    nextId: index !== -1 && index < orderedBooks.length - 1 ? orderedBooks[index + 1].id : null,
  }
}
