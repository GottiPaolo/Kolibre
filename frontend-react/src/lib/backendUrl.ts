import { scegliIlBackend } from './sceltaDelBackend'

// Estratto in un modulo proprio (non dentro api.ts) per evitare un import
// circolare: sia api.ts sia auth.ts hanno bisogno di questo, e auth.ts è
// già importato DA api.ts (per iniettare l'header Authorization).
//
// Dal 01/10/2026 al 15/12/2026 questo modulo importava `currentAuthToken` da
// auth.ts, per mettere la sessione nell'indirizzo delle immagini: il ciclo
// auth → backendUrl → auth se n'e' andato con S5 (passo P3), quando le
// immagini sono passate all'intestazione.
const BACKEND_PORT = import.meta.env.VITE_BACKEND_PORT || '8081'

// Base URL di produzione: il nuovo nginx di frontend-react non fa reverse
// proxy verso il backend (a differenza di quello di frontend/, che lo fa —
// vedi frontend/nginx.conf) — CORS è già aperto (allow_origins="*" +
// allow_credentials=True in backend/app/main.py), quindi il browser chiama
// il backend direttamente. In dev, invece, il proxy di vite.config.ts si
// occupa di '/api' e questa costante resta stringa vuota (relativa),
// stesso principio già usato da frontend/vite.config.js.
//
// **L'indirizzo scritto da chi installa** (piano della sicurezza, Q70):
// `config.js`, accanto a index.html, lo scrive il container del frontend
// all'avvio da `KOLIBRE_BACKEND_URL` (vedi docker/40-kolibre-config.sh).
// Se c'e', il frontend chiama il backend li' (per esempio
// `https://kolibre-backend.casa.example`) quando la pagina e' aperta da un
// nome; da un IP o da localhost no (Q79, sceltaDelBackend.ts). Vuoto, come
// prima: il nome della pagina con la porta del backend.
function indirizzoConfigurato(): string {
  try {
    const valore = (window as unknown as { __KOLIBRE_CONFIG__?: { backendUrl?: unknown } }).__KOLIBRE_CONFIG__?.backendUrl
    return typeof valore === 'string' && /^https?:\/\/[^\s"'<>]+$/.test(valore) ? valore.replace(/\/+$/, '') : ''
  } catch {
    return ''
  }
}

// Quale dei due lo decide `scegliIlBackend` (Q79): da un IP o da localhost
// sempre la stessa macchina con BACKEND_PORT, da un nome l'indirizzo
// configurato. `window.location.hostname` di un IPv6 e' fra quadre
// («[::1]»), ed e' gia' la forma giusta per un indirizzo.
export const baseUrl = import.meta.env.DEV
  ? ''
  : scegliIlBackend(window.location.protocol, window.location.hostname, BACKEND_PORT, indirizzoConfigurato())

// Nessuna credenziale nell'indirizzo (S5, passo P3, 15/12/2026). Fino ad
// allora `withBackendUrl` aggiungeva la sessione in `?token=` alle rotte di
// immagini e file, per gli `<img>` e i link che non possono mandare
// l'intestazione. Ora le immagini le chiede `ImmagineAutenticata` con fetch e
// l'intestazione, e i link prendono un token di 5 minuti al clic
// (`indirizzoPerUnLink`, src/lib/linkConToken.ts).

// L'indirizzo del backend per dirlo a chi legge (il messaggio «il server non
// risponde all'indirizzo ...»): quello vero, anche in sviluppo.
export function indirizzoDelBackend(): string {
  return baseUrl || window.location.origin
}

export function withBackendUrl(path: string): string {
  if (path.startsWith('http')) return path
  return `${baseUrl}${path}`
}
