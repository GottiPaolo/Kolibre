import { useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import type { components } from '@/api/schema'
import { useLingua, type Valori } from '@/lib/i18n'
import { messaggioErrore } from '@/lib/messaggiErrore'
import { summarizeMoves, type ReaderOutcome } from '@/lib/effettiDelTrasloco'

// La conferma di un trasloco o di un accorpamento (F2 e F7,
// 30/11/2026): la finestra di Kolibre al posto di quella grigia del
// browser, e dentro, per ogni lettore che ha il libro, che cosa gli succede
// — la copia resta senza riscaricarla (stesso file, o stessi capitoli), o si
// toglie alla prossima Sync, e perché. Vedi lib/effettiDelTrasloco.ts.
//
// L'anteprima è un'informazione in più, non un permesso: finché non arriva
// (o se fallisce) la finestra resta usabile e dice solo che sta guardando.

// Il libro e' il suo id (`books.id`, Kolibre 2.0); `target_library_slug`
// resta, perche' li' si sceglie una BIBLIOTECA d'arrivo, non un libro. I
// nomi sono quelli di `POST /api/v1/books/move-impact`.
export interface PlannedOperation {
  book_id: number
  target_library_slug: string
  /** Assente per «Copia ed elimina»: il libro di arrivo lo decide il server. */
  target_book_id?: number | null
}

interface Props {
  title: string
  children?: ReactNode
  operations: PlannedOperation[]
  confirmLabel: string
  busyLabel: string
  failedMessage: string
  onConfirm: () => Promise<void>
  onClose: () => void
}

function motivi(r: ReaderOutcome, t: (chiave: string, valori?: Valori) => string): string {
  const noti: Record<string, string> = {
    not_capable: 'moveImpact.reason.notCapable',
    different_file: 'moveImpact.reason.differentFile',
    unknown_file: 'moveImpact.reason.unknownFile',
    format_missing: 'moveImpact.reason.formatMissing',
    already_on_device: 'moveImpact.reason.alreadyOnDevice',
    already_removing: 'moveImpact.reason.alreadyRemoving',
  }
  return r.reasons.map((m) => (noti[m] ? t(noti[m]) : m)).join('; ')
}

export function ConfermaTraslocoDialog({
  title, children, operations, confirmLabel, busyLabel, failedMessage, onConfirm, onClose,
}: Props) {
  const { t } = useLingua()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { data, isLoading } = useQuery({
    queryKey: ['move-impact', operations],
    queryFn: async () => {
      const { data, error } = await api.POST('/api/v1/books/move-impact', {
        body: { operations },
      })
      if (error) throw error
      return (data as components['schemas']['MoveImpact']).operations
    },
    staleTime: 0,
    enabled: operations.length > 0,
  })
  const sintesi = summarizeMoves(data)

  async function conferma() {
    setBusy(true)
    setError(null)
    try {
      await onConfirm()
    } catch (err) {
      setError(messaggioErrore(err, failedMessage))
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        {children}
        {isLoading && <p className="text-[12.5px] text-muted-foreground">{t('moveImpact.checking')}</p>}
        {sintesi.refused > 0 && (
          <p className="text-[13px]">{t('moveImpact.refused', { count: sintesi.refused, n: sintesi.refused })}</p>
        )}
        {sintesi.readers.length > 0 && (
          <div className="space-y-1.5 text-[13px]">
            <p>{t('moveImpact.onReaders', { count: sintesi.readers.length, n: sintesi.readers.length })}</p>
            <ul className="max-h-48 space-y-1 overflow-y-auto pl-1">
              {sintesi.readers.map((r) => (
                <li key={r.deviceId} data-reader={r.deviceName}>
                  <span className="font-medium">{r.deviceName}</span>
                  {': '}
                  {r.kept > 0 && (
                    <span>
                      {t(r.keptByChapters > 0 ? 'moveImpact.keptChapters' : 'moveImpact.kept', { count: r.kept, n: r.kept })}
                    </span>
                  )}
                  {r.kept > 0 && r.removed > 0 && '; '}
                  {r.removed > 0 && (
                    <span className="text-destructive">
                      {t('moveImpact.removed', { count: r.removed, n: r.removed })}
                      {r.reasons.length > 0 && ` (${motivi(r, t)})`}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
        {error && <p className="text-[12.5px] text-destructive">{error}</p>}
        <DialogFooter>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {t('common.cancel')}
          </Button>
          <Button onClick={() => void conferma()} disabled={busy}>
            {busy ? busyLabel : confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
