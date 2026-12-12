// Il cestino delle biblioteche (Kolibre 2.0, Q13 b e Q16): l'elenco delle
// biblioteche eliminate, con i due gesti che il server consente a chi guarda.
//
// **Che cos'è.** «Elimina biblioteca» la mette nel cestino: resta sul server
// con i suoi libri, le note, le letture, i permessi e il suo posto
// nell'ordine, ma non si vede da nessuna parte, e i suoi libri si tolgono dai
// lettori. Non scade da sola. Per ogni biblioteca nel cestino:
//
//  - **Ripristina** (il proprietario, o il fondatore): torna tutto. Le copie
//    sui lettori non tornano da sole: se qualche lettore aveva dei suoi libri
//    e li ha già tolti, la sezione propone di rimandarli (la coda di sempre);
//  - **Elimina per sempre** (un amministratore, o il fondatore): prima una
//    finestra dice coi numeri che cosa sparisce (`deletion-impact`), poi la
//    cancellazione vera. Le note dei libri il server le salva prima in un file.
//
// La stessa sezione sta nella pagina del Cestino, accanto ai libri, e in
// Impostazioni → Librerie, dove si eliminano. Le regole senza React (che cosa
// rimandare, quando si vede la voce della barra) stanno in
// lib/cestinoDelleBiblioteche.ts, con la loro prova.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2, RotateCcw, Trash2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useLingua } from '@/lib/i18n'
import { toast } from '@/lib/toast'
import { messaggioErrore } from '@/lib/messaggiErrore'
import { formatBytes } from '@/lib/format'
import { formatDateTime } from '@/lib/deviceFormat'
import { queueBookForDevice } from '@/lib/deviceActions'
import { impactParts, type ImpactKey } from '@/lib/cosaSparisce'
import { rinfrescaDopoUnaBiblioteca } from '@/lib/cestinoDeiLibri'
import {
  chiaveDelRiepilogo, dopoIlRipristino, inviiDaProporre, perLettore, type CopiaTolta, type InvioDaProporre,
} from '@/lib/cestinoDelleBiblioteche'
import {
  deleteTrashedLibraryForever,
  getLibraryDeletionImpact,
  restoreTrashedLibrary,
  useTrashedLibraries,
  type TrashedLibrary,
} from '@/lib/librarySettingsActions'

const CHIAVI: Record<ImpactKey, string> = {
  notes: 'library.deleteBook.impactNotes',
  sessions: 'library.deleteBook.impactSessions',
  positions: 'library.deleteBook.impactPositions',
  coverage: 'library.deleteBook.impactCoverage',
  page_reads: 'library.deleteBook.impactPageReads',
  // Non la frase del libro singolo («che lo aveva»): qui i libri sono tanti.
  devices: 'trash.libraries.impactDevices',
}

type Domanda =
  | { tipo: 'per-sempre'; biblioteca: TrashedLibrary }
  | { tipo: 'rimanda'; biblioteca: TrashedLibrary; invii: InvioDaProporre[]; inScadenza: number }

/**
 * `nascondiSeVuoto`: in Impostazioni la sezione c'è solo quando dentro c'è
 * qualcosa; nella pagina del Cestino dice «nessuna biblioteca nel cestino».
 */
export function CestinoDelleBiblioteche({ nascondiSeVuoto = false }: { nascondiSeVuoto?: boolean }) {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data: biblioteche = [], isLoading, isError, refetch } = useTrashedLibraries()
  const [domanda, setDomanda] = useState<Domanda | null>(null)

  const ripristina = useMutation({
    mutationFn: async (biblioteca: TrashedLibrary) => ({ biblioteca, esito: await restoreTrashedLibrary(biblioteca.id) }),
    onSuccess: async ({ biblioteca, esito }) => {
      await rinfrescaDopoUnaBiblioteca(queryClient, 'ripristinata')
      // Libri gia' nel cestino dei libri da piu' di 30 giorni: il compito
      // giornaliero li cancella al prossimo giro. Si dice nella finestra,
      // che resta finche' non la si chiude: un avviso di pochi secondi,
      // magari sotto un'altra finestra, si perde (giro WebKit, 03/12/2026).
      // Lo schema di v1 dichiara le copie come oggetti liberi: la forma e'
      // quella di sempre (book_id, title, device_id, device_name, format).
      const invii = inviiDaProporre(esito.devices_that_had_it as unknown as CopiaTolta[])
      const inScadenza = Number(esito.books_expiring ?? 0) || 0
      if (dopoIlRipristino(invii.length, inScadenza) === 'finestra') setDomanda({ tipo: 'rimanda', biblioteca, invii, inScadenza })
      else toast.success(t('trash.libraries.restored', { name: biblioteca.name }))
    },
    onError: (e: { error?: unknown; stato?: number }) =>
      toast.error(messaggioErrore(e?.error ?? e, t('trash.restoreFailed'), e?.stato)),
  })

  const perSempre = useMutation({
    mutationFn: async (biblioteca: TrashedLibrary) => ({ biblioteca, esito: await deleteTrashedLibraryForever(biblioteca.id) }),
    onSuccess: ({ biblioteca, esito }) => {
      toast.success(esito.notes_file_name
        ? t('trash.libraries.deletedForeverWithNotes', { name: biblioteca.name, file: esito.notes_file_name })
        : t('trash.libraries.deletedForever', { name: biblioteca.name }))
    },
    onError: (e: { error?: unknown; stato?: number }) =>
      toast.error(messaggioErrore(e?.error ?? e, t('trash.deleteForeverFailed'), e?.stato)),
    onSettled: async () => {
      setDomanda(null)
      await rinfrescaDopoUnaBiblioteca(queryClient, 'cancellata')
    },
  })

  const rimanda = useMutation({
    mutationFn: async (invii: InvioDaProporre[]) => {
      const esiti = await Promise.allSettled(invii.map((i) =>
        queueBookForDevice(i.deviceId, { book_id: i.bookId, format: i.format, action: 'send' })))
      return esiti.filter((e) => e.status === 'rejected').length
    },
    onSuccess: (falliti, invii) => {
      if (falliti > 0) toast.error(t('trash.resendSomeFailed', { n: falliti, total: invii.length }))
      else toast.success(t('trash.libraries.resendQueued', { count: invii.length, n: invii.length }))
    },
    onSettled: () => {
      setDomanda(null)
      void queryClient.invalidateQueries({ queryKey: ['devices'] })
    },
  })

  const occupato = ripristina.isPending || perSempre.isPending

  if (nascondiSeVuoto && !isLoading && !isError && biblioteche.length === 0) return null

  return (
    <div className="flex flex-col gap-2" data-testid="cestino-biblioteche">
      {isLoading && <p className="text-[13px] text-muted-foreground">{t('common.loading')}</p>}
      {isError && (
        <p className="text-[13px] text-destructive">
          {t('trash.libraries.loadFailed')}{' '}
          <button type="button" className="underline" onClick={() => void refetch()}>{t('common.retry')}</button>
        </p>
      )}
      {!isLoading && !isError && biblioteche.length === 0 && (
        <p className="rounded-md border border-border p-4 text-[13px] text-muted-foreground" data-testid="cestino-biblioteche-vuoto">
          {t('trash.libraries.nothing')}
        </p>
      )}

      {biblioteche.length > 0 && (
        <ul className="flex flex-col divide-y divide-border rounded-md border border-border">
          {biblioteche.map((b) => (
            <li key={b.id} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2" data-testid="cestino-biblioteca-riga">
              <div className="min-w-0 flex-1">
                <div className="truncate text-[13px] font-medium">{b.name}</div>
                <div className="truncate text-[11.5px] text-muted-foreground">
                  {[
                    b.owner ? t('trash.libraries.owner', { owner: b.owner }) : null,
                    t('trash.libraries.books', { count: b.books_count, n: b.books_count }),
                    formatBytes(b.size_bytes),
                  ].filter(Boolean).join(' · ')}
                </div>
                <div className="text-[11.5px] text-muted-foreground">
                  {b.deleted_by
                    ? t('trash.libraries.deletedAtBy', { date: formatDateTime(b.deleted_at), user: b.deleted_by })
                    : t('trash.libraries.deletedAt', { date: formatDateTime(b.deleted_at) })}
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                {b.can_restore && (
                  <Button size="xs" variant="outline" disabled={occupato}
                          onClick={() => ripristina.mutate(b)} data-testid="cestino-biblioteca-ripristina">
                    {ripristina.isPending && ripristina.variables?.id === b.id
                      ? <Loader2 className="size-3.5 animate-spin" />
                      : <RotateCcw className="size-3.5" />}
                    {t('trash.restore')}
                  </Button>
                )}
                {b.can_delete_forever && (
                  <Button size="xs" variant="outline" disabled={occupato}
                          onClick={() => setDomanda({ tipo: 'per-sempre', biblioteca: b })}
                          data-testid="cestino-biblioteca-per-sempre">
                    <Trash2 className="size-3.5" />
                    {t('trash.deleteForever')}
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}

      {domanda?.tipo === 'per-sempre' && (
        <Dialog open onOpenChange={(open) => !open && !perSempre.isPending && setDomanda(null)}>
          <DialogContent className="max-w-md">
            <DialogHeader>
              <DialogTitle>{t('trash.libraries.confirmForeverTitle', { name: domanda.biblioteca.name })}</DialogTitle>
            </DialogHeader>
            <RiepilogoDellaBiblioteca id={domanda.biblioteca.id} />
            <DialogFooter>
              <Button variant="ghost" onClick={() => setDomanda(null)} disabled={perSempre.isPending}>
                {t('common.cancel')}
              </Button>
              <Button variant="destructive" onClick={() => perSempre.mutate(domanda.biblioteca)}
                      disabled={perSempre.isPending} data-testid="cestino-biblioteca-per-sempre-conferma">
                {perSempre.isPending && <Loader2 className="size-3.5 animate-spin" />}
                {t('trash.deleteForever')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}

      {domanda?.tipo === 'rimanda' && (
        <Dialog open onOpenChange={(open) => !open && !rimanda.isPending && setDomanda(null)}>
          <DialogContent className="max-w-md" data-testid="cestino-biblioteca-rimanda">
            <DialogHeader>
              <DialogTitle>{t('trash.libraries.restored', { name: domanda.biblioteca.name })}</DialogTitle>
            </DialogHeader>
            {domanda.inScadenza > 0 && (
              <p className="text-[13px] font-medium text-destructive" data-testid="cestino-biblioteca-in-scadenza">
                {t('trash.libraries.booksExpiring', { count: domanda.inScadenza, n: domanda.inScadenza })}
              </p>
            )}
            {domanda.invii.length > 0 && (
              <>
                <p className="text-[13px]">
                  {t('trash.libraries.devicesHadThem', {
                    devices: perLettore(domanda.invii)
                      .map((p) => t('trash.libraries.deviceBooks', { device: p.deviceName, count: p.libri, n: p.libri }))
                      .join(', '),
                  })}
                </p>
                <p className="text-[12.5px] text-muted-foreground">{t('trash.resendHint')}</p>
              </>
            )}
            <DialogFooter>
              {domanda.invii.length > 0 ? (
                <>
                  <Button variant="ghost" onClick={() => setDomanda(null)} disabled={rimanda.isPending}>
                    {t('trash.resendNo')}
                  </Button>
                  <Button onClick={() => rimanda.mutate(domanda.invii)} disabled={rimanda.isPending}
                          data-testid="cestino-biblioteca-rimanda-si">
                    {rimanda.isPending && <Loader2 className="size-3.5 animate-spin" />}
                    {t('trash.libraries.resendYes')}
                  </Button>
                </>
              ) : (
                <Button onClick={() => setDomanda(null)}>{t('trash.libraries.close')}</Button>
              )}
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </div>
  )
}

/** Il riepilogo prima di cancellare per sempre: i conti dal server, le frasi qui. */
function RiepilogoDellaBiblioteca({ id }: { id: number }) {
  const { t } = useLingua()
  const { data, isLoading, isError } = useQuery({
    // Fuori da ['libraries-trash']: vedi chiaveDelRiepilogo.
    queryKey: chiaveDelRiepilogo(id),
    queryFn: () => getLibraryDeletionImpact(id),
    staleTime: 0,
  })
  if (isLoading) return <p className="text-[13px] text-muted-foreground">{t('common.loading')}</p>
  if (isError || !data) return <p className="text-[13px] text-destructive">{t('trash.libraries.impactFailed')}</p>
  const parti = impactParts(data, 'forever')
  return (
    <div className="space-y-1.5 text-[13px]" data-testid="cestino-biblioteca-riepilogo">
      <p>{t('trash.libraries.foreverSentence', { count: data.books, n: data.books })}</p>
      {parti.length > 0 && (
        <p>
          {t('trash.libraries.impact', {
            parts: parti.map((p) => t(CHIAVI[p.key], { count: p.n, n: p.n })).join(', '),
          })}
        </p>
      )}
      {data.notes > 0 && <p className="text-muted-foreground">{t('trash.libraries.notesSaved')}</p>}
      {data.shared_with.length > 0 && (
        <p>{t('trash.libraries.sharedWith', { names: data.shared_with.join(', ') })}</p>
      )}
    </div>
  )
}
