// Le regole della sessione del browser (S6, Q73 B), senza rete e senza DOM:
// le usano auth.ts, ProfileTab e la pagina dei token, e le prove le eseguono
// da sole (prove/la_sessione_del_browser.ts).
//
// **Da zero.** Dalla S6 il frontend entra con un token suo (`kolibre_web_...`),
// che scade dopo 30 giorni senza uso e compare nella pagina dei token. Chi ha
// ancora nel browser il JWT di prima (7 giorni) lo scambia da se' al primo
// avvio, senza rientrare.

export const WEB_TOKEN_PREFIX = 'kolibre_web_'
const APP_TOKEN_PREFIX = 'kolibre_app_'

/** Un token da scambiare: c'e', e non e' gia' un token del browser (ne' un
 *  token d'applicazione, che il server rifiuterebbe). */
export function daScambiare(token: string | null | undefined): boolean {
  return !!token && !token.startsWith(WEB_TOKEN_PREFIX) && !token.startsWith(APP_TOKEN_PREFIX)
}

/**
 * Che cosa fare dopo lo scambio. Solo un 200 col token nuovo lo sostituisce.
 * Tutto il resto lo tiene, e si riprova al prossimo avvio: un 401 vuol dire
 * che il JWT e' scaduto (lo dira' la prima richiesta vera, che porta alla
 * schermata d'accesso); la rete, un server vecchio senza la rotta (404, 405)
 * o un 5xx non devono buttare fuori nessuno (pm, 15/12/2026).
 */
export function esitoDelloScambio(stato: number | 'rete', corpo: unknown): { tipo: 'nuovo'; token: string } | { tipo: 'tieni' } {
  if (stato === 200 && corpo && typeof corpo === 'object') {
    const token = (corpo as { access_token?: unknown }).access_token
    if (typeof token === 'string' && token.startsWith(WEB_TOKEN_PREFIX)) return { tipo: 'nuovo', token }
  }
  return { tipo: 'tieni' }
}

/**
 * Il logout: il token si toglie dal browser SEMPRE. Se era un token del
 * browser e il server non ha detto di averlo spento (rete, 5xx), si avvisa
 * che nella pagina dei token potrebbe restare acceso. Un 401 vuol dire che
 * era gia' spento o scaduto: niente avviso. Un JWT di prima non sta nella
 * pagina dei token: niente avviso nemmeno li'.
 */
export function avvisoDopoLUscita(token: string | null | undefined, stato: number | 'rete'): boolean {
  if (!token || !token.startsWith(WEB_TOKEN_PREFIX)) return false
  return !(stato === 200 || stato === 401)
}

/** Spegnere una riga della pagina dei token: il browser in uso chiede la
 *  conferma che dice che si esce; gli altri si spengono senza uscire. */
export function revocaDi(riga: { type?: string; current?: boolean }): 'esci' | 'spegni' {
  return riga.type === 'web' && riga.current ? 'esci' : 'spegni'
}
