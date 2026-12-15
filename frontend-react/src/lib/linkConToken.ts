// I link che il browser apre da se' (un download in una scheda): l'unico
// posto dove la credenziale va ancora nell'indirizzo (S5, passo P3).
//
// **Da zero.** «Scarica» di un libro, il file in sala d'attesa, lo zip dei
// backup di un lettore: li apre il browser, che a un link non puo' mettere
// l'intestazione `Authorization`. Il token va quindi in `?token=`, ma non e'
// la sessione: e' un token per i link, chiesto al clic
// (`POST /api/v1/auth/media-token`), che vale 5 minuti e apre solo le rotte
// dei download (`auth.MEDIA_ROUTES` nel backend). Il controllo avviene
// all'inizio della richiesta: un file grande non si interrompe se il token
// scade mentre arriva. Un link aperto troppo tardi risponde 401, col
// messaggio che dice di ripartire da Kolibre.
import { api } from './api'
import { withBackendUrl } from './backendUrl'
import { t } from './i18n'
import { messaggioErrore } from './messaggiErrore'
import { scaricaIndirizzo } from './scarica'
import { toast } from './toast'

/**
 * Il token del link non e' arrivato (la sessione e' scaduta, il server non
 * risponde). Il link NON si apre: aperto senza token, il server risponderebbe
 * 401 in JSON, che non e' un allegato, e la scheda andrebbe sulla pagina
 * d'errore lasciando Kolibre (pm, 15/12/2026).
 */
export class LinkSenzaToken extends Error {
  constructor() {
    super('link token not granted')
    this.name = 'LinkSenzaToken'
  }
}

/** L'indirizzo completo col token aggiunto (puro: per le prove). */
export function conToken(indirizzo: string, token: string | null | undefined): string {
  if (!token) return indirizzo
  return `${indirizzo}${indirizzo.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}`
}

/** Un token per i link, appena chiesto; null se non si e' potuto avere. */
export async function tokenPerILink(): Promise<string | null> {
  const { data } = await api.POST('/api/v1/auth/media-token', {})
  return data?.media_token ?? null
}

/** L'indirizzo di un download del backend, col suo token di 5 minuti.
 *  Senza token lancia `LinkSenzaToken`: il link non si apre. */
export async function indirizzoPerUnLink(percorso: string): Promise<string> {
  let token: string | null = null
  try {
    token = await tokenPerILink()
  } catch {
    token = null
  }
  if (!token) throw new LinkSenzaToken()
  return conToken(withBackendUrl(percorso), token)
}

/** Apre un download preparato al momento; se il link non si puo' avere, non
 *  apre niente e lo dice. Vero se e' partito. */
export async function apriLink(prepara: () => Promise<string>): Promise<boolean> {
  try {
    scaricaIndirizzo(await prepara())
    return true
  } catch (err) {
    // Il token negato ha la sua frase; un altro guasto dice il suo motivo
    // (prove/il_rifiuto_dice_il_motivo.py).
    toast.error(err instanceof LinkSenzaToken
      ? t('common.download.linkFailed')
      : messaggioErrore(err, t('common.download.linkFailed')))
    return false
  }
}
