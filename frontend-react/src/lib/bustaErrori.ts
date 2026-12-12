// Il testo che il server scrive in un errore, nelle due forme che il sito
// riceve dalla tappa 3 del piano API in poi.
//
//   * Le rotte vecchie (`/api/kolibre/...`, `/api/...`) rispondono come
//     FastAPI: `{"detail": "..."}`.
//   * Le rotte di `/api/v1` (i libri, dalla tappa 3) rispondono con la busta
//     `{"error": {"code", "message", "details"}}` (backend/app/api/v1_common.py).
//
// Qui solo la lettura delle due forme, senza import, cosi' la prova
// `prove/la_busta_degli_errori.ts` carica il file dal sorgente. Che cosa
// dire quando il server non ha scritto niente di utile lo decide
// lib/messaggiErrore.ts.

/** La busta di un errore di v1, o null se il corpo non e' la busta. */
export interface ErroreV1 {
  code: string
  message: string
  details: Record<string, unknown>
}

export function erroreV1(err: unknown): ErroreV1 | null {
  if (!err || typeof err !== 'object' || !('error' in err)) return null
  const e = (err as { error?: unknown }).error
  if (!e || typeof e !== 'object') return null
  const { code, message, details } = e as { code?: unknown; message?: unknown; details?: unknown }
  if (typeof code !== 'string') return null
  return {
    code,
    message: typeof message === 'string' ? message : '',
    details: details && typeof details === 'object' ? (details as Record<string, unknown>) : {},
  }
}

/**
 * I codici di v1 il cui messaggio non e' roba da mostrare a una persona: la
 * validazione (con la rotta vecchia era un `detail` a lista, che il sito
 * non mostrava) e l'errore imprevisto (con la rotta vecchia un testo nudo,
 * che il sito non leggeva). Per questi vale il messaggio di ripiego di chi
 * chiama, come prima.
 */
const CODICI_SENZA_TESTO = new Set(['validation_error', 'internal_error'])

/**
 * Il testo che il server ha scritto per una persona, o null. Della busta di
 * v1 si legge `message`: il rifiuto per permessi
 * (`library_permission_denied`) porta lo stesso testo di prima, gli altri
 * messaggi di v1 sono in inglese.
 */
export function testoDelServer(err: unknown): string | null {
  const v1 = erroreV1(err)
  if (v1) {
    if (CODICI_SENZA_TESTO.has(v1.code)) return null
    return v1.message.trim() ? v1.message : null
  }
  if (err && typeof err === 'object' && 'detail' in err) {
    const d = (err as { detail?: unknown }).detail
    if (typeof d === 'string' && d.trim()) return d
    // Gli errori di validazione di FastAPI hanno un detail a lista: non è
    // roba da mostrare a una persona, e fingere di no sarebbe peggio.
  }
  return null
}
