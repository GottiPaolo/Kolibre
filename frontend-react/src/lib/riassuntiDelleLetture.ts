// I riassunti delle letture: la scheda di un libro e la striscia di un
// autore (fase di analisi, A7c).
//
// Da zero: fino alla 2.0 la scheda del libro e la striscia dell'autore
// leggevano le sessioni stimate del server (reading_sessions), che A7 toglie.
// Ora si calcolano dalle righe di lettura, con lo STESSO modulo e le stesse
// impostazioni della pagina delle statistiche del libro
// (lib/statisticheDelLibro.ts): le soglie della velocità, i lettori che
// contano, il giorno che finisce alle 4, il tempo delle note e i loro
// caratteri. Così i numeri della scheda e quelli della pagina non possono
// essere diversi.
//
// Le regole di questo file:
//   * **La copertura** («quanto del libro hai visto»): l'unione dei tratti
//     del libro coperti dalle righe che contano con la posizione esatta,
//     come frazione del libro. Non supera mai il 100%, e rileggere non la
//     alza. Senza righe esatte non c'è (null).
//   * **Le pagine** (per un PDF, che non ha caratteri): le pagine diverse
//     delle righe che contano.
//   * **Il primo e l'ultimo giorno**: i giorni di lettura con tempo, non il
//     giorno di un «finito».
//   * **Il tempo cumulativo**: giorno per giorno, il totale fino a quel
//     giorno, solo nei giorni letti.
//
// Niente qui importa dal resto del frontend: la prova
// `prove/i_riassunti_delle_letture.ts` lo esegue con node.

import {
  righeCheContano,
  statisticheDelLibro,
  type FonteDiLetturaMinima,
  type ImpostazioniDeiConti,
  type LetturaAltrove,
  type RigaDiLettura,
} from './statisticheDelLibro.ts'

export interface RiassuntoDelLibro {
  secondi: number
  sessioni: number
  caratteri: number
  /** Fra 0 e 1, o null senza righe con la posizione esatta. */
  copertura: number | null
  pagine: number
  primoGiorno: string | null
  ultimoGiorno: string | null
  /** Per giorno letto: le ore lette fino a quel giorno compreso. */
  cumulativo: { giorno: string; ore: number }[]
}

/** La frazione del libro coperta da intervalli [inizio, fine) in 0-1. */
export function unioneDegliIntervalli(intervalli: [number, number][]): number {
  const ordinati = intervalli
    .map(([a, b]) => [Math.max(0, Math.min(1, a)), Math.max(0, Math.min(1, b))] as [number, number])
    .filter(([a, b]) => b > a)
    .sort((x, y) => x[0] - y[0])
  let totale = 0
  let corrente: [number, number] | null = null
  for (const [a, b] of ordinati) {
    if (!corrente || a > corrente[1]) {
      if (corrente) totale += corrente[1] - corrente[0]
      corrente = [a, b]
    } else if (b > corrente[1]) {
      corrente[1] = b
    }
  }
  if (corrente) totale += corrente[1] - corrente[0]
  return totale
}

export function riassuntoDelLibro(
  righe: RigaDiLettura[],
  fonti: FonteDiLetturaMinima[],
  imp: ImpostazioniDeiConti,
  altriLibri: LetturaAltrove[] = []
): RiassuntoDelLibro {
  const s = statisticheDelLibro(righe, fonti, imp, [], altriLibri)
  const contate = righeCheContano(righe, fonti, imp)

  const intervalli: [number, number][] = []
  const pagine = new Set<number>()
  for (const r of contate) {
    if (r.type !== 'page') continue
    if (r.conversion_status === 'exact' && r.char_start != null && r.char_end != null && r.book_chars) {
      intervalli.push([r.char_start / r.book_chars, r.char_end / r.book_chars])
    }
    if (r.page != null) pagine.add(r.page)
  }

  const letti = s.perGiorno.filter((g) => g.secondi > 0)
  let finora = 0
  const cumulativo = letti.map((g) => {
    finora += g.secondi
    return { giorno: g.giorno, ore: Math.round((finora / 3600) * 10) / 10 }
  })
  return {
    secondi: s.secondi,
    sessioni: s.sessioni.length,
    caratteri: s.caratteri,
    copertura: intervalli.length ? unioneDegliIntervalli(intervalli) : null,
    pagine: pagine.size,
    primoGiorno: letti[0]?.giorno ?? null,
    ultimoGiorno: letti[letti.length - 1]?.giorno ?? null,
    cumulativo,
  }
}

export interface RiassuntoDellAutore {
  secondi: number
  caratteri: number
  /** I libri con almeno una riga che conta. */
  libriAperti: number
  primoGiorno: string | null
  ultimoGiorno: string | null
}

/** La striscia di un autore: la somma dei riassunti dei suoi libri. */
export function riassuntoDellAutore(
  righePerLibro: RigaDiLettura[][],
  fonti: FonteDiLetturaMinima[],
  imp: ImpostazioniDeiConti
): RiassuntoDellAutore {
  let secondi = 0
  let caratteri = 0
  let libriAperti = 0
  let primo: string | null = null
  let ultimo: string | null = null
  for (const righe of righePerLibro) {
    const r = riassuntoDelLibro(righe, fonti, imp)
    if (!r.primoGiorno) continue
    libriAperti += 1
    secondi += r.secondi
    caratteri += r.caratteri
    if (primo == null || r.primoGiorno < primo) primo = r.primoGiorno
    if (ultimo == null || (r.ultimoGiorno != null && r.ultimoGiorno > ultimo)) ultimo = r.ultimoGiorno
  }
  return { secondi, caratteri, libriAperti, primoGiorno: primo, ultimoGiorno: ultimo }
}
