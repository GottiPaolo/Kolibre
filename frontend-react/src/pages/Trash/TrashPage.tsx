// La pagina del cestino dei libri (`/libri/cestino`, Kolibre 2.0).
//
// **Che cos'è.** «Elimina» su un libro lo mette nel cestino della sua
// biblioteca per 30 giorni: letture, note e posizioni restano sul server,
// nascoste; le copie sui lettori si tolgono subito. Qui si vede che cosa c'è
// nel cestino, e per ogni libro si sceglie:
//
//  - **Ripristina**: il libro torna con tutto quello che aveva. La copia sui
//    lettori non torna da sola: se qualche lettore la aveva, la pagina lo
//    dice e propone di rimandargliela (la coda di sempre, `/queue`);
//  - **Elimina definitivamente**: la cancellazione vera, con i file. Prima
//    una finestra dice coi numeri che cosa sparisce (`deletion-impact` con
//    `mode: "forever"`).
//
// «Svuota il cestino» fa la cancellazione vera di tutti i libri mostrati.
// Le regole senza React (giorni rimasti, a chi rimandare, il riassunto dello
// svuotamento) stanno in lib/cestinoDeiLibri.ts, con la loro prova.
//
// **Le biblioteche nel cestino** (Q13 b) stanno sotto, in una sezione loro
// (components/CestinoDelleBiblioteche.tsx), che compare solo quando ce n'e'
// almeno una: una biblioteca nel cestino non scade, e i suoi libri non sono
// nell'elenco qui sopra (tornano con lei).
import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2, RotateCcw, Trash2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { CosaSparisce } from '@/components/CosaSparisce'
import { CestinoDelleBiblioteche } from '@/components/CestinoDelleBiblioteche'
import { useTrashedLibraries } from '@/lib/librarySettingsActions'
import { api } from '@/lib/api'
import type { components } from '@/api/schema'
import { bookAuthor } from '@/lib/bookFields'
import { useCestinoDeiLibri, useLibraries, type LibroNelCestino } from '@/lib/queries'
import { useLingua } from '@/lib/i18n'
import { toast } from '@/lib/toast'
import { messaggioErrore } from '@/lib/messaggiErrore'
import { formatDate } from '@/lib/format'
import { formatDateTime } from '@/lib/deviceFormat'
import { useSetPageHeader } from '@/lib/pageHeaderContext'
import { queueBookForDevice } from '@/lib/deviceActions'
import { daRimandare, esitoDelloSvuotamento, giorniRimasti, nomiDeiLettori, type DaRimandare } from '@/lib/cestinoDeiLibri'


/** Tutte le biblioteche: il valore del selettore senza `?library=`. */
const TUTTE = '*'

type Domanda =
  | { tipo: 'per-sempre'; libro: LibroNelCestino }
  | { tipo: 'svuota'; libri: LibroNelCestino[] }
  | { tipo: 'rimanda'; libro: LibroNelCestino; righe: DaRimandare[] }

export function TrashPage() {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data: libraries = [] } = useLibraries()
  const [searchParams, setSearchParams] = useSearchParams()
  const scelta = searchParams.get('library') || TUTTE
  const library = scelta === TUTTE ? null : scelta
  const { data: libri = [], isLoading, isError, refetch } = useCestinoDeiLibri(library)
  const [domanda, setDomanda] = useState<Domanda | null>(null)
  const { data: bibliotecheNelCestino = [] } = useTrashedLibraries()
  const adesso = new Date()

  useSetPageHeader(t('trash.pageTitle'))

  function rinfresca(cartella?: string) {
    void queryClient.invalidateQueries({ queryKey: ['book-trash'] })
    if (cartella) {
      void queryClient.invalidateQueries({ queryKey: ['books', cartella] })
      void queryClient.invalidateQueries({ queryKey: ['books-page', cartella] })
    } else {
      void queryClient.invalidateQueries({ queryKey: ['books'] })
      void queryClient.invalidateQueries({ queryKey: ['books-page'] })
    }
    void queryClient.invalidateQueries({ queryKey: ['devices'] })
  }

  const ripristina = useMutation({
    mutationFn: async (libro: LibroNelCestino) => {
      const { data, error, response } = await api.POST('/api/v1/books/trash/{book_id}/restore', {
        params: { path: { book_id: libro.book_id } },
      })
      if (error) throw { error, stato: response.status }
      return { libro, esito: data as components['schemas']['BookRestored'] }
    },
    onSuccess: ({ libro, esito }) => {
      rinfresca(libro.library_slug)
      const righe = daRimandare(esito.devices_that_had_it)
      if (righe.length > 0) setDomanda({ tipo: 'rimanda', libro, righe })
      else toast.success(t('trash.restored', { title: libro.title }))
    },
    onError: (e: { error?: unknown; stato?: number }) =>
      toast.error(messaggioErrore(e?.error ?? e, t('trash.restoreFailed'), e?.stato)),
  })

  const perSempre = useMutation({
    mutationFn: async (libro: LibroNelCestino) => {
      const { error, response } = await api.DELETE('/api/v1/books/trash/{book_id}', {
        params: { path: { book_id: libro.book_id } },
      })
      if (error) throw { error, stato: response.status }
      return libro
    },
    onSuccess: (libro) => toast.success(t('trash.deletedForever', { title: libro.title })),
    onError: (e: { error?: unknown; stato?: number }) =>
      toast.error(messaggioErrore(e?.error ?? e, t('trash.deleteForeverFailed'), e?.stato)),
    onSettled: () => {
      setDomanda(null)
      rinfresca()
    },
  })

  const svuota = useMutation({
    mutationFn: async () => {
      const { data, error, response } = await api.DELETE('/api/v1/books/trash', {
        params: { query: library ? { library_slug: library } : {} },
      })
      if (error) throw { error, stato: response.status }
      return data as components['schemas']['TrashEmptied']
    },
    onSuccess: (risposta) => {
      const esito = esitoDelloSvuotamento(risposta as Parameters<typeof esitoDelloSvuotamento>[0])
      if (esito.falliti > 0) {
        toast.error(t('trash.emptiedWithFailures', {
          n: esito.cancellati, failed: esito.falliti, reason: esito.motivo ?? '',
        }))
      } else {
        toast.success(t('trash.emptied', { count: esito.cancellati, n: esito.cancellati }))
      }
    },
    onError: (e: { error?: unknown; stato?: number }) =>
      toast.error(messaggioErrore(e?.error ?? e, t('trash.emptyFailed'), e?.stato)),
    onSettled: () => {
      setDomanda(null)
      rinfresca()
    },
  })

  const rimanda = useMutation({
    mutationFn: async ({ libro, righe }: { libro: LibroNelCestino; righe: DaRimandare[] }) => {
      const esiti = await Promise.allSettled(righe.map((r) =>
        queueBookForDevice(r.deviceId, { book_id: libro.book_id, format: r.format, action: 'send' })))
      return esiti.filter((e) => e.status === 'rejected').length
    },
    onSuccess: (falliti, { righe }) => {
      if (falliti > 0) toast.error(t('trash.resendSomeFailed', { n: falliti, total: righe.length }))
      else toast.success(t('trash.resendQueued', { count: righe.length, n: righe.length }))
    },
    onSettled: () => {
      setDomanda(null)
      void queryClient.invalidateQueries({ queryKey: ['devices'] })
    },
  })

  const occupato = ripristina.isPending || perSempre.isPending || svuota.isPending
  const nomeDellaBiblioteca = (cartella: string) =>
    libraries.find((l) => l.slug === cartella)?.name ?? cartella

  function cambiaBiblioteca(valore: string) {
    const q = new URLSearchParams(searchParams)
    if (valore === TUTTE) q.delete('library')
    else q.set('library', valore)
    setSearchParams(q, { replace: true })
  }

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-col gap-4">
      <p className="text-[13px] text-muted-foreground">{t('trash.explanation')}</p>

      <div className="flex flex-wrap items-center gap-2">
        {libraries.length > 1 && (
          <Select value={scelta} onValueChange={cambiaBiblioteca}>
            <SelectTrigger className="h-8 w-[240px] text-[12.5px]" data-testid="cestino-biblioteca">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={TUTTE}>{t('trash.allLibraries')}</SelectItem>
              {libraries.map((l) => (
                <SelectItem key={l.id} value={l.slug}>{l.name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
        <Button
          variant="destructive"
          size="sm"
          className="ml-auto"
          disabled={occupato || libri.length === 0}
          onClick={() => setDomanda({ tipo: 'svuota', libri })}
          data-testid="cestino-svuota"
        >
          <Trash2 className="size-3.5" />
          {t('trash.empty')}
        </Button>
      </div>

      {isLoading && <p className="text-[13px] text-muted-foreground">{t('common.loading')}</p>}
      {isError && (
        <p className="text-[13px] text-destructive">
          {t('trash.loadFailed')}{' '}
          <button type="button" className="underline" onClick={() => void refetch()}>{t('common.retry')}</button>
        </p>
      )}
      {!isLoading && !isError && libri.length === 0 && (
        <p className="rounded-md border border-border p-4 text-[13px] text-muted-foreground" data-testid="cestino-vuoto">
          {t('trash.nothing')}
        </p>
      )}

      {libri.length > 0 && (
        <ul className="flex flex-col divide-y divide-border rounded-md border border-border">
          {libri.map((libro) => {
            const giorni = giorniRimasti(libro.expires_at, adesso)
            return (
              <li key={libro.book_id} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2" data-testid="cestino-libro">
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[13px] font-medium">{libro.title}</div>
                  <div className="truncate text-[11.5px] text-muted-foreground">
                    {[bookAuthor(libro), library ? null : (libro.library_name || nomeDellaBiblioteca(libro.library_slug))]
                      .filter(Boolean).join(' · ')}
                  </div>
                  <div className="text-[11.5px] text-muted-foreground">
                    {t('trash.deletedAt', { date: formatDateTime(libro.deleted_at) })}
                    {' · '}
                    {giorni === null
                      ? t('trash.noExpiry')
                      : giorni === 0
                        // Scadenza gia' passata (un libro tornato con la sua
                        // biblioteca): niente data nel passato, si dice
                        // quando succede davvero.
                        ? t('trash.expiresNextRound')
                        : t('trash.expiresIn', { count: Math.max(giorni, 1), n: giorni, date: formatDate(libro.expires_at) })}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <Button size="xs" variant="outline" disabled={occupato}
                          onClick={() => ripristina.mutate(libro)} data-testid="cestino-ripristina">
                    {ripristina.isPending && ripristina.variables?.book_id === libro.book_id
                      ? <Loader2 className="size-3.5 animate-spin" />
                      : <RotateCcw className="size-3.5" />}
                    {t('trash.restore')}
                  </Button>
                  <Button size="xs" variant="outline" disabled={occupato}
                          onClick={() => setDomanda({ tipo: 'per-sempre', libro })} data-testid="cestino-per-sempre">
                    {t('trash.deleteForever')}
                  </Button>
                </div>
              </li>
            )
          })}
        </ul>
      )}

      {bibliotecheNelCestino.length > 0 && (
        <section className="mt-4 flex flex-col gap-2" data-testid="cestino-sezione-biblioteche">
          <h2 className="text-[14px] font-semibold">{t('trash.libraries.title')}</h2>
          <p className="text-[13px] text-muted-foreground">{t('trash.libraries.explanation')}</p>
          <CestinoDelleBiblioteche />
        </section>
      )}

      {domanda?.tipo === 'per-sempre' && (
        <Dialog open onOpenChange={(open) => !open && !perSempre.isPending && setDomanda(null)}>
          <DialogContent className="max-w-sm">
            <DialogHeader>
              <DialogTitle>{t('trash.confirmForeverTitle', { title: domanda.libro.title })}</DialogTitle>
            </DialogHeader>
            <CosaSparisce ids={[domanda.libro.book_id]} mode="forever" />
            <DialogFooter>
              <Button variant="ghost" onClick={() => setDomanda(null)} disabled={perSempre.isPending}>
                {t('common.cancel')}
              </Button>
              <Button variant="destructive" onClick={() => perSempre.mutate(domanda.libro)} disabled={perSempre.isPending}>
                {perSempre.isPending && <Loader2 className="size-3.5 animate-spin" />}
                {t('trash.deleteForever')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}

      {domanda?.tipo === 'svuota' && (
        <Dialog open onOpenChange={(open) => !open && !svuota.isPending && setDomanda(null)}>
          <DialogContent className="max-w-sm">
            <DialogHeader>
              <DialogTitle>
                {t('trash.confirmEmptyTitle', { count: domanda.libri.length, n: domanda.libri.length })}
              </DialogTitle>
            </DialogHeader>
            <CosaSparisce ids={domanda.libri.map((l) => l.book_id)} mode="forever" />
            <DialogFooter>
              <Button variant="ghost" onClick={() => setDomanda(null)} disabled={svuota.isPending}>
                {t('common.cancel')}
              </Button>
              <Button variant="destructive" onClick={() => svuota.mutate()} disabled={svuota.isPending}
                      data-testid="cestino-svuota-conferma">
                {svuota.isPending && <Loader2 className="size-3.5 animate-spin" />}
                {t('trash.empty')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}

      {domanda?.tipo === 'rimanda' && (
        <Dialog open onOpenChange={(open) => !open && !rimanda.isPending && setDomanda(null)}>
          <DialogContent className="max-w-md" data-testid="cestino-rimanda">
            <DialogHeader>
              <DialogTitle>{t('trash.restored', { title: domanda.libro.title })}</DialogTitle>
            </DialogHeader>
            <p className="text-[13px]">
              {t('trash.devicesHadIt', {
                count: nomiDeiLettori(domanda.righe).length,
                n: nomiDeiLettori(domanda.righe).length,
                devices: domanda.righe.map((r) => `${r.deviceName} (${r.format})`).join(', '),
              })}
            </p>
            <p className="text-[12.5px] text-muted-foreground">{t('trash.resendHint')}</p>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setDomanda(null)} disabled={rimanda.isPending}>
                {t('trash.resendNo')}
              </Button>
              <Button onClick={() => rimanda.mutate({ libro: domanda.libro, righe: domanda.righe })}
                      disabled={rimanda.isPending} data-testid="cestino-rimanda-si">
                {rimanda.isPending && <Loader2 className="size-3.5 animate-spin" />}
                {t('trash.resendYes')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </div>
  )
}
