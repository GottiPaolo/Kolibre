import { useMemo } from 'react'
import type { RiassuntoDelLibro } from '@/lib/riassuntiDelleLetture'
import { formatDate } from '@/lib/format'
import { LineChart } from '@/components/charts/LineChart'
import { numeroCompatto, useLingua } from '@/lib/i18n'

// I caratteri si leggono a colpo d'occhio solo abbreviati: "1,2 M" dice
// quello che "1.203.918" non dice.
function formatCaratteri(n: number): string {
  return numeroCompatto(n)
}

function formatDurationHuman(seconds: number): string {
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  if (hours > 0) return `${hours}h ${minutes}m`
  return `${minutes}m`
}

// Dalle righe di lettura (A7c): lib/riassuntiDelleLetture.ts, con le stesse
// regole e impostazioni della pagina delle statistiche del libro.
export function StatsPanel({
  riassunto,
  evidenziazioni,
  soloPdf = false,
}: {
  riassunto: RiassuntoDelLibro
  evidenziazioni: number
  soloPdf?: boolean
}) {
  const { t } = useLingua()
  // Tempo di lettura cumulativo giorno per giorno — non il tempo letto
  // quel giorno isolato, ma il totale progressivo: una linea che sale, mai
  // che scende.
  const cumulative = useMemo(
    () => riassunto.cumulativo.map((d) => ({ label: formatDate(d.giorno), value: d.ore })),
    [riassunto.cumulativo]
  )

  if (riassunto.secondi === 0) {
    return <p className="text-[12.5px] text-muted-foreground">{t('library.statsPanel.noSessions')}</p>
  }

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-4 gap-2">
        <Kpi label={t('library.statsPanel.totalTime')} value={formatDurationHuman(riassunto.secondi)} />
        <Kpi label={t('library.statsPanel.sessions')} value={String(riassunto.sessioni)} />
        <Kpi label={t('library.statsPanel.highlights')} value={String(evidenziazioni)} />
        {/* "Quanto libro" al posto delle pagine: una pagina di KOReader
            dipende dal corpo del carattere, e fra due libri — o fra due
            riletture dello stesso con impostazioni diverse — non è la stessa
            quantità di testo. I caratteri e la copertura invece sì. La
            copertura dice fin dove si è visto il libro e non supera mai il
            100%: rileggere non la alza. Senza caratteri (un PDF) restano le
            pagine diverse lette. */}
        {riassunto.caratteri > 0 ? (
          <Kpi
            label={t('library.detail.read')}
            value={formatCaratteri(riassunto.caratteri)}
            sub={
              riassunto.copertura != null
                ? t('library.statsPanel.charsReadWithCoverage', { pct: Math.round(riassunto.copertura * 100) })
                : t('library.statsPanel.charsRead')
            }
          />
        ) : (
          <Kpi label={t('library.statsPanel.pagesRead')} value={String(riassunto.pagine)} />
        )}
      </div>
      {/* D6 (23/11/2026): un PDF non ha indirizzi nel testo, quindi per lui
          si misura il tempo e non la quantita'. Lo si dice invece di
          lasciare che un «quanto libro» vuoto o stimato sembri un dato. */}
      {soloPdf && <p className="text-[12px] text-muted-foreground">{t('library.statsPanel.pdfTimeOnly')}</p>}
      <p className="text-[12px] text-muted-foreground">
        {t('library.statsPanel.readRange', {
          first: formatDate(riassunto.primoGiorno ?? undefined) ?? '',
          last: formatDate(riassunto.ultimoGiorno ?? undefined) ?? '',
        })}
      </p>
      {cumulative.length > 1 ? (
        <LineChart points={cumulative} valueSuffix=" h" height={160} />
      ) : (
        <p className="text-[12px] text-muted-foreground">{t('library.statsPanel.needMoreDays')}</p>
      )}
    </div>
  )
}

function Kpi({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-md border border-border bg-card p-2 text-center">
      <p className="text-[15px] font-semibold">{value}</p>
      <p className="text-[10.5px] text-muted-foreground">{label}</p>
      {sub && <p className="text-[9.5px] text-muted-foreground/70">{sub}</p>}
    </div>
  )
}
