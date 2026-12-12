// Le coppie «Sono diversi» dei doppioni, rilette e ritirabili.
//
// **Il contesto, da zero.** Nella ricerca dei doppioni, «Sono diversi» dice
// «questi due libri non sono lo stesso» (due tomi di un'opera, un'antologia
// e il racconto che le dà il nome): la coppia si ricorda e la ricerca non la
// propone più. Fino al 30/11/2026 quel segno si metteva e basta: un «no»
// detto per sbaglio era definitivo, e non si vedeva da nessuna parte. Qui
// le coppie si vedono, con i due libri, e il segno si ritira.
//
// Ritirarlo non rifà la ricerca (legge i file dal disco, è cara): la coppia
// torna fra i doppioni alla prossima. La conferma lo dice.
//
// Dalla tappa 3 del piano API (parte 3c) da `/api/v1/interventions/duplicates/
// distinct` (l'elenco a pagine, il ritiro con DELETE).
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { Loader2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { api } from '@/lib/api'
import type { components } from '@/api/schema'
import { tutteLePagine } from '@/lib/tutteLePagine'
import { formatDateTime } from '@/lib/deviceFormat'
import { toast } from '@/lib/toast'
import { messaggioErrore } from '@/lib/messaggiErrore'
import { useLingua, type Valori } from '@/lib/i18n'
import { percorsoDelLibro } from '@/lib/indirizzi'

type Coppia = components['schemas']['DistinctPairPage']['items'][number]
type Lato = Coppia['book_a']
type Traduci = (chiave: string, valori?: Valori) => string

const CHIAVE = ['interventi', 'coppie-diverse']

async function leggiCoppie(): Promise<Coppia[]> {
  return tutteLePagine(async (offset) => {
    const { data, error } = await api.GET('/api/v1/interventions/duplicates/distinct', {
      params: { query: { limit: 2000, offset } },
    })
    if (error) throw error
    return data
  })
}

function nomeDelLato(lato: Lato, t: Traduci): string {
  return lato.title ?? t('interventions.distinctPairs.bookGone', { id: lato.book_id })
}

/** Uno dei due libri: il titolo porta alla sua scheda, come negli altri
 *  Interventi (`/{biblioteca}/{id}`, lib/indirizzi.ts). */
function Libro({ lato }: { lato: Lato }) {
  const { t } = useLingua()
  const navigate = useNavigate()
  return (
    <div className="min-w-0 flex-1">
      {lato.title != null && lato.library_slug ? (
        <button
          type="button"
          className="block max-w-full truncate text-left text-[12.5px] font-medium hover:underline"
          title={t('interventions.conflicts.openBook')}
          onClick={() => lato.library_slug && navigate(
            percorsoDelLibro(lato.library_slug, lato.book_id),
            { state: { libraryFolder: lato.library_slug } },
          )}
        >
          {lato.title}
        </button>
      ) : (
        <span className="block truncate text-[12.5px] text-muted-foreground">{nomeDelLato(lato, t)}</span>
      )}
      <span className="block truncate text-[11.5px] text-muted-foreground">
        {[lato.author, lato.library_name].filter(Boolean).join(' · ')}
      </span>
    </div>
  )
}

export function CoppieDiversePanel() {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data } = useQuery({ queryKey: CHIAVE, queryFn: leggiCoppie })
  const [daRitirare, setDaRitirare] = useState<Coppia | null>(null)

  const ritiro = useMutation({
    mutationFn: async (c: Coppia) => {
      const { data, error, response } = await api.DELETE('/api/v1/interventions/duplicates/distinct/{pair_id}', {
        params: { path: { pair_id: c.pair_id } },
      })
      if (error) throw { error, stato: response.status }
      return data
    },
    onSuccess: () => toast.success(t('interventions.distinctPairs.undone')),
    onError: (e: { error?: unknown; stato?: number }) =>
      toast.error(messaggioErrore(e?.error ?? e, t('interventions.distinctPairs.undoFailed'), e?.stato)),
    onSettled: () => {
      setDaRitirare(null)
      void queryClient.invalidateQueries({ queryKey: CHIAVE })
    },
  })

  const coppie = data ?? []

  return (
    <div className="flex flex-col gap-3">
      <p className="text-[12.5px] text-muted-foreground">{t('interventions.distinctPairs.explanation')}</p>
      <div className="flex max-h-[520px] flex-col divide-y divide-border/60 overflow-y-auto rounded-md border border-border/70">
        {coppie.map((c) => (
          <div key={c.pair_id} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-2.5 py-1.5" data-testid="coppia-diversa">
            <Libro lato={c.book_a} />
            <span className="text-[11.5px] text-[var(--text-faint)]">≠</span>
            <Libro lato={c.book_b} />
            {c.decided_at && (
              <span className="text-[11px] text-muted-foreground">
                {t('interventions.distinctPairs.markedOn', { date: formatDateTime(c.decided_at) })}
              </span>
            )}
            <Button size="xs" variant="outline" disabled={ritiro.isPending} onClick={() => setDaRitirare(c)}>
              {t('interventions.distinctPairs.undo')}
            </Button>
          </div>
        ))}
      </div>

      {daRitirare && (
        <Dialog open onOpenChange={(open) => !open && !ritiro.isPending && setDaRitirare(null)}>
          <DialogContent className="max-w-md" data-testid="coppie-conferma">
            <DialogHeader>
              <DialogTitle>{t('interventions.distinctPairs.confirmTitle')}</DialogTitle>
            </DialogHeader>
            <p className="text-[13px] leading-relaxed">
              {t('interventions.distinctPairs.confirmBody', {
                a: nomeDelLato(daRitirare.book_a, t), b: nomeDelLato(daRitirare.book_b, t),
              })}
            </p>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setDaRitirare(null)} disabled={ritiro.isPending}>
                {t('common.cancel')}
              </Button>
              <Button onClick={() => ritiro.mutate(daRitirare)} disabled={ritiro.isPending}>
                {ritiro.isPending && <Loader2 className="size-3.5 animate-spin" />}
                {t('interventions.distinctPairs.undo')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </div>
  )
}

/** Quante coppie ci sono: la sezione esiste solo se ce n'è almeno una. */
export function useQuanteCoppieDiverse(): number | null {
  const { data } = useQuery({ queryKey: CHIAVE, queryFn: leggiCoppie })
  return data ? data.length : null
}
