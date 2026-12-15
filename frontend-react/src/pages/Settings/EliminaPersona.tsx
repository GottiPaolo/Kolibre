import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { api } from '@/lib/api'
import { messaggioErrore } from '@/lib/messaggiErrore'
import type { components } from '@/api/schema'
import { useLingua } from '@/lib/i18n'

// La finestra per togliere una persona (Q91, 15/12/2026).
//
// Prima era un `window.confirm` che diceva «le sue biblioteche restano,
// senza proprietario»: non era piu' vero (nessuna biblioteca resta senza
// proprietario), e non diceva QUALI biblioteche ne' con quante persone erano
// condivise. Ora la finestra chiede l'impatto al server
// (`GET /api/v1/users/{id}/deletion-impact`) e, prima del bottone, dice:
//   - quante biblioteche vanno nel cestino (e diventano di chi elimina) e
//     con quante persone sono condivise, in una frase che segue le scelte;
//   - per ogni biblioteca viva, la scelta: nel cestino (gia' scelta) o a
//     un'altra persona;
//   - quelle gia' nel cestino, che diventano di chi elimina;
//   - i file della sala d'attesa e quello che se ne va con la persona.
// Il bottone manda le scelte in `DELETE /api/v1/users/{id}`.

type Persona = components['schemas']['User']
type Impatto = components['schemas']['UserDeletionImpact']
type Esito = components['schemas']['UserDeleted']

const CESTINO = 'trash'

export function EliminaPersona({
  persona,
  persone,
  onClose,
  onDone,
}: {
  persona: Persona
  persone: Persona[]
  onClose: () => void
  onDone: (esito: Esito) => void
}) {
  const { t } = useLingua()
  // Per biblioteca: 'trash' oppure l'id (come testo) della persona che la riceve.
  const [scelte, setScelte] = useState<Record<string, string>>({})
  const [inCorso, setInCorso] = useState(false)
  const [errore, setErrore] = useState<string | null>(null)

  const { data: impatto, error: erroreImpatto, isLoading } = useQuery({
    queryKey: ['deletion-impact-persona', persona.id],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/users/{user_id}/deletion-impact', {
        params: { path: { user_id: persona.id } },
      })
      if (error) throw new Error(messaggioErrore(error, t('entities.error.generic'), response?.status))
      return data as Impatto
    },
    staleTime: 0,
  })

  const vive = useMemo(() => (impatto?.libraries ?? []).filter((l) => !l.in_trash), [impatto])
  const giaNelCestino = useMemo(() => (impatto?.libraries ?? []).filter((l) => l.in_trash), [impatto])
  const altre = persone.filter((p) => p.id !== persona.id)
  const sceltaDi = (slug: string) => scelte[slug] ?? CESTINO
  const nelCestino = vive.filter((l) => sceltaDi(l.library_slug) === CESTINO)
  const condivisioniNelCestino = nelCestino.reduce((somma, l) => somma + l.shared_with, 0)
  const cedute = vive.length - nelCestino.length

  async function conferma() {
    setInCorso(true)
    setErrore(null)
    const libraries: Record<string, components['schemas']['LibraryChoice']> = {}
    for (const l of vive) {
      const s = sceltaDi(l.library_slug)
      libraries[l.library_slug] = s === CESTINO ? { action: 'trash' } : { action: 'transfer', to_user_id: Number(s) }
    }
    try {
      const { data, error, response } = await api.DELETE('/api/v1/users/{user_id}', {
        params: { path: { user_id: persona.id } },
        body: { libraries },
      })
      if (error) {
        setErrore(messaggioErrore(error, t('entities.error.generic'), response?.status))
        return
      }
      onDone(data as Esito)
    } catch (e) {
      setErrore(messaggioErrore(e, t('entities.error.noResponse')))
    } finally {
      setInCorso(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !inCorso && onClose()}>
      <DialogContent className="max-w-lg" data-testid="elimina-persona">
        <DialogHeader>
          <DialogTitle>{t('settings.people.delete.title', { name: persona.username })}</DialogTitle>
        </DialogHeader>

        {isLoading && <p className="text-[13px] text-muted-foreground">{t('common.loading')}</p>}
        {erroreImpatto && <p className="text-[13px] text-destructive">{(erroreImpatto as Error).message}</p>}

        {impatto && (
          <div className="space-y-3 text-[13px]">
            <p data-testid="elimina-persona-riepilogo" className="font-medium">
              {nelCestino.length > 0
                ? t('settings.people.delete.summaryTrash', {
                    count: nelCestino.length,
                    n: nelCestino.length,
                    people: t('settings.people.delete.people', { count: condivisioniNelCestino, n: condivisioniNelCestino }),
                  })
                : t('settings.people.delete.summaryNoTrash')}
              {cedute > 0 && ' ' + t('settings.people.delete.summaryGiven', { count: cedute, n: cedute })}
            </p>

            {vive.length > 0 && (
              <ul className="space-y-2" data-testid="elimina-persona-biblioteche">
                {vive.map((l) => (
                  <li key={l.library_id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border px-3 py-2">
                    <div className="min-w-0">
                      <div className="truncate font-medium">{l.name}</div>
                      <div className="text-[12px] text-muted-foreground">
                        {t('settings.people.delete.libraryFacts', {
                          books: t('settings.people.delete.books', { count: l.books, n: l.books }),
                          people: t('settings.people.delete.people', { count: l.shared_with, n: l.shared_with }),
                        })}
                      </div>
                    </div>
                    <select
                      value={sceltaDi(l.library_slug)}
                      onChange={(e) => setScelte((s) => ({ ...s, [l.library_slug]: e.target.value }))}
                      aria-label={t('settings.people.delete.choiceLabel', { library: l.name })}
                      data-testid={`elimina-persona-scelta-${l.library_slug}`}
                      disabled={inCorso}
                      className="rounded-md border border-border bg-background px-2.5 py-1.5 text-[12.5px] outline-none focus:border-primary"
                    >
                      <option value={CESTINO}>{t('settings.people.delete.toTrash')}</option>
                      {altre.map((p) => (
                        <option key={p.id} value={String(p.id)}>
                          {t('settings.people.delete.toPerson', { name: p.username })}
                        </option>
                      ))}
                    </select>
                  </li>
                ))}
              </ul>
            )}

            {giaNelCestino.length > 0 && (
              <p>{t('settings.people.delete.alreadyInTrash', { count: giaNelCestino.length, n: giaNelCestino.length })}</p>
            )}
            {impatto.ingest_files > 0 && (
              <p>{t('settings.people.delete.ingestFiles', { count: impatto.ingest_files, n: impatto.ingest_files })}</p>
            )}
            <p className="text-muted-foreground">
              {t('settings.people.delete.goesWith', {
                devices: impatto.devices,
                highlights: impatto.highlights,
                sessions: impatto.reading_sessions,
              })}
            </p>
            {errore && <p className="text-destructive" data-testid="elimina-persona-errore">{errore}</p>}
          </div>
        )}

        <DialogFooter>
          <Button variant="ghost" onClick={onClose} disabled={inCorso}>
            {t('common.cancel')}
          </Button>
          <Button variant="destructive" onClick={() => void conferma()} disabled={!impatto || inCorso}
                  data-testid="elimina-persona-conferma">
            {inCorso && <Loader2 className="size-3.5 animate-spin" />}
            {t('settings.people.delete.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
