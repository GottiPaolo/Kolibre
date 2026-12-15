// Download plugin desktop/device (Fase 8, parte 2 — tab Dispositivi e
// Integrazioni) — porting da frontend/src/App.vue (downloadMockPlugin/
// confirmDownloadPlugin, downloadCalibrePlugin/confirmDownloadCalibrePlugin,
// downloadObsidianPlugin/confirmDownloadObsidianPlugin, guessPluginServerUrl/
// guessFrontendPort/triggerBlobDownload, righe ~6369-6501). Dalla tappa 3
// del piano API (parte 3a) passa da v1: le due porte da
// `GET /api/v1/system/public-endpoints` (backend/app/api/system_v1.py), gli
// zip da `GET /api/v1/plugins/{calibre,obsidian,koreader}/package`
// (backend/app/api/plugins_v1.py, che chiama le stesse funzioni di prima).
//
// Le tre zip sono servite come FileResponse binaria: openapi-fetch tenterebbe
// di fare JSON.parse del corpo, quindi qui si usa un fetch grezzo verso
// withBackendUrl(...) — stesso schema già usato da bookActions.ts::
// convertBookFormat per lo stesso motivo.
import { authHeaders } from './auth'
import { withBackendUrl } from './backendUrl'
import { t } from './i18n'

// Le due porte pubbliche, chieste una volta sola: prima erano due rotte
// (`server-port`, `frontend-port`), in v1 sono una (`public-endpoints`), e le
// porte arrivano come testo (vengono da variabili d'ambiente).
type IndirizziPubblici = { api: number | null; web: number | null; apiBase: string | null }
let portePubbliche: Promise<IndirizziPubblici> | null = null

function porta(valore: unknown): number | null {
  const n = Number(valore)
  return Number.isInteger(n) && n > 0 ? n : null
}

function chiediLePorte(): Promise<IndirizziPubblici> {
  if (!portePubbliche) {
    portePubbliche = (async () => {
      try {
        const res = await fetch(withBackendUrl('/api/v1/system/public-endpoints'))
        if (!res.ok) return { api: null, web: null, apiBase: null }
        const data = (await res.json()) as { api_port?: unknown; web_port?: unknown; api_base_url?: unknown }
        const apiBase = typeof data.api_base_url === 'string' && /^https?:\/\//.test(data.api_base_url)
          ? data.api_base_url.replace(/\/+$/, '')
          : null
        return { api: porta(data.api_port), web: porta(data.web_port), apiBase }
      } catch {
        return { api: null, web: null, apiBase: null }
      }
    })()
  }
  return portePubbliche
}

// Indirizzo LAN-raggiungibile del backend da suggerire all'utente prima del
// download: BACKEND_URL/baseUrl nel browser è spesso "localhost", che un
// KOReader/Calibre/Obsidian su un'altra macchina non può raggiungere — vedi
// config.PUBLIC_BACKEND_PORT lato server.
export async function guessBackendPort(): Promise<number> {
  return (await chiediLePorte()).api ?? 8081
}

// L'indirizzo del backend per Calibre e Obsidian: quello che il backend dice
// di se' (`api_base_url`: `PUBLIC_API_URL` se c'e', il backend dietro un
// proxy col suo nome), altrimenti il nome della pagina con la porta del
// backend.
export async function guessPluginServerUrl(): Promise<string> {
  const { apiBase } = await chiediLePorte()
  if (apiBase) return apiBase
  const port = await guessBackendPort()
  return `${window.location.protocol}//${window.location.hostname}:${port}`
}

// L'indirizzo per un lettore KOReader: SEMPRE http, sul nome della pagina e
// la porta del backend. Il plugin KOReader parla solo http finche' non arriva
// la 1.2.0 (piano della sicurezza, S4): un indirizzo https, anche giusto,
// oggi non lo raggiungerebbe.
export async function guessReaderServerUrl(): Promise<string> {
  const port = await guessBackendPort()
  return `http://${window.location.hostname}:${port}`
}

export async function guessFrontendPort(): Promise<number> {
  return (await chiediLePorte()).web ?? 8080
}

async function downloadBlob(url: string, filename: string, withAuth: boolean): Promise<void> {
  const res = await fetch(url, withAuth ? { headers: await authHeaders() } : undefined)
  if (!res.ok) throw new Error(t('settings.plugins.httpError', { status: res.status }))
  const blob = await res.blob()
  const objectUrl = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = objectUrl
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  setTimeout(() => URL.revokeObjectURL(objectUrl), 2000)
}

// device_id + server_url pre-configurano gconfig.lua col device_token —
// niente altro da scaricare/impostare a mano su KOReader. Dal 20/11/2026 il
// server conserva solo l'impronta del token, quindi questo download ne
// FABBRICA uno nuovo (rotazione): il token vecchio del dispositivo smette di
// valere, e torna tutto a posto installando lo zip appena scaricato.
// L'endpoint
// richiede un utente autenticato (proprietario del dispositivo): a
// differenza del Vue esistente (che non poteva allegare un header e passava
// ?token= in query), qui il download passa per fetch(), quindi l'header
// Authorization funziona normalmente.
export async function downloadKoreaderPlugin(deviceId: number, serverUrl: string): Promise<void> {
  const params = new URLSearchParams({ device_id: String(deviceId), server_url: serverUrl })
  await downloadBlob(withBackendUrl(`/api/v1/plugins/koreader/package?${params.toString()}`), 'kolibre.koplugin.zip', true)
}

// server_url/frontend_url/username sono opzionali: quando presenti il
// backend li scrive in kolibre_preconfig.json dentro lo zip, così il plugin
// Calibre si autoconfigura al primo avvio (login già effettuato). Il token
// dentro lo zip lo crea il server (un token d'applicazione nuovo, «Calibre
// (scaricato il ...)»): dal passo P4 di S5 la sessione del browser non va
// più né nell'indirizzo né nello zip. La richiesta si autentica con
// l'intestazione, come ogni fetch.
// Calibre parla solo col backend, con un indirizzo intero (Q71): niente piu'
// host e due porte. L'indirizzo del frontend, per «Naviga su Kolibre», il
// plugin lo chiede al backend (`public-endpoints`).
export async function downloadCalibrePlugin(serverUrl: string, username: string): Promise<void> {
  const params = new URLSearchParams({ server_url: serverUrl, username })
  await downloadBlob(withBackendUrl(`/api/v1/plugins/calibre/package?${params.toString()}`), 'kolibre_sync.zip', true)
}

// Stessa logica del plugin Calibre, ma scrive un data.json reale (Obsidian
// legge le impostazioni plugin da lì) invece di una risorsa indiretta.
export async function downloadObsidianPlugin(serverUrl: string, username: string): Promise<void> {
  const params = new URLSearchParams({ server_url: serverUrl, username })
  await downloadBlob(withBackendUrl(`/api/v1/plugins/obsidian/package?${params.toString()}`), 'kolibre-highlights.zip', true)
}

// Username dell'utente loggato, per precompilare il campo nei plugin
// scaricati — nessun hook condiviso lo espone ancora (queries.ts non va
// toccato, la tab Profilo è di competenza dell'altro agente in parallelo),
// quindi qui è una chiamata diretta e "usa e getta", non un hook react-query.
export async function fetchCurrentUsername(): Promise<string> {
  try {
    const res = await fetch(withBackendUrl('/api/v1/users/me'), { headers: await authHeaders() })
    if (!res.ok) return ''
    const data = (await res.json()) as { username?: string }
    return typeof data.username === 'string' ? data.username : ''
  } catch {
    return ''
  }
}
