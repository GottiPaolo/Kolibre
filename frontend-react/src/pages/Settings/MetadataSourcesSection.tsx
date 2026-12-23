// Le fonti dei metadati nelle Impostazioni (piano dei metadati, tappa M2).
//
// **Da zero.** «Cerca metadati» chiede un libro a delle fonti esterne (Open
// Library, Google Books, Wikidata...), una dopo l'altra: prima quelle forti
// nella lingua del libro, poi le altre nell'ordine di questo elenco
// (backend/app/services/metadata_sources.py). Qui si accendono, si spengono
// e si ordinano (`PATCH /api/v1/settings`, sezione `metadata`), e si vede
// come sta ognuna (`GET /api/v1/system/metadata-sources`): una fonte che
// sbaglia di fila va in pausa da sola, una senza chiave e' «non
// configurata». L'amministratore puo' provarla adesso con il suo libro di
// prova.
import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, Loader2 } from 'lucide-react'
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
import { SoloAmministratore } from '@/components/settings/SoloAmministratore'
import { useCambiaImpostazioni } from '@/lib/impostazioniDelServer'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/deviceFormat'
import { useLingua } from '@/lib/i18n'
import type { components } from '@/api/schema'

type Fonte = components['schemas']['MetadataSourceInfo']

const CHIAVE_FONTI = ['metadata-sources'] as const

async function leggiFonti(): Promise<Fonte[]> {
  const { data, error } = await api.GET('/api/v1/system/metadata-sources')
  if (error) throw error
  return data.items
}

/** Il tono della pillola dello stato: verde se va, arancio se no. */
function tonoDelloStato(stato: string): 'ok' | 'warn' | 'neutral' {
  if (stato === 'ok') return 'ok'
  if (stato === 'unknown') return 'neutral'
  return 'warn'
}

export function MetadataSourcesSection() {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data: fonti } = useQuery({ queryKey: CHIAVE_FONTI, queryFn: leggiFonti, staleTime: 30_000 })
  const { cambia, puoCambiare } = useCambiaImpostazioni()
  const [errore, setErrore] = useState(false)
  const [inProva, setInProva] = useState<string | null>(null)

  async function salva(nuove: Fonte[]) {
    setErrore(false)
    // Si mostra subito il nuovo ordine; il server poi dice com'e' rimasto.
    queryClient.setQueryData(CHIAVE_FONTI, nuove)
    try {
      await cambia({ metadata: { sources: nuove.map((f) => ({ key: f.key, enabled: f.enabled })) } })
    } catch {
      setErrore(true)
    }
    void queryClient.invalidateQueries({ queryKey: CHIAVE_FONTI })
  }

  function sposta(idx: number, verso: -1 | 1) {
    if (!fonti) return
    const nuove = [...fonti]
    const [f] = nuove.splice(idx, 1)
    nuove.splice(idx + verso, 0, f)
    void salva(nuove)
  }

  function accendi(idx: number, acceso: boolean) {
    if (!fonti) return
    void salva(fonti.map((f, i) => (i === idx ? { ...f, enabled: acceso } : f)))
  }

  async function prova(key: string) {
    setInProva(key)
    try {
      await api.POST('/api/v1/system/metadata-sources/{key}/check', { params: { path: { key } } })
    } finally {
      setInProva(null)
      void queryClient.invalidateQueries({ queryKey: CHIAVE_FONTI })
    }
  }

  return (
    <SettingsSection label={t('settings.integrations.metadataSources.label')}>
      <SettingsRow
        name={t('settings.integrations.metadataSources.orderName')}
        description={t('settings.integrations.metadataSources.orderDescription')}
        stack
        last
      >
        <SettingsList className="w-full">
          {(fonti ?? []).map((f, idx) => {
            const stato = f.health.state
            return (
              <SettingsListRow key={f.key}>
                <div className="flex min-w-0 flex-col gap-0.5">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <span className="text-[13px] font-medium">{f.name}</span>
                    <SettingsPill tone={tonoDelloStato(f.configured ? stato : 'not_configured')}>
                      {f.configured
                        ? t(`settings.integrations.metadataSources.state.${stato}`)
                        : t('settings.integrations.metadataSources.state.not_configured')}
                    </SettingsPill>
                    {f.level === 'work' && (
                      <SettingsPill>{t('settings.integrations.metadataSources.work')}</SettingsPill>
                    )}
                  </div>
                  {stato === 'paused' && f.health.paused_until && (
                    <span className="text-[11.5px] text-[var(--text-faint)]">
                      {t('settings.integrations.metadataSources.pausedUntil', {
                        when: formatDateTime(f.health.paused_until),
                      })}
                    </span>
                  )}
                  {f.health.last_check_at && (
                    <span className="text-[11.5px] text-[var(--text-faint)]">
                      {t(
                        f.health.last_check_ok
                          ? 'settings.integrations.metadataSources.lastCheckOk'
                          : 'settings.integrations.metadataSources.lastCheckFailed',
                        { when: formatDateTime(f.health.last_check_at) },
                      )}
                    </span>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  {puoCambiare && (
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={inProva !== null || !f.configured}
                      onClick={() => void prova(f.key)}
                    >
                      {inProva === f.key && <Loader2 className="size-3.5 animate-spin" />}
                      {t('settings.integrations.metadataSources.check')}
                    </Button>
                  )}
                  <SettingsToggle
                    label={t('settings.integrations.metadataSources.use', { name: f.name })}
                    checked={f.enabled}
                    disabled={!puoCambiare}
                    onChange={(acceso) => accendi(idx, acceso)}
                  />
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    title={t('settings.libraries.connected.moveUp')}
                    disabled={!puoCambiare || idx === 0}
                    onClick={() => sposta(idx, -1)}
                  >
                    <ChevronUp className="size-3.5" />
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    title={t('settings.libraries.connected.moveDown')}
                    disabled={!puoCambiare || idx === (fonti ?? []).length - 1}
                    onClick={() => sposta(idx, 1)}
                  >
                    <ChevronDown className="size-3.5" />
                  </Button>
                </div>
              </SettingsListRow>
            )
          })}
        </SettingsList>
      </SettingsRow>

      <SoloAmministratore visibile={!puoCambiare} />

      {errore && (
        <SettingsFeedback kind="error">{t('settings.integrations.metadataSources.saveError')}</SettingsFeedback>
      )}

      <SettingsHint>{t('settings.integrations.metadataSources.hint')}</SettingsHint>
    </SettingsSection>
  )
}
