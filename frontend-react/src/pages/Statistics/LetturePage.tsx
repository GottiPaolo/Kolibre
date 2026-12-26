import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { BarChart } from '@/components/charts/BarChart'
import { localeDi, numero, useLingua } from '@/lib/i18n'
import { percorsoDellAutore, percorsoDelLibro } from '@/lib/indirizzi'
import { useSettingsDialog } from '@/lib/settingsDialogContext'
import { cn } from '@/lib/utils'
import type { ImpostazioniStatistiche } from '@/lib/impostazioniStatistiche'
import {
  caratteriPerPagina,
  finitiDellaPersona,
  fontiDiLettura,
  impostazioniDelleStatistiche,
  righeDellaPersona,
  titoliDeiLibri,
} from '@/lib/statisticheDalServer'
import { righeCheContano, type FonteDiLetturaMinima, type RigaDiLettura } from '@/lib/statisticheDelLibro'
import { graficoAlGiorno, type FinestraDelGrafico, type MisuraDelGrafico } from '@/lib/graficoAlGiorno'
import { heatmapDelleLetture } from '@/lib/heatmapDelleLetture'
import { autoriConPiuTempo, type AutoreDelLibro } from '@/lib/autoriConPiuTempo'
import { recordDiSempre } from '@/lib/recordDiSempre'
import { HeatmapCalendar } from './HeatmapCalendar'
import { LibriLetti } from './LibriLetti'
import { statisticheGenerali, type FinitoDiUnLibro, type Periodo } from '@/lib/statisticheGenerali'

// La scheda Lettura delle statistiche (/statistiche; fase di analisi, A6, e
// dal 26/12/2026, A7f, al posto della scheda vecchia fatta dalle sessioni): i
// totali per periodo, i record, il grafico al giorno, la heatmap, i dieci
// autori con piu' tempo, i libri dell'anno, i libri finiti per autore e per
// chi li ha scritti. Le regole stanno in lib/statisticheGenerali.ts e negli
// altri lib/ che la pagina importa. Il titolo della pagina lo mette
// StatisticsPage, che ha anche la scheda Libreria.

interface Dati {
  righe: RigaDiLettura[]
  fonti: FonteDiLetturaMinima[]
  impostazioni: ImpostazioniStatistiche
  finiti: FinitoDiUnLibro[]
  perPagina: number
}

const PERIODI: Periodo[] = ['sempre', 'anno', 'mesi12', 'giorni30', 'giorni7']

export function LetturePage() {
  const { t, lingua } = useLingua()
  const { openSettings } = useSettingsDialog()
  const [dati, setDati] = useState<Dati | null>(null)
  const [errore, setErrore] = useState(false)
  const [periodo, setPeriodo] = useState<Periodo>('anno')
  const [titoli, setTitoli] = useState<Map<number, { title: string; library: string; authors: AutoreDelLibro[]; pages: number | null }>>(new Map())
  // Il grafico delle letture al giorno (P1): la finestra, di quante
  // finestre si e' andati indietro, e la misura.
  const [finestra, setFinestra] = useState<FinestraDelGrafico>('settimana')
  const [spostamento, setSpostamento] = useState(0)
  const [misuraGiorni, setMisuraGiorni] = useState<MisuraDelGrafico>('tempo')


  useEffect(() => {
    let annullato = false
    Promise.all([righeDellaPersona(), fontiDiLettura(), impostazioniDelleStatistiche(), finitiDellaPersona(), caratteriPerPagina()])
      .then(([righe, fonti, impostazioni, finiti, perPagina]) => {
        if (!annullato) setDati({ righe, fonti, impostazioni, finiti, perPagina })
      })
      .catch(() => {
        if (!annullato) setErrore(true)
      })
    return () => {
      annullato = true
    }
  }, [])

  const s = useMemo(
    () => (dati ? statisticheGenerali(dati.righe, dati.fonti, dati.impostazioni, dati.finiti, periodo, dati.perPagina) : null),
    [dati, periodo]
  )
  const contate = useMemo(() => (dati ? righeCheContano(dati.righe, dati.fonti, dati.impostazioni) : []), [dati])
  const giorni = useMemo(() => graficoAlGiorno(contate, finestra, spostamento, misuraGiorni), [contate, finestra, spostamento, misuraGiorni])
  const heatmap = useMemo(() => heatmapDelleLetture(contate), [contate])
  // I titoli (e gli autori) di tutti i libri letti: le strisce, le serie del
  // grafico al giorno, i dieci autori (P4), che sono di sempre.
  const idDelleStrisce = useMemo(
    () => [...new Set([...(s ? s.strisce.map((x) => x.book_id) : []),
      ...giorni.serie.map((x) => x.book_id).filter((x): x is number => x != null),
      ...contate.map((r) => r.book_id).filter((x): x is number => x != null)])],
    [s, giorni, contate]
  )
  const [autoriPronti, setAutoriPronti] = useState(false)
  const autori = useMemo(
    () => autoriConPiuTempo(contate, new Map([...titoli].map(([id, x]) => [id, x.authors]))),
    [contate, titoli]
  )
  // I record di sempre: l'autore con piu' tempo e' il primo dei dieci autori.
  const record = useMemo(
    () => recordDiSempre(contate, dati ? dati.finiti : [], new Map([...titoli].map(([id, x]) => [id, x.pages]))),
    [contate, dati, titoli]
  )
  useEffect(() => {
    if (!dati) return
    let annullato = false
    titoliDeiLibri(idDelleStrisce.filter((id) => !titoli.has(id)))
      .then((nuovi) => {
        if (annullato) return
        if (nuovi.size) setTitoli((prima) => new Map([...prima, ...nuovi]))
        setAutoriPronti(true)
      })
      .catch(() => {
        if (!annullato) setAutoriPronti(true)
      })
    return () => {
      annullato = true
    }
    // Si chiedono solo i titoli che mancano: `titoli` cresce, non va fra le dipendenze.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dati, idDelleStrisce])

  const locale = localeDi(lingua)
  const durata = (secondi: number) => {
    const minuti = Math.round(secondi / 60)
    const ore = Math.floor(minuti / 60)
    return ore > 0 ? t('bookStats.hoursMinutes', { h: ore, m: minuti % 60 }) : t('bookStats.minutes', { m: minuti })
  }
  const caratteriBrevi = (n: number) =>
    n >= 1_000_000 ? `${numero(n / 1_000_000, { maximumFractionDigits: 2 })} M` : `${numero(n / 1000, { maximumFractionDigits: 0 })}K`

  if (errore) return <div className="mx-auto max-w-5xl space-y-4"><p className="text-[13px] text-destructive">{t('readingStats.loadError')}</p></div>
  if (!dati || !s) return <div className="mx-auto max-w-5xl space-y-4"><p className="text-muted-foreground">{t('common.loading')}</p></div>

  const anno = new Date().getFullYear()
  const inizioAnno = new Date(anno, 0, 1).getTime()
  const giorniAnno = (new Date(anno + 1, 0, 1).getTime() - inizioAnno) / 86400000
  const posizione = (g: string) => {
    const [a, m, d] = g.split('-').map(Number)
    return ((new Date(a, m - 1, d, 12).getTime() - inizioAnno) / 86400000 / giorniAnno) * 100
  }
  const mesi = Array.from({ length: 12 }, (_, i) => new Date(anno, i, 1).toLocaleDateString(locale, { month: 'short' }))

  const comeData = (chiave: string, opzioni: Intl.DateTimeFormatOptions) => {
    const [a, m, d] = chiave.split('-').map(Number)
    return new Date(a, m - 1, d ?? 1, 12).toLocaleDateString(locale, opzioni)
  }
  const etichetteGiorni = giorni.chiavi.map((k) =>
    giorni.finestra === 'anno' ? comeData(k, { month: 'short' })
      : giorni.finestra === 'mese' ? comeData(k, { day: 'numeric', month: 'short' })
        : comeData(k, { weekday: 'short', day: 'numeric' }))
  const primaChiave = giorni.chiavi[0]
  const ultimaChiave = giorni.chiavi[giorni.chiavi.length - 1]
  const intervallo = giorni.finestra === 'anno'
    ? `${comeData(primaChiave, { month: 'short', year: 'numeric' })} – ${comeData(ultimaChiave, { month: 'short', year: 'numeric' })}`
    : `${comeData(primaChiave, { day: 'numeric', month: 'short' })} – ${comeData(ultimaChiave, { day: 'numeric', month: 'short', year: 'numeric' })}`

  const nomeDelPeriodo: Record<Periodo, string> = {
    sempre: t('readingStats.period.always'),
    anno: t('readingStats.period.year'),
    mesi12: t('readingStats.period.months12'),
    giorni30: t('readingStats.period.days30'),
    giorni7: t('readingStats.period.days7'),
  }
  const giornoBreve = (g: string) => comeData(g, { day: 'numeric', month: 'short', year: 'numeric' })
  // Il titolo di un libro dei record, col link alla sua pagina delle statistiche.
  const titoloDelRecord = (bookId: number) => {
    const libro = titoli.get(bookId)
    return libro
      ? <Link to={`${percorsoDelLibro(libro.library, bookId)}/statistiche`} className="hover:underline" title={libro.title}>{libro.title}</Link>
      : '…'
  }
  const pillola = (attiva: boolean) =>
    cn('rounded-md px-3 py-1.5 text-[12.5px]', attiva ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground')

  return (
    <div className="mx-auto max-w-5xl space-y-6 pb-10" data-statistiche-generali>
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-serif text-[30px] leading-tight">{t('readingStats.title')}</h1>
          <p className="text-[12.5px] text-muted-foreground">
            {t('readingStats.subtitle')}{' '}
            <button type="button" className="underline underline-offset-2" onClick={() => openSettings('statistiche')}>
              {t('bookStats.openSettings')}
            </button>
          </p>
        </div>
        <div role="group" aria-label={t('readingStats.period')} className="flex flex-wrap gap-1 rounded-lg border border-border p-1">
          {PERIODI.map((p) => (
            <button key={p} type="button" aria-pressed={periodo === p} data-periodo={p} onClick={() => setPeriodo(p)} className={pillola(periodo === p)}>
              {nomeDelPeriodo[p]}
            </button>
          ))}
        </div>
      </header>

      <section className="grid grid-cols-1 gap-3 sm:grid-cols-3" data-totali>
        <div className="flex flex-col gap-1 rounded-lg border border-border bg-card px-4 py-3">
          <span className="text-[11.5px] text-muted-foreground">{t('bookStats.totalTime')}</span>
          <span className="text-[24px] font-medium tabular-nums" data-totale-tempo>{durata(s.secondi)}</span>
          <span className="text-[11px] text-muted-foreground">{t('readingStats.daysRead', { days: s.giorniLetti })}</span>
        </div>
        <div className="flex flex-col gap-1 rounded-lg border border-border bg-card px-4 py-3">
          <span className="text-[11.5px] text-muted-foreground">{t('readingStats.charsRead')}</span>
          <span className="text-[24px] font-medium tabular-nums" data-totale-caratteri>{caratteriBrevi(s.caratteri)}</span>
          <span className="text-[11px] text-muted-foreground" data-totale-pagine>
            {t('readingStats.standardPages', { pages: numero(Math.round(s.pagineStandard)), per: numero(dati.perPagina) })}
          </span>
        </div>
        <div className="flex flex-col gap-1 rounded-lg border border-border bg-card px-4 py-3">
          <span className="text-[11.5px] text-muted-foreground">{t('readingStats.booksFinished')}</span>
          <span className="text-[24px] font-medium tabular-nums" data-totale-finiti>{s.libriFiniti}</span>
          <span className="text-[11px] text-muted-foreground">{t('readingStats.booksRead', { books: s.libriLetti })}</span>
        </div>
      </section>

      {/* L'intestazione (P2): i numeri piccoli della pagina vecchia, in una
          riga sotto i tre grandi. I giorni di fila non dipendono dal periodo. */}
      <p className="-mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[12.5px] text-muted-foreground" data-intestazione>
        <span data-giorni-di-fila>
          <span className="tabular-nums text-foreground">{s.giorniDiFila}</span> {t('readingStats.header.streak', { count: s.giorniDiFila })}
        </span>
        {s.velocita != null && (
          <span data-velocita>
            <span className="tabular-nums text-foreground">{caratteriBrevi(s.velocita)}</span> {t('readingStats.header.speed')}
          </span>
        )}
        {s.giornataMigliore && (
          <span data-giornata-migliore>
            {t('readingStats.header.bestDay')}{' '}
            <span className="tabular-nums text-foreground">{durata(s.giornataMigliore.secondi)}</span>{' '}
            ({giornoBreve(s.giornataMigliore.giorno)})
          </span>
        )}
        {s.sessionePiuLunga && (
          <span data-sessione-piu-lunga>
            {t('readingStats.header.longestSession')}{' '}
            <span className="tabular-nums text-foreground">{durata(s.sessionePiuLunga.secondi)}</span>{' '}
            ({giornoBreve(s.sessionePiuLunga.giorno)})
          </span>
        )}
        {s.quotaEsatta != null && (
          <span data-quota-esatta>
            <span className="tabular-nums text-foreground">{Math.round(s.quotaEsatta * 100)}%</span> {t('readingStats.header.exactShare')}
          </span>
        )}
      </p>

      {autoriPronti && (record.annoConPiuFiniti || record.libroConPiuTempo || record.seriePiuLunga
        || record.libroPiuLungo || autori.primi.length > 0) && (
        <section className="space-y-1.5" data-sezione="record">
          <h2 className="text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">{t('readingStats.records.title')}</h2>
          <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-[12.5px] sm:grid-cols-2">
            {record.annoConPiuFiniti && (
              <div className="flex min-w-0 items-baseline justify-between gap-3" data-record="anno">
                <dt className="shrink-0 text-muted-foreground">{t('readingStats.records.bestYear')}</dt>
                <dd className="min-w-0 truncate text-right">
                  <span className="tabular-nums">{record.annoConPiuFiniti.anno}</span>{' · '}
                  {t('readingStats.records.books', { count: record.annoConPiuFiniti.libri, n: record.annoConPiuFiniti.libri })}
                </dd>
              </div>
            )}
            {record.libroConPiuTempo && (
              <div className="flex min-w-0 items-baseline justify-between gap-3" data-record="libro-tempo"
                data-libro={record.libroConPiuTempo.book_id}>
                <dt className="shrink-0 text-muted-foreground">{t('readingStats.records.mostTimeBook')}</dt>
                <dd className="min-w-0 truncate text-right">
                  {titoloDelRecord(record.libroConPiuTempo.book_id)}{' · '}
                  <span className="tabular-nums">{durata(record.libroConPiuTempo.secondi)}</span>
                </dd>
              </div>
            )}
            {record.seriePiuLunga && (
              <div className="flex min-w-0 items-baseline justify-between gap-3" data-record="serie"
                data-giorni={record.seriePiuLunga.giorni}>
                <dt className="shrink-0 text-muted-foreground">{t('readingStats.records.longestStreak')}</dt>
                <dd className="min-w-0 truncate text-right">
                  {t('readingStats.records.days', { count: record.seriePiuLunga.giorni, n: record.seriePiuLunga.giorni })}{' '}
                  ({giornoBreve(record.seriePiuLunga.dal)} – {giornoBreve(record.seriePiuLunga.al)})
                </dd>
              </div>
            )}
            {record.libroPiuLungo && (
              <div className="flex min-w-0 items-baseline justify-between gap-3" data-record="libro-lungo"
                data-libro={record.libroPiuLungo.book_id}>
                <dt className="shrink-0 text-muted-foreground">{t('readingStats.records.longestBook')}</dt>
                <dd className="min-w-0 truncate text-right">
                  {titoloDelRecord(record.libroPiuLungo.book_id)}{' · '}
                  {t('readingStats.records.pages', { count: record.libroPiuLungo.pagine, n: numero(record.libroPiuLungo.pagine) })}
                </dd>
              </div>
            )}
            {autori.primi.length > 0 && (
              <div className="flex min-w-0 items-baseline justify-between gap-3" data-record="autore"
                data-autore={autori.primi[0].author_id}>
                <dt className="shrink-0 text-muted-foreground">{t('readingStats.records.topAuthor')}</dt>
                <dd className="min-w-0 truncate text-right">
                  <Link to={percorsoDellAutore(autori.primi[0].author_id)} className="hover:underline">{autori.primi[0].name}</Link>{' · '}
                  <span className="tabular-nums">{durata(autori.primi[0].secondi)}</span>
                </dd>
              </div>
            )}
          </dl>
        </section>
      )}

      <section className="space-y-2" data-sezione="al-giorno" data-barre={giorni.chiavi.length} data-serie={giorni.serie.length}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">{t('readingStats.daily.title')}</h2>
          <div role="group" aria-label={t('readingStats.measure')} className="flex gap-1">
            {(['tempo', 'caratteri'] as const).map((m) => (
              <button key={m} type="button" aria-pressed={misuraGiorni === m} data-misura-giorni={m} onClick={() => setMisuraGiorni(m)}
                className={cn('rounded-md border px-2.5 py-1 text-[12px]', misuraGiorni === m ? 'border-primary text-foreground' : 'border-border text-muted-foreground')}>
                {m === 'tempo' ? t('readingStats.measure.time') : t('readingStats.measure.chars')}
              </button>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div role="group" aria-label={t('readingStats.daily.window')} className="flex gap-1 rounded-lg border border-border p-1">
            {(['settimana', 'mese', 'anno'] as const).map((f) => (
              <button key={f} type="button" aria-pressed={finestra === f} data-finestra={f}
                onClick={() => { setFinestra(f); setSpostamento(0) }} className={pillola(finestra === f)}>
                {t(`readingStats.daily.${f === 'settimana' ? 'week' : f === 'mese' ? 'month' : 'year'}`)}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-1 text-[12px]">
            <button type="button" data-indietro onClick={() => setSpostamento((x) => x - 1)}
              className="rounded-md border border-border px-2 py-1 text-muted-foreground hover:text-foreground">
              {t('readingStats.daily.previous')}
            </button>
            <span className="min-w-[120px] text-center text-muted-foreground tabular-nums" data-intervallo>{intervallo}</span>
            <button type="button" data-avanti disabled={spostamento >= 0} onClick={() => setSpostamento((x) => Math.min(0, x + 1))}
              className="rounded-md border border-border px-2 py-1 text-muted-foreground hover:text-foreground disabled:opacity-40">
              {t('readingStats.daily.next')}
            </button>
            {spostamento !== 0 && (
              <button type="button" data-oggi onClick={() => setSpostamento(0)}
                className="rounded-md border border-border px-2 py-1 text-muted-foreground hover:text-foreground">
                {t('readingStats.daily.today')}
              </button>
            )}
          </div>
        </div>
        <p className="text-[12px] text-muted-foreground">{t('readingStats.daily.description')}</p>
        {giorni.serie.length === 0 ? (
          <p className="text-[12.5px] text-muted-foreground" data-al-giorno-vuoto>{t('readingStats.daily.empty')}</p>
        ) : (
          <BarChart
            labels={etichetteGiorni}
            datasets={giorni.serie.map((x) => ({
              label: x.book_id == null ? t('readingStats.daily.other') : (titoli.get(x.book_id)?.title ?? `#${x.book_id}`),
              data: x.dati,
            }))}
            stacked
            yUnit={misuraGiorni === 'tempo' ? 'min' : 'car'}
            height={260}
          />
        )}
      </section>

      <section className="space-y-2" data-sezione="heatmap" data-giorni-letti={heatmap.filter((d) => d.value > 0).length}>
        <h2 className="text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">{t('readingStats.heatmap.title')}</h2>
        <p className="text-[12px] text-muted-foreground">{t('readingStats.heatmap.description')}</p>
        <HeatmapCalendar days={heatmap} />
      </section>

      <section className="space-y-2" data-sezione="autori" data-autori={autori.primi.length}>
        <h2 className="text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">{t('readingStats.authors.title')}</h2>
        <p className="text-[12px] text-muted-foreground">{t('readingStats.authors.description')}</p>
        {!autoriPronti ? (
          <p className="text-[12.5px] text-muted-foreground">{t('common.loading')}</p>
        ) : autori.primi.length === 0 ? (
          <p className="text-[12.5px] text-muted-foreground">{t('readingStats.authors.none')}</p>
        ) : (
          <ol className="divide-y divide-border text-[12.5px]">
            {autori.primi.map((a, i) => (
              <li key={a.author_id} className="flex items-baseline gap-3 py-1.5" data-autore={a.author_id}>
                <span className="w-5 shrink-0 text-right text-muted-foreground tabular-nums">{i + 1}</span>
                <Link to={percorsoDellAutore(a.author_id)} className="min-w-0 flex-1 truncate hover:underline" title={a.name}>{a.name}</Link>
                <span className="shrink-0 text-[11.5px] text-muted-foreground tabular-nums">{t('readingStats.authors.books', { count: a.libri, n: a.libri })}</span>
                <span className="w-20 shrink-0 text-right tabular-nums" data-secondi={a.secondi}>{durata(a.secondi)}</span>
              </li>
            ))}
            {autori.altri.autori > 0 && (
              <li className="flex items-baseline gap-3 py-1.5 text-muted-foreground" data-altri-autori={autori.altri.autori}>
                <span className="w-5 shrink-0" />
                <span className="min-w-0 flex-1">{t('stats.reading.otherAuthors', { n: autori.altri.autori })}</span>
                <span className="w-20 shrink-0 text-right tabular-nums">{durata(autori.altri.secondi)}</span>
              </li>
            )}
          </ol>
        )}
      </section>

      <section className="space-y-2" data-sezione="strisce">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">{t('readingStats.yearBooks', { year: anno })}</h2>
          <span className="rounded-full border border-dashed border-[var(--warning)] px-2 py-0.5 text-[10.5px] text-[var(--warning)]">
            {t('readingStats.yearBooksPending')}
          </span>
        </div>
        {s.strisce.length === 0 ? (
          <p className="text-[12.5px] text-muted-foreground">{t('readingStats.noYearBooks')}</p>
        ) : (
          <div className="space-y-1">
            <div className="relative ml-[35%] flex h-4 justify-between text-[10.5px] text-muted-foreground sm:ml-[25%]">
              {mesi.map((m, i) => <span key={i}>{m}</span>)}
            </div>
            {s.strisce.map((x) => {
              const libro = titoli.get(x.book_id)
              const da = posizione(x.inizio)
              const a = posizione(x.fine)
              return (
                <div key={x.book_id} className="flex items-center gap-2" data-striscia={x.book_id}>
                  <span className="w-[35%] truncate text-[12px] sm:w-[25%]" title={libro?.title}>
                    {libro ? (
                      <Link to={`${percorsoDelLibro(libro.library, x.book_id)}/statistiche`} className="hover:underline">{libro.title}</Link>
                    ) : '…'}
                  </span>
                  <span className="relative h-3 flex-1 rounded-sm bg-muted">
                    <span className={cn('absolute top-0 h-3 rounded-sm', x.finito ? 'bg-primary' : 'bg-muted-foreground/60')}
                      style={{ left: `${da}%`, width: `${Math.max(0.6, a - da)}%` }} />
                  </span>
                </div>
              )
            })}
            <p className="pt-1 text-[11px] text-muted-foreground">{t('readingStats.yearBooksLegend')}</p>
          </div>
        )}
      </section>

      <section className="space-y-2" data-sezione="libri-letti">
        <h2 className="text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">{t('readingStats.finishedBooks.title')}</h2>
        <p className="text-[12px] text-muted-foreground">{t('readingStats.finishedBooks.description')}</p>
        <LibriLetti />
      </section>
    </div>
  )
}
