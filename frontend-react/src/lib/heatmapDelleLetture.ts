// La heatmap dell'anno (statistiche, porting P3, 25/12/2026): un quadretto per
// giorno, piu' scuro quanto piu' si e' letto.
//
// Da zero: nella pagina vecchia la heatmap leggeva la linea del tempo delle
// sessioni (GET /stats/timeline). Qui la stessa resa, dalle righe di lettura
// che contano (righeCheContano: i lettori esclusi, il lettore web, le
// soglie), con le regole delle altre pagine:
//   * gli ultimi `giorni` giorni (365), oggi compreso; il giorno finisce alle
//     4 del mattino (giornoDiLettura);
//   * i minuti di un giorno sono secondiDellaRiga / 60 (le note dei formati
//     vecchi non aggiungono tempo);
//   * il livello 0-4 e' la stessa scala della pagina vecchia: 0 senza
//     letture, poi 1-4 per quarti del giorno piu' letto della finestra.
//
// Niente qui importa dal resto del frontend: la prova
// `prove/la_heatmap_delle_letture.ts` lo esegue con node.

import { giornoDiLettura, secondiDellaRiga, type RigaDiLettura } from './statisticheDelLibro.ts'

export interface HeatmapDay {
  date: string
  minutes: number
  value: 0 | 1 | 2 | 3 | 4
}

function due(n: number): string {
  return String(n).padStart(2, '0')
}

export function heatmapDelleLetture(contate: RigaDiLettura[], giorni = 365, adesso: Date = new Date()): HeatmapDay[] {
  const [a, m, g] = giornoDiLettura(adesso).split('-').map(Number)
  const chiavi = Array.from({ length: giorni }, (_, i) => {
    const d = new Date(a, m - 1, g - (giorni - 1) + i, 12)
    return `${d.getFullYear()}-${due(d.getMonth() + 1)}-${due(d.getDate())}`
  })
  const dentro = new Set(chiavi)
  const secondi = new Map<string, number>()
  for (const r of contate) {
    const giorno = giornoDiLettura(new Date(r.at))
    if (!dentro.has(giorno)) continue
    secondi.set(giorno, (secondi.get(giorno) ?? 0) + secondiDellaRiga(r))
  }
  const massimo = Math.max(1, ...secondi.values())
  return chiavi.map((date) => {
    const s = secondi.get(date) ?? 0
    const quota = s / massimo
    const value = (s === 0 ? 0 : quota > 0.75 ? 4 : quota > 0.5 ? 3 : quota > 0.25 ? 2 : 1) as HeatmapDay['value']
    return { date, minutes: Math.round(s / 60), value }
  })
}
