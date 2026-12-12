import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import type { components } from '@/api/schema'
import { useLingua } from '@/lib/i18n'
import { impactParts, type DeletionMode, type ImpactKey } from '@/lib/cosaSparisce'

// Nelle finestre di eliminazione: che cosa succede ai libri e a quello che
// si portano dietro (F1, 30/11/2026; due momenti col cestino dei libri,
// Kolibre 2.0). Vedi lib/cosaSparisce.ts.
//
// Due righe: la frase del momento («va nel cestino per 30 giorni…» oppure
// «sparisce per sempre…»), che si dice sempre, e i conti, che si dicono solo
// quando ce n'è almeno uno. Come AvvisoDispositivi, i conti arrivano dopo:
// sono un'informazione in più e non un permesso.
const CHIAVI: Record<ImpactKey, string> = {
  notes: 'library.deleteBook.impactNotes',
  sessions: 'library.deleteBook.impactSessions',
  positions: 'library.deleteBook.impactPositions',
  coverage: 'library.deleteBook.impactCoverage',
  page_reads: 'library.deleteBook.impactPageReads',
  devices: 'library.deleteBook.impactDevices',
}

export function CosaSparisce({ ids, mode }: { ids: number[]; mode: DeletionMode }) {
  const { t } = useLingua()
  const { data } = useQuery({
    queryKey: ['deletion-impact', mode, ids],
    queryFn: async () => {
      const { data, error } = await api.POST('/api/v1/books/deletion-impact', {
        body: { book_ids: ids, mode },
      })
      if (error) throw error
      return (data as components['schemas']['DeletionImpact']).totals
    },
    staleTime: 0,
  })
  const parti = impactParts(data, mode)
  const n = ids.length
  return (
    <div className="space-y-1.5 text-[13px]">
      <p>{t(mode === 'trash' ? 'library.deleteBook.trashSentence' : 'library.deleteBook.foreverSentence', { count: n, n })}</p>
      {parti.length > 0 && (
        <p>
          {t(mode === 'trash' ? 'library.deleteBook.impactTrash' : 'library.deleteBook.impact', {
            parts: parti.map((p) => t(CHIAVI[p.key], { count: p.n, n: p.n })).join(', '),
          })}
        </p>
      )}
    </div>
  )
}
