// I conti della pagina principale delle statistiche (fase di analisi, A6).
//
// Da zero: tutte le righe di lettura della persona, di ogni libro, lette
// leggere (GET /api/v1/readings/compact), e i conti qui, al volo (decisione
// del 14/12). Le stesse regole della pagina di un libro
// (lib/statisticheDelLibro.ts): le righe che contano, le soglie e i lettori
// delle impostazioni, il giorno che finisce alle 4.
//
// Le regole di questa pagina:
//   * **Il periodo**: sempre, quest'anno (dal 1° gennaio), gli ultimi 12 mesi,
//     gli ultimi 30 giorni, gli ultimi 7 giorni (P2), contati sul giorno di
//     lettura (alle 4).
//   * **L'intestazione** (P2, 25/12/2026, dalla pagina vecchia):
//     - i giorni di fila letti fino a oggi (o fino a ieri, se oggi non si e'
//       ancora letto), su tutte le righe che contano, non solo del periodo;
//     - la giornata migliore del periodo (il giorno con piu' tempo);
//     - la sessione piu' lunga del periodo: le sessioni della persona, su
//       tutti i libri, con le regole della pagina del libro (il numero di
//       sessione del lettore; senza numero, la pausa di 15 minuti e il
//       cambio di libro), e la durata come somma dei secondi delle sue righe;
//     - la velocita' media: i caratteri sul tempo delle sole righe che hanno
//       caratteri;
//     - la quota del tempo misurata in caratteri esatti (righe convertite).
//   * **I totali**: il tempo, i caratteri, le pagine standard (caratteri
//     diviso i caratteri per pagina di Kolibre, l'impostazione del server
//     `chars_per_page`), i libri finiti nel periodo: i libri diversi con un
//     «finito» della storia in quei giorni (una rilettura dello stesso libro
//     nello stesso periodo conta una volta).
//   * Il giorno della settimana e l'ora del giorno c'erano fino al 26/12:
//     tolti dalla pagina (scelta del 26/12), e i loro conti con loro.
//   * **I libri dell'anno** (proposta 2): una striscia per libro letto
//     nell'anno, dalla prima apertura alla fine (l'ultimo «finito», o
//     l'ultima lettura se non è finito), tagliata ai confini dell'anno.
//     Quale giorno usare è ancora una domanda aperta (l'altra strada è dal
//     5% al 95% del tempo): la regola sta tutta in `strisciaDelLibro`.
//
// Niente qui importa dal resto del frontend: la prova
// `prove/le_statistiche_generali.ts` lo esegue con node.

import {
  caratteriDellaRiga,
  giornoDiLettura,
  PAUSA_FRA_SESSIONI_SECONDI,
  righeCheContano,
  secondiDellaRiga,
  type FonteDiLetturaMinima,
  type ImpostazioniDeiConti,
  type RigaDiLettura,
} from './statisticheDelLibro.ts'

export type Periodo = 'sempre' | 'anno' | 'mesi12' | 'giorni30' | 'giorni7'

export interface FinitoDiUnLibro {
  book_id: number
  day: string
}

function due(n: number): string {
  return String(n).padStart(2, '0')
}

function giornoDi(d: Date): string {
  return `${d.getFullYear()}-${due(d.getMonth() + 1)}-${due(d.getDate())}`
}

/** Il primo giorno di lettura del periodo, `YYYY-MM-DD`, o null per «sempre». */
export function inizioDelPeriodo(periodo: Periodo, adesso: Date): string | null {
  const oggi = giornoDiLettura(adesso)
  const [a, m, g] = oggi.split('-').map(Number)
  if (periodo === 'anno') return `${a}-01-01`
  if (periodo === 'mesi12') return giornoDi(new Date(a - 1, m - 1, g + 1))
  if (periodo === 'giorni30') return giornoDi(new Date(a, m - 1, g - 29))
  if (periodo === 'giorni7') return giornoDi(new Date(a, m - 1, g - 6))
  return null
}

/** I giorni di fila letti fino a oggi, o fino a ieri se oggi non si e' letto. */
export function giorniDiFila(giorniLetti: Set<string>, adesso: Date): number {
  const [a, m, g] = giornoDiLettura(adesso).split('-').map(Number)
  let d = new Date(a, m - 1, g, 12)
  if (!giorniLetti.has(giornoDi(d))) d = new Date(a, m - 1, g - 1, 12)
  let fila = 0
  while (giorniLetti.has(giornoDi(d))) {
    fila += 1
    d = new Date(d.getFullYear(), d.getMonth(), d.getDate() - 1, 12)
  }
  return fila
}

export interface SessioneDellaPersona {
  inizio: Date
  giorno: string
  secondi: number
}

/**
 * Le sessioni della persona su tutti i libri, dalle righe che contano in
 * ordine: con il numero di sessione del lettore, quella; senza (lo storico,
 * il formato 1), la riga continua l'ultima sessione senza numero dello stesso
 * lettore se e' dello stesso libro e la pausa e' sotto i 15 minuti. Le
 * stesse regole della pagina del libro, compreso il cambio di libro (1a).
 */
interface SessioneInCorso extends SessioneDellaPersona {
  fine: number
  libro: number | null
}

export function sessioniDellaPersona(contate: RigaDiLettura[]): SessioneDellaPersona[] {
  const sessioni: SessioneInCorso[] = []
  const numerate = new Map<string, SessioneInCorso>()
  const ultimaSenzaNumero = new Map<number, SessioneInCorso>()
  for (const r of contate) {
    const inizio = new Date(r.at)
    const fine = inizio.getTime() + r.duration * 1000
    const libro = r.book_id ?? null
    let s: SessioneInCorso | undefined
    if (r.session != null) {
      s = numerate.get(`${r.source_id}:${r.session}`)
    } else {
      const u = ultimaSenzaNumero.get(r.source_id)
      if (u && u.libro === libro && (inizio.getTime() - u.fine) / 1000 < PAUSA_FRA_SESSIONI_SECONDI) s = u
    }
    if (!s) {
      const nuova: SessioneInCorso = { inizio, giorno: giornoDiLettura(inizio), secondi: 0, fine, libro }
      sessioni.push(nuova)
      if (r.session != null) numerate.set(`${r.source_id}:${r.session}`, nuova)
      s = nuova
    }
    s.secondi += secondiDellaRiga(r)
    if (fine > s.fine) s.fine = fine
    if (r.session == null) ultimaSenzaNumero.set(r.source_id, s)
    else ultimaSenzaNumero.delete(r.source_id)
  }
  return sessioni.map(({ inizio, giorno, secondi }) => ({ inizio, giorno, secondi }))
}

export interface Striscia {
  book_id: number
  inizio: string
  fine: string
  finito: boolean
}

/** La striscia di un libro: dalla prima lettura all'ultimo «finito» (o
 * all'ultima lettura), nei giorni dati. */
export function strisciaDelLibro(bookId: number, giorniLetti: string[], finiti: string[]): Striscia | null {
  if (!giorniLetti.length) return null
  const primo = giorniLetti[0]
  const ultimaLettura = giorniLetti[giorniLetti.length - 1]
  const finitiDopo = finiti.filter((d) => d >= primo).sort()
  const ultimoFinito = finitiDopo[finitiDopo.length - 1]
  const fine = ultimoFinito && ultimoFinito > ultimaLettura ? ultimoFinito : ultimaLettura
  return { book_id: bookId, inizio: primo, fine, finito: finitiDopo.length > 0 }
}

export interface StatisticheGenerali {
  periodo: Periodo
  dal: string | null
  secondi: number
  caratteri: number
  pagineStandard: number
  libriFiniti: number
  libriLetti: number
  giorniLetti: number
  /** Le strisce dell'anno di `adesso`, dalla prima che comincia. */
  strisce: Striscia[]
  /** I giorni di fila letti fino a oggi (non dipende dal periodo). */
  giorniDiFila: number
  /** Il giorno del periodo con piu' tempo, o null. */
  giornataMigliore: { giorno: string; secondi: number } | null
  /** La sessione del periodo con piu' tempo, o null. */
  sessionePiuLunga: SessioneDellaPersona | null
  /** Caratteri all'ora, sulle righe del periodo con caratteri; null se nessuna. */
  velocita: number | null
  /** La parte del tempo del periodo da righe convertite esatte (0-1), o null senza tempo. */
  quotaEsatta: number | null
}

export function statisticheGenerali(
  righe: RigaDiLettura[],
  fonti: FonteDiLetturaMinima[],
  imp: ImpostazioniDeiConti,
  finiti: FinitoDiUnLibro[],
  periodo: Periodo,
  caratteriPerPagina: number,
  adesso: Date = new Date()
): StatisticheGenerali {
  const dal = inizioDelPeriodo(periodo, adesso)
  const tutte = righeCheContano(righe, fonti, imp)
  const nelPeriodo = dal ? tutte.filter((r) => giornoDiLettura(new Date(r.at)) >= dal) : tutte

  let secondi = 0
  let caratteri = 0
  let secondiConCaratteri = 0
  let secondiEsatti = 0
  const secondiDelGiorno = new Map<string, number>()
  const libri = new Set<number>()
  for (const r of nelPeriodo) {
    const giorno = giornoDiLettura(new Date(r.at))
    const cc = caratteriDellaRiga(r)
    secondi += secondiDellaRiga(r)
    caratteri += cc ?? 0
    if (cc != null) secondiConCaratteri += secondiDellaRiga(r)
    if (r.conversion_status === 'exact') secondiEsatti += secondiDellaRiga(r)
    secondiDelGiorno.set(giorno, (secondiDelGiorno.get(giorno) ?? 0) + secondiDellaRiga(r))
    if (r.book_id != null) libri.add(r.book_id)
  }

  const finitiNelPeriodo = new Set(finiti.filter((f) => !dal || f.day >= dal).map((f) => f.book_id))

  // Le strisce dell'anno: i giorni letti di ogni libro, su tutte le righe che
  // contano (non solo quelle del periodo: la striscia è dell'anno).
  const anno = String(adesso.getFullYear())
  const giorniDelLibro = new Map<number, Set<string>>()
  for (const r of tutte) {
    if (r.book_id == null) continue
    const g = giornoDiLettura(new Date(r.at))
    let insieme = giorniDelLibro.get(r.book_id)
    if (!insieme) {
      insieme = new Set()
      giorniDelLibro.set(r.book_id, insieme)
    }
    insieme.add(g)
  }
  const finitiDelLibro = new Map<number, string[]>()
  for (const f of finiti) finitiDelLibro.set(f.book_id, [...(finitiDelLibro.get(f.book_id) ?? []), f.day])
  const strisce: Striscia[] = []
  for (const [bookId, insieme] of giorniDelLibro) {
    const s = strisciaDelLibro(bookId, [...insieme].sort(), finitiDelLibro.get(bookId) ?? [])
    if (!s || s.fine < `${anno}-01-01` || s.inizio > `${anno}-12-31`) continue
    strisce.push({
      ...s,
      inizio: s.inizio < `${anno}-01-01` ? `${anno}-01-01` : s.inizio,
      fine: s.fine > `${anno}-12-31` ? `${anno}-12-31` : s.fine,
    })
  }
  strisce.sort((x, y) => (x.inizio < y.inizio ? -1 : x.inizio > y.inizio ? 1 : x.book_id - y.book_id))

  let giornataMigliore: { giorno: string; secondi: number } | null = null
  for (const [giorno, s] of secondiDelGiorno) {
    if (s > 0 && (!giornataMigliore || s > giornataMigliore.secondi)) giornataMigliore = { giorno, secondi: s }
  }
  let sessionePiuLunga: SessioneDellaPersona | null = null
  for (const s of sessioniDellaPersona(tutte)) {
    if (dal && s.giorno < dal) continue
    if (s.secondi > 0 && (!sessionePiuLunga || s.secondi > sessionePiuLunga.secondi)) sessionePiuLunga = s
  }
  const tuttiIGiorni = new Set(tutte.map((r) => giornoDiLettura(new Date(r.at))))

  return {
    periodo,
    dal,
    secondi,
    caratteri,
    pagineStandard: caratteriPerPagina > 0 ? caratteri / caratteriPerPagina : 0,
    libriFiniti: finitiNelPeriodo.size,
    libriLetti: libri.size,
    giorniLetti: secondiDelGiorno.size,
    strisce,
    giorniDiFila: giorniDiFila(tuttiIGiorni, adesso),
    giornataMigliore,
    sessionePiuLunga,
    velocita: secondiConCaratteri > 0 ? (caratteri / secondiConCaratteri) * 3600 : null,
    quotaEsatta: secondi > 0 ? secondiEsatti / secondi : null,
  }
}
