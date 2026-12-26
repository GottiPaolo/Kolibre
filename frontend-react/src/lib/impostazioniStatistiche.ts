// Le impostazioni «Statistiche» della persona (fase di analisi, tappa A1).
//
// Che cosa le pagine delle statistiche contano: sotto quale velocità una
// riga di lettura non è lettura (il lettore acceso e posato), sopra quale è
// pagine scorse, quali lettori non contano, se conta il lettore web, e se
// la pagina di un libro si apre solo per i libri letti. Stanno sul server,
// nelle preferenze della persona (`statistics` di
// /api/v1/users/me/preferences): due client che contassero con soglie
// diverse darebbero due tempi di lettura diversi.
//
// Non cambiano i dati raccolti: le righe fuori soglia restano, i conti le
// saltano.
//
// La parte pura (i conti sulle soglie, quali fonti mostrare) non importa
// niente: la prova `prove/le_impostazioni_delle_statistiche.ts` la esegue
// con node.

export type PaginaDelLibro = 'finished' | 'all'

export interface ImpostazioniStatistiche {
  /** Caratteri all'ora: sotto, la riga non conta. */
  minSpeed: number
  /** Caratteri all'ora: sopra, la riga non conta. */
  maxSpeed: number
  /** Gli id delle fonti `device` che non contano. */
  excludedSources: number[]
  /** Il lettore web conta, per tutti i browser insieme. */
  webReaderCounts: boolean
  bookPage: PaginaDelLibro
}

/** Lo stesso tetto del server (services/preferenze_utente.py, VELOCITA_TETTO). */
export const VELOCITA_TETTO = 1_000_000

/** Una fonte delle righe, come la dà GET /api/v1/readings/sources. */
export interface FonteDiLettura {
  id: number
  type: string
  name: string | null
  deleted_at: string | null
  last_sent_at: string | null
}

export function daServer(s: {
  min_speed: number
  max_speed: number
  excluded_sources: number[]
  web_reader_counts: boolean
  book_page: PaginaDelLibro
}): ImpostazioniStatistiche {
  return {
    minSpeed: s.min_speed,
    maxSpeed: s.max_speed,
    excludedSources: [...s.excluded_sources],
    webReaderCounts: s.web_reader_counts,
    bookPage: s.book_page,
  }
}

/** Le chiavi di v1 per le sole impostazioni cambiate. */
export function versoServer(cambi: Partial<ImpostazioniStatistiche>) {
  const body: Record<string, unknown> = {}
  if (cambi.minSpeed !== undefined) body.min_speed = cambi.minSpeed
  if (cambi.maxSpeed !== undefined) body.max_speed = cambi.maxSpeed
  if (cambi.excludedSources !== undefined) body.excluded_sources = cambi.excludedSources
  if (cambi.webReaderCounts !== undefined) body.web_reader_counts = cambi.webReaderCounts
  if (cambi.bookPage !== undefined) body.book_page = cambi.bookPage
  return body
}

/** Il separatore dei decimali: la virgola in italiano, il punto in inglese. */
export type Decimale = ',' | '.'

/**
 * Una velocità in migliaia per il campo, esatta: 6000 → "6", 6500 → "6,5"
 * in italiano, 6050 → "6.05" in inglese. Esatta perché il campo, riletto,
 * deve ridare il numero salvato: arrotondato, il bottone «Salva» si
 * accenderebbe da solo per un valore che nessuno ha cambiato.
 */
export function inMigliaia(caratteriAllOra: number, decimale: Decimale = '.'): string {
  return String(caratteriAllOra / 1000).replace('.', decimale)
}

/**
 * Il testo di un campo, in migliaia di caratteri all'ora, come numero di
 * caratteri all'ora; `null` se non è un numero da salvare. Il campo tiene
 * quello che si scrive: questa funzione decide solo se si può salvare.
 *
 * **Solo il separatore della lingua.** In inglese «1,000» è mille, in
 * italiano «6,5» è sei e mezzo: accettare tutti e due vorrebbe dire leggere
 * mille come uno, in una delle due lingue. L'altro separatore si rifiuta, e
 * il messaggio lo dice.
 */
export function daMigliaia(testo: string, decimale: Decimale = '.'): number | null {
  const pulito = testo.trim()
  const forma = decimale === ',' ? /^\d+(,\d+)?$/ : /^\d+(\.\d+)?$/
  if (!forma.test(pulito)) return null
  const n = Math.round(Number(pulito.replace(',', '.')) * 1000)
  if (!Number.isFinite(n) || n < 0 || n > VELOCITA_TETTO) return null
  return n
}

export type ProblemaDelleSoglie = 'min_not_a_number' | 'max_not_a_number' | 'min_not_below_max' | null

export function controllaSoglie(minimo: string, massimo: string, decimale: Decimale = '.'): ProblemaDelleSoglie {
  const lo = daMigliaia(minimo, decimale)
  const hi = daMigliaia(massimo, decimale)
  if (lo === null) return 'min_not_a_number'
  if (hi === null) return 'max_not_a_number'
  if (lo >= hi) return 'min_not_below_max'
  return null
}

/**
 * Le fonti da mostrare: i lettori uno per uno (vivi prima, poi gli
 * eliminati, ciascun gruppo per nome), e i browser contati insieme, perché
 * il lettore web si accende e si spegne per tutti.
 */
export function lettoriDaMostrare(fonti: FonteDiLettura[]): { lettori: FonteDiLettura[]; browser: number } {
  const lettori = fonti
    .filter((f) => f.type === 'device')
    .sort((a, b) => {
      const ea = a.deleted_at ? 1 : 0
      const eb = b.deleted_at ? 1 : 0
      if (ea !== eb) return ea - eb
      return (a.name ?? '').localeCompare(b.name ?? '') || a.id - b.id
    })
  return { lettori, browser: fonti.filter((f) => f.type === 'web').length }
}

/** L'elenco degli esclusi dopo aver acceso o spento un lettore. */
export function conLettore(esclusi: number[], id: number, conta: boolean): number[] {
  const senza = esclusi.filter((x) => x !== id)
  return (conta ? senza : [...senza, id]).sort((a, b) => a - b)
}
