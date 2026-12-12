import { useEffect, useState } from 'react'
import { AlertTriangle } from 'lucide-react'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useLingua } from '@/lib/i18n'
import type { Book, MetadataCandidate } from '@/types/library'
import { cercaMetadatiOnline, type EsitoFonte } from '@/lib/bookActions'
import { formatDateTime } from '@/lib/deviceFormat'
import { MetadataWizardBar, type MetadataWizardControls } from './MetadataWizardBar'

interface MetadataSearchResultsDialogProps {
  book: Book
  initialCandidates: MetadataCandidate[]
  onClose: () => void
  onSelectCandidate: (candidate: MetadataCandidate, allCandidates: MetadataCandidate[]) => void
  // Solo dalla procedura guidata per più libri: posizione, «salta», «interrompi».
  wizard?: MetadataWizardControls
}

/** L'anno di una data del candidato (`1867`, `1867-05`, `1867-05-12`), o null. */
function annoDi(data: string | null): string | null {
  const m = /^(\d{4})/.exec(data ?? '')
  return m ? m[1] : null
}

export function MetadataSearchResultsDialog({
  book,
  initialCandidates,
  onClose,
  onSelectCandidate,
  wizard,
}: MetadataSearchResultsDialogProps) {
  const { t } = useLingua()
  const [candidates, setCandidates] = useState(initialCandidates)
  const [fonti, setFonti] = useState<EsitoFonte[]>([])
  const [loading, setLoading] = useState(initialCandidates.length === 0)
  const [error, setError] = useState<string | null>(null)
  // La data della ricerca, quando il server ha rimandato quella tenuta (D6):
  // chi guarda deve sapere che non e' appena arrivata dalle fonti.
  const [cercataIl, setCercataIl] = useState<string | null>(null)
  const [giro, setGiro] = useState(0)

  useEffect(() => {
    if (giro === 0 && initialCandidates.length > 0) return
    let cancelled = false
    setLoading(true)
    setError(null)
    cercaMetadatiOnline(book.id, giro > 0)
      .then(({ candidates: results, fonti: esiti, cached, fetchedAt }) => {
        if (cancelled) return
        setCandidates(results)
        setFonti(esiti || [])
        setCercataIl(cached ? fetchedAt : null)
        setLoading(false)
        if (results.length === 0) setError(t('library.metadata.noOnlineResults'))
      })
      .catch(() => {
        if (!cancelled) {
          setError(t('library.metadata.onlineSearchFailed'))
          setLoading(false)
        }
      })
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [giro])

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t('library.metadata.searchResultsTitle', { title: book.title })}</DialogTitle>
        </DialogHeader>

        {wizard && <MetadataWizardBar wizard={wizard} />}

        {loading && <p className="text-[12.5px] text-muted-foreground">{t('library.metadata.searching')}</p>}
        {!loading && (
          <p className="flex flex-wrap items-center gap-2 text-[11.5px] text-muted-foreground">
            {cercataIl && <span>{t('library.metadata.cachedSearch', { when: formatDateTime(cercataIl) })}</span>}
            <button type="button" onClick={() => setGiro((g) => g + 1)} className="underline hover:text-foreground">
              {t('library.metadata.searchAgain')}
            </button>
          </p>
        )}
        {error && <p className="text-[12.5px] text-muted-foreground">{error}</p>}

        {/* Una lista corta puo' voler dire "questo libro non e' nei
            cataloghi" oppure "una delle tre fonti oggi non risponde": senza
            dirlo, le due cose sono identiche a chi guarda. */}
        {fonti.filter((f) => f.status !== 'ok').map((f) => (
          <p key={f.name} className="flex items-start gap-1.5 text-[11.5px] leading-snug text-[var(--warning)]">
            <AlertTriangle className="mt-px size-3.5 shrink-0" />
            <span><b>{f.name}</b>: {f.detail || t('library.metadata.sourceNoResponse')}</span>
          </p>
        ))}

        <div className="flex max-h-[60vh] flex-col gap-1.5 overflow-y-auto">
          {candidates.map((cand, idx) => (
            <button
              key={idx}
              onClick={() => onSelectCandidate(cand, candidates)}
              className="flex items-center gap-3 rounded-md border border-border p-2 text-left hover:bg-accent"
            >
              <div className="h-16 w-11 shrink-0 overflow-hidden rounded bg-muted">
                {cand.cover_url && <img src={cand.cover_url} alt="" className="h-full w-full object-cover" />}
              </div>
              <div className="min-w-0 flex-1">
                <p className="truncate text-[13px] font-medium">{cand.title ?? t('library.metadata.untitled')}</p>
                <p className="truncate text-[12px] text-muted-foreground">{cand.authors.join(' & ')}</p>
                <p className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                  <span>{cand.source}</span>
                  {annoDi(cand.pub_date) ? <span>· {annoDi(cand.pub_date)}</span> : null}
                  {/* Wikidata descrive l'OPERA, le altre due l'EDIZIONE: 1867
                      e 2015 sono due risposte giuste a due domande diverse, e
                      senza questa etichetta sembrano una contraddizione. */}
                  {cand.level === 'work' && (
                    <span className="rounded border border-border px-1 py-px text-[10px]">
                      {t('library.metadata.workNotEditionData')}
                    </span>
                  )}
                </p>
              </div>
            </button>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  )
}
