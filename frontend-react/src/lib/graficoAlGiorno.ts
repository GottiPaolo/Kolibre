// Il grafico delle letture al giorno (statistiche, porting P1, 25/12/2026).
//
// Da zero: nella pagina vecchia c'erano tre istogrammi coi libri impilati (una
// settimana, le ultime dieci settimane, un anno per mese), dalle sessioni.
// La scelta del 25/12 e' un grafico solo, con la scelta del periodo dentro. Qui i
// conti, dalle righe di lettura che contano (righeCheContano: i lettori
// esclusi, il lettore web, le soglie), con le regole delle altre pagine.
//
// Le regole:
//   * **Le finestre.** `settimana`: i sette giorni da lunedì a domenica della
//     settimana di oggi; `mese`: gli ultimi 30 giorni, oggi compreso; `anno`:
//     gli ultimi 12 mesi, questo compreso, una barra per mese (365 barre non
//     si leggono: domanda 1 (a), 25/12). `spostamento` va indietro di una
//     finestra intera per volta (-1, -2, ...); 0 e' quella di oggi.
//   * **Il giorno** finisce alle 4 del mattino (giornoDiLettura).
//   * **La misura.** `tempo` in minuti (secondiDellaRiga: il tempo delle
//     note dei formati vecchi e' gia' nella pagina) o `caratteri`
//     (caratteriDellaRiga: le note non ne danno).
//   * **I libri.** Un colore per ciascuno degli 8 libri con piu' TEMPO nella
//     finestra, gli altri (e le righe senza libro) in «Altro». L'ordine si
//     prende sempre dal tempo, cosi' cambiando misura i colori non cambiano
//     libro.
//   * **Una barra dice solo i suoi libri.** Un libro che in quella barra non
//     ha niente vale null, non 0: il BarChart lascia fuori dal riquadro del
//     mouse le serie a null (richiesta del 25/12).
//
// Niente qui importa dal resto del frontend: la prova
// `prove/il_grafico_al_giorno.ts` lo esegue con node.

import {
  caratteriDellaRiga,
  giornoDellaSettimana,
  giornoDiLettura,
  secondiDellaRiga,
  type RigaDiLettura,
} from './statisticheDelLibro.ts'

export type FinestraDelGrafico = 'settimana' | 'mese' | 'anno'
export type MisuraDelGrafico = 'tempo' | 'caratteri'

/** Quanti libri hanno un colore loro; gli altri vanno in «Altro». */
export const LIBRI_COL_COLORE = 8

export interface SerieDelGrafico {
  /** L'id del libro, o null per «Altro». */
  book_id: number | null
  /** Un valore per barra: minuti o caratteri, null se il libro li' non c'e'. */
  dati: (number | null)[]
}

export interface GraficoAlGiorno {
  finestra: FinestraDelGrafico
  /** Le chiavi delle barre: `AAAA-MM-GG` per i giorni, `AAAA-MM` per i mesi. */
  chiavi: string[]
  serie: SerieDelGrafico[]
  /** Il totale di ogni barra, nella misura scelta. */
  totali: number[]
}

function due(n: number): string {
  return String(n).padStart(2, '0')
}

function giornoDi(d: Date): string {
  return `${d.getFullYear()}-${due(d.getMonth() + 1)}-${due(d.getDate())}`
}

/** Le chiavi delle barre di una finestra. */
export function chiaviDellaFinestra(finestra: FinestraDelGrafico, spostamento: number, adesso: Date): string[] {
  const [a, m, g] = giornoDiLettura(adesso).split('-').map(Number)
  if (finestra === 'anno') {
    // Dodici mesi che finiscono con questo, spostati di 12 per volta.
    return Array.from({ length: 12 }, (_, i) => {
      const d = new Date(a, m - 1 + spostamento * 12 - 11 + i, 1, 12)
      return `${d.getFullYear()}-${due(d.getMonth() + 1)}`
    })
  }
  if (finestra === 'mese') {
    return Array.from({ length: 30 }, (_, i) => giornoDi(new Date(a, m - 1, g + spostamento * 30 - 29 + i, 12)))
  }
  // La settimana di oggi, da lunedi'.
  const lunedi = g - giornoDellaSettimana(`${a}-${due(m)}-${due(g)}`) + spostamento * 7
  return Array.from({ length: 7 }, (_, i) => giornoDi(new Date(a, m - 1, lunedi + i, 12)))
}

export function graficoAlGiorno(
  contate: RigaDiLettura[],
  finestra: FinestraDelGrafico,
  spostamento: number,
  misura: MisuraDelGrafico,
  adesso: Date = new Date()
): GraficoAlGiorno {
  const chiavi = chiaviDellaFinestra(finestra, spostamento, adesso)
  const indice = new Map(chiavi.map((k, i) => [k, i]))
  const chiaveDi = (r: RigaDiLettura) => {
    const g = giornoDiLettura(new Date(r.at))
    return finestra === 'anno' ? g.slice(0, 7) : g
  }

  // Le righe della finestra, e il tempo di ogni libro per scegliere i colori.
  const dentro: { r: RigaDiLettura; i: number }[] = []
  const tempoDelLibro = new Map<number, number>()
  for (const r of contate) {
    const i = indice.get(chiaveDi(r))
    if (i == null) continue
    dentro.push({ r, i })
    if (r.book_id != null) tempoDelLibro.set(r.book_id, (tempoDelLibro.get(r.book_id) ?? 0) + secondiDellaRiga(r))
  }
  const colorati = [...tempoDelLibro.entries()]
    .sort((x, y) => y[1] - x[1] || x[0] - y[0])
    .slice(0, LIBRI_COL_COLORE)
    .map(([id]) => id)
  const posto = new Map(colorati.map((id, j) => [id, j]))
  const valori = Array.from({ length: colorati.length + 1 }, () => Array.from({ length: chiavi.length }, () => 0))
  const altro = colorati.length
  for (const { r, i } of dentro) {
    const j = r.book_id != null && posto.has(r.book_id) ? posto.get(r.book_id)! : altro
    valori[j][i] += misura === 'tempo' ? secondiDellaRiga(r) / 60 : (caratteriDellaRiga(r) ?? 0)
  }
  const arrotonda = (v: number) => Math.round(v * 10) / 10
  const serie: SerieDelGrafico[] = colorati.map((id, j) => ({
    book_id: id,
    dati: valori[j].map((v) => (v > 0 ? arrotonda(v) : null)),
  }))
  if (valori[altro].some((v) => v > 0)) {
    serie.push({ book_id: null, dati: valori[altro].map((v) => (v > 0 ? arrotonda(v) : null)) })
  }
  const totali = chiavi.map((_, i) => arrotonda(valori.reduce((somma, v) => somma + v[i], 0)))
  return { finestra, chiavi, serie, totali }
}
