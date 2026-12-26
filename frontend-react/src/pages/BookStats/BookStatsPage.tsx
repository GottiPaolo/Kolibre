import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'
import { BarChart } from '@/components/charts/BarChart'
import { LineChart } from '@/components/charts/LineChart'
import { localeDi, numero, useLingua } from '@/lib/i18n'
import { idDallIndirizzo, percorsoDelLibro } from '@/lib/indirizzi'
import { useBookDetail } from '@/lib/queries'
import { useSetPageHeader } from '@/lib/pageHeaderContext'
import { useSettingsDialog } from '@/lib/settingsDialogContext'
import type { ImpostazioniStatistiche } from '@/lib/impostazioniStatistiche'
import {
  altreLetture,
  fontiDiLettura,
  finitiDelLibro,
  impostazioniDelleStatistiche,
  righeDelLibro,
} from '@/lib/statisticheDalServer'
import { statisticheDelLibro, type FinitoMinimo, type FonteDiLetturaMinima, type LetturaAltrove, type RigaDiLettura } from '@/lib/statisticheDelLibro'

// La pagina delle statistiche di un libro (fase di analisi, tappa A3): i
// numeri generali, le sessioni, le date, «quanto ti ha conquistato»,
// l'avanzamento, il Giorno d'Oro, l'ora e il giorno della settimana.
// I conti stanno in lib/statisticheDelLibro.ts (con le regole); qui solo la
// forma. La Book Map (A4) e la curva della stanchezza (A5) vengono dopo.
//
// Si apre dal pulsante accanto alle statistiche della scheda del libro. Di
// base solo per un libro finito, come un premio (A3 a); l'impostazione
// «Per tutti i libri» la apre sempre.

interface Dati {
  righe: RigaDiLettura[]
  fonti: FonteDiLetturaMinima[]
  impostazioni: ImpostazioniStatistiche
  finiti: FinitoMinimo[]
  /** Le letture di altri libri degli stessi lettori (A7k: il cambio di libro). */
  altrove: LetturaAltrove[]
}

function Numero({ etichetta, valore, nota }: { etichetta: string; valore: string; nota?: string }) {
  return (
    <div className="flex flex-col gap-1 rounded-lg border border-border bg-card px-4 py-3">
      <span className="text-[11.5px] text-muted-foreground">{etichetta}</span>
      <span className="text-[22px] font-medium tabular-nums">{valore}</span>
      {nota && <span className="text-[11px] leading-snug text-muted-foreground">{nota}</span>}
    </div>
  )
}

function Sezione({ titolo, children, id }: { titolo: string; children: React.ReactNode; id?: string }) {
  return (
    <section className="space-y-2" data-sezione={id}>
      <h2 className="text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">{titolo}</h2>
      {children}
    </section>
  )
}

export function BookStatsPage() {
  const { t, lingua } = useLingua()
  const { library = '', id } = useParams()
  const bookId = idDallIndirizzo(id) ?? NaN
  const { data: libro } = useBookDetail(Number.isFinite(bookId) ? bookId : undefined)
  const { openSettings } = useSettingsDialog()
  const [dati, setDati] = useState<Dati | null>(null)
  const [errore, setErrore] = useState(false)

  useSetPageHeader(libro?.title ? t('bookStats.pageTitle', { title: libro.title }) : t('bookStats.title'))

  useEffect(() => {
    if (!Number.isFinite(bookId)) return
    let annullato = false
    Promise.all([righeDelLibro(bookId), fontiDiLettura(), impostazioniDelleStatistiche(), finitiDelLibro(bookId)])
      .then(async ([righe, fonti, impostazioni, finiti]) => {
        const altrove = await altreLetture(bookId, righe)
        if (!annullato) setDati({ righe, fonti, impostazioni, finiti, altrove })
      })
      .catch(() => {
        if (!annullato) setErrore(true)
      })
    return () => {
      annullato = true
    }
  }, [bookId])

  const s = useMemo(
    () => (dati ? statisticheDelLibro(dati.righe, dati.fonti, dati.impostazioni, dati.finiti, dati.altrove) : null),
    [dati]
  )

  const locale = localeDi(lingua)
  const dataBreve = (g: string) => {
    const [a, m, d] = g.split('-').map(Number)
    return new Date(a, m - 1, d).toLocaleDateString(locale, { day: 'numeric', month: 'short' })
  }
  const dataLunga = (g: string) => {
    const [a, m, d] = g.split('-').map(Number)
    return new Date(a, m - 1, d).toLocaleDateString(locale, { weekday: 'long', day: 'numeric', month: 'long' })
  }
  const durata = (secondi: number) => {
    const minuti = Math.round(secondi / 60)
    const ore = Math.floor(minuti / 60)
    return ore > 0 ? t('bookStats.hoursMinutes', { h: ore, m: minuti % 60 }) : t('bookStats.minutes', { m: minuti })
  }
  const migliaia = (n: number) => numero(n / 1000, { maximumFractionDigits: 1 })
  const etichettaFascia = (da: number, a: number) =>
    Number.isFinite(a) ? t('bookStats.fatigueBand', { from: da, to: a }) : t('bookStats.fatigueBandOpen', { from: da })

  const indietro = Number.isFinite(bookId) && library ? percorsoDelLibro(library, bookId) : '/'
  const testata = (
    <div className="flex flex-wrap items-center gap-3">
      <Link to={indietro} className="inline-flex items-center gap-1 text-[12.5px] text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-3.5" />
        {t('bookStats.backToBook')}
      </Link>
    </div>
  )

  if (!Number.isFinite(bookId)) return <p className="text-muted-foreground">{t('bookStats.notFound')}</p>
  if (errore) {
    return (
      <div className="mx-auto max-w-4xl space-y-4">
        {testata}
        <p className="text-[13px] text-destructive">{t('bookStats.loadError')}</p>
      </div>
    )
  }
  if (!dati || !s) {
    return (
      <div className="mx-auto max-w-4xl space-y-4">
        {testata}
        <p className="text-muted-foreground">{t('common.loading')}</p>
      </div>
    )
  }

  const finito = s.finito || Boolean(libro?.read)
  if (dati.impostazioni.bookPage === 'finished' && !finito) {
    return (
      <div className="mx-auto max-w-4xl space-y-4" data-pagina-chiusa>
        {testata}
        <p className="text-[13.5px]">{t('bookStats.onlyFinished')}</p>
        <button type="button" className="text-[12.5px] text-primary underline underline-offset-2"
          onClick={() => openSettings('statistiche')}>
          {t('bookStats.openSettings')}
        </button>
      </div>
    )
  }
  if (s.righeContate === 0) {
    return (
      <div className="mx-auto max-w-4xl space-y-4" data-pagina-vuota>
        {testata}
        <h1 className="font-serif text-[26px]">{libro?.title}</h1>
        <p className="text-[13.5px] text-muted-foreground">{t('bookStats.noReadings')}</p>
      </div>
    )
  }

  const scartate = s.righeScartate.source + s.righeScartate.too_slow + s.righeScartate.too_fast
  const giorniPerEtichetta = s.perGiorno.map((g) => dataBreve(g.giorno))
  const nomiDeiGiorni = [0, 1, 2, 3, 4, 5, 6].map((i) =>
    new Date(2026, 10, 2 + i).toLocaleDateString(locale, { weekday: 'short' }))

  return (
    <div className="mx-auto max-w-4xl space-y-7 pb-10" data-statistiche-del-libro>
      {testata}
      <header className="space-y-1">
        <h1 className="font-serif text-[28px] leading-tight">{libro?.title}</h1>
        {libro && <p className="text-[13px] text-muted-foreground">{libro.authors.join(', ')}</p>}
        <p className="flex flex-wrap items-center gap-3 pt-1">
          <Link to={`${indietro}/statistiche/mappa`} data-apri-mappa
            className="text-[12.5px] text-primary underline-offset-2 hover:underline">
            {t('bookStats.openMap')}
          </Link>
          <span
            data-posizioni={s.posizioniEsatte ? 'esatte' : 'stimate'}
            className="rounded-full border border-border px-2.5 py-0.5 text-[11.5px] text-muted-foreground"
          >
            {s.posizioniEsatte ? t('bookStats.positionsExact') : t('bookStats.positionsEstimated')}
          </span>
        </p>
      </header>

      <section className="grid grid-cols-2 gap-3 sm:grid-cols-4" data-sezione="numeri">
        <Numero etichetta={t('bookStats.totalTime')} valore={durata(s.secondi)} />
        <Numero etichetta={t('bookStats.sessions')} valore={String(s.sessioni.length)} />
        <Numero
          etichetta={t('bookStats.speed')}
          valore={s.velocita != null ? `${migliaia(s.velocita)}K` : '—'}
          nota={t('bookStats.speedUnit')}
        />
        <Numero
          etichetta={t('bookStats.conquest')}
          valore={s.conquista != null ? `${numero(s.conquista * 100, { maximumFractionDigits: 1 })}%` : '—'}
          nota={t('bookStats.conquestNote')}
        />
      </section>

      <Sezione titolo={t('bookStats.sessionsTitle')} id="sessioni">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Numero etichetta={t('bookStats.averageSession')} valore={durata(s.durataMediaSessione)} />
          <Numero etichetta={t('bookStats.charsPerSession')} valore={`${migliaia(s.caratteriPerSessione)}K`} />
          <Numero
            etichetta={t('bookStats.sessionSpeed')}
            valore={s.velocitaMediaDelleSessioni != null ? `${migliaia(s.velocitaMediaDelleSessioni)}K` : '—'}
            nota={t('bookStats.speedUnit')}
          />
        </div>
      </Sezione>

      <Sezione titolo={t('bookStats.datesTitle')} id="date">
        <p className="text-[13px] text-muted-foreground" data-date>
          {t('bookStats.datesSummary', { days: s.giorni.length, read: s.giorniConLettura })}
        </p>
        <svg viewBox="0 0 1000 40" width="100%" role="img" aria-label={t('bookStats.datesAria')} className="block">
          <rect x="0" y="16" width="1000" height="8" rx="4" fill="var(--muted)" />
          {s.perGiorno.map((g, i) =>
            g.secondi > 0 ? (
              <rect key={g.giorno} x={(i / Math.max(1, s.perGiorno.length)) * 1000} y="8"
                width={Math.max(4, 1000 / Math.max(1, s.perGiorno.length) - 2)} height="24" rx="2" fill="var(--primary)" />
            ) : null
          )}
        </svg>
        {s.primoGiorno && s.ultimoGiorno && (
          <div className="flex justify-between text-[12px] text-muted-foreground">
            <span>{t('bookStats.firstOpened', { day: dataBreve(s.primoGiorno) })}</span>
            <span>{s.finito ? t('bookStats.finishedOn', { day: dataBreve(s.ultimoGiorno) }) : t('bookStats.lastRead', { day: dataBreve(s.ultimoGiorno) })}</span>
          </div>
        )}
      </Sezione>

      <Sezione titolo={t('bookStats.progressTitle')} id="avanzamento">
        <LineChart
          points={s.perGiorno.map((g, i) => ({ label: giorniPerEtichetta[i], value: Math.round((g.avanzamento ?? 0) * 1000) / 10 }))}
          valueSuffix="%"
          height={200}
          stepped
        />
      </Sezione>

      {s.giornoDOro && (
        <Sezione titolo={t('bookStats.goldenDayTitle')} id="giorno-d-oro">
          <p className="text-[13.5px]">
            <span className="font-serif text-[20px] text-[var(--warning)]" data-giorno-d-oro={s.giornoDOro.giorno}>
              {dataLunga(s.giornoDOro.giorno)}
            </span>
            <br />
            <span className="text-muted-foreground">
              {t('bookStats.goldenDayDetail', {
                time: durata(s.giornoDOro.secondi),
                sessions: s.giornoDOro.sessioni,
                chars: migliaia(s.giornoDOro.caratteri),
              })}
            </span>
          </p>
          <BarChart labels={giorniPerEtichetta}
            datasets={[{ label: t('bookStats.minutesRead'), data: s.perGiorno.map((g) => Math.round(g.secondi / 60)) }]}
            yUnit="min" height={160} showLegend={false} />
        </Sezione>
      )}

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <Sezione titolo={t('bookStats.hourTitle')} id="ora">
          <BarChart labels={Array.from({ length: 24 }, (_, h) => String(h))}
            datasets={[{ label: t('bookStats.minutesRead'), data: s.minutiPerOra.map((m) => Math.round(m)) }]}
            yUnit="min" height={180} showLegend={false} />
        </Sezione>
        <Sezione titolo={t('bookStats.weekdayTitle')} id="settimana">
          <BarChart labels={nomiDeiGiorni}
            datasets={[{ label: t('bookStats.minutesRead'), data: s.minutiPerGiornoDellaSettimana.map((m) => Math.round(m)) }]}
            yUnit="min" height={180} showLegend={false} />
        </Sezione>
      </div>

      <Sezione titolo={t('bookStats.fatigueTitle')} id="stanchezza">
        <p className="text-[12.5px] text-muted-foreground">{t('bookStats.fatigueDescription')}</p>
        {s.stanchezza.some((f) => f.velocita != null) ? (
          <>
            <LineChart
              labels={s.stanchezza.map((f) => etichettaFascia(f.da, f.a))}
              series={[{ label: t('bookStats.speed'), data: s.stanchezza.map((f) => (f.velocita != null ? Math.round(f.velocita / 100) / 10 : null)) as number[] }]}
              valueSuffix="K"
              height={180}
            />
            <div className="grid grid-cols-5 gap-1 text-center text-[11.5px] text-muted-foreground" data-fasce>
              {s.stanchezza.map((f) => (
                <span key={f.da} data-fascia={f.da}>
                  {etichettaFascia(f.da, f.a)}
                  <br />
                  <span className="text-foreground tabular-nums">{f.velocita != null ? `${migliaia(f.velocita)}K` : t('bookStats.fatigueTooFew')}</span>
                </span>
              ))}
            </div>
          </>
        ) : (
          <p className="text-[12.5px] text-muted-foreground" data-stanchezza-vuota>{t('bookStats.fatigueNone')}</p>
        )}
      </Sezione>

      <p className="text-[11.5px] leading-relaxed text-muted-foreground" data-scartate={scartate}>
        {t('bookStats.footnote', { counted: s.righeContate, skipped: scartate })}{' '}
        <button type="button" className="underline underline-offset-2" onClick={() => openSettings('statistiche')}>
          {t('bookStats.openSettings')}
        </button>
      </p>
    </div>
  )
}
