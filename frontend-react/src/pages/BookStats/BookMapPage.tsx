import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'
import { numero, useLingua } from '@/lib/i18n'
import { idDallIndirizzo, percorsoDelLibro } from '@/lib/indirizzi'
import { useBookDetail } from '@/lib/queries'
import { useSetPageHeader } from '@/lib/pageHeaderContext'
import { useSettingsDialog } from '@/lib/settingsDialogContext'
import { cn } from '@/lib/utils'
import type { ImpostazioniStatistiche } from '@/lib/impostazioniStatistiche'
import {
  evidenziazioniDelLibro,
  finitiDelLibro,
  altreLetture,
  fontiDiLettura,
  impostazioniDelleStatistiche,
  indiceInCaratteri,
  righeDelLibro,
} from '@/lib/statisticheDalServer'
import {
  righeCheContano,
  statisticheDelLibro,
  type FinitoMinimo,
  type FonteDiLetturaMinima,
  type LetturaAltrove,
  type RigaDiLettura,
} from '@/lib/statisticheDelLibro'
import {
  bookMap,
  livelloDeiCapitoli,
  schedaDellaZona,
  TRATTI,
  vociPerLivello,
  type EvidenziazioneInCaratteri,
  type VoceInCaratteri,
} from '@/lib/bookMap'

// La Book Map di un libro (fase di analisi, tappa A4): il libro intero
// sull'asse, il tempo su ogni tratto (o le evidenziazioni), l'indice su tre
// livelli da cliccare, l'impronta delle evidenziazioni, la scheda della zona
// scelta e il tempo per capitolo. Le regole stanno in lib/bookMap.ts.

interface Dati {
  righe: RigaDiLettura[]
  fonti: FonteDiLetturaMinima[]
  impostazioni: ImpostazioniStatistiche
  finiti: FinitoMinimo[]
  indice: { status: string; book_chars: number | null; entries: VoceInCaratteri[] }
  evidenziazioni: EvidenziazioneInCaratteri[]
  /** Le letture di altri libri degli stessi lettori (A7k: il cambio di libro). */
  altrove: LetturaAltrove[]
}

type Strato = 'densita' | 'evidenziazioni'

const ALTEZZA = 180

function area(valori: number[], massimo: number): string {
  if (massimo <= 0) return ''
  const w = 1000 / valori.length
  let d = `M0 ${ALTEZZA}`
  valori.forEach((v, i) => {
    const y = ALTEZZA - (v / massimo) * (ALTEZZA - 10)
    d += ` L${(i * w).toFixed(1)} ${y.toFixed(1)} L${((i + 1) * w).toFixed(1)} ${y.toFixed(1)}`
  })
  return d + ` L1000 ${ALTEZZA} Z`
}

export function BookMapPage() {
  const { t } = useLingua()
  const { library = '', id } = useParams()
  const bookId = idDallIndirizzo(id) ?? NaN
  const { data: libro } = useBookDetail(Number.isFinite(bookId) ? bookId : undefined)
  const { openSettings } = useSettingsDialog()
  const [dati, setDati] = useState<Dati | null>(null)
  const [errore, setErrore] = useState(false)
  const [strato, setStrato] = useState<Strato>('densita')
  const [conSoste, setConSoste] = useState(false)
  const [scelta, setScelta] = useState<number | null>(null)

  useSetPageHeader(libro?.title ? t('bookMap.pageTitle', { title: libro.title }) : t('bookMap.title'))

  useEffect(() => {
    if (!Number.isFinite(bookId)) return
    let annullato = false
    Promise.all([righeDelLibro(bookId), fontiDiLettura(), impostazioniDelleStatistiche(), finitiDelLibro(bookId),
      indiceInCaratteri(bookId), evidenziazioniDelLibro(bookId)])
      .then(async ([righe, fonti, impostazioni, finiti, indice, evidenziazioni]) => {
        const altrove = await altreLetture(bookId, righe)
        if (!annullato) setDati({ righe, fonti, impostazioni, finiti, indice, evidenziazioni, altrove })
      })
      .catch(() => {
        if (!annullato) setErrore(true)
      })
    return () => {
      annullato = true
    }
  }, [bookId])

  const calcolo = useMemo(() => {
    if (!dati || !dati.indice.book_chars) return null
    const imp = dati.impostazioni
    const contano = righeCheContano(dati.righe, dati.fonti, imp)
    const s = statisticheDelLibro(dati.righe, dati.fonti, imp, dati.finiti, dati.altrove)
    const totale = dati.indice.book_chars
    return { s, contano, totale, mappa: bookMap(contano, s.sessioni, totale, dati.evidenziazioni) }
  }, [dati])

  const indietro = Number.isFinite(bookId) && library ? `${percorsoDelLibro(library, bookId)}/statistiche` : '/'
  const testata = (
    <Link to={indietro} className="inline-flex items-center gap-1 text-[12.5px] text-muted-foreground hover:text-foreground">
      <ArrowLeft className="size-3.5" />
      {t('bookMap.backToStats')}
    </Link>
  )
  const involucro = (contenuto: React.ReactNode, attributi: Record<string, string> = {}) => (
    <div className="mx-auto max-w-5xl space-y-4" {...attributi}>
      {testata}
      {contenuto}
    </div>
  )

  if (!Number.isFinite(bookId)) return <p className="text-muted-foreground">{t('bookStats.notFound')}</p>
  if (errore) return involucro(<p className="text-[13px] text-destructive">{t('bookStats.loadError')}</p>)
  if (!dati) return involucro(<p className="text-muted-foreground">{t('common.loading')}</p>)

  const finito = (calcolo?.s.finito ?? false) || Boolean(libro?.read)
  if (dati.impostazioni.bookPage === 'finished' && !finito) {
    return involucro(
      <>
        <p className="text-[13.5px]">{t('bookStats.onlyFinished')}</p>
        <button type="button" className="text-[12.5px] text-primary underline underline-offset-2"
          onClick={() => openSettings('statistiche')}>{t('bookStats.openSettings')}</button>
      </>, { 'data-pagina-chiusa': '' })
  }
  if (!calcolo) {
    return involucro(<p className="text-[13.5px] text-muted-foreground">{t('bookMap.noFile')}</p>, { 'data-mappa-senza-file': '' })
  }

  const { contano, totale, mappa } = calcolo
  const voci = dati.indice.entries
  const livelli = vociPerLivello(voci)
  const voceScelta = scelta != null ? voci.find((v) => v.order === scelta) ?? null : null
  const da = voceScelta?.char_start ?? 0
  const a = voceScelta?.char_end ?? totale
  const scheda = schedaDellaZona(contano, totale, dati.evidenziazioni, da, a)
  const sopra = voceScelta
    ? voci.filter((v) => v.level < voceScelta.level && v.char_start <= voceScelta.char_start && v.char_end >= voceScelta.char_end)
        .sort((x, y) => x.level - y.level).map((v) => v.title)
    : []
  const x = (c: number) => (c / totale) * 1000
  const selezione = voceScelta ? `M${x(da).toFixed(1)} 0 H${x(a).toFixed(1)} V${ALTEZZA} H${x(da).toFixed(1)} Z` : ''

  // Lo strato sopra l'indice: la densità, o le evidenziazioni per tratto.
  const evPerTratto = Array.from({ length: TRATTI }, () => 0)
  for (const f of mappa.impronta) evPerTratto[Math.min(TRATTI - 1, Math.floor(f * TRATTI))] += 1
  const valori = strato === 'densita' ? mappa.densita : evPerTratto
  const massimo = Math.max(0, ...valori)
  const massimoSoste = Math.max(0, ...mappa.soste)
  const passo = 1000 / TRATTI
  const soste = strato === 'densita' && conSoste && massimoSoste > 0
    ? mappa.soste.map((n, i) => (n ? `M${(i * passo + passo / 2).toFixed(1)} ${ALTEZZA} V${(ALTEZZA - (n / massimoSoste) * (ALTEZZA - 10)).toFixed(1)}` : '')).join(' ')
    : ''

  const durata = (secondi: number) => {
    const minuti = Math.round(secondi / 60)
    const ore = Math.floor(minuti / 60)
    return ore > 0 ? t('bookStats.hoursMinutes', { h: ore, m: minuti % 60 }) : t('bookStats.minutes', { m: minuti })
  }
  const migliaia = (n: number) => numero(n / 1000, { maximumFractionDigits: 1 })

  const livelloCap = livelloDeiCapitoli(voci)
  const capitoli = voci.filter((v) => v.level === livelloCap && v.char_end > v.char_start).map((v) => ({
    voce: v,
    secondi: schedaDellaZona(contano, totale, [], v.char_start, v.char_end).secondi,
    dentro: v.char_start >= da && v.char_end <= a && voceScelta != null,
  }))
  const massimoCap = Math.max(1, ...capitoli.map((c) => c.secondi))

  const pulsanteStrato = (valore: Strato, nome: string) => (
    <button type="button" aria-pressed={strato === valore} onClick={() => setStrato(valore)}
      className={cn('rounded-md px-3 py-1.5 text-[12.5px]', strato === valore ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground')}>
      {nome}
    </button>
  )

  return (
    <div className="mx-auto max-w-5xl space-y-6 pb-10" data-book-map>
      {testata}
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="space-y-1">
          <h1 className="font-serif text-[28px] leading-tight">{t('bookMap.title')}</h1>
          <p className="text-[13px] text-muted-foreground">
            {t('bookMap.subtitle', { title: libro?.title ?? '', chars: migliaia(totale), parts: TRATTI })}
          </p>
          {(mappa.righeStimate > 0 || mappa.righeFuori > 0) && (
            <p className="text-[12px] text-[var(--warning)]" data-mappa-stimata>
              {mappa.righeStimate > 0 && t('bookMap.estimated', { count: mappa.righeStimate })}{' '}
              {mappa.righeFuori > 0 && t('bookMap.outside', { count: mappa.righeFuori, time: durata(mappa.secondiFuori) })}
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <div role="group" aria-label={t('bookMap.layer')} className="flex gap-1 rounded-lg border border-border p-1">
            {pulsanteStrato('densita', t('bookMap.density'))}
            {pulsanteStrato('evidenziazioni', t('bookMap.highlights'))}
          </div>
          {strato === 'densita' && (
            <label className="flex items-center gap-2 text-[12.5px]">
              <input type="checkbox" checked={conSoste} onChange={(e) => setConSoste(e.target.checked)} data-soste />
              {t('bookMap.stops')}
            </label>
          )}
        </div>
      </header>

      <section className="space-y-2" data-mappa>
        <div className="flex justify-between text-[11.5px] text-muted-foreground">
          <span>{strato === 'densita' ? t('bookMap.densityLegend') : t('bookMap.highlightsLegend')}</span>
          <span>{t('bookMap.scale')}</span>
        </div>
        <svg viewBox={`0 0 1000 ${ALTEZZA}`} width="100%" height={ALTEZZA} preserveAspectRatio="none" role="img"
          aria-label={t('bookMap.mapAria')} className="block rounded-md bg-card">
          <path d={selezione} fill="var(--foreground)" fillOpacity="0.07" />
          <path d={area(valori, massimo)} fill={strato === 'densita' ? 'var(--primary)' : 'var(--warning)'} fillOpacity="0.55"
            data-strato={strato} />
          <path d={soste} stroke="var(--foreground)" strokeOpacity="0.6" strokeWidth="1" vectorEffect="non-scaling-stroke" fill="none"
            data-soste-disegnate={soste ? '1' : '0'} />
        </svg>
        {voci.length > 0 ? (
          <div className="space-y-1" data-indice>
            {livelli.map((riga, l) =>
              riga.length ? (
                <div key={l} className={cn('relative w-full', l === 2 ? 'h-3' : 'h-7')}>
                  {riga.map((v) => (
                    <button key={v.order} type="button" title={v.title} aria-label={v.title}
                      aria-pressed={scelta === v.order} data-voce={v.order}
                      onClick={() => setScelta(scelta === v.order ? null : v.order)}
                      style={{ left: `${(v.char_start / totale) * 100}%`, width: `${((v.char_end - v.char_start) / totale) * 100}%` }}
                      className={cn('absolute top-0 h-full overflow-hidden rounded-sm border border-background px-1 text-left text-[11px] whitespace-nowrap',
                        scelta === v.order ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground hover:bg-accent')}>
                      {l === 2 ? '' : v.title}
                    </button>
                  ))}
                </div>
              ) : null
            )}
            <p className="text-[11.5px] text-muted-foreground">{t('bookMap.tocHint')}</p>
          </div>
        ) : (
          <p className="text-[12px] text-muted-foreground" data-senza-indice>{t('bookMap.noToc')}</p>
        )}
      </section>

      <section className="space-y-2" data-impronta>
        <div className="flex justify-between text-[11.5px] text-muted-foreground">
          <h2 className="text-[11px] font-semibold tracking-wide uppercase">{t('bookMap.footprintTitle')}</h2>
          <span>{t('bookMap.footprintCount', { count: mappa.impronta.length })}</span>
        </div>
        <svg viewBox="0 0 1000 36" width="100%" height="36" preserveAspectRatio="none" role="img"
          aria-label={t('bookMap.footprintAria')} className="block rounded-md bg-card">
          {voceScelta && <rect x={x(da)} y="0" width={Math.max(1, x(a) - x(da))} height="36" fill="var(--foreground)" fillOpacity="0.07" />}
          <path d={mappa.impronta.map((f) => `M${(f * 1000).toFixed(1)} 4 V32`).join(' ')} stroke="var(--warning)" strokeWidth="1.5"
            vectorEffect="non-scaling-stroke" />
        </svg>
      </section>

      <div className="grid grid-cols-1 gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
        <section className="space-y-3 rounded-lg border border-border bg-card p-4" data-scheda>
          <div>
            {sopra.length > 0 && <p className="text-[11.5px] text-muted-foreground">{sopra.join(' › ')}</p>}
            <h2 className="font-serif text-[20px]" data-scheda-titolo>{voceScelta?.title ?? t('bookMap.wholeBook')}</h2>
            <p className="text-[12px] text-muted-foreground">
              {t('bookMap.extent', { chars: migliaia(scheda.caratteri), percent: numero(scheda.parte * 100, { maximumFractionDigits: 1 }) })}
              {voceScelta && !voceScelta.exact && ` · ${t('bookMap.notExact')}`}
            </p>
          </div>
          <dl className="grid grid-cols-2 gap-3 text-[12px]">
            <div><dt className="text-muted-foreground">{t('bookMap.time')}</dt><dd className="text-[18px] tabular-nums" data-scheda-tempo>{durata(scheda.secondi)}</dd></div>
            <div><dt className="text-muted-foreground">{t('bookMap.speed')}</dt><dd className="text-[18px] tabular-nums">{scheda.velocita != null ? `${migliaia(scheda.velocita)}K` : '—'}</dd></div>
            <div><dt className="text-muted-foreground">{t('bookMap.days')}</dt><dd className="text-[18px] tabular-nums" data-scheda-giorni>{scheda.giorni}</dd></div>
            <div><dt className="text-muted-foreground">{t('bookMap.highlightCount')}</dt><dd className="text-[18px] tabular-nums" data-scheda-evidenziazioni>{scheda.evidenziazioni}</dd></div>
          </dl>
        </section>

        {capitoli.length > 0 && (
          <section className="space-y-2" data-capitoli>
            <h2 className="text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">{t('bookMap.timePerChapter')}</h2>
            <div className="space-y-1">
              {capitoli.map((c) => (
                <button key={c.voce.order} type="button" onClick={() => setScelta(c.voce.order)}
                  className="grid w-full grid-cols-[minmax(0,1fr)_minmax(0,2fr)_auto] items-center gap-2 text-left text-[12px]"
                  data-capitolo={c.voce.order} data-dentro={c.dentro ? '1' : '0'}>
                  <span className="truncate">{c.voce.title}</span>
                  <span className="h-2 rounded-full bg-muted">
                    <span className={cn('block h-2 rounded-full', c.dentro ? 'bg-primary' : 'bg-muted-foreground/50')}
                      style={{ width: `${(c.secondi / massimoCap) * 100}%` }} />
                  </span>
                  <span className="tabular-nums text-muted-foreground">{durata(c.secondi)}</span>
                </button>
              ))}
            </div>
          </section>
        )}
      </div>
    </div>
  )
}
