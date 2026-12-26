// I record di sempre (statistiche, 26/12/2026): un riquadro sotto
// l'intestazione della pagina nuova, come nella pagina vecchia.
//
// Da zero: nella pagina vecchia i record li calcolava il server, dalle
// sessioni (stats_service.compute_summary). Qui dalle righe di lettura che
// contano (righeCheContano: i lettori esclusi, il lettore web, le soglie),
// con le regole delle altre pagine, su TUTTA la storia (non seguono il
// periodo scelto in cima):
//   * **l'anno con piu' libri finiti**: dalla storia dei «finito», i libri
//     diversi finiti in ogni anno (una rilettura nello stesso anno conta una
//     volta); a parita', l'anno piu' recente;
//   * **il libro con piu' tempo**: la somma di secondiDellaRiga per libro; a
//     parita', l'id piu' basso;
//   * **la serie piu' lunga di giorni letti**, con il primo e l'ultimo
//     giorno: giorni di lettura (alle 4) consecutivi; a parita', la piu'
//     recente;
//   * **il libro piu' lungo in pagine**: fra i libri con righe che contano,
//     le pagine del libro nel catalogo (un dato del libro, non della
//     lettura, come nella pagina vecchia); a parita', l'id piu' basso;
//   * **l'autore con piu' tempo** e' il primo dei dieci autori
//     (lib/autoriConPiuTempo.ts): non si ricalcola qui.
//
// Niente qui importa dal resto del frontend: la prova
// `prove/i_record_di_sempre.ts` lo esegue con node.

import { giornoDiLettura, secondiDellaRiga, type RigaDiLettura } from './statisticheDelLibro.ts'

export interface RecordDiSempre {
  annoConPiuFiniti: { anno: string; libri: number } | null
  libroConPiuTempo: { book_id: number; secondi: number } | null
  seriePiuLunga: { giorni: number; dal: string; al: string } | null
  libroPiuLungo: { book_id: number; pagine: number } | null
}

function giornoDopo(giorno: string): string {
  const [a, m, g] = giorno.split('-').map(Number)
  const d = new Date(a, m - 1, g + 1, 12)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

export function recordDiSempre(
  contate: RigaDiLettura[],
  finiti: { book_id: number; day: string }[],
  pagineDelLibro: Map<number, number | null | undefined>
): RecordDiSempre {
  // L'anno con piu' libri finiti.
  const perAnno = new Map<string, Set<number>>()
  for (const f of finiti) {
    const anno = f.day.slice(0, 4)
    if (!perAnno.has(anno)) perAnno.set(anno, new Set())
    perAnno.get(anno)!.add(f.book_id)
  }
  let annoConPiuFiniti: RecordDiSempre['annoConPiuFiniti'] = null
  for (const [anno, libri] of perAnno) {
    if (!annoConPiuFiniti || libri.size > annoConPiuFiniti.libri
      || (libri.size === annoConPiuFiniti.libri && anno > annoConPiuFiniti.anno)) {
      annoConPiuFiniti = { anno, libri: libri.size }
    }
  }

  // Il tempo per libro e i giorni letti.
  const tempo = new Map<number, number>()
  const giorni = new Set<string>()
  for (const r of contate) {
    giorni.add(giornoDiLettura(new Date(r.at)))
    if (r.book_id != null) tempo.set(r.book_id, (tempo.get(r.book_id) ?? 0) + secondiDellaRiga(r))
  }
  let libroConPiuTempo: RecordDiSempre['libroConPiuTempo'] = null
  for (const [book_id, secondi] of [...tempo].sort((x, y) => x[0] - y[0])) {
    if (secondi > 0 && (!libroConPiuTempo || secondi > libroConPiuTempo.secondi)) libroConPiuTempo = { book_id, secondi }
  }

  // La serie piu' lunga di giorni consecutivi.
  let seriePiuLunga: RecordDiSempre['seriePiuLunga'] = null
  const ordinati = [...giorni].sort()
  let dal = ordinati[0]
  let lunga = 0
  for (let i = 0; i < ordinati.length; i++) {
    lunga = i > 0 && ordinati[i] === giornoDopo(ordinati[i - 1]) ? lunga + 1 : 1
    if (lunga === 1) dal = ordinati[i]
    if (!seriePiuLunga || lunga >= seriePiuLunga.giorni) seriePiuLunga = { giorni: lunga, dal, al: ordinati[i] }
  }

  // Il libro piu' lungo, fra quelli letti.
  let libroPiuLungo: RecordDiSempre['libroPiuLungo'] = null
  for (const book_id of [...tempo.keys()].sort((x, y) => x - y)) {
    const pagine = pagineDelLibro.get(book_id) ?? 0
    if (pagine > 0 && (!libroPiuLungo || pagine > libroPiuLungo.pagine)) libroPiuLungo = { book_id, pagine }
  }

  return { annoConPiuFiniti, libroConPiuTempo, seriePiuLunga, libroPiuLungo }
}
