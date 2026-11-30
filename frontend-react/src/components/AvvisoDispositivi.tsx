import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { useLingua } from '@/lib/i18n'
import { booksOnSomeDevice, devicesWithBooks, type BookRef } from '@/lib/libriSuiDispositivi'

// L'avviso nelle finestre di eliminazione: su quali dispositivi stanno i
// libri, e che verranno tolti anche da lì alla prossima Sync (Paolo,
// 26/11/2026: «testo unico e rimozione automatica in questo caso»). Vedi
// lib/libriSuiDispositivi.ts per il perché.
//
// Finché la risposta non arriva non si mostra niente: l'avviso è
// un'informazione in più, non un permesso, e la finestra resta usabile.
export function AvvisoDispositivi({ books, libraryFolder }: { books: BookRef[]; libraryFolder: string }) {
  const { t } = useLingua()
  const ids = books.map((b) => b.id)
  const { data } = useQuery({
    queryKey: ['books-on-devices', libraryFolder, ids],
    queryFn: async () => {
      const { data, error } = await api.POST('/api/kolibre/books/on-devices', {
        params: { query: { library: libraryFolder } },
        body: { ids },
      })
      if (error) throw error
      return data.books
    },
    staleTime: 0,
  })
  if (!data) return null
  const dispositivi = devicesWithBooks(books, data)
  if (dispositivi.length === 0) return null

  if (books.length === 1) {
    return (
      <p className="text-[13px]">
        {t('library.deleteBook.onDevices', {
          devices: dispositivi.map((d) => d.deviceName).join(', '),
        })}
      </p>
    )
  }
  const quanti = booksOnSomeDevice(books, data)
  return (
    <div className="space-y-1.5 text-[13px]">
      <p>{t('library.bulkDelete.onDevices', { count: quanti, n: quanti })}</p>
      <details className="text-muted-foreground">
        <summary className="cursor-pointer select-none">{t('library.bulkDelete.onDevicesDetails')}</summary>
        <ul className="mt-1 max-h-40 space-y-1 overflow-y-auto pl-1">
          {dispositivi.map((d) => (
            <li key={d.deviceId}>
              <span className="font-medium text-foreground">{d.deviceName}</span>
              {': '}
              {d.titles.join(', ')}
            </li>
          ))}
        </ul>
      </details>
    </div>
  )
}
