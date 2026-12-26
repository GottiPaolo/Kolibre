import { useMemo, useState } from 'react'
import { Button } from '@/components/ui/button'
import { BarChart } from '@/components/charts/BarChart'
import { ChartCard, EmptyNote, StatBarRow } from './StatBar'
import { useLingua } from '@/lib/i18n'
import { useLibriLetti } from '@/lib/statsQueries'
import {
  authorCenturyShare,
  authorDataCoverage,
  authorGenderShare,
  authorNationalityShare,
  authorOccupationShare,
  autoriDeiLibriLetti,
  libriLettiPerAutore,
  libriPerDecennioDiNascita,
} from './statsCompute'

// I libri finiti per autore, per decennio o secolo di nascita dell'autore,
// per mestiere, per nazionalita' e per genere (A7f, 26/12/2026: portati dalla
// scheda Lettura vecchia nella pagina nuova, cosi' com'erano). Contano i libri
// con «Letto» acceso (GET /api/v1/stats/completed-books, user_books), non la
// storia dei «finito»: e' la scelta di oggi, da non cambiare senza chiedere.

const CHART_1 = 'var(--chart-1)'
const CHART_2 = 'var(--chart-2)'

export function LibriLetti() {
  const { t } = useLingua()
  const { data: letti } = useLibriLetti()
  const [epoca, setEpoca] = useState<'secolo' | 'decennio'>('decennio')

  // Memorizzato e non `letti?.items ?? []` scritto sul posto: quel `[]` e' un
  // array nuovo ad ogni render, e tutti i useMemo che lo guardano
  // ricalcolerebbero sempre.
  const libri = useMemo(() => letti?.items ?? [], [letti])
  const autoriLetti = useMemo(() => autoriDeiLibriLetti(libri), [libri])
  const perAutore = useMemo(() => libriLettiPerAutore(libri, 10), [libri])
  const nascite = useMemo(
    () => (epoca === 'decennio' ? libriPerDecennioDiNascita(libri, t) : authorCenturyShare(autoriLetti, t)),
    [epoca, libri, autoriLetti, t]
  )
  const mestieri = useMemo(() => authorOccupationShare(autoriLetti, 12), [autoriLetti])
  const nazioni = useMemo(() => authorNationalityShare(autoriLetti, 10), [autoriLetti])
  const generi = useMemo(() => authorGenderShare(autoriLetti), [autoriLetti])
  const coperturaGenere = useMemo(() => authorDataCoverage(autoriLetti, 'gender'), [autoriLetti])

  return (
    <div className="grid grid-cols-1 gap-3 xl:grid-cols-2" data-libri-letti={libri.length}>
        <ChartCard title={t('stats.reading.booksFinishedByAuthor.title')}>
          {perAutore.length > 0 ? (
            <div className="flex flex-col gap-2">
              {perAutore.map((a) => (
                <StatBarRow
                  key={a.label}
                  label={a.label}
                  etichettaLarga
                  value={t('stats.library.bookCount', { count: a.count, n: a.count })}
                  percent={a.percent}
                  color={CHART_2}
                />
              ))}
            </div>
          ) : (
            <EmptyNote>{t('stats.reading.noFinishedBooks')}</EmptyNote>
          )}
          <p className="mt-2 text-[11px] text-muted-foreground/70">
            {t('stats.reading.finishedBooksNote')}
            {libri.length > 0 && ` ${t('stats.reading.finishedBooksCount', { books: libri.length, authors: autoriLetti.length })}`}
          </p>
        </ChartCard>

        <ChartCard
          title={t('stats.reading.booksByAuthorBirth.title')}
          action={
            <div className="flex items-center gap-1">
              <Button variant={epoca === 'decennio' ? 'secondary' : 'ghost'} size="xs" onClick={() => setEpoca('decennio')}>
                {t('stats.reading.decades')}
              </Button>
              <Button variant={epoca === 'secolo' ? 'secondary' : 'ghost'} size="xs" onClick={() => setEpoca('secolo')}>
                {t('stats.reading.centuries')}
              </Button>
            </div>
          }
        >
          {nascite.length > 0 ? (
            <BarChart
              labels={nascite.map((n) => n.label)}
              datasets={[{ label: t('stats.reading.finishedBooksLabel'), data: nascite.map((n) => n.books) }]}
              height={220}
              showLegend={false}
            />
          ) : (
            <EmptyNote>{t('stats.reading.noBirthDateData')}</EmptyNote>
          )}
          {letti && letti.authors_without_profile.length > 0 && (
            <p className="mt-2 text-[11px] text-muted-foreground/70">
              {t('stats.reading.missingBirthDate', { count: letti.authors_without_profile.length, n: letti.authors_without_profile.length })}
            </p>
          )}
        </ChartCard>

        <ChartCard title={t('stats.reading.occupationOfFinished.title')}>
          {mestieri.length > 0 ? (
            <div className="flex flex-col gap-2">
              {mestieri.map((m) => (
                <StatBarRow
                  key={m.label}
                  label={m.label}
                  value={t('stats.library.bookCount', { count: m.books, n: m.books })}
                  percent={Math.round(m.percent)}
                  color={CHART_1}
                />
              ))}
            </div>
          ) : (
            <EmptyNote>{t('stats.reading.noOccupationData')}</EmptyNote>
          )}
          <p className="mt-2 text-[11px] text-muted-foreground/70">
            {t('stats.reading.occupationNote')}
          </p>
        </ChartCard>

        <ChartCard title={t('stats.reading.nationalityOfFinished.title')}>
          {nazioni.length > 0 ? (
            <div className="flex flex-col gap-2">
              {nazioni.map((n) => (
                <StatBarRow
                  key={n.label}
                  label={n.label}
                  value={t('stats.library.bookCount', { count: n.books, n: n.books })}
                  percent={Math.round(n.percent)}
                  color={CHART_2}
                />
              ))}
            </div>
          ) : (
            <EmptyNote>{t('stats.reading.noNationalityData')}</EmptyNote>
          )}
          <p className="mt-2 text-[11px] text-muted-foreground/70">
            {t('stats.reading.nationalityNote')}
          </p>
        </ChartCard>

        <ChartCard title={t('stats.reading.genderOfFinished.title')}>
          {generi.length > 0 ? (
            <div className="flex flex-col gap-2">
              {generi.map((g) => (
                <StatBarRow
                  key={g.label}
                  label={g.label}
                  value={`${t('stats.library.bookCount', { count: g.books, n: g.books })} · ${Math.round(g.percent)}%`}
                  percent={Math.round(g.percent)}
                  color={CHART_1}
                />
              ))}
            </div>
          ) : (
            <EmptyNote>{t('stats.reading.noGenderData')}</EmptyNote>
          )}
          {/* La percentuale è calcolata sul NOTO, quindi un'unica barra dice
              sempre 100%: senza questa riga sembrerebbe una certezza invece di
              un «di quelli che sappiamo». */}
          <p className="mt-2 text-[11px] text-muted-foreground/70">
            {t('stats.reading.genderCoverage', { known: coperturaGenere.booksKnown, total: coperturaGenere.booksTotal })}
          </p>
        </ChartCard>
    </div>
  )
}
