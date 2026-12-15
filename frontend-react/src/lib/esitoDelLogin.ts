// Che cosa vuol dire una risposta del login (pura: la prova
// `il_server_che_non_risponde.ts` la chiama senza rete).
//   - 200 col token: dentro;
//   - 401: credenziali sbagliate;
//   - 429 con `details.retry_after_seconds`: troppi tentativi (login_guard);
//   - TUTTO IL RESTO non e' Kolibre che risponde: una pagina 404 del proxy,
//     un 502, un 200 che non e' il nostro JSON, la rete che non c'e'. Prima
//     diventava «credenziali non valide», e chi aveva un indirizzo del
//     backend sbagliato cercava l'errore nella password (14/12/2026, il
//     nome del backend che Caddy non conosceva).
export type EsitoDelLogin =
  | { tipo: 'dentro'; token: string }
  | { tipo: 'credenziali' }
  | { tipo: 'attesa'; secondi: number }
  | { tipo: 'irraggiungibile' }

export function esitoDelLogin(stato: number | null, corpo: unknown): EsitoDelLogin {
  const c = (corpo && typeof corpo === 'object' ? corpo : {}) as {
    access_token?: unknown
    error?: { code?: unknown; details?: { retry_after_seconds?: unknown } }
  }
  if (stato === 200 && typeof c.access_token === 'string' && c.access_token) return { tipo: 'dentro', token: c.access_token }
  if (stato === 401 && c.error && typeof c.error.code === 'string') return { tipo: 'credenziali' }
  if (stato === 429 && c.error && c.error.code === 'rate_limited') {
    const attesa = Number(c.error.details?.retry_after_seconds)
    return { tipo: 'attesa', secondi: Number.isFinite(attesa) && attesa > 0 ? attesa : 60 }
  }
  return { tipo: 'irraggiungibile' }
}
