import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, Download, Loader2, NotebookPen, Plug, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  SettingsFeedback,
  SettingsHint,
  SettingsList,
  SettingsListRow,
  SettingsPill,
  SettingsRow,
  SettingsSection,
  SettingsToggle,
} from '@/components/settings/SettingsPrimitives'
import { loadScraperSettings, saveScraperSettings, type ScraperSettings } from '@/lib/scraperSettingsActions'
import { useCambiaImpostazioni, useImpostazioniDelServer } from '@/lib/impostazioniDelServer'
import { SoloAmministratore } from '@/components/settings/SoloAmministratore'
import { autonym } from '@/lib/wikipediaLanguages'
import { dictionaryErrorDetail, installDictionary, uninstallDictionary, useDictionaries } from '@/lib/dictionaryActions'
import { avviaUnLavoro } from '@/lib/avviaUnLavoro'
import { puoUsare } from '@/lib/comandiRiservati'
import { useMe } from '@/lib/settingsActions'
import type { Job } from '@/lib/jobQueries'
import { LavoroInCoda } from '@/components/LavoroInCoda'
import { CalibrePluginDialog, ObsidianPluginDialog } from './DesktopPluginDialogs'
import { TokenSenzaVersione, useCiSonoTokenSenzaVersione, VersioniDelPlugin } from './VersioniDeiPluginDesktop'
import { numero, useLingua } from '@/lib/i18n'
import { MetadataSourcesSection } from './MetadataSourcesSection'

// Impostazioni ▸ Integrazioni: quello che collega Kolibre a programmi e
// servizi esterni (plugin desktop, Wikipedia, dizionari offline).
//
// Dal 23/11/2026 ANCHE le lingue sono un'impostazione backend reale
// (AppSetting "wikipedia_bio_languages"): le lingue attive qui sono quelle
// che lo scraper percorre e per cui la pagina autore mostra un pannello.
// localStorage resta una cache per il primo paint (nomi e ordine della
// lista compresi), sovrascritta dal valore del backend appena arriva.
//
// Dalla tappa 3 del piano API le due impostazioni arrivano dalla query
// condivisa (`wikipedia` di GET /api/v1/settings) e si cambiano con un
// PATCH coi soli campi diversi; le cambia solo l'amministratore.
export function IntegrationsTab() {
  const { t } = useLingua()
  const [showCalibre, setShowCalibre] = useState(false)
  const [showObsidian, setShowObsidian] = useState(false)
  const [settings, setSettings] = useState<ScraperSettings>(() => loadScraperSettings())
  const [autoWikiSaveError, setAutoWikiSaveError] = useState(false)
  const [languagesSaveError, setLanguagesSaveError] = useState(false)
  const tokenSenzaVersione = useCiSonoTokenSenzaVersione()
  const { data: impostazioni } = useImpostazioniDelServer()
  const { cambia, puoCambiare } = useCambiaImpostazioni()

  // Backend irraggiungibile: restano i valori da localStorage già caricati.
  const autoScrape = impostazioni?.wikipedia.auto_scrape
  useEffect(() => {
    if (autoScrape === undefined) return
    setSettings((prev) => ({ ...prev, autoWikiOnAuthorEdit: autoScrape }))
    saveScraperSettings({ ...loadScraperSettings(), autoWikiOnAuthorEdit: autoScrape })
  }, [autoScrape])

  const attive = impostazioni?.wikipedia.languages
  useEffect(() => {
    if (!attive) return
    // Il backend è la verità sulle ATTIVE: la lista locale si riconcilia
    // (una lingua attiva sul server ma assente qui viene aggiunta, col
    // suo autonimo), nomi e ordine della lista restano cose della UI.
    setSettings((prev) => {
      const noti = new Set(prev.languages.map((l) => l.code))
      const aggiunte = attive
        .filter((code) => !noti.has(code))
        .map((code) => ({ code, name: autonym(code), active: true }))
      const languages = [
        ...prev.languages.map((l) => ({ ...l, active: attive.includes(l.code) })),
        ...aggiunte,
      ]
      const next = { ...prev, languages }
      saveScraperSettings(next)
      return next
    })
  }, [attive])

  function persist(next: ScraperSettings) {
    setSettings(next)
    saveScraperSettings(next)
  }

  async function toggleAutoWiki(enabled: boolean) {
    persist({ ...settings, autoWikiOnAuthorEdit: enabled })
    setAutoWikiSaveError(false)
    try {
      await cambia({ wikipedia: { auto_scrape: enabled } })
    } catch {
      persist({ ...settings, autoWikiOnAuthorEdit: !enabled })
      setAutoWikiSaveError(true)
    }
  }

  // Le lingue ATTIVE, nell'ordine della lista, vanno anche al server: sono
  // l'impostazione vera (lo scraper le percorre in quest'ordine, e la prima
  // che ha una foto vince). Su errore si torna com'era, come per auto-wiki.
  async function persistLanguages(languages: ScraperSettings['languages']) {
    const prima = settings
    persist({ ...settings, languages })
    setLanguagesSaveError(false)
    try {
      await cambia({ wikipedia: { languages: languages.filter((l) => l.active).map((l) => l.code) } })
    } catch {
      persist(prima)
      setLanguagesSaveError(true)
    }
  }

  function shiftLanguage(idx: number, dir: -1 | 1) {
    const target = idx + dir
    if (target < 0 || target >= settings.languages.length) return
    const languages = [...settings.languages]
    ;[languages[idx], languages[target]] = [languages[target], languages[idx]]
    void persistLanguages(languages)
  }

  function toggleLanguage(idx: number) {
    const languages = settings.languages.map((l, i) => (i === idx ? { ...l, active: !l.active } : l))
    void persistLanguages(languages)
  }

  return (
    <>
      <SettingsSection
        label={t('settings.integrations.desktopPlugins.label')}
        description={t('settings.integrations.desktopPlugins.description')}
      >
        {/* Sotto ogni plugin, la versione che dichiara ogni token che lo usa
            e il banner «da aggiornare»: vedi VersioniDeiPluginDesktop.tsx. */}
        <SettingsRow
          name="Calibre"
          description={
            <>
              {t('settings.integrations.desktopPlugins.calibreDescription')}
              <VersioniDelPlugin plugin="calibre" nome="Calibre" />
            </>
          }
        >
          <Button variant="outline" size="sm" onClick={() => setShowCalibre(true)}>
            <Plug className="size-3.5" /> {t('settings.plugins.download')}
          </Button>
        </SettingsRow>

        <SettingsRow
          name="Obsidian"
          description={
            <>
              {t('settings.integrations.desktopPlugins.obsidianDescription')}
              <VersioniDelPlugin plugin="obsidian" nome="Obsidian" />
            </>
          }
          last={!tokenSenzaVersione}
        >
          <Button variant="outline" size="sm" onClick={() => setShowObsidian(true)}>
            <NotebookPen className="size-3.5" /> {t('settings.plugins.download')}
          </Button>
        </SettingsRow>

        {tokenSenzaVersione && (
          <SettingsRow
            name={t('settings.integrations.pluginVersions.undeclaredName')}
            description={
              <>
                {t('settings.integrations.pluginVersions.undeclaredDescription')}
                <TokenSenzaVersione />
              </>
            }
            last
          />
        )}
      </SettingsSection>

      <SettingsSection label={t('settings.integrations.wikipedia.label')}>
        <SettingsRow
          name={t('settings.integrations.wikipedia.autoSearchName')}
          description={t('settings.integrations.wikipedia.autoSearchDescription')}
        >
          <SettingsToggle
            label={t('settings.integrations.wikipedia.autoSearchToggle')}
            checked={settings.autoWikiOnAuthorEdit}
            disabled={!puoCambiare}
            onChange={(next) => void toggleAutoWiki(next)}
          />
        </SettingsRow>

        <SoloAmministratore visibile={!puoCambiare} />

        {autoWikiSaveError && (
          <SettingsFeedback kind="error">{t('settings.integrations.wikipedia.saveError')}</SettingsFeedback>
        )}

        <SettingsRow
          name={t('settings.integrations.wikipedia.preferredLanguagesName')}
          description={t('settings.integrations.wikipedia.preferredLanguagesDescription')}
          stack
          last
        >
          <SettingsList className="w-full">
            {settings.languages.map((lang, idx) => (
              <SettingsListRow key={lang.code}>
                <div className="flex min-w-0 items-center gap-2">
                  <span className="text-[13px] font-medium">{lang.name}</span>
                  <SettingsPill>{lang.code.toUpperCase()}</SettingsPill>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <SettingsToggle
                    label={t('settings.integrations.wikipedia.useLanguage', { name: lang.name })}
                    checked={lang.active}
                    disabled={!puoCambiare}
                    onChange={() => toggleLanguage(idx)}
                  />
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    title={t('settings.libraries.connected.moveUp')}
                    disabled={!puoCambiare || idx === 0}
                    onClick={() => shiftLanguage(idx, -1)}
                  >
                    <ChevronUp className="size-3.5" />
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    title={t('settings.libraries.connected.moveDown')}
                    disabled={!puoCambiare || idx === settings.languages.length - 1}
                    onClick={() => shiftLanguage(idx, 1)}
                  >
                    <ChevronDown className="size-3.5" />
                  </Button>
                </div>
              </SettingsListRow>
            ))}
          </SettingsList>
        </SettingsRow>

        {languagesSaveError && (
          <SettingsFeedback kind="error">{t('settings.integrations.wikipedia.saveError')}</SettingsFeedback>
        )}

        <SettingsHint>{t('settings.integrations.wikipedia.hint')}</SettingsHint>
      </SettingsSection>

      <MetadataSourcesSection />

      <DictionariesSection />

      {showCalibre && <CalibrePluginDialog onClose={() => setShowCalibre(false)} />}
      {showObsidian && <ObsidianPluginDialog onClose={() => setShowObsidian(false)} />}
    </>
  )
}

// Dizionari StarDict locali (stardict_service.py) — stessa idea di KOReader:
// un dizionario vero, offline, installato esplicitamente, usato dalla
// scheda "Cerca definizione" del Vocabolario (DeviceVocabularyTable.tsx)
// PRIMA di ripiegare sul lookup online in inglese.
function DictionariesSection() {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data: dictionaries = [], isLoading } = useDictionaries()
  const { data: me } = useMe()
  // Installare e togliere valgono per tutto il server: solo l'amministratore
  // (il server risponde 403 `admin_required` agli altri). Per gli altri i
  // pulsanti si vedono spenti, con la riga che dice perche'.
  const puoInstallare = puoUsare('dictionary.install', me)
  const puoTogliere = puoUsare('dictionary.remove', me)
  const [busyLang, setBusyLang] = useState<string | null>(null)
  const [message, setMessage] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null)
  // L'installazione e' un lavoro della coda (scarica da internet): se ne
  // segue l'avanzamento col riquadro del lavoro, e alla fine si rilegge
  // l'elenco. Un'installazione della stessa lingua gia' in corso (409) la
  // dice `avviaUnLavoro`, e si segue quella.
  const [installazione, setInstallazione] = useState<{ jobId: number; name: string } | null>(null)

  async function invalidate() {
    await queryClient.invalidateQueries({ queryKey: ['dictionaries'] })
  }

  async function handleInstall(lang: string, displayName: string) {
    setBusyLang(lang)
    setMessage(null)
    const jobId = await avviaUnLavoro(() => installDictionary(lang), t('settings.integrations.dictionaries.installError'))
    setBusyLang(null)
    if (jobId != null) setInstallazione({ jobId, name: displayName })
  }

  function installazioneFinita(job: Job) {
    void invalidate()
    const nome = installazione?.name ?? ''
    if (job.status === 'succeeded') {
      setMessage({ kind: 'ok', text: t('settings.integrations.dictionaries.installed', { name: nome }) })
    } else if (job.status === 'failed') {
      setMessage({ kind: 'error', text: job.error_message || t('settings.integrations.dictionaries.installError') })
    }
  }

  async function handleUninstall(lang: string, displayName: string) {
    setBusyLang(lang)
    setMessage(null)
    try {
      await uninstallDictionary(lang)
      await invalidate()
      setMessage({ kind: 'ok', text: t('settings.integrations.dictionaries.removed', { name: displayName }) })
    } catch (err) {
      setMessage({ kind: 'error', text: dictionaryErrorDetail(err, t('settings.integrations.dictionaries.removeError')) })
    } finally {
      setBusyLang(null)
    }
  }

  return (
    <SettingsSection
      label={t('settings.integrations.dictionaries.label')}
      description={t('settings.integrations.dictionaries.description')}
    >
      {isLoading && <p className="py-3 text-[12.5px] text-muted-foreground">{t('common.loading')}</p>}

      {dictionaries.length > 0 && (
        <SettingsList className="mt-3">
          {dictionaries.map((d) => (
            <SettingsListRow key={d.language}>
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="text-[13px] font-medium">{d.display_name}</span>
                  {d.installed && (
                    <SettingsPill tone="ok">
                      {d.word_count != null ? numero(d.word_count) : '?'} {t('settings.integrations.dictionaries.words')}
                    </SettingsPill>
                  )}
                </div>
                <div className="mt-1 text-[11.5px] text-muted-foreground">{d.attribution}</div>
              </div>
              {d.installed ? (
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-destructive"
                  disabled={busyLang !== null || !puoTogliere}
                  onClick={() => void handleUninstall(d.language, d.display_name)}
                >
                  {busyLang === d.language ? <Loader2 className="size-3.5 animate-spin" /> : <Trash2 className="size-3.5" />}
                  {t('settings.integrations.dictionaries.remove')}
                </Button>
              ) : (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busyLang !== null || !puoInstallare}
                  onClick={() => void handleInstall(d.language, d.display_name)}
                >
                  {busyLang === d.language ? (
                    <Loader2 className="size-3.5 animate-spin" />
                  ) : (
                    <Download className="size-3.5" />
                  )}
                  {t('settings.integrations.dictionaries.install')}
                </Button>
              )}
            </SettingsListRow>
          ))}
        </SettingsList>
      )}

      <SoloAmministratore visibile={!puoInstallare} testo={t('common.adminOnlyCommand')} />
      {installazione && (
        <div className="pt-2">
          <LavoroInCoda
            jobId={installazione.jobId}
            label={t('settings.integrations.dictionaries.jobLabel', { name: installazione.name })}
            onDone={installazioneFinita}
          />
        </div>
      )}
      {message && <SettingsFeedback kind={message.kind}>{message.text}</SettingsFeedback>}

      <SettingsHint>{t('settings.integrations.dictionaries.hint')}</SettingsHint>
    </SettingsSection>
  )
}
