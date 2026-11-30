import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import type { Book } from '@/types/library'
import { useConvertInfo } from '@/lib/queries'
import { BULK_CONVERT_JOB_KEY, expectSummaryFor, startBulkConvertJob } from '@/lib/bulkConvertJob'
import { errorDetail } from '@/lib/librarySettingsActions'
import { toast } from '@/lib/toast'
import { useLingua } from '@/lib/i18n'

interface BulkConvertDialogProps {
  books: Book[]
  libraryFolder: string
  onClose: () => void
}

// «Converti formato» per più libri (menu multiplo della Libreria). Qui si
// sceglie solo la destinazione: il formato d'origine lo sceglie il server
// libro per libro (l'EPUB se c'è), perché con venti libri di formati diversi
// una sola scelta d'origine non avrebbe senso. Il formato si AGGIUNGE al
// libro, come «Aggiungi come formato del libro» nella conversione singola:
// scaricare venti file convertiti non è un'opzione utile.
//
// Il giro parte sul server e questa finestra si chiude subito: l'avanzamento
// lo mostra BulkConvertJobIndicator, che c'è in ogni pagina.
export function BulkConvertDialog({ books, libraryFolder, onClose }: BulkConvertDialogProps) {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data: info, isLoading } = useConvertInfo()
  const [targetFormat, setTargetFormat] = useState('')
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (info?.supported_targets.length && !targetFormat) setTargetFormat(info.supported_targets[0])
  }, [info, targetFormat])

  // Quanti hanno già il formato scelto: lo si dice prima di partire, non solo
  // nel riepilogo. Il server li salta comunque, senza sovrascrivere.
  const alreadyThere = books.filter((b) => b.formats.some((f) => f.toLowerCase() === targetFormat.toLowerCase())).length

  async function start() {
    setStarting(true)
    setError(null)
    try {
      const avvio = await startBulkConvertJob(libraryFolder, books.map((b) => b.id), targetFormat)
      expectSummaryFor(avvio.job_id)
      await queryClient.invalidateQueries({ queryKey: BULK_CONVERT_JOB_KEY })
      toast.info(t('library.bulkConvert.started', { count: avvio.total, n: avvio.total, format: targetFormat.toUpperCase() }))
      onClose()
    } catch (e) {
      // Il 409 (un giro già in corso) arriva qui col suo motivo.
      setError(errorDetail(e, t('library.convert.failed')))
      setStarting(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle>{t('library.bulkConvert.title', { count: books.length, n: books.length })}</DialogTitle>
        </DialogHeader>

        {isLoading && <p className="text-[12.5px] text-muted-foreground">{t('library.convert.checkingEngine')}</p>}

        {!isLoading && !info?.available && (
          <p className="text-[12.5px] text-muted-foreground">
            {t('library.convert.engineUnavailable')} <code>KOLIBRE_EBOOK_CONVERT</code>.
          </p>
        )}

        {!isLoading && info?.available && (
          <div className="space-y-3">
            <div>
              <label className="mb-1 block text-[11px] font-medium text-muted-foreground">{t('library.convert.targetFormat')}</label>
              <Select value={targetFormat} onValueChange={setTargetFormat}>
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {info.supported_targets.map((f) => (
                    <SelectItem key={f} value={f}>
                      {f.toUpperCase()}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <p className="text-[12.5px] text-muted-foreground">{t('library.bulkConvert.explanation')}</p>
            {alreadyThere > 0 && (
              <p className="text-[12.5px] text-muted-foreground">
                {t('library.bulkConvert.alreadyThere', { count: alreadyThere, n: alreadyThere, format: targetFormat.toUpperCase() })}
              </p>
            )}
            {error && <p className="text-[12.5px] text-destructive">{error}</p>}
          </div>
        )}

        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            {info?.available ? t('common.cancel') : t('common.close')}
          </Button>
          {info?.available && (
            <Button onClick={() => void start()} disabled={starting || !targetFormat}>
              {t('library.convert.convert')}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
