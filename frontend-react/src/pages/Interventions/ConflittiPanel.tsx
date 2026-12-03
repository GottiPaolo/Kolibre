// I conflitti coi lettori: le copie sui lettori che non sono più il file del
// server.
//
// **Il contesto, da zero.** Quando cambiano i metadati di un libro, il server
// riscrive il suo EPUB. Le copie già consegnate ai lettori restano quelle di
// prima, e ognuna è un «conflitto» (backend/app/services/device_conflicts.py).
// Per ogni copia si sceglie una di tre strade, o nessuna:
//
//  - «Sovrascrivi»: al prossimo Sync il lettore riceve il file nuovo al posto
//    del vecchio e tiene posizione, note e statistiche. Si può solo con i
//    capitoli uguali (altrimenti le note finirebbero nel posto sbagliato) e
//    con un plugin che sa farlo (1.0.6);
//  - «Togli dal lettore»: la rimozione di sempre;
//  - «Togli e rimanda»: tolta, e mandata di nuovo. I dati di lettura che il
//    lettore tiene accanto al file si perdono, ma note e posizione tornano
//    dal server.
//
// **Il conflitto «di nome»** (Kolibre 2.0): una copia rimasta col nome
// vecchio dopo il cambio dell'id dei libri. Lì le strade sono «Riprova il
// cambio di nome» (la prima), «Togli dal lettore» e «Togli e rimanda»; mai
// «Sovrascrivi» (lib/conflittiDeiLettori.ts, `rowActions`).
//
// **«Lascia così» non è un pulsante** (decisione del 30/11/2026): non
// fare niente è già lasciarla, e la riga resta come promemoria finché il
// libro non lascia il lettore. La pagina lo dice in una riga.
//
// Le regole che leggono le righe (perché Sovrascrivi è spento, a che punto è
// una decisione) stanno in lib/conflittiDeiLettori.ts, che ha la sua prova.
import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { ChevronDown, Loader2, RefreshCw, Smartphone } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { DeviceStatusPill } from '@/components/DeviceStatusPill'
import type { PillTone } from '@/lib/deviceFormat'
import { formatDateTime } from '@/lib/deviceFormat'
import { api } from '@/lib/api'
import { toast } from '@/lib/toast'
import { messaggioErrore } from '@/lib/messaggiErrore'
import { useMe } from '@/lib/settingsActions'
import { useLingua, type Valori } from '@/lib/i18n'
import {
  decisionState, groupByBook, isNameConflict, overwritableNow, overwriteBlock, readingTimeParts, rowActions,
  rowsForBookAction,
  type BookConflicts, type ConflictAction, type DecisionState, type DeviceConflictRow, type OverwriteBlock,
} from '@/lib/conflittiDeiLettori'
import { percorsoDelLibro } from '@/lib/indirizzi'

type Traduci = (chiave: string, valori?: Valori) => string
type Azione = ConflictAction

const CHIAVE = ['interventi', 'conflitti-coi-lettori']

async function leggiConflitti() {
  const { data, error } = await api.GET('/api/kolibre/interventions/device-conflicts', {})
  if (error) throw error
  return data
}

/** Lo stato dei capitoli come chip: colore e frase. Chiavi scritte per intero
 *  perché la prova delle traduzioni le trovi. */
function chipCapitoli(riga: DeviceConflictRow, t: Traduci): { label: string; tone: PillTone; title: string } {
  // Un conflitto «di nome» non è una questione di capitoli: il chip dice
  // che cosa è successo al nome.
  if (isNameConflict(riga)) {
    return { label: t('interventions.conflicts.kind.name'), tone: 'warning', title: t('interventions.conflicts.kind.nameHelp') }
  }
  const chapters = riga.chapters
  if (chapters === 'same') {
    return { label: t('interventions.conflicts.chapters.same'), tone: 'positive', title: t('interventions.conflicts.chapters.sameHelp') }
  }
  if (chapters === 'different') {
    return { label: t('interventions.conflicts.chapters.different'), tone: 'warning', title: t('interventions.conflicts.chapters.differentHelp') }
  }
  return { label: t('interventions.conflicts.chapters.unknown'), tone: 'muted', title: t('interventions.conflicts.chapters.unknownHelp') }
}

function motivoSovrascrivi(blocco: OverwriteBlock, t: Traduci): string {
  if (blocco === 'chapters_different') return t('interventions.conflicts.overwriteBlocked.chaptersDifferent')
  if (blocco === 'chapters_unknown') return t('interventions.conflicts.overwriteBlocked.chaptersUnknown')
  return t('interventions.conflicts.overwriteBlocked.pluginTooOld')
}

function fraseDecisione(stato: DecisionState, t: Traduci): string | null {
  switch (stato) {
    case 'none': return null
    case 'overwrite_waiting': return t('interventions.conflicts.decision.overwriteWaiting')
    case 'remove_waiting': return t('interventions.conflicts.decision.removeWaiting')
    case 'resend_waiting': return t('interventions.conflicts.decision.resendWaiting')
    case 'remove_declined': return t('interventions.conflicts.decision.removeDeclined')
    default: return t('interventions.conflicts.decision.waiting')
  }
}

function nomeAzione(azione: Azione, t: Traduci): string {
  if (azione === 'retry_rename') return t('interventions.conflicts.action.retryRename')
  if (azione === 'overwrite') return t('interventions.conflicts.action.overwrite')
  if (azione === 'remove') return t('interventions.conflicts.action.remove')
  return t('interventions.conflicts.action.removeAndResend')
}

/** Che cosa succede, detto prima: la frase della finestra di conferma. */
function conseguenza(azione: Azione, t: Traduci): string {
  if (azione === 'retry_rename') return t('interventions.conflicts.confirm.retryRenameEffect')
  if (azione === 'overwrite') return t('interventions.conflicts.confirm.overwriteEffect')
  if (azione === 'remove') return t('interventions.conflicts.confirm.removeEffect')
  return t('interventions.conflicts.confirm.removeAndResendEffect')
}

/** Il titolo della conferma: una frase per azione, perché in italiano il
 *  verbo cambia la preposizione («su» il Kindle, «dal» Kindle). */
function titoloRiga(azione: Azione, riga: DeviceConflictRow, t: Traduci): string {
  const valori = { title: riga.title ?? '', device: riga.device_name }
  if (azione === 'retry_rename') return t('interventions.conflicts.confirm.rowTitleRetryRename', valori)
  if (azione === 'overwrite') return t('interventions.conflicts.confirm.rowTitleOverwrite', valori)
  if (azione === 'remove') return t('interventions.conflicts.confirm.rowTitleRemove', valori)
  return t('interventions.conflicts.confirm.rowTitleRemoveAndResend', valori)
}

function titoloLibro(azione: Azione, titolo: string, quante: number, t: Traduci): string {
  const valori = { title: titolo, count: quante, n: quante }
  if (azione === 'retry_rename') return t('interventions.conflicts.confirm.bookTitleRetryRename', valori)
  if (azione === 'overwrite') return t('interventions.conflicts.confirm.bookTitleOverwrite', valori)
  if (azione === 'remove') return t('interventions.conflicts.confirm.bookTitleRemove', valori)
  return t('interventions.conflicts.confirm.bookTitleRemoveAndResend', valori)
}

/** La domanda in sospeso: su una copia, su un libro, o su tutte. */
type Domanda =
  | { tipo: 'riga'; azione: Azione; riga: DeviceConflictRow }
  | { tipo: 'libro'; azione: Azione; libro: BookConflicts }
  | { tipo: 'tutti'; righe: DeviceConflictRow[] }

export function ConflittiPanel() {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { data: me } = useMe()
  const { data, isLoading } = useQuery({ queryKey: CHIAVE, queryFn: leggiConflitti })
  const [domanda, setDomanda] = useState<Domanda | null>(null)

  const righe = useMemo(() => data?.conflicts ?? [], [data])
  const libri = useMemo(() => groupByBook(righe), [righe])
  const sovrascrivibili = useMemo(() => overwritableNow(righe), [righe])

  // Una decisione cambia anche lo stato della copia sul dispositivo: la
  // pagina del dispositivo e la colonna della Libreria devono rileggerlo.
  const ricarica = () => {
    void queryClient.invalidateQueries({ queryKey: CHIAVE })
    void queryClient.invalidateQueries({ queryKey: ['devices'] })
  }

  const esitoDecisioni = (esito: { applied: number; refused: { reason: string }[] }) => {
    if (esito.applied > 0) {
      toast.success(t('interventions.conflicts.applied', { count: esito.applied, n: esito.applied }))
    }
    // I rifiuti non sono un errore, ma vanno detti, col motivo del primo:
    // sono quasi sempre tutti lo stesso (un lettore che non accetta rimozioni).
    if (esito.refused.length > 0) {
      toast.info(t('interventions.conflicts.refused', {
        count: esito.refused.length, n: esito.refused.length, reason: esito.refused[0].reason,
      }))
    }
  }

  const decido = useMutation({
    mutationFn: async (d: Domanda) => {
      if (d.tipo === 'riga') {
        const { data, error, response } = await api.POST('/api/kolibre/interventions/device-conflicts/{conflict_id}/decide', {
          params: { path: { conflict_id: d.riga.id } },
          body: { action: d.azione },
        })
        if (error) throw { error, stato: response.status }
        return data
      }
      if (d.tipo === 'libro') {
        const { data, error, response } = await api.POST('/api/kolibre/interventions/device-conflicts/decide-book', {
          body: { book_id: d.libro.bookId, format: d.libro.format, action: d.azione },
        })
        if (error) throw { error, stato: response.status }
        return data
      }
      const { data, error, response } = await api.POST('/api/kolibre/interventions/device-conflicts/overwrite-all', {})
      if (error) throw { error, stato: response.status }
      return data
    },
    onSuccess: esitoDecisioni,
    onError: (e: { error?: unknown; stato?: number }) =>
      toast.error(messaggioErrore(e?.error ?? e, t('interventions.conflicts.decideFailed'), e?.stato)),
    onSettled: () => {
      setDomanda(null)
      ricarica()
    },
  })

  const controllo = useMutation({
    mutationFn: async () => {
      const { data, error, response } = await api.POST('/api/kolibre/interventions/device-conflicts/check', {})
      if (error) throw { error, stato: response.status }
      return data
    },
    onSuccess: (esito) => {
      toast.success(t('interventions.conflicts.checked', { checked: esito.checked, opened: esito.opened, open: esito.open }))
    },
    onError: (e: { error?: unknown; stato?: number }) =>
      toast.error(messaggioErrore(e?.error ?? e, t('interventions.conflicts.checkFailed'), e?.stato)),
    onSettled: ricarica,
  })

  const occupato = decido.isPending

  return (
    <div className="flex flex-col gap-3">
      <p className="text-[12.5px] text-muted-foreground">{t('interventions.conflicts.explanation')}</p>
      <p className="text-[12.5px] text-muted-foreground">{t('interventions.conflicts.leaveItHint')}</p>

      <div className="flex flex-wrap items-center gap-2 rounded-md bg-muted/40 p-2.5">
        <Button
          size="xs"
          disabled={occupato || sovrascrivibili.length === 0}
          title={sovrascrivibili.length === 0 ? t('interventions.conflicts.overwriteAllNone') : undefined}
          onClick={() => setDomanda({ tipo: 'tutti', righe: sovrascrivibili })}
        >
          {t('interventions.conflicts.overwriteAll', { n: sovrascrivibili.length })}
        </Button>
        {me?.is_admin && (
          <Button
            variant="outline"
            size="xs"
            className="ml-auto"
            disabled={controllo.isPending}
            title={t('interventions.conflicts.checkNowHelp')}
            onClick={() => controllo.mutate()}
          >
            {controllo.isPending ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />}
            {t('interventions.conflicts.checkNow')}
          </Button>
        )}
      </div>

      {isLoading && <p className="text-[13px] text-muted-foreground">{t('common.loading')}</p>}

      {!isLoading && righe.length === 0 && (
        <p className="text-[13px] text-muted-foreground" data-testid="conflitti-vuoto">
          {t('interventions.conflicts.empty')}
        </p>
      )}

      {libri.length > 0 && (
        <div className="flex max-h-[640px] flex-col gap-2.5 overflow-y-auto">
          {libri.map((libro) => (
            <div key={libro.key} className="rounded-md border border-border/70" data-testid="conflitti-libro">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-border/70 px-2.5 py-1.5">
                {/* Il titolo porta al libro, come negli altri Interventi:
                    `/{biblioteca}/{id}` (lib/indirizzi.ts). */}
                {libro.title != null && libro.library ? (
                  <button
                    type="button"
                    className="min-w-0 truncate text-left text-[13px] font-medium hover:underline"
                    title={t('interventions.conflicts.openBook')}
                    onClick={() => libro.library && navigate(
                      percorsoDelLibro(libro.library, libro.bookId),
                      { state: { libraryFolder: libro.library } },
                    )}
                  >
                    {libro.title}
                  </button>
                ) : (
                  <span className="text-[13px] text-muted-foreground">
                    {t('interventions.conflicts.bookGone', { id: libro.bookId })}
                  </span>
                )}
                {libro.author && <span className="truncate text-[12px] text-muted-foreground">{libro.author}</span>}
                <span className="text-[11px] text-[var(--text-faint)]">{libro.format}</span>
                <span className="text-[11.5px] text-muted-foreground">
                  · {t('interventions.conflicts.readerCount', { count: libro.rows.length, n: libro.rows.length })}
                </span>
                {/* La stessa decisione su tutti i lettori del libro. Solo con
                    più di un lettore: con uno solo sono i pulsanti della riga. */}
                {libro.rows.length > 1 && (
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="ghost" size="xs" className="ml-auto" disabled={occupato}>
                        {t('interventions.conflicts.bookActions')}
                        <ChevronDown className="size-3" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="min-w-[14rem]">
                      {(['retry_rename', 'overwrite', 'remove', 'remove_and_resend'] as const).map((azione) => {
                        const quante = rowsForBookAction(libro, azione)
                        // «Riprova il cambio di nome» solo dove c'è un
                        // conflitto di nome; le altre voci restano, spente
                        // quando non toccherebbero nessuna copia.
                        if (azione === 'retry_rename' && quante === 0) return null
                        return (
                          <DropdownMenuItem
                            key={azione}
                            disabled={quante === 0}
                            onSelect={() => setDomanda({ tipo: 'libro', azione, libro })}
                          >
                            {t('interventions.conflicts.bookActionItem', { action: nomeAzione(azione, t), n: quante })}
                          </DropdownMenuItem>
                        )
                      })}
                    </DropdownMenuContent>
                  </DropdownMenu>
                )}
              </div>
              <div className="flex flex-col divide-y divide-border/60">
                {libro.rows.map((r) => (
                  <RigaConflitto
                    key={r.id}
                    riga={r}
                    disattivato={occupato}
                    onDecidi={(azione) => setDomanda({ tipo: 'riga', azione, riga: r })}
                    onApriLettore={() => navigate(`/dispositivi/${r.device_id}`)}
                    t={t}
                  />
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      {domanda && (
        <ConfermaDecisione
          domanda={domanda}
          inCorso={decido.isPending}
          onChiudi={() => !decido.isPending && setDomanda(null)}
          onConferma={() => decido.mutate(domanda)}
          t={t}
        />
      )}
    </div>
  )
}

function RigaConflitto({
  riga, disattivato, onDecidi, onApriLettore, t,
}: {
  riga: DeviceConflictRow
  disattivato: boolean
  onDecidi: (azione: Azione) => void
  onApriLettore: () => void
  t: Traduci
}) {
  const chip = chipCapitoli(riga, t)
  const azioni = rowActions(riga)
  const blocco = isNameConflict(riga) ? null : overwriteBlock(riga)
  const stato = decisionState(riga)
  const fraseStato = fraseDecisione(stato, t)
  const tempo = readingTimeParts(riga.reading_seconds)

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-2.5 py-1.5" data-testid="conflitto">
      <button
        type="button"
        className="flex min-w-[9rem] items-center gap-1.5 text-left text-[12.5px] font-medium hover:underline"
        title={t('interventions.conflicts.openDevice')}
        onClick={onApriLettore}
      >
        <Smartphone className="size-3.5 shrink-0 text-muted-foreground" />
        {riga.device_name}
      </button>
      <DeviceStatusPill label={chip.label} tone={chip.tone} title={chip.title} />
      <span className="text-[11.5px] text-muted-foreground">
        {riga.reading_seconds > 0
          ? t('interventions.conflicts.readingTime', {
              time: tempo.hours > 0
                ? t('interventions.conflicts.hoursMinutes', { h: tempo.hours, m: tempo.minutes })
                : t('interventions.conflicts.minutes', { m: tempo.minutes }),
              date: formatDateTime(riga.last_read_at),
            })
          : t('interventions.conflicts.neverRead')}
        {' · '}
        {t('interventions.conflicts.notesCount', { count: riga.notes_count, n: riga.notes_count })}
      </span>

      <div className="ml-auto flex flex-wrap items-center gap-1.5">
        {fraseStato && (
          <span className="text-[11.5px] text-[var(--warning)]" data-testid="conflitto-decisione"
                title={riga.decided_at ? t('interventions.conflicts.decidedAt', { date: formatDateTime(riga.decided_at) }) : undefined}>
            {fraseStato}
          </span>
        )}
        {/* Un pulsante spento da solo non dice perché: il motivo sta nel
            suggerimento del suo contenitore, che riceve il passaggio del
            mouse anche quando il pulsante è disattivato. */}
        {azioni.map((azione) =>
          azione === 'overwrite' ? (
            <span key={azione} title={blocco ? motivoSovrascrivi(blocco, t) : t('interventions.conflicts.overwriteHelp')}>
              <Button size="xs" variant="outline" disabled={disattivato || blocco !== null}
                      onClick={() => onDecidi('overwrite')}>
                {t('interventions.conflicts.action.overwrite')}
              </Button>
            </span>
          ) : (
            <Button key={azione} size="xs" variant={azione === 'retry_rename' ? 'default' : 'outline'}
                    disabled={disattivato} onClick={() => onDecidi(azione)} data-testid={`conflitto-${azione}`}>
              {nomeAzione(azione, t)}
            </Button>
          ),
        )}
      </div>
      {blocco && (
        <p className="basis-full text-[11px] text-[var(--text-faint)]" data-testid="conflitto-motivo">
          {motivoSovrascrivi(blocco, t)}
        </p>
      )}
    </div>
  )
}

function ConfermaDecisione({
  domanda, inCorso, onChiudi, onConferma, t,
}: {
  domanda: Domanda
  inCorso: boolean
  onChiudi: () => void
  onConferma: () => void
  t: Traduci
}) {
  let titolo: string
  let corpo: string
  let nota: string | null = null
  let bottone: string
  if (domanda.tipo === 'riga') {
    titolo = titoloRiga(domanda.azione, domanda.riga, t)
    corpo = conseguenza(domanda.azione, t)
    bottone = nomeAzione(domanda.azione, t)
  } else if (domanda.tipo === 'libro') {
    const quante = rowsForBookAction(domanda.libro, domanda.azione)
    titolo = titoloLibro(domanda.azione, domanda.libro.title ?? '', quante, t)
    corpo = conseguenza(domanda.azione, t)
    const escluse = domanda.libro.rows.length - quante
    if (escluse > 0) {
      nota = domanda.azione === 'retry_rename'
        ? t('interventions.conflicts.confirm.bookSkippedRename', { count: escluse, n: escluse })
        : domanda.azione === 'overwrite'
          ? t('interventions.conflicts.confirm.bookSkipped', { count: escluse, n: escluse })
          : t('interventions.conflicts.confirm.bookSkippedRemove', { count: escluse, n: escluse })
    }
    bottone = nomeAzione(domanda.azione, t)
  } else {
    const quante = domanda.righe.length
    titolo = t('interventions.conflicts.confirm.allTitle', { count: quante, n: quante })
    corpo = t('interventions.conflicts.confirm.allEffect')
    bottone = t('interventions.conflicts.action.overwrite')
  }
  const distruttiva = domanda.tipo !== 'tutti' && domanda.azione !== 'overwrite' && domanda.azione !== 'retry_rename'

  return (
    <Dialog open onOpenChange={(open) => !open && onChiudi()}>
      <DialogContent className="max-w-md" data-testid="conflitti-conferma">
        <DialogHeader>
          <DialogTitle>{titolo}</DialogTitle>
        </DialogHeader>
        <p className="text-[13px] leading-relaxed">{corpo}</p>
        {nota && <p className="text-[12.5px] text-muted-foreground">{nota}</p>}
        <DialogFooter>
          <Button variant="ghost" onClick={onChiudi} disabled={inCorso}>
            {t('common.cancel')}
          </Button>
          <Button variant={distruttiva ? 'destructive' : 'default'} onClick={onConferma} disabled={inCorso}>
            {inCorso && <Loader2 className="size-3.5 animate-spin" />}
            {bottone}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/** Quanti conflitti aperti: serve all'intestazione, che si legge da chiusa. */
export function useQuantiConflitti(): number | null {
  const { data } = useQuery({ queryKey: CHIAVE, queryFn: leggiConflitti })
  return data ? data.total : null
}
