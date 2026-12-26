import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, Download, Smartphone } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  SettingsFeedback,
  SettingsList,
  SettingsListRow,
  SettingsPill,
  SettingsRow,
  SettingsSection,
  SettingsToggle,
} from '@/components/settings/SettingsPrimitives'
import { useDevices } from '@/lib/deviceQueries'
import { errorDetail } from '@/lib/librarySettingsActions'
import { useCambiaImpostazioni, useImpostazioniDelServer } from '@/lib/impostazioniDelServer'
import { SoloAmministratore } from '@/components/settings/SoloAmministratore'
import type { Device } from '@/types/device'
import { KoreaderPluginDialog } from './KoreaderPluginDialog'
import { useLingua } from '@/lib/i18n'
import { leggiPreferenze, salvaRigheDalLettoreWeb } from '@/lib/preferenzeUtente'

// Impostazioni ▸ Dispositivi: solo ciò che è configurazione — il plugin
// KOReader da scaricare per un dispositivo (il feed OPDS c'era fino allo
// stacco della 7a: tolto, Q75; il ricalcolo delle statistiche fino ad A7j,
// 26/12/2026, tolto con le sessioni che rifaceva).
//
// Decisione di scope (porting di settingsActiveTab === 'devices' in
// frontend/src/App.vue): la tab del vecchio Vue era in gran parte una SECONDA
// lista dispositivi (nome, modello, ultima sync, backup, formati) — dati che
// la pagina Dispositivi già migrata (pages/Devices/DevicesPage.tsx e
// DeviceDetailPage.tsx) mostra in modo più ricco e con azioni reali.
// Duplicarla qui pari pari avrebbe significato due liste dispositivi diverse
// nella stessa app, una delle quali sempre "indietro": da qui il rimando a
// quella pagina invece della copia.
//
// Il lettore web e la soglia delle sessioni brevi sono
// impostazioni del server: dalla tappa 3 del piano API vengono dalla query
// condivisa (GET /api/v1/settings) e si cambiano con un PATCH coi soli campi
// diversi (lib/impostazioniDelServer.ts). Le cambia solo l'amministratore:
// per gli altri si vedono, spente.
export function DevicesSettingsTab() {
  const { t } = useLingua()
  const navigate = useNavigate()
  const { data: devices = [], isLoading } = useDevices()
  const [pluginDevice, setPluginDevice] = useState<Device | null>(null)
  const { data: impostazioni, isError: impostazioniNonLette } = useImpostazioniDelServer()
  const { cambia, puoCambiare } = useCambiaImpostazioni()
  // Sotto quanti secondi una sessione non conta. Zero = nessun filtro.
  const [soglia, setSoglia] = useState<number | null>(null)
  const [salvandoSoglia, setSalvandoSoglia] = useState(false)
  const [sogliaSaveError, setSogliaSaveError] = useState<string | null>(null)

  // I valori del server diventano lo stato mostrato; se non si leggono si
  // mostra spento (lettore web) e zero (soglia), come prima.
  const trackingSalvato = impostazioni?.reading.web_reader_tracking
  const sogliaSalvata = impostazioni?.reading.stats_session_threshold_seconds
  // null finché il backend non risponde: un interruttore che parte spento e
  // poi salta su da solo e' peggio di uno che compare un istante dopo.
  const [webReaderTracking, setWebReaderTrackingState] = useState<boolean | null>(null)
  const [webReaderError, setWebReaderError] = useState(false)
  // Le righe di lettura del lettore web (statistiche T4): un'opzione della
  // persona, spenta all'inizio, che vale solo con l'interruttore del server
  // acceso. null finché le preferenze non arrivano.
  const [righeWeb, setRigheWeb] = useState<boolean | null>(null)
  const [righeWebError, setRigheWebError] = useState(false)

  useEffect(() => {
    let annullato = false
    void leggiPreferenze().then((p) => {
      if (!annullato) setRigheWeb(p?.righeDalLettoreWeb ?? false)
    })
    return () => {
      annullato = true
    }
  }, [])

  async function toggleRigheWeb(acceso: boolean) {
    const precedente = righeWeb
    setRigheWeb(acceso)
    setRigheWebError(false)
    try {
      setRigheWeb(await salvaRigheDalLettoreWeb(acceso))
    } catch {
      setRigheWeb(precedente)
      setRigheWebError(true)
    }
  }

  useEffect(() => {
    // Se la richiesta fallisce si mostra SPENTO, che e' anche il predefinito
    // del server: nel dubbio, un interruttore che raccoglie dati non va
    // disegnato acceso. Prima il ripiego era `true`, cioe' la vecchia
    // preimpostazione scritta a mano in un secondo posto.
    if (trackingSalvato !== undefined) setWebReaderTrackingState(trackingSalvato)
    else if (impostazioniNonLette) setWebReaderTrackingState(false)
  }, [trackingSalvato, impostazioniNonLette])

  useEffect(() => {
    if (sogliaSalvata !== undefined) setSoglia(sogliaSalvata)
    else if (impostazioniNonLette) setSoglia(0)
  }, [sogliaSalvata, impostazioniNonLette])

  // Su errore si rimette il valore di prima e lo si dice, come il
  // tracciamento del lettore web qui accanto. Fino alla tappa 3 il
  // fallimento era silenzioso: il campo restava sul valore scelto, che il
  // server non aveva salvato, e riaprendo la pagina «tornava» da solo.
  async function salvaSoglia(secondi: number) {
    const precedente = sogliaSalvata ?? soglia
    setSoglia(secondi)
    setSogliaSaveError(null)
    setSalvandoSoglia(true)
    try {
      const salvate = await cambia({ reading: { stats_session_threshold_seconds: secondi } })
      setSoglia(salvate.reading.stats_session_threshold_seconds)
    } catch (err) {
      setSoglia(precedente)
      setSogliaSaveError(errorDetail(err, t('settings.devices.stats.thresholdSaveError')))
    }
    setSalvandoSoglia(false)
  }

  async function toggleWebReaderTracking(enabled: boolean) {
    const precedente = webReaderTracking
    setWebReaderTrackingState(enabled)
    setWebReaderError(false)
    try {
      await cambia({ reading: { web_reader_tracking: enabled } })
    } catch {
      setWebReaderTrackingState(precedente)
      setWebReaderError(true)
    }
  }


  return (
    <>
      <SettingsSection
        label={t('settings.devices.webReader.label')}
        description={t('settings.devices.webReader.description')}
      >
        <SettingsRow
          name={t('settings.devices.webReader.rowName')}
          description={
            webReaderTracking === false
              ? t('settings.devices.webReader.excludedDescription')
              : t('settings.devices.webReader.includedDescription')
          }
        >
          <SettingsToggle
            label={t('settings.devices.webReader.toggleLabel')}
            checked={webReaderTracking ?? true}
            disabled={!puoCambiare}
            onChange={(next) => void toggleWebReaderTracking(next)}
          />
        </SettingsRow>
        <SoloAmministratore visibile={!puoCambiare} />
        {webReaderError && (
          <SettingsFeedback kind="error">{t('settings.devices.webReader.saveError')}</SettingsFeedback>
        )}
        <SettingsRow
          name={t('settings.devices.webReader.rowsName')}
          description={
            webReaderTracking === false
              ? t('settings.devices.webReader.rowsServerOff')
              : t('settings.devices.webReader.rowsDescription')
          }
        >
          <SettingsToggle
            label={t('settings.devices.webReader.rowsToggleLabel')}
            checked={webReaderTracking !== false && righeWeb === true}
            disabled={webReaderTracking === false || righeWeb === null}
            onChange={(next) => void toggleRigheWeb(next)}
          />
        </SettingsRow>
        {righeWebError && (
          <SettingsFeedback kind="error">{t('settings.devices.webReader.saveError')}</SettingsFeedback>
        )}
      </SettingsSection>

      <SettingsSection
        label={t('settings.devices.plugin.label')}
        description={t('settings.devices.plugin.description')}
      >
        {isLoading && <p className="py-3 text-[12.5px] text-muted-foreground">{t('common.loading')}</p>}

        {!isLoading && devices.length === 0 && (
          <p className="py-3 text-[12.5px] text-muted-foreground">{t('settings.devices.plugin.empty')}</p>
        )}

        {devices.length > 0 && (
          <SettingsList className="mt-3">
            {devices.map((d) => (
              <SettingsListRow key={d.id}>
                <div className="flex min-w-0 items-center gap-3">
                  <Smartphone className="size-4 shrink-0 text-primary" />
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-[13px] font-medium">{d.name}</span>
                      {d.plugin_version && (
                        <SettingsPill tone="ok">
                          {t('settings.devices.plugin.versionPill', { version: d.plugin_version })}
                        </SettingsPill>
                      )}
                    </div>
                    <div className="mt-1 text-[11.5px] text-muted-foreground">
                      {d.model || t('settings.devices.plugin.noModel')}
                    </div>
                  </div>
                </div>
                <Button variant="outline" size="sm" onClick={() => setPluginDevice(d)}>
                  <Download className="size-3.5" /> {t('settings.devices.plugin.download')}
                </Button>
              </SettingsListRow>
            ))}
          </SettingsList>
        )}

        <SettingsRow
          name={t('settings.devices.plugin.manageName')}
          description={t('settings.devices.plugin.manageDescription')}
          last
        >
          <Button variant="outline" size="sm" onClick={() => navigate('/dispositivi')}>
            {t('settings.devices.plugin.goToDevices')} <ArrowRight className="size-3.5" />
          </Button>
        </SettingsRow>
      </SettingsSection>

      <SettingsSection label={t('settings.devices.stats.label')}>
        <SettingsRow
          name={t('settings.devices.stats.ignoreShorterName')}
          description={t('settings.devices.stats.ignoreShorterDescription')}
        >
          <div className="flex items-center gap-2">
            <input
              type="number"
              min={0}
              max={3600}
              step={10}
              value={soglia ?? 0}
              disabled={!puoCambiare}
              onChange={(e) => setSoglia(Number(e.target.value))}
              onBlur={(e) => void salvaSoglia(Number(e.target.value))}
              className="w-20 rounded-md border border-border bg-background px-2 py-1 text-[13px] tabular-nums outline-none focus:border-primary disabled:cursor-default disabled:opacity-50"
            />
            <span className="text-[12px] text-muted-foreground">
              {t('settings.devices.stats.secondsLabel')}
              {salvandoSoglia ? t('settings.devices.stats.saving') : ''}
            </span>
          </div>
        </SettingsRow>
        {sogliaSaveError && <SettingsFeedback kind="error">{sogliaSaveError}</SettingsFeedback>}
        <SoloAmministratore visibile={!puoCambiare} />
      </SettingsSection>

      {pluginDevice && <KoreaderPluginDialog device={pluginDevice} onClose={() => setPluginDevice(null)} />}
    </>
  )
}
