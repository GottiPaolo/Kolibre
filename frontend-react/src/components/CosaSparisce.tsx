import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { useLingua } from '@/lib/i18n'
import { impactParts, type ImpactKey } from '@/lib/cosaSparisce'

// Nelle finestre di eliminazione: che cosa sparisce con i libri (Paolo, F1,
// 30/11/2026), coi numeri — note nel cestino, sessioni, posizioni,
// dispositivi. Vedi lib/cosaSparisce.ts.
//
// Come AvvisoDispositivi: finché la risposta non arriva non si mostra
// niente, perché è un'informazione in più e non un permesso.
const CHIAVI: Record<ImpactKey, string> = {
  notes: 'library.deleteBook.impactNotes',
  sessions: 'library.deleteBook.impactSessions',
  positions: 'library.deleteBook.impactPositions',
  devices: 'library.deleteBook.impactDevices',
}

export function CosaSparisce({ ids, libraryFolder }: { ids: number[]; libraryFolder: string }) {
  const { t } = useLingua()
  const { data } = useQuery({
    queryKey: ['deletion-impact', libraryFolder, ids],
    queryFn: async () => {
      const { data, error } = await api.POST('/api/kolibre/books/deletion-impact', {
        params: { query: { library: libraryFolder } },
        body: { ids },
      })
      if (error) throw error
      return data.totals
    },
    staleTime: 0,
  })
  const parti = impactParts(data)
  if (parti.length === 0) return null
  return (
    <p className="text-[13px]">
      {t('library.deleteBook.impact', {
        parts: parti.map((p) => t(CHIAVI[p.key], { count: p.n, n: p.n })).join(', '),
      })}
    </p>
  )
}
