// Il modo comune di far partire un comando che risponde 202 (un lavoro della
// coda): l'avanzamento poi lo mostra components/LavoroInCoda.tsx.
import { lavoroGiaInCorso } from './lavoriInCoda'
import { messaggioErrore } from './messaggiErrore'
import { t } from './i18n'
import { toast } from './toast'

/**
 * Fa partire il comando e torna l'id del lavoro da seguire, oppure null se
 * non c'è niente da seguire.
 *
 * Col 409 `job_already_running` non solleva: dice che un lavoro uguale c'è
 * già e torna il suo id, se il server l'ha dato (a chi lo può vedere), così
 * chi chiama ne mostra l'avanzamento invece di avviarne un secondo. Ogni
 * altro errore lo dice col motivo del server, o con `fallback`, e torna null.
 */
export async function avviaUnLavoro(avvia: () => Promise<number>, fallback: string): Promise<number | null> {
  try {
    return await avvia()
  } catch (e) {
    const gia = lavoroGiaInCorso(e)
    if (gia) {
      toast.info(gia.jobId != null ? t('jobs.alreadyRunning') : t('jobs.alreadyRunningHidden'))
      return gia.jobId
    }
    toast.error(messaggioErrore(e, fallback))
    return null
  }
}
