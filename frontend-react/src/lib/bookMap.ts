// La Book Map di un libro (statistiche, fase di analisi, tappa A4).
//
// Da zero: sull'asse c'è il libro intero, in caratteri dal principio, la
// stessa misura delle righe di lettura e dell'indice in caratteri
// (GET /api/v1/books/{id}/toc/characters). Sopra, il tempo passato su ogni
// tratto del libro; sotto, l'indice; a parte, l'impronta delle
// evidenziazioni. Si sceglie una voce dell'indice (una parte, un capitolo, un
// paragrafo) e la scheda dice quanto tempo ci si è passato, a che velocità,
// in quanti giorni, con quante evidenziazioni.
//
// Le regole:
//   * **Il libro in 200 tratti uguali** per il disegno (la nota pratica del
//     piano: 100-200 tratti più i confini esatti dell'indice). I conti di una
//     voce non passano dai tratti: si fanno sui suoi caratteri esatti.
//   * **Una riga distribuisce il suo tempo** in parti uguali sui caratteri
//     che copre: una riga di 60 s su 600 caratteri, metà dentro un capitolo,
//     ne dà 30 s al capitolo.
//   * **Dove sta una riga.** Una riga convertita sta nei suoi caratteri
//     esatti. Una senza (le letture di prima del 19/11, lo storico importato
//     da KOReader, un PDF) sta dove dice la sua pagina: da (pagina − 1) a
//     pagina, sul totale delle pagine, in proporzione al libro. È una stima, e
//     la mappa lo dice. Una riga senza nessuna delle due resta fuori dalla
//     mappa, e anche questo si dice.
//   * **Le righe che contano** sono quelle della pagina del libro
//     (lib/statisticheDelLibro.ts): le soglie, i lettori, il lettore web.
//   * **I punti di sosta** (proposta di kolibre, sovrapposti alla densità):
//     dove finisce ogni sessione, il punto più avanti della sua ultima riga.
//   * **La velocità di una voce** è caratteri coperti dentro la voce diviso
//     il tempo passato dentro la voce, sulle sole righe con posizione esatta.
//
// Niente qui importa dal resto del frontend: la prova `prove/la_book_map.ts`
// lo esegue con node.

import {
  caratteriDellaRiga,
  giornoDiLettura,
  secondiDellaRiga,
  type RigaDiLettura,
  type Sessione,
} from './statisticheDelLibro.ts'

export const TRATTI = 200

export interface VoceInCaratteri {
  order: number
  title: string
  level: number
  char_start: number
  char_end: number
  exact: boolean
}

export interface EvidenziazioneInCaratteri {
  id: number
  char_start: number | null
  char_end: number | null
  book_chars: number | null
}

/** Dove sta una riga sul libro: `[inizio, fine)` in caratteri, ed esatta o stimata. */
export function posizioneDellaRiga(r: RigaDiLettura, caratteriDelLibro: number) {
  if (r.conversion_status === 'exact' && r.char_start != null && r.char_end != null && r.char_end > r.char_start) {
    // Il totale della riga è quello del file quando è stata convertita: se il
    // file è cambiato (lo stesso testo, un'impronta nuova) la si riporta.
    const fattore = r.book_chars && r.book_chars !== caratteriDelLibro ? caratteriDelLibro / r.book_chars : 1
    return { inizio: r.char_start * fattore, fine: r.char_end * fattore, esatta: true }
  }
  if (r.page != null && r.pages && r.pages > 0) {
    const da = Math.max(0, Math.min(r.pages, r.page - 1))
    return { inizio: (da / r.pages) * caratteriDelLibro, fine: (Math.min(r.pages, da + 1) / r.pages) * caratteriDelLibro, esatta: false }
  }
  return null
}

/** I secondi di una riga che cadono in `[da, a)`: in parti uguali sui caratteri. */
function quotaIn(inizio: number, fine: number, secondi: number, da: number, a: number): number {
  const lunghezza = fine - inizio
  if (lunghezza <= 0) return 0
  const dentro = Math.max(0, Math.min(fine, a) - Math.max(inizio, da))
  return (secondi * dentro) / lunghezza
}

export interface BookMap {
  caratteriDelLibro: number
  /** Secondi per tratto (TRATTI). */
  densita: number[]
  /** Sessioni che finiscono in ciascun tratto. */
  soste: number[]
  /** Le evidenziazioni, come frazione del libro (0-1), in ordine. */
  impronta: number[]
  /** Le righe che contano e stanno sulla mappa per stima (dalla pagina). */
  righeStimate: number
  /** Le righe che contano e non hanno né caratteri né pagina. */
  righeFuori: number
  secondiFuori: number
}

interface RigaSulLibro {
  riga: RigaDiLettura
  inizio: number
  fine: number
  esatta: boolean
}

function sulLibro(righe: RigaDiLettura[], caratteriDelLibro: number) {
  const dentro: RigaSulLibro[] = []
  let fuori = 0
  let secondiFuori = 0
  for (const r of righe) {
    const p = posizioneDellaRiga(r, caratteriDelLibro)
    if (!p) {
      fuori += 1
      secondiFuori += secondiDellaRiga(r)
      continue
    }
    dentro.push({ riga: r, ...p })
  }
  return { dentro, fuori, secondiFuori }
}

export function bookMap(
  righe: RigaDiLettura[],
  sessioni: Sessione[],
  caratteriDelLibro: number,
  evidenziazioni: EvidenziazioneInCaratteri[]
): BookMap {
  const passo = caratteriDelLibro / TRATTI
  const densita = Array.from({ length: TRATTI }, () => 0)
  const soste = Array.from({ length: TRATTI }, () => 0)
  const { dentro, fuori, secondiFuori } = sulLibro(righe, caratteriDelLibro)
  for (const { riga, inizio, fine } of dentro) {
    const primo = Math.max(0, Math.floor(inizio / passo))
    const ultimo = Math.min(TRATTI - 1, Math.floor((fine - 1e-9) / passo))
    for (let i = primo; i <= ultimo; i++) densita[i] += quotaIn(inizio, fine, secondiDellaRiga(riga), i * passo, (i + 1) * passo)
  }
  // Una sosta: la fine della sessione, il punto più avanti della sua ultima
  // riga sulla mappa. Un passaggio solo: la sessione sa le sue righe in
  // ordine, e si cerca dalla fine la prima che sta sulla mappa (prima, per
  // ogni sessione si guardavano tutte le righe: 375 sessioni per 15.000
  // righe erano 150 ms; misura di A5).
  const fineDellaRiga = new Map<number, number>()
  for (const { riga, fine } of dentro) fineDellaRiga.set(riga.id, fine)
  for (const s of sessioni) {
    let fineDellaSosta: number | undefined
    for (let k = s.idRighe.length - 1; k >= 0 && fineDellaSosta === undefined; k--) fineDellaSosta = fineDellaRiga.get(s.idRighe[k])
    if (fineDellaSosta !== undefined) soste[Math.min(TRATTI - 1, Math.max(0, Math.floor((fineDellaSosta - 1e-9) / passo)))] += 1
  }
  const impronta = evidenziazioni
    .filter((e) => e.char_start != null)
    .map((e) => {
      const fattore = e.book_chars && e.book_chars !== caratteriDelLibro ? caratteriDelLibro / e.book_chars : 1
      return Math.min(1, Math.max(0, ((e.char_start as number) * fattore) / caratteriDelLibro))
    })
    .sort((a, b) => a - b)
  return {
    caratteriDelLibro,
    densita,
    soste,
    impronta,
    righeStimate: dentro.filter((d) => !d.esatta).length,
    righeFuori: fuori,
    secondiFuori,
  }
}

export interface SchedaDellaZona {
  inizio: number
  fine: number
  caratteri: number
  /** La frazione del libro, 0-1. */
  parte: number
  secondi: number
  /** Caratteri all'ora, sulle righe esatte dentro la zona; null se nessuna. */
  velocita: number | null
  giorni: number
  evidenziazioni: number
}

export function schedaDellaZona(
  righe: RigaDiLettura[],
  caratteriDelLibro: number,
  evidenziazioni: EvidenziazioneInCaratteri[],
  inizio: number,
  fine: number
): SchedaDellaZona {
  const { dentro } = sulLibro(righe, caratteriDelLibro)
  let secondi = 0
  let secondiEsatti = 0
  let caratteriEsatti = 0
  const giorni = new Set<string>()
  for (const { riga, inizio: ri, fine: rf, esatta } of dentro) {
    const quota = quotaIn(ri, rf, secondiDellaRiga(riga), inizio, fine)
    if (quota <= 0) continue
    secondi += quota
    giorni.add(giornoDiLettura(new Date(riga.at)))
    // Una riga senza caratteri (una nota) conta nel tempo della zona ma non
    // nella sua velocita' (D6 (a)).
    const c = caratteriDellaRiga(riga)
    if (esatta && c != null) {
      const lunghezza = rf - ri
      // I caratteri della riga dentro la zona, nella stessa proporzione del tempo.
      caratteriEsatti += lunghezza > 0 ? (c * Math.max(0, Math.min(rf, fine) - Math.max(ri, inizio))) / lunghezza : 0
      secondiEsatti += quota
    }
  }
  const nEv = evidenziazioni.filter((e) => {
    if (e.char_start == null) return false
    const fattore = e.book_chars && e.book_chars !== caratteriDelLibro ? caratteriDelLibro / e.book_chars : 1
    const p = e.char_start * fattore
    return p >= inizio && p < fine
  }).length
  return {
    inizio,
    fine,
    caratteri: fine - inizio,
    parte: caratteriDelLibro > 0 ? (fine - inizio) / caratteriDelLibro : 0,
    secondi,
    velocita: secondiEsatti > 0 ? (caratteriEsatti / secondiEsatti) * 3600 : null,
    giorni: giorni.size,
    evidenziazioni: nEv,
  }
}

/** Il livello dei capitoli per «il tempo per capitolo»: il secondo, se l'indice
 * ne ha almeno due, altrimenti il primo. */
export function livelloDeiCapitoli(voci: VoceInCaratteri[]): number {
  const livelli = new Set(voci.map((v) => v.level))
  return livelli.has(2) ? 2 : 1
}

/** I tre livelli dell'indice che la mappa mostra (1, 2, 3); oltre, si tengono i tre. */
export function vociPerLivello(voci: VoceInCaratteri[]): VoceInCaratteri[][] {
  return [1, 2, 3].map((l) => voci.filter((v) => v.level === l && v.char_end > v.char_start))
}
