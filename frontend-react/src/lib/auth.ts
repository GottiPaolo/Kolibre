// Replica del meccanismo placeholder già in uso in frontend/src/App.vue
// (stessa chiave localStorage AUTH_CREDS_KEY) — con due differenze reali:
// 1. Login silenzioso vero anche in produzione: usare `withBackendUrl(...)`
//    (oggi `/api/v1/auth/token`; fino alla tappa 3 del piano API `/token`)
//    invece di un path relativo. Un path relativo funzionava solo in dev
//    (proxy Vite) — in produzione il nginx di frontend-react non fa reverse
//    proxy verso il backend (vedi backendUrl.ts), quindi un fetch a
//    "/token" colpiva il proprio nginx invece del backend: try_files lo
//    faceva ricadere sull'index.html della SPA (200 OK, corpo HTML), e
//    `res.json()` lanciava un errore di parsing mai catturato — ogni
//    richiesta autenticata falliva silenziosamente, libreria compresa.
// 2. Se non c'è una sessione valida si arriva a una vera schermata di login
//    — vedi AuthGate.tsx — invece di un fallimento invisibile con app vuota.
//
// Cosa si conserva fra un reload e l'altro è cambiato, ed è una scelta di
// sicurezza: PRIMA qui finivano username e password IN CHIARO, più un
// DEFAULT_CREDS con utente e password cablato nel bundle. Due problemi:
// chiunque avesse accesso al codice servito conosceva le credenziali di
// default, e qualunque script che riuscisse a girare in questa origine
// (il caso reale: gli script dentro un EPUB, vedi ReaderPage.tsx) poteva
// leggere la password vera e riusarla ovunque, per sempre.
// ORA si conserva solo il token del browser (S6, `kolibre_web_...`): scade
// dopo 30 giorni senza uso, compare nella pagina dei token e si spegne da li'
// o col logout; non e' riutilizzabile per cambiare la password e non dice
// nulla su quali altre credenziali la persona usi altrove. Fino a S6 era un
// JWT di 7 giorni, che al primo avvio si scambia da se' (`ensureAuthToken`).
import { withBackendUrl } from './backendUrl'
import { t } from './i18n'
import { esitoDelLogin, type EsitoDelLogin } from './esitoDelLogin'
import { avvisoDopoLUscita, daScambiare, esitoDelloScambio } from './sessioneDelBrowser'

// Chiave nuova, non la vecchia 'kolibre_auth_creds': così la password
// salvata dalle versioni precedenti viene abbandonata invece che riletta —
// e la rimuoviamo attivamente al primo avvio, sotto.
const AUTH_TOKEN_KEY = 'kolibre_auth_token'
const LEGACY_CREDS_KEY = 'kolibre_auth_creds'

function readStoredToken(): string | null {
  try {
    // Pulizia una tantum: la password in chiaro di una versione precedente
    // non deve sopravvivere su un browser già usato.
    localStorage.removeItem(LEGACY_CREDS_KEY)
    return localStorage.getItem(AUTH_TOKEN_KEY)
  } catch {
    // localStorage può lanciare (finestra privata, cookie di terze parti
    // bloccati): si resta senza sessione persistente, non si spacca l'app.
    return null
  }
}

function writeStoredToken(token: string | null): void {
  try {
    if (token) localStorage.setItem(AUTH_TOKEN_KEY, token)
    else localStorage.removeItem(AUTH_TOKEN_KEY)
  } catch {
    /* vedi sopra */
  }
}

export function logout(): void {
  writeStoredToken(null)
  authToken = null
}

/**
 * Esce davvero (S6): spegne sul server il token del browser
 * (`DELETE /api/v1/auth/web-session`) e lo toglie dal browser IN OGNI CASO.
 * Vero se il server non ha potuto spegnerlo (rete, 5xx): chi chiama dice
 * che nella pagina dei token il browser potrebbe restare acceso.
 */
export async function esci(): Promise<boolean> {
  const token = authToken ?? readStoredToken()
  let stato: number | 'rete' = 'rete'
  if (token) {
    try {
      const res = await fetch(withBackendUrl('/api/v1/auth/web-session'), {
        method: 'DELETE', headers: { Authorization: `Bearer ${token}` },
      })
      stato = res.status
    } catch {
      stato = 'rete'
    }
  }
  logout()
  return avvisoDopoLUscita(token, stato)
}

// Il passaggio al deploy di S6: il JWT di prima diventa un token del browser,
// una volta per caricamento, senza rientrare. Se non riesce per un motivo
// che non e' 401 (rete, server vecchio), si tiene il JWT e si riprova al
// prossimo avvio: non si butta fuori nessuno (sessioneDelBrowser.ts).
let scambio: Promise<void> | null = null

// **Un tempo massimo per lo scambio** (pm, 15/12/2026): ensureAuthToken lo fa
// aspettare a TUTTE le richieste, e una rete che si pianta (la richiesta non
// fallisce, resta appesa) terrebbe ferma l'app finche' il browser non
// rinuncia, anche minuti. Allo scadere vale come la rete: si tiene il JWT e
// si riprova al prossimo avvio.
const TEMPO_MASSIMO_SCAMBIO_MS = 5000

async function scambiaLaSessioneDiPrima(): Promise<void> {
  const vecchio = authToken
  if (!daScambiare(vecchio)) return
  let stato: number | 'rete' = 'rete'
  let corpo: unknown = null
  try {
    const res = await fetch(withBackendUrl('/api/v1/auth/web-session/from-session'), {
      method: 'POST', headers: { Authorization: `Bearer ${vecchio}` },
      signal: AbortSignal.timeout(TEMPO_MASSIMO_SCAMBIO_MS),
    })
    stato = res.status
    corpo = await res.json().catch(() => null)
  } catch {
    stato = 'rete'
  }
  const esito = esitoDelloScambio(stato, corpo)
  // Solo se nel frattempo nessuno ha cambiato il token (un login, un logout).
  if (esito.tipo === 'nuovo' && authToken === vecchio) {
    authToken = esito.token
    writeStoredToken(authToken)
  }
}

let authToken: string | null = null
let pendingLogin: Promise<string | null> | null = null

// Usata sia dal login silenzioso sia da un submit esplicito di AuthGate —
// stessa chiamata, `withBackendUrl` la rende corretta in dev e produzione.
// Aggiorna anche il token in memoria: senza, un login manuale riuscito da
// AuthGate lasciava `authToken` a null, e la primissima richiesta reale
// dell'app rifaceva da capo un secondo login silenzioso ridondante.
export async function login(username: string, password: string): Promise<string | null> {
  return (await loginConEsito(username, password)).token
}

// Il login con il perché di un rifiuto: `attesaSecondi` c'è quando il server
// risponde 429 (troppi tentativi sbagliati: backend/app/services/
// login_guard.py), e dice fra quanto riprovare. Si legge dal corpo
// (`details.retry_after_seconds`) e non dall'intestazione `Retry-After`:
// il backend sta su un'altra origine, e il CORS quell'intestazione non la
// lascia leggere.
// Il login con il perche' di un rifiuto. `attesaSecondi` c'e' per un 429
// (si legge dal corpo e non da `Retry-After`, che da un'altra origine non
// sempre si legge); `irraggiungibile` quando a rispondere non e' Kolibre.
export async function loginConEsito(
  username: string,
  password: string,
): Promise<{ token: string | null; attesaSecondi?: number; irraggiungibile?: boolean }> {
  const body = new URLSearchParams({ username, password })
  let esito: EsitoDelLogin
  try {
    // `POST /api/v1/auth/web-session` (S6): lo stesso form del login e le
    // stesse chiavi, ma il token e' quello del browser (`kolibre_web_...`),
    // non un JWT (backend/app/api/auth_v1.py).
    const res = await fetch(withBackendUrl('/api/v1/auth/web-session'), { method: 'POST', body })
    esito = esitoDelLogin(res.status, await res.json().catch(() => null))
  } catch {
    // Rete irraggiungibile: mai un'eccezione che spacca ogni richiesta a valle.
    esito = { tipo: 'irraggiungibile' }
  }
  if (esito.tipo === 'dentro') {
    authToken = esito.token
    writeStoredToken(authToken)
    return { token: authToken }
  }
  if (esito.tipo === 'attesa') return { token: null, attesaSecondi: esito.secondi }
  if (esito.tipo === 'irraggiungibile') return { token: null, irraggiungibile: true }
  return { token: null }
}

// Risponde Kolibre, all'indirizzo del backend? `GET /api/v1/system/version`
// (pubblica) deve dare il nostro JSON, con `api` intero: una pagina del
// proxy, anche con 200, non conta.
export async function kolibreRisponde(): Promise<boolean> {
  try {
    const res = await fetch(withBackendUrl('/api/v1/system/version'), { cache: 'no-store' })
    if (!res.ok) return false
    const corpo = (await res.json().catch(() => null)) as { api?: unknown } | null
    return !!corpo && Number.isInteger(corpo.api)
  } catch {
    return false
  }
}

// Token dalla memoria, altrimenti da localStorage. Non c'è più un "login
// silenzioso" che rigioca le credenziali salvate: se il token manca o è
// scaduto si passa dalla schermata di accesso, una volta a settimana.
// `pendingLogin` resta per il caso in cui più richieste partano insieme
// mentre un login esplicito è in volo.
export async function ensureAuthToken(): Promise<string | null> {
  if (authToken) return authToken
  if (pendingLogin) {
    authToken = await pendingLogin
    return authToken
  }
  authToken = readStoredToken()
  if (daScambiare(authToken)) {
    scambio ??= scambiaLaSessioneDiPrima()
    await scambio
  }
  return authToken
}

// L'avviso dopo un logout che il server non ha potuto registrare: la pagina
// si ricarica, quindi passa da sessionStorage (che sopravvive al
// ricaricamento) e lo legge AuthGate sulla schermata d'accesso, una volta.
const AVVISO_USCITA_KEY = 'kolibre_avviso_uscita'

export function ricordaAvvisoDiUscita(): void {
  try {
    sessionStorage.setItem(AVVISO_USCITA_KEY, '1')
  } catch {
    /* come localStorage: senza, niente avviso */
  }
}

export function prendiAvvisoDiUscita(): boolean {
  try {
    const c = sessionStorage.getItem(AVVISO_USCITA_KEY) === '1'
    sessionStorage.removeItem(AVVISO_USCITA_KEY)
    return c
  } catch {
    return false
  }
}

/** Il token in uso e' quello del browser (S6)? */
export function sessioneDelBrowser(): boolean {
  return !!authToken && !daScambiare(authToken)
}

// Scarta il token OVUNQUE, memoria e localStorage. Chiamata dal middleware
// su 401: tenere quello salvato significherebbe rileggere allo giro dopo lo
// stesso token scaduto che ha appena prodotto il 401 — un ciclo infinito in
// cui AuthGate non mostra mai la schermata di accesso, perché
// ensureAuthToken continuerebbe a restituire qualcosa.
export function clearAuthToken(): void {
  authToken = null
  writeStoredToken(null)
  for (const avvisa of chiAscoltaLaScadenza) avvisa()
}

// Chi vuole sapere che la sessione è finita: AuthGate, che torna alla
// schermata di accesso. Senza, una sessione scaduta ad app aperta lasciava
// AuthGate su «authenticated» con il token ormai scartato: ogni richiesta
// partiva senza Authorization e prendeva 401, e nessuno chiedeva di
// rientrare (26/11/2026).
const chiAscoltaLaScadenza = new Set<() => void>()

export function onSessionExpired(avvisa: () => void): () => void {
  chiAscoltaLaScadenza.add(avvisa)
  return () => {
    chiAscoltaLaScadenza.delete(avvisa)
  }
}

// Token già in memoria, senza await. Serve a costruire gli URL passati a
// window.open: un `await` prima di window.open fa scattare il blocco popup
// di Safari/Firefox, che considera "iniziata dall'utente" solo una finestra
// aperta nello stesso tick del click. A quel punto l'app ha per forza già
// fatto login (non si arriva a un pulsante "Scarica" senza aver caricato la
// libreria), quindi il token c'è: null significa sessione scaduta, e il
// download risponderà 401 come qualunque altra richiesta.
export function currentAuthToken(): string | null {
  return authToken
}

export async function authHeaders(): Promise<Record<string, string>> {
  const token = await ensureAuthToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

// «Troppi tentativi, riprova fra N minuti»: il messaggio di un 429 del login
// o del cambio password, coi minuti arrotondati per eccesso.
export function troppiTentativi(secondi: number): string {
  const minuti = Math.max(1, Math.ceil(secondi / 60))
  return minuti === 1 ? t('common.auth.rateLimitedOne') : t('common.auth.rateLimited', { n: minuti })
}
