// L'avanzamento della conversione di formato in blocco, in ogni pagina.
//
// Il giro vive sul server (lib/bulkConvertJob.ts): questo riquadro lo
// interroga, dice a che punto è e quale libro sta convertendo, e ha «Ferma».
// Compare anche riaprendo il browser a giro in corso, perché il primo
// caricamento lo ritrova. Solo a chi l'ha avviato: il giro di un'altra
// persona riguarda i suoi libri.
//
// Alla fine — se questa scheda l'ha visto girare — il riepilogo arriva come
// notifiche normali (riusciti, già nel formato, falliti col motivo) e le
// viste dei libri della biblioteca si rinfrescano: i formati nuovi ci sono.
import { useEffect, useRef } from 'react'
import { Loader2 } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import {
  BULK_CONVERT_JOB_KEY, clearExpectedSummary, isExpectedSummary, stopBulkConvertJob, useBulkConvertJob,
  type BulkConvertJob,
} from '@/lib/bulkConvertJob'
import { errorDetail } from '@/lib/librarySettingsActions'
import { toast } from '@/lib/toast'
import { numero, useLingua } from '@/lib/i18n'

// Le stesse quattro viste di BulkBookContextMenu/bookActionsContext.
const BOOK_VIEW_KEYS = ['books', 'books-page', 'books-pagination', 'valori-campi']

export function BulkConvertJobIndicator() {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data: job } = useBulkConvertJob()
  // L'id del giro visto girare da questa scheda: il riepilogo si mostra una
  // volta sola, e mai per un giro finito prima che la pagina si aprisse.
  const seenRunning = useRef<number | null>(null)

  useEffect(() => {
    if (!job || !job.started_by_you) return
    if (job.running) {
      seenRunning.current = job.job_id
      return
    }
    if (seenRunning.current !== job.job_id && !isExpectedSummary(job.job_id)) return
    seenRunning.current = null
    clearExpectedSummary()
    announceSummary(job)
    const folder = job.params.library_slug
    if (folder) {
      for (const key of BOOK_VIEW_KEYS) queryClient.invalidateQueries({ queryKey: [key, folder] })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job])

  function announceSummary(j: BulkConvertJob) {
    const format = (j.params.target_format ?? '').toUpperCase()
    if (j.interrupted) {
      toast.info(t('library.bulkConvert.interrupted', { done: j.processed, total: j.total }))
    }
    if (j.succeeded > 0) {
      toast.success(t('library.bulkConvert.done', { count: j.succeeded, n: j.succeeded, format }))
    }
    if (j.skipped > 0) {
      const titles = j.skips.map((s) => s.title ?? `#${s.id}`).join('; ')
      toast.info(t('library.bulkConvert.skipped', { count: j.skipped, n: j.skipped, format, titles }))
    }
    if (j.failed > 0) {
      const details = j.errors.map((e) => `${e.title ?? `#${e.id}`}: ${e.reason}`).join('; ')
      toast.error(t('library.bulkConvert.failed', { count: j.failed, n: j.failed, details }))
    }
  }

  async function stop() {
    try {
      if (job?.job_id) await stopBulkConvertJob(job.job_id)
    } catch (e) {
      toast.error(errorDetail(e, t('library.bulkConvert.stopFailed')))
    } finally {
      queryClient.invalidateQueries({ queryKey: BULK_CONVERT_JOB_KEY })
    }
  }

  if (!job?.running || !job.started_by_you) return null

  const format = (job.params.target_format ?? '').toUpperCase()
  const percent = Math.round((job.processed / Math.max(1, job.total)) * 100)

  return (
    <div className="pointer-events-auto rounded-md border border-primary/40 bg-card px-3 py-2.5 text-[13px] shadow-lg">
      <div className="flex items-center gap-2.5">
        <Loader2 className="size-4 shrink-0 animate-spin text-primary" />
        <span className="min-w-0 flex-1 tabular-nums">
          {t('library.bulkConvert.progress', { format, done: numero(job.processed), total: numero(job.total) })}
        </span>
        <Button variant="outline" size="sm" disabled={job.stop_requested} onClick={() => void stop()}>
          {t('library.bulkConvert.stop')}
        </Button>
      </div>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted">
        <div className="h-full bg-primary transition-[width] duration-300" style={{ width: `${percent}%` }} />
      </div>
      <p className="mt-1.5 truncate text-[12px] text-muted-foreground">
        {job.stop_requested
          ? t('library.bulkConvert.stopping')
          : job.current
            ? t('library.bulkConvert.current', { title: job.current.title ?? `#${job.current.id}` })
            : t('library.bulkConvert.canLeave')}
      </p>
    </div>
  )
}
