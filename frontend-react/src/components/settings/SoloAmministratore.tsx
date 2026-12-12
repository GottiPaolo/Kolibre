// La riga che spiega perche' un controllo e' spento: le impostazioni del
// server le cambia solo l'amministratore (il server risponde 403
// `admin_required` a chiunque altro, vedi backend/app/api/settings_v1.py).
//
// Si mostrano lo stesso, disattivate: chi non e' amministratore ha diritto a
// sapere come e' configurato il server su cui legge, e un controllo che
// sparisce non dice a chi chiedere. Senza questa riga, un interruttore
// grigio sembrerebbe un guasto.
//
// Dalla parte 3c vale anche per i comandi riservati (installare un
// dizionario, ricalcolare tutto il server, controllare i conflitti di tutti
// i lettori: lib/comandiRiservati.ts), con un `testo` che parla di comandi
// invece che di impostazioni.
import { useLingua } from '@/lib/i18n'

export function SoloAmministratore({ visibile, testo }: { visibile: boolean; testo?: string }) {
  const { t } = useLingua()
  if (!visibile) return null
  return <p className="pt-2 text-[12px] text-muted-foreground">{testo ?? t('settings.adminOnly')}</p>
}
