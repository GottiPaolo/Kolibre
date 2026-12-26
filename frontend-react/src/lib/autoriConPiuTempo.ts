// I dieci autori con piu' tempo (statistiche, porting P4, 26/12/2026).
//
// Da zero: nella pagina vecchia era una torta, dalle sessioni (il tempo per
// autore scritto nella sessione). Qui una classifica, dalle righe di lettura
// che contano (righeCheContano: i lettori esclusi, il lettore web, le
// soglie), con le regole delle altre pagine:
//   * di sempre, come nella pagina vecchia: non segue il periodo in cima;
//   * il tempo di una riga e' secondiDellaRiga (le note dei formati vecchi
//     non aggiungono tempo);
//   * gli autori di un libro sono quelli del catalogo, nell'ordine del libro.
//     Un libro con piu' autori da' TUTTO il suo tempo a ciascuno: tre ore
//     con un libro scritto a due mani sono tre ore con l'uno e con l'altro.
//     Per questo le quote non sommano a 100 e la classifica dice il tempo,
//     non la percentuale;
//   * le righe senza libro, e i libri senza autori o che non si possono
//     leggere (il server non li manda), non vanno a nessuno;
//   * a parita' di tempo vince l'id piu' basso, perche' l'ordine non cambi
//     da una volta all'altra;
//   * dopo i primi `quanti`, gli altri in una riga sola: quanti sono e il
//     loro tempo (nella pagina vecchia «Altri N autori»).
//
// Niente qui importa dal resto del frontend: la prova
// `prove/gli_autori_con_piu_tempo.ts` lo esegue con node.

import { secondiDellaRiga, type RigaDiLettura } from './statisticheDelLibro.ts'

export interface AutoreDelLibro {
  author_id: number
  name: string
}

export interface AutoreConTempo extends AutoreDelLibro {
  secondi: number
  /** Quanti libri diversi di questo autore hanno tempo. */
  libri: number
}

export interface AutoriConPiuTempo {
  primi: AutoreConTempo[]
  /** Gli autori dopo i primi: quanti, e il loro tempo sommato. */
  altri: { autori: number; secondi: number }
}

export const AUTORI_IN_CLASSIFICA = 10

export function autoriConPiuTempo(
  contate: RigaDiLettura[],
  autoriDelLibro: Map<number, AutoreDelLibro[]>,
  quanti = AUTORI_IN_CLASSIFICA
): AutoriConPiuTempo {
  const tempoDelLibro = new Map<number, number>()
  for (const r of contate) {
    if (r.book_id == null) continue
    tempoDelLibro.set(r.book_id, (tempoDelLibro.get(r.book_id) ?? 0) + secondiDellaRiga(r))
  }
  const per = new Map<number, AutoreConTempo>()
  for (const [bookId, secondi] of tempoDelLibro) {
    if (secondi <= 0) continue
    // Lo stesso autore due volte sullo stesso libro conta una volta.
    const visti = new Set<number>()
    for (const a of autoriDelLibro.get(bookId) ?? []) {
      if (visti.has(a.author_id)) continue
      visti.add(a.author_id)
      const v = per.get(a.author_id) ?? { author_id: a.author_id, name: a.name, secondi: 0, libri: 0 }
      v.secondi += secondi
      v.libri += 1
      per.set(a.author_id, v)
    }
  }
  const ordinati = [...per.values()].sort((x, y) => y.secondi - x.secondi || x.author_id - y.author_id)
  const resto = ordinati.slice(quanti)
  return {
    primi: ordinati.slice(0, quanti),
    altri: { autori: resto.length, secondi: resto.reduce((somma, a) => somma + a.secondi, 0) },
  }
}
