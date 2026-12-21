import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Download, Loader2, RefreshCw, Smartphone } from 'lucide-react'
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
import { useDevices } from '@/lib/deviceQueries'
import { errorDetail } from '@/lib/librarySettingsActions'
import { avviaUnLavoro } from '@/lib/avviaUnLavoro'
import { recomputeStats } from '@/lib/statsActions'
import { puoUsare } from '@/lib/comandiRiservati'
import { useMe } from '@/lib/settingsActions'
import type { Job } from '@/lib/jobQueries'
import { LavoroInCoda } from '@/components/LavoroInCoda'
import { useCambiaImpostazioni, useImpostazioniDelServer } from '@/lib/impostazioniDelServer'
import { SoloAmministratore } from '@/components/settings/SoloAmministratore'
import type { Device } from '@/types/device'
import { KoreaderPluginDialog } from './KoreaderPluginDialog'
import { useLingua } from '@/lib/i18n'
import { leggiPreferenze, salvaRigheDalLettoreWeb } from '@/lib/preferenzeUtente'

// Impostazioni ▸ Dispositivi: solo ciò che è configurazione — il plugin
// KOReader da scaricare per un dispositivo e il ricalcolo delle statistiche
// (il feed OPDS c'era fino allo stacco della 7a: tolto, Q75).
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
  const queryClient = useQueryClient()
  const { data: devices = [], isLoading } = useDevices()
  const [pluginDevice, setPluginDevice] = useState<Device | null>(null)
  const [recomputing, setRecomputing] = useState(false)
  const { data: impostazioni, isError: impostazioniNonLette } = useImpostazioniDelServer()
  const { cambia, puoCambiare } = useCambiaImpostazioni()
  // Sotto quanti secondi una sessione non conta. Zero = nessun filtro.
  const [soglia, setSoglia] = useState<number | null>(null)
  const [salvandoSoglia, setSalvandoSoglia] = useState(false)
  const [sogliaSaveError, setSogliaSaveError] = useState<string | null>(null)
  const [recomputeMessage, setRecomputeMessage] = useState<string | null>(null)
  const [recomputeFailed, setRecomputeFailed] = useState(false)
  const [lavoroRicalcolo, setLavoroRicalcolo] = useState<number | null>(null)
  const { data: me } = useMe()
  const puoRicalcolareTutto = puoUsare('stats.recompute_all', me)

  // I valori del server diventano lo stato mostrato; se non si leggono si
  // mostra spento (lettore web) e zero (soglia), come prima.
  const trackingSalvato = impostazioni?.reading.web_reader_tracking
  const sogliaSalvata = impostazioni?.reading.stats_session_threshold_seconds
  // Il refresh statistiche di fondo (main.py::_refresh_stats_loop) gira solo
  // all'avvio del server e poi ogni 24h — un rescan/ricalcolo hash che
  // risolve libri prima orfani non fa ripartire da sola la rilettura dei
  // backup già salvati. Senza riavviare il server o rifare un backup dal
  // dispositivo, l'utente resta a guardare statistiche mancanti per un
  // giorno intero senza nessun modo per forzarlo — questo bottone espone
  // esattamente quello che fa il loop di fondo, a comando.
  //
  // Dalla tappa 3 del piano API (parte 3c) e' un lavoro della coda
  // (`POST /api/v1/stats/recompute`, 202), seguito col riquadro del lavoro.
  // Due ambiti: le proprie statistiche (chiunque) e tutto il server (solo
  // l'amministratore, lib/comandiRiservati.ts; per gli altri il pulsante e'
  // spento, con la riga che dice perche'). Un ricalcolo uguale gia' in corso
  // (409) lo dice `avviaUnLavoro`, e si segue quello.
  async function handleRecomputeStats(scope: 'me' | 'all') {
    setRecomputing(true)
    setRecomputeMessage(null)
    setRecomputeFailed(false)
    const id = await avviaUnLavoro(() => recomputeStats(scope), t('settings.devices.stats.recomputeError'))
    setRecomputing(false)
    if (id != null) setLavoroRicalcolo(id)
  }

  function ricalcoloFinito(job: Job) {
    // Chiavi separate ('stats-summary'/'stats-raw'/'stats-timeline', vedi
    // statsQueries.ts) — 'stats' da solo non le invaliderebbe, il match a
    // prefisso di React Query è per elemento d'array, non per sottostringa.
    void queryClient.invalidateQueries({ predicate: (q) => typeof q.queryKey[0] === 'string' && q.queryKey[0].startsWith('stats-') })
    if (job.status !== 'succeeded') {
      // Il motivo del lavoro fallito lo scrive gia' il riquadro del lavoro.
      setRecomputeFailed(job.status === 'failed')
      return
    }
    const result = (job.result ?? {}) as { devices_processed?: number; sessions_added?: number; libraries_refreshed?: number }
    setRecomputeMessage(
      t('settings.devices.stats.recomputeSuccess', {
        added: result.sessions_added ?? 0,
        devices: result.devices_processed ?? 0,
        libraries: result.libraries_refreshed ?? 0,
      })
    )
  }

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
      // I numeri del cruscotto vengono da una cache che il server ha appena
      // rifatto: senza questo resterebbero quelli di prima.
      queryClient.invalidateQueries({ queryKey: ['stats-summary'] })
      queryClient.invalidateQueries({ queryKey: ['stats-raw'] })
      queryClient.invalidateQueries({ queryKey: ['stats-timeline'] })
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
          name={t('settings.devices.stats.recomputeName')}
          description={t('settings.devices.stats.recomputeDescription')}
        >
          <Button variant="outline" size="sm" onClick={() => void handleRecomputeStats('me')} disabled={recomputing}>
            {recomputing ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />}
            {t('settings.bulkOperations.recalculate')}
          </Button>
        </SettingsRow>
        <SettingsRow
          name={t('settings.devices.stats.recomputeAllName')}
          description={t('settings.devices.stats.recomputeAllDescription')}
          last
        >
          <Button
            variant="outline"
            size="sm"
            onClick={() => void handleRecomputeStats('all')}
            disabled={recomputing || !puoRicalcolareTutto}
          >
            <RefreshCw className="size-3.5" />
            {t('settings.bulkOperations.recalculate')}
          </Button>
        </SettingsRow>
        <SoloAmministratore visibile={!puoRicalcolareTutto} testo={t('common.adminOnlyCommand')} />

        {lavoroRicalcolo != null && (
          <div className="pt-2">
            <LavoroInCoda jobId={lavoroRicalcolo} label={t('settings.devices.stats.jobLabel')} onDone={ricalcoloFinito} />
          </div>
        )}
        {recomputeMessage && (
          <SettingsFeedback kind="ok">{recomputeMessage}</SettingsFeedback>
        )}
        {recomputeFailed && (
          <SettingsFeedback kind="error">{t('settings.devices.stats.recomputeError')}</SettingsFeedback>
        )}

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

        <SettingsHint>{t('settings.devices.stats.hint')}</SettingsHint>
      </SettingsSection>

      {pluginDevice && <KoreaderPluginDialog device={pluginDevice} onClose={() => setPluginDevice(null)} />}
    </>
  )
}
