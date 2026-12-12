// Le versioni dei plugin di Obsidian e di Calibre, token per token.
//
// **Da zero: che cosa sono, e perché la versione conta.** Il plugin di
// Obsidian e quello di Calibre girano sul computer di chi li usa e parlano
// con Kolibre attraverso un token d'applicazione. Ognuno ha la versione che
// si è installato, che può essere più vecchia di quella che il server
// distribuisce: non si rompe, ma non sa fare le cose arrivate dopo. Da
// Obsidian 1.7.1 e Calibre 2.5.1 ogni richiesta del plugin dichiara la sua
// versione (`X-Kolibre-Plugin`), il server la scrive sul token, e questa
// pagina la mostra — come la scheda di un dispositivo mostra la versione del
// plugin KOReader (`pages/Devices/VersionePlugin.tsx`).
//
// Lo stato («da aggiornare» solo se PIÙ VECCHIA, non se diversa) lo decide
// il server (`GET /api/v1/plugins/versions`, backend/app/api/plugins_v1.py):
// qui si mostra e basta, così il confronto vive in un posto solo.
import { useQuery } from '@tanstack/react-query'
import { Puzzle, RefreshCw } from 'lucide-react'
import { api } from '@/lib/api'
import { useLingua } from '@/lib/i18n'
import { SettingsPill } from '@/components/settings/SettingsPrimitives'
import type { components } from '@/api/schema'

type Versioni = components['schemas']['PluginVersions']
type TokenDiUnPlugin = components['schemas']['PluginToken']
export type PluginDesktop = 'obsidian' | 'calibre'

export function useVersioniDeiPluginDesktop() {
  return useQuery({
    queryKey: ['versioni-plugin-desktop'],
    queryFn: async (): Promise<Versioni> => {
      const { data, error } = await api.GET('/api/v1/plugins/versions')
      if (error) throw error
      return data
    },
  })
}

/** Una riga: il nome del token e la sua versione, nel colore del suo stato. */
function RigaDelToken({ token, ultima }: { token: TokenDiUnPlugin; ultima: string | null }) {
  const { t } = useLingua()
  const indietro = token.status === 'outdated'
  return (
    <li className="flex items-center justify-between gap-3 py-1">
      <span className="min-w-0 truncate text-foreground">{token.name}</span>
      {token.status === 'unknown' || !token.version ? (
        <span title={t('settings.integrations.pluginVersions.unknownTitle')}>
          <SettingsPill>{t('settings.integrations.pluginVersions.unknown')}</SettingsPill>
        </span>
      ) : (
        <SettingsPill tone={indietro ? 'warn' : 'neutral'}>
          <span className="inline-flex items-center gap-1">
            {indietro ? <RefreshCw className="size-3" /> : <Puzzle className="size-3" />}
            {indietro && ultima ? `v${token.version} → v${ultima}` : `v${token.version}`}
          </span>
        </SettingsPill>
      )}
    </li>
  )
}

/**
 * Sotto la riga di un plugin: il banner «da aggiornare», se almeno un token
 * è indietro, e l'elenco dei token che hanno dichiarato quel plugin.
 */
export function VersioniDelPlugin({ plugin, nome }: { plugin: PluginDesktop; nome: string }) {
  const { t } = useLingua()
  const { data } = useVersioniDeiPluginDesktop()
  const voce = data?.plugins.find((p) => p.plugin === plugin)
  if (!voce) return null

  return (
    <div className="mt-2 flex flex-col gap-1.5">
      {voce.distributed_version && (
        <span>{t('settings.integrations.pluginVersions.latest', { version: voce.distributed_version })}</span>
      )}
      {voce.outdated && (
        <span className="inline-flex items-start gap-1.5 text-[var(--warning)]">
          <RefreshCw className="mt-0.5 size-3.5 shrink-0" />
          {t('settings.integrations.pluginVersions.outdatedBanner', {
            plugin: nome,
            version: voce.distributed_version ?? '',
          })}
        </span>
      )}
      {voce.tokens.length > 0 ? (
        <ul className="flex flex-col">
          {voce.tokens.map((tk) => (
            <RigaDelToken key={tk.id} token={tk} ultima={voce.distributed_version} />
          ))}
        </ul>
      ) : (
        <span>{t('settings.integrations.pluginVersions.noTokens')}</span>
      )}
    </div>
  )
}

/**
 * I token che non hanno mai dichiarato un plugin: di questi non si sa
 * nemmeno se siano di Obsidian o di Calibre, quindi stanno a parte, ognuno
 * con «versione sconosciuta».
 */
export function TokenSenzaVersione() {
  const { data } = useVersioniDeiPluginDesktop()
  const senza = data?.undeclared_tokens ?? []
  if (senza.length === 0) return null
  return (
    <ul className="mt-2 flex flex-col">
      {senza.map((tk) => (
        <RigaDelToken key={tk.id} token={tk} ultima={null} />
      ))}
    </ul>
  )
}

export function useCiSonoTokenSenzaVersione(): boolean {
  const { data } = useVersioniDeiPluginDesktop()
  return (data?.undeclared_tokens.length ?? 0) > 0
}
