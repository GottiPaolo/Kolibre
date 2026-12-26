import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  SettingsFeedback,
  SettingsHint,
  SettingsInput,
  SettingsPill,
  SettingsRow,
  SettingsSection,
  SettingsToggle,
} from '@/components/settings/SettingsPrimitives'
import { api } from '@/lib/api'
import { useLingua } from '@/lib/i18n'
import {
  conLettore,
  controllaSoglie,
  daMigliaia,
  daServer,
  inMigliaia,
  lettoriDaMostrare,
  versoServer,
  type Decimale,
  type FonteDiLettura,
  type ImpostazioniStatistiche,
  type PaginaDelLibro,
} from '@/lib/impostazioniStatistiche'

// Impostazioni ▸ Statistiche (fase di analisi, tappa A1): che cosa contano
// le pagine delle statistiche. Sono della persona e stanno sul server
// (lib/impostazioniStatistiche.ts spiega perché).
//
// Le soglie si salvano col bottone, perché due numeri vanno d'accordo fra
// loro (la minima sotto la massima) e un campo a metà scrittura non è una
// scelta. Gli interruttori e la pagina del libro si salvano al clic, come
// gli altri interruttori delle Impostazioni; se il server rifiuta si torna
// al valore di prima e lo si dice.

async function leggi(): Promise<ImpostazioniStatistiche> {
  const { data, error } = await api.GET('/api/v1/users/me/preferences')
  if (error || !data) throw new Error('preferences not read')
  return daServer(data.statistics)
}

async function salva(cambi: Partial<ImpostazioniStatistiche>): Promise<ImpostazioniStatistiche> {
  const { data, error } = await api.PATCH('/api/v1/users/me/preferences', {
    body: { statistics: versoServer(cambi) },
  })
  if (error || !data) throw new Error('statistics settings not saved')
  return daServer(data.statistics)
}

async function leggiFonti(): Promise<FonteDiLettura[]> {
  const { data, error } = await api.GET('/api/v1/readings/sources')
  if (error || !data) throw new Error('reading sources not read')
  return data.items
}

export function StatisticsTab() {
  const { t, lingua } = useLingua()
  const dec: Decimale = lingua === 'it' ? ',' : '.'
  const [salvate, setSalvate] = useState<ImpostazioniStatistiche | null>(null)
  const [fonti, setFonti] = useState<FonteDiLettura[] | null>(null)
  const [nonLette, setNonLette] = useState(false)
  // I campi tengono quello che si scrive, anche a metà; si salva il numero.
  const [minimo, setMinimo] = useState('')
  const [massimo, setMassimo] = useState('')
  const [salvando, setSalvando] = useState(false)
  const [esito, setEsito] = useState<'saved' | 'error' | null>(null)
  const [erroreInterruttore, setErroreInterruttore] = useState(false)

  useEffect(() => {
    let annullato = false
    Promise.all([leggi(), leggiFonti()])
      .then(([s, f]) => {
        if (annullato) return
        setSalvate(s)
        setFonti(f)
        setMinimo(inMigliaia(s.minSpeed, lingua === 'it' ? ',' : '.'))
        setMassimo(inMigliaia(s.maxSpeed, lingua === 'it' ? ',' : '.'))
      })
      .catch(() => {
        if (!annullato) setNonLette(true)
      })
    return () => {
      annullato = true
    }
    // La lingua si legge solo all'apertura: cambiarla con la pagina aperta
    // riscriverebbe i campi sotto gli occhi di chi sta scrivendo.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (nonLette) {
    return <SettingsFeedback kind="error">{t('settings.statistics.loadError')}</SettingsFeedback>
  }
  if (!salvate || !fonti) {
    return <p className="pt-6 text-[12px] text-muted-foreground">{t('settings.statistics.loading')}</p>
  }

  const problema = controllaSoglie(minimo, massimo, dec)
  const cambiate =
    daMigliaia(minimo, dec) !== salvate.minSpeed || daMigliaia(massimo, dec) !== salvate.maxSpeed

  async function salvaSoglie() {
    const lo = daMigliaia(minimo, dec)
    const hi = daMigliaia(massimo, dec)
    if (lo === null || hi === null || problema) return
    setSalvando(true)
    setEsito(null)
    try {
      const nuove = await salva({ minSpeed: lo, maxSpeed: hi })
      setSalvate(nuove)
      setMinimo(inMigliaia(nuove.minSpeed, dec))
      setMassimo(inMigliaia(nuove.maxSpeed, dec))
      setEsito('saved')
    } catch {
      setEsito('error')
    } finally {
      setSalvando(false)
    }
  }

  function annullaSoglie() {
    if (!salvate) return
    setMinimo(inMigliaia(salvate.minSpeed, dec))
    setMassimo(inMigliaia(salvate.maxSpeed, dec))
    setEsito(null)
  }

  // Al clic: si mostra subito, e se il server rifiuta si torna indietro.
  async function cambiaAlVolo(cambi: Partial<ImpostazioniStatistiche>) {
    if (!salvate) return
    const prima = salvate
    setSalvate({ ...salvate, ...cambi })
    setErroreInterruttore(false)
    try {
      setSalvate(await salva(cambi))
    } catch {
      setSalvate(prima)
      setErroreInterruttore(true)
    }
  }

  const { lettori, browser } = lettoriDaMostrare(fonti)
  const testoProblema =
    problema === 'min_not_a_number'
      ? t('settings.statistics.speed.minInvalid')
      : problema === 'max_not_a_number'
        ? t('settings.statistics.speed.maxInvalid')
        : problema === 'min_not_below_max'
          ? t('settings.statistics.speed.minNotBelowMax')
          : null

  return (
    <>
      <SettingsSection label={t('settings.statistics.speed.section')} description={t('settings.statistics.speed.description')}>
        <SettingsRow name={t('settings.statistics.speed.minName')} description={t('settings.statistics.speed.minDescription')}>
          <SettingsInput
            ariaLabel={t('settings.statistics.speed.minName')}
            value={minimo}
            onChange={(v) => {
              setMinimo(v)
              setEsito(null)
            }}
            className="w-24 text-right tabular-nums"
          />
          <span className="text-[12px] text-muted-foreground">{t('settings.statistics.speed.unit')}</span>
        </SettingsRow>
        <SettingsRow name={t('settings.statistics.speed.maxName')} description={t('settings.statistics.speed.maxDescription')}>
          <SettingsInput
            ariaLabel={t('settings.statistics.speed.maxName')}
            value={massimo}
            onChange={(v) => {
              setMassimo(v)
              setEsito(null)
            }}
            className="w-24 text-right tabular-nums"
          />
          <span className="text-[12px] text-muted-foreground">{t('settings.statistics.speed.unit')}</span>
        </SettingsRow>
        <SettingsRow last>
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="sm" disabled={!cambiate || salvando} onClick={annullaSoglie}>
              {t('settings.statistics.speed.cancel')}
            </Button>
            <Button size="sm" disabled={!cambiate || !!problema || salvando} onClick={() => void salvaSoglie()}>
              {t('settings.statistics.speed.save')}
            </Button>
          </div>
        </SettingsRow>
        {testoProblema && <SettingsFeedback kind="error">{testoProblema}</SettingsFeedback>}
        {esito === 'saved' && <SettingsFeedback kind="ok">{t('settings.statistics.speed.saved')}</SettingsFeedback>}
        {esito === 'error' && <SettingsFeedback kind="error">{t('settings.statistics.saveError')}</SettingsFeedback>}
        <SettingsHint>{t('settings.statistics.speed.provisional')}</SettingsHint>
      </SettingsSection>

      <SettingsSection label={t('settings.statistics.readers.section')} description={t('settings.statistics.readers.description')}>
        {lettori.length === 0 && (
          <SettingsRow description={t('settings.statistics.readers.none')} />
        )}
        {lettori.map((f) => {
          const conta = !salvate.excludedSources.includes(f.id)
          const nome = f.name || t('settings.statistics.readers.unnamed', { id: f.id })
          return (
            <SettingsRow
              key={f.id}
              name={
                <span className="flex items-center gap-2" data-lettore={f.id}>
                  {nome}
                  {f.deleted_at && <SettingsPill>{t('settings.statistics.readers.deleted')}</SettingsPill>}
                </span>
              }
              description={conta ? t('settings.statistics.readers.counts') : t('settings.statistics.readers.doesNotCount')}
            >
              <SettingsToggle
                label={t('settings.statistics.readers.toggleLabel', { name: nome })}
                checked={conta}
                onChange={(next) =>
                  void cambiaAlVolo({ excludedSources: conLettore(salvate.excludedSources, f.id, next) })
                }
              />
            </SettingsRow>
          )
        })}
        <SettingsRow
          last
          name={<span data-lettore-web>{t('settings.statistics.readers.webName')}</span>}
          description={
            browser === 0
              ? t('settings.statistics.readers.webNoBrowser')
              : t('settings.statistics.readers.webDescription', { count: browser })
          }
        >
          <SettingsToggle
            label={t('settings.statistics.readers.webName')}
            checked={salvate.webReaderCounts}
            onChange={(next) => void cambiaAlVolo({ webReaderCounts: next })}
          />
        </SettingsRow>
        {erroreInterruttore && <SettingsFeedback kind="error">{t('settings.statistics.saveError')}</SettingsFeedback>}
      </SettingsSection>

      <SettingsSection label={t('settings.statistics.bookPage.section')}>
        <div role="radiogroup" aria-label={t('settings.statistics.bookPage.section')} className="flex flex-col">
          {(['finished', 'all'] as PaginaDelLibro[]).map((valore, i) => (
            <label
              key={valore}
              className={
                'flex cursor-pointer items-start gap-3 py-3.5' +
                (i === 0 ? ' border-b border-[var(--border-soft)]' : '')
              }
            >
              <input
                type="radio"
                name="statistiche-pagina-del-libro"
                value={valore}
                checked={salvate.bookPage === valore}
                onChange={() => void cambiaAlVolo({ bookPage: valore })}
                className="mt-0.5 size-4 accent-[var(--primary)]"
              />
              <span className="min-w-0">
                <span className="block text-[13.5px] font-medium">
                  {valore === 'finished'
                    ? t('settings.statistics.bookPage.finishedName')
                    : t('settings.statistics.bookPage.allName')}
                </span>
                <span className="mt-0.5 block max-w-[58ch] text-[12px] leading-relaxed text-muted-foreground">
                  {valore === 'finished'
                    ? t('settings.statistics.bookPage.finishedDescription')
                    : t('settings.statistics.bookPage.allDescription')}
                </span>
              </span>
            </label>
          ))}
        </div>
      </SettingsSection>
    </>
  )
}
