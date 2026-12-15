// Un brano cambiato in tutte due le parti, e la scelta.
//
// **Perché questa cosa esiste.** Il plugin aggiorna un blocco quando la nota
// cambia in Kolibre, e lascia stare quello che l'utente ha scritto. Ma se lo
// stesso brano è cambiato da tutte due le parti — lui ha corretto un refuso
// nel vault, e intanto è arrivata una risincronizzazione dal lettore —
// nessuno dei due programmi può decidere chi ha ragione. Qui si vedono
// affiancati e si dice quale vince; il plugin lo esegue al prossimo giro.
import { ArrowUpRight, Check, Loader2, RotateCcw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useLingua } from '@/lib/i18n'
import type { ConflittoDiAppunti, SceltaDelConflitto } from '@/lib/appuntiActions'
import { ConfrontoDeiDueTesti } from './ConfrontoDeiDueTesti'

export function ConflittoDaDecidere({
  conflitto,
  inCorso,
  onScegli,
}: {
  conflitto: ConflittoDiAppunti
  inCorso: boolean
  onScegli: (scelta: SceltaDelConflitto | null) => void
}) {
  const { t } = useLingua()
  const deciso = conflitto.choice

  return (
    <div className="rounded-md border border-border bg-background p-2.5">
      {/* I due testi affiancati, con le differenze in luce: a sinistra
          l'originale di Kolibre, a destra quella che sta nel tuo vault. */}
      <ConfrontoDeiDueTesti
        inKolibre={conflitto.server_text}
        nelVault={conflitto.vault_text}
        evidenzia={deciso === 'vault' ? 'vault' : deciso === 'server' ? 'kolibre' : null}
      />

      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
        {deciso ? (
          <>
            <span className="inline-flex items-center gap-1 text-[12px] text-muted-foreground">
              <Check className="size-3.5 text-primary" />
              {deciso === 'vault' ? t('appunti.conflitto.decisoMio') : t('appunti.conflitto.decisoKolibre')}
            </span>
            <Button size="sm" variant="ghost" disabled={inCorso} onClick={() => onScegli(null)}>
              {inCorso ? <Loader2 className="size-3.5 animate-spin" /> : <RotateCcw className="size-3.5" />}
              {t('appunti.conflitto.annullaScelta')}
            </Button>
          </>
        ) : (
          <>
            <Button size="sm" variant="outline" disabled={inCorso} onClick={() => onScegli('vault')}>
              {t('appunti.conflitto.tieniIlMio')}
            </Button>
            <Button size="sm" variant="outline" disabled={inCorso} onClick={() => onScegli('server')}>
              {t('appunti.conflitto.prendiKolibre')}
            </Button>
          </>
        )}
        {conflitto.link && (
          <a
            href={conflitto.link}
            className="ml-auto inline-flex items-center gap-1 text-[12px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
          >
            {t('appunti.conflitto.apriInKolibre')}
            <ArrowUpRight className="size-3.5" />
          </a>
        )}
      </div>
    </div>
  )
}
