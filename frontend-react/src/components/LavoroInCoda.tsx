// L'avanzamento di un lavoro della coda del server, con «Ferma».
//
// Un componente solo per tutti i comandi che rispondono 202 (scansione,
// pagine, impronte, allineamento, percorsi, qualità, indice di ricerca,
// importazione di una biblioteca, importazione in blocco): legge
// `GET /api/v1/jobs/{id}` ogni secondo finché il lavoro non finisce, mostra
// quanti su quanti, e ferma con `POST /api/v1/jobs/{id}/cancel`. Alla fine
// chiama `onDone` una volta, col lavoro finito: chi l'ha avviato decide che
// cosa dire e che cosa rinfrescare.
//
// `avviaUnLavoro` (lib/avviaUnLavoro.ts) è il modo comune di far partire un
// comando: col 409 `job_already_running` dice che un lavoro uguale c'è già
// e, se il server ne ha dato l'id, si mostra l'avanzamento di quello.
import { useEffect, useRef } from 'react'
import { CheckCircle2, Loader2, XCircle } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { cancelJob, jobKey, useJob, type Job } from '@/lib/jobQueries'
import { lavoroFermabile, lavoroFinito, percentualeDelLavoro } from '@/lib/lavoriInCoda'
import { messaggioErrore } from '@/lib/messaggiErrore'
import { numero, useLingua } from '@/lib/i18n'
import { toast } from '@/lib/toast'

interface Props {
  jobId: number
  /** Che cosa sta facendo, in poche parole («Scansione della biblioteca»). */
  label: string
  /** Chiamata una volta, quando il lavoro finisce (riuscito, fallito o fermato). */
  onDone?: (job: Job) => void
}

export function LavoroInCoda({ jobId, label, onDone }: Props) {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data: job, error } = useJob(jobId)
  const avvisato = useRef<number | null>(null)

  useEffect(() => {
    if (!job || !lavoroFinito(job) || avvisato.current === job.id) return
    avvisato.current = job.id
    onDone?.(job)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job])

  async function ferma() {
    try {
      const fermato = await cancelJob(jobId)
      queryClient.setQueryData(jobKey(jobId), fermato)
    } catch (e) {
      toast.error(messaggioErrore(e, t('jobs.stopFailed')))
    }
  }

  if (error) return <p className="text-[12px] text-destructive">{messaggioErrore(error, t('jobs.loadFailed'))}</p>
  if (!job) {
    return (
      <div className="flex items-center gap-2 text-[13px] text-muted-foreground">
        <Loader2 className="size-4 animate-spin" />
        {label}
      </div>
    )
  }

  const finito = lavoroFinito(job)
  const percentuale = percentualeDelLavoro(job)
  const quanti =
    job.progress_total != null && job.progress_total > 0
      ? t('jobs.progress', { done: numero(job.progress_current ?? 0), total: numero(job.progress_total) })
      : null

  return (
    <div className="rounded-md border border-border bg-card px-3 py-2.5 text-[13px]" data-job-id={job.id}>
      <div className="flex items-center gap-2.5">
        {job.status === 'succeeded' ? (
          <CheckCircle2 className="size-4 shrink-0 text-primary" />
        ) : job.status === 'failed' ? (
          <XCircle className="size-4 shrink-0 text-destructive" />
        ) : finito ? (
          <XCircle className="size-4 shrink-0 text-muted-foreground" />
        ) : (
          <Loader2 className="size-4 shrink-0 animate-spin text-primary" />
        )}
        <span className="min-w-0 flex-1">
          {label}
          {' · '}
          <span className="text-muted-foreground">{t(`jobs.status.${job.status}`)}</span>
          {quanti && !finito && <span className="tabular-nums text-muted-foreground"> · {quanti}</span>}
        </span>
        {lavoroFermabile(job) && (
          <Button variant="outline" size="sm" onClick={() => void ferma()}>
            {t('jobs.stop')}
          </Button>
        )}
      </div>
      {!finito && percentuale != null && (
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted">
          <div className="h-full bg-primary transition-[width] duration-300" style={{ width: `${percentuale}%` }} />
        </div>
      )}
      {job.status === 'failed' && job.error_message && (
        <p className="mt-1.5 text-[12px] text-destructive">{job.error_message}</p>
      )}
    </div>
  )
}

