import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { EyeOff, Link2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { toast } from '@/lib/toast'
import { useForeignReadings, type LetturaFuoriBiblioteca } from '@/lib/statsQueries'
import { assignForeignReading, hideForeignReading, unhideForeignReading } from '@/lib/statsActions'
import { formatDateTime } from '@/lib/deviceFormat'
import { messaggioErrore } from '@/lib/messaggiErrore'
import { useLingua } from '@/lib/i18n'
import { formatDurationHuman } from '@/pages/Statistics/statsCompute'
import { BookPickerDialog } from '@/pages/Devices/BookPickerDialog'
import type { Book } from '@/types/library'

// Le letture fuori biblioteca (N8; Kolibre 2.0, fase F3, blocchi C3 e C6).
//
// Da zero: ogni lettore KOReader tiene le sue statistiche, e il server ne ha
// una copia per lettore (il «deposito»). Con N2 Kolibre gestisce solo i suoi
// libri: la lettura di un file che non è un libro della biblioteca resta nel
// deposito e non diventa una riga. Questa pagina la mostra, ricalcolata dal
// server a ogni apertura (backend/app/services/foreign_readings.py), con due
// azioni:
//   * «Questo è il libro…»: si sceglie il libro della biblioteca, l'impronta
//     del file diventa sua e il server ridà subito le sessioni dal deposito;
//   * «Nascondi»: la voce non compare più (resta in fondo, per rimetterla).
//
// Prende il posto delle due code di prima — le note orfane e le sessioni
// orfane, con «Accoppia» e «Scarta» — che con N2 non esistono più. Le note
// dei libri estranei non si raccolgono: se il libro entra in biblioteca,
// arrivano dal lettore alla sincronizzazione dopo.
//
// Una voce è un'impronta, mai un titolo: due libri il cui titolo differisce
// solo per le maiuscole sono due voci, come nell'esportazione.

export function ForeignReadingsPanel() {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data, isLoading } = useForeignReadings()
  const [scegliendo, setScegliendo] = useState<LetturaFuoriBiblioteca | null>(null)
  const [occupata, setOccupata] = useState<string | null>(null)

  const voci = data?.items ?? []
  const visibili = voci.filter((v) => !v.hidden)
  const nascoste = voci.filter((v) => v.hidden)

  function titoloDi(v: LetturaFuoriBiblioteca): string {
    return v.title || t('interventions.foreignReadings.unknownTitle')
  }

  function aggiorna() {
    void queryClient.invalidateQueries({ queryKey: ['stats-foreign-readings'] })
  }

  async function attribuisci(book: Book) {
    if (!scegliendo) return
    const voce = scegliendo
    setOccupata(voce.file_hash)
    try {
      const esito = await assignForeignReading(voce.file_hash, book.id)
      setScegliendo(null)
      toast.success(t('interventions.foreignReadings.assigned', {
        count: esito.pages_added, n: esito.pages_added, title: book.title,
      }))
      aggiorna()
      // Le righe di lettura ridate (A7i) cambiano le statistiche di quel libro.
      void queryClient.invalidateQueries({
        predicate: (q) => typeof q.queryKey[0] === 'string' && q.queryKey[0].startsWith('stats-'),
      })
    } catch (err) {
      // Il motivo del server, se c'e' (per esempio: l'impronta e' gia' di un
      // altro libro), e non una frase generica.
      toast.error(messaggioErrore(err, t('interventions.foreignReadings.assignFailed')))
    } finally {
      setOccupata(null)
    }
  }

  async function nascondi(v: LetturaFuoriBiblioteca) {
    setOccupata(v.file_hash)
    try {
      await hideForeignReading(v.file_hash)
      aggiorna()
    } catch (err) {
      toast.error(messaggioErrore(err, t('interventions.foreignReadings.hideFailed')))
    } finally {
      setOccupata(null)
    }
  }

  async function rimetti(v: LetturaFuoriBiblioteca) {
    try {
      await unhideForeignReading(v.file_hash)
      aggiorna()
    } catch (err) {
      toast.error(messaggioErrore(err, t('interventions.foreignReadings.hideFailed')))
    }
  }

  if (isLoading) {
    return <p className="text-[13px] text-muted-foreground">{t('common.loading')}</p>
  }

  return (
    <>
      <p className="mb-3 text-[12.5px] text-muted-foreground">{t('interventions.foreignReadings.intro')}</p>

      {visibili.length === 0 && (
        <p className="text-[13px] text-muted-foreground">{t('interventions.foreignReadings.none')}</p>
      )}

      <div className="flex max-h-[520px] flex-col gap-1 overflow-y-auto">
        {visibili.map((v) => (
          <div key={v.file_hash} className="group flex flex-wrap items-start gap-x-2.5 gap-y-1 rounded-md px-2 py-1.5 text-[13px] hover:bg-accent">
            <div className="min-w-0 flex-1">
              <span className="block truncate font-medium" title={titoloDi(v)}>{titoloDi(v)}</span>
              {v.authors && <span className="block truncate text-[12px] text-muted-foreground">{v.authors}</span>}
              {v.devices.map((r) => (
                <span key={r.device_id} className="block truncate text-[12px] text-muted-foreground">
                  {t('interventions.foreignReadings.readerLine', {
                    device: r.device_name,
                    time: formatDurationHuman(r.duration_seconds),
                    pages: r.pages,
                    count: r.pages,
                    n: r.pages,
                  })}
                  {r.last_opened_at && ` · ${t('interventions.foreignReadings.lastOpen', { date: formatDateTime(r.last_opened_at) })}`}
                </span>
              ))}
            </div>
            <div className="flex shrink-0 items-center gap-1">
              <Button size="xs" variant="outline" disabled={occupata === v.file_hash} onClick={() => setScegliendo(v)}>
                <Link2 className="size-3" />
                {t('interventions.foreignReadings.assignButton')}
              </Button>
              <Button
                size="xs"
                variant="ghost"
                disabled={occupata === v.file_hash}
                title={t('interventions.foreignReadings.hideTitle')}
                onClick={() => void nascondi(v)}
              >
                <EyeOff className="size-3" />
                {t('interventions.foreignReadings.hideButton')}
              </Button>
            </div>
          </div>
        ))}
      </div>

      {/* I nascosti restano in fondo, con il modo di rimetterli: un
          «nascondi» dato per sbaglio non deve diventare definitivo. */}
      {nascoste.length > 0 && (
        <div className="mt-2.5 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-border pt-2.5 text-[12px] text-muted-foreground">
          <span>{t('interventions.foreignReadings.hiddenCount', { n: nascoste.length, count: nascoste.length })}</span>
          {nascoste.map((v) => (
            <Button key={v.file_hash} variant="ghost" size="sm" className="h-6 px-1.5 text-[12px]" onClick={() => void rimetti(v)}>
              {t('interventions.foreignReadings.bringBack', { title: titoloDi(v) })}
            </Button>
          ))}
        </div>
      )}

      {scegliendo && (
        <BookPickerDialog
          title={t('interventions.foreignReadings.pickerTitle', { title: titoloDi(scegliendo) })}
          onClose={() => occupata === null && setScegliendo(null)}
          onSelect={(book) => void attribuisci(book)}
          initialQuery={scegliendo.title ?? ''}
        />
      )}
    </>
  )
}

/** Quante letture fuori biblioteca sono visibili: serve all'intestazione. */
export function useQuanteLettureFuori(): number | null {
  const { data } = useForeignReadings()
  return data ? data.visible_count : null
}
