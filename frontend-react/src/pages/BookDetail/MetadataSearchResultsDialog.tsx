// I risultati della ricerca dei metadati online (piano dei metadati, tappa
// M5): la griglia delle fonti, quanto e' sicura la scelta, e la tabella dei
// candidati da aprire.
//
// **La griglia delle fonti (D8).** Ogni fonte interrogata ha una casella:
// la rotella mentre si cerca, poi il numero dei campi che ha trovato; una
// fonte che non ha risposto, in pausa o senza chiave mostra il suo stato
// (D11). **La sicurezza (D15 (b)).** Quando c'e' una sola edizione e il suo
// ISBN e' quello del libro, la scelta e' «sicura» e il candidato e' gia'
// evidenziato; altrimenti si sceglie dalla tabella, che dice per ognuno
// anno, editore, se ha copertina e descrizione, e porta alla pagina della
// fonte.
//
// Vale per un libro e per una voce in ingest: il «bersaglio»
// (lib/bersagliDeiMetadati.ts) dice come si cerca.
import { useEffect, useState } from 'react'
import { AlertTriangle, Check, ExternalLink, Image as ImageIcon, Loader2, Text } from 'lucide-react'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { useLingua } from '@/lib/i18n'
import type { MetadataCandidate } from '@/types/library'
import { formatDateTime } from '@/lib/deviceFormat'
import { messaggioErrore } from '@/lib/messaggiErrore'
import type { BersaglioDeiMetadati, EsitoDellaFonte } from '@/lib/bersagliDeiMetadati'
import { annoDi, statoDellaFonte } from '@/lib/sceltaDeiMetadati'
import { MetadataWizardBar, type MetadataWizardControls } from './MetadataWizardBar'

interface MetadataSearchResultsDialogProps {
  bersaglio: BersaglioDeiMetadati
  initialCandidates: MetadataCandidate[]
  onClose: () => void
  onSelectCandidate: (candidate: MetadataCandidate, allCandidates: MetadataCandidate[]) => void
  /** Dopo «Nessuno di questi» (solo se il bersaglio lo sa fare). */
  onNessuno?: () => void
  // Solo dalla procedura guidata per più libri: posizione, «salta», «interrompi».
  wizard?: MetadataWizardControls
}

export function MetadataSearchResultsDialog({
  bersaglio,
  initialCandidates,
  onClose,
  onSelectCandidate,
  onNessuno,
  wizard,
}: MetadataSearchResultsDialogProps) {
  const { t } = useLingua()
  const [candidates, setCandidates] = useState(initialCandidates)
  const [fonti, setFonti] = useState<EsitoDellaFonte[]>([])
  const [sicura, setSicura] = useState(false)
  const [loading, setLoading] = useState(initialCandidates.length === 0)
  const [error, setError] = useState<string | null>(null)
  // La data della ricerca, quando il server ha rimandato quella tenuta (D6):
  // chi guarda deve sapere che non e' appena arrivata dalle fonti.
  const [cercataIl, setCercataIl] = useState<string | null>(null)
  const [giro, setGiro] = useState(0)
  const [scartando, setScartando] = useState(false)

  async function nessunoDiQuesti() {
    if (!bersaglio.nessuno) return
    setScartando(true)
    try {
      await bersaglio.nessuno()
      onNessuno?.()
      onClose()
    } catch (err) {
      // Il motivo del server, se c'e' (una voce non piu' in attesa, una
      // biblioteca in sola lettura): «non riuscito» da solo non dice cosa fare.
      setError(messaggioErrore(err, t('library.metadata.noneOfTheseFailed')))
      setScartando(false)
    }
  }

  useEffect(() => {
    if (giro === 0 && initialCandidates.length > 0) return
    let cancelled = false
    setLoading(true)
    setError(null)
    bersaglio
      .cerca(giro > 0)
      .then((r) => {
        if (cancelled) return
        setCandidates(r.candidates)
        setFonti(r.fonti || [])
        setSicura(r.confidence === 'sure')
        setCercataIl(r.cached ? r.fetchedAt : null)
        setLoading(false)
        if (r.candidates.length === 0) setError(t('library.metadata.noOnlineResults'))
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
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>{t('library.metadata.searchResultsTitle', { title: bersaglio.titolo })}</DialogTitle>
        </DialogHeader>

        {wizard && <MetadataWizardBar wizard={wizard} />}

        {/* La griglia delle fonti (D8). Mentre si cerca non si sa ancora
            quali fonti risponderanno: una casella sola con la rotella. */}
        <div className="flex flex-wrap gap-1.5" data-griglia-fonti>
          {loading && (
            <span className="flex items-center gap-1.5 rounded-md border border-border px-2 py-1 text-[11.5px] text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" />
              {t('library.metadata.searching')}
            </span>
          )}
          {!loading &&
            fonti.map((f) => {
              const s = statoDellaFonte(f)
              return (
                <span
                  key={f.name}
                  title={f.detail || undefined}
                  data-fonte={f.name}
                  className={`flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11.5px] ${
                    s.tono === 'avviso'
                      ? 'border-[var(--warning)] text-[var(--warning)]'
                      : s.tono === 'vuota'
                        ? 'border-border text-muted-foreground'
                        : 'border-border'
                  }`}
                >
                  {s.tono === 'avviso' && <AlertTriangle className="size-3.5" />}
                  <b className="font-medium">{f.name}</b>
                  <span className="tabular-nums">
                    {s.campi !== null
                      ? t('library.metadata.sourceFields', { n: s.campi })
                      : t(`library.metadata.sourceStatus.${f.status}`)}
                  </span>
                </span>
              )
            })}
        </div>

        {!loading && (
          <p className="flex flex-wrap items-center gap-2 text-[11.5px] text-muted-foreground">
            {cercataIl && <span>{t('library.metadata.cachedSearch', { when: formatDateTime(cercataIl) })}</span>}
            <button type="button" onClick={() => setGiro((g) => g + 1)} className="underline hover:text-foreground">
              {t('library.metadata.searchAgain')}
            </button>
          </p>
        )}
        {!loading && candidates.length > 0 && (
          <p className="text-[12px]" data-sicurezza={sicura ? 'sure' : 'doubtful'}>
            {sicura ? t('library.metadata.confidenceSure') : t('library.metadata.confidenceDoubtful')}
          </p>
        )}
        {error && <p className="text-[12.5px] text-muted-foreground">{error}</p>}

        {/* La scelta del libro: una riga per candidato. */}
        {!loading && candidates.length > 0 && (
          <div className="max-h-[55vh] overflow-auto rounded-md border border-border">
            <table className="w-full text-left text-[12.5px]">
              <thead className="sticky top-0 bg-background text-[11px] text-muted-foreground">
                <tr>
                  <th className="px-2 py-1.5 font-medium">{t('library.field.title')}</th>
                  <th className="px-2 py-1.5 font-medium">{t('library.field.published')}</th>
                  <th className="px-2 py-1.5 font-medium">{t('library.field.publisher')}</th>
                  <th className="px-2 py-1.5 font-medium" title={t('library.field.cover')}>
                    <ImageIcon className="size-3.5" />
                  </th>
                  <th className="px-2 py-1.5 font-medium" title={t('library.field.description')}>
                    <Text className="size-3.5" />
                  </th>
                  <th className="px-2 py-1.5 font-medium">{t('library.metadata.sourcesColumn')}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {candidates.map((cand, idx) => (
                  <tr
                    key={idx}
                    onClick={() => onSelectCandidate(cand, candidates)}
                    className={`cursor-pointer border-t border-border hover:bg-accent ${sicura && idx === 0 ? 'bg-accent/60' : ''}`}
                    data-candidato={idx}
                  >
                    <td className="max-w-[16rem] px-2 py-1.5">
                      <p className="truncate font-medium">{cand.title ?? t('library.metadata.untitled')}</p>
                      <p className="truncate text-[11.5px] text-muted-foreground">{cand.authors.join(' & ')}</p>
                      {cand.level === 'work' && (
                        <span className="rounded border border-border px-1 py-px text-[10px]">
                          {t('library.metadata.workNotEditionData')}
                        </span>
                      )}
                    </td>
                    <td className="px-2 py-1.5 tabular-nums">{annoDi(cand.pub_date) ?? '—'}</td>
                    <td className="max-w-[10rem] truncate px-2 py-1.5">{cand.publisher ?? '—'}</td>
                    <td className="px-2 py-1.5">{cand.cover_url ? <Check className="size-3.5" /> : '—'}</td>
                    <td className="px-2 py-1.5">{cand.description ? <Check className="size-3.5" /> : '—'}</td>
                    <td className="px-2 py-1.5 text-[11px] text-muted-foreground">{cand.source}</td>
                    <td className="px-2 py-1.5">
                      {cand.page_url && (
                        <a
                          href={cand.page_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          onClick={(e) => e.stopPropagation()}
                          title={t('library.metadata.openOnSource')}
                        >
                          <ExternalLink className="size-3.5" />
                        </a>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* «Nessuno di questi» (decisione 9, 23/12/2026): una voce con
            candidati da confermare non si importa finche' non si sceglie, e
            senza questa via restarebbe ferma. */}
        {bersaglio.nessuno && !loading && candidates.length > 0 && (
          <div className="flex justify-end">
            <Button variant="outline" size="sm" onClick={nessunoDiQuesti} disabled={scartando} data-nessuno>
              {scartando ? <Loader2 className="size-3.5 animate-spin" /> : null}
              {t('library.metadata.noneOfThese')}
            </Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
