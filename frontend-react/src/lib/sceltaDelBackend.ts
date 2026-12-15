// Dove il frontend chiama il backend (Q79, decisione del 14/12/2026). Pura:
// la prova `il_server_che_non_risponde.ts` la chiama senza browser.
//
// **La regola, fissa e senza tentativi:**
//   - pagina aperta da un indirizzo IP (v4 o v6) o da localhost: lo stesso
//     host con la porta del backend (BACKEND_PORT), come prima della 2.0;
//   - pagina aperta da un nome: l'indirizzo scritto da chi installa
//     (`PUBLIC_API_URL`, che arriva in config.js), se c'e'; se no, come
//     sopra.
//
// **Perche'.** Il 14/12/2026 `PUBLIC_API_URL` puntava a un nome che il
// proxy non conosceva ancora, e il frontend, che lo usava da qualunque
// indirizzo, non entrava piu' nemmeno da `http://192.168.1.10:5566`. Con la
// regola, l'accesso per IP da casa resta sempre una porta d'uscita, e un
// errore di configurazione resta visibile dal nome (il messaggio di
// AuthGate). Niente ripiego automatico «prova l'uno, poi l'altro»: lo
// nasconderebbe, e farebbe parlare lo stesso frontend con indirizzi diversi
// a seconda del momento.
export function eUnIndirizzoLocale(host: string): boolean {
  const h = host.toLowerCase().replace(/^\[|\]$/g, '')
  if (h === 'localhost' || h.endsWith('.localhost')) return true
  if (/^\d{1,3}(\.\d{1,3}){3}$/.test(h)) return true
  return h.includes(':') // IPv6: un nome non ha mai «:»
}

export function scegliIlBackend(protocollo: string, host: string, porta: string, configurato: string): string {
  const diQuestaMacchina = `${protocollo}//${host}:${porta}`
  if (eUnIndirizzoLocale(host)) return diQuestaMacchina
  return configurato || diQuestaMacchina
}
