// I conti della pagina di un libro (statistiche, fase di analisi, tappa A3).
//
// Da zero: il server tiene le righe di lettura così come sono arrivate
// (GET /api/v1/readings), e i conti si fanno qui, al volo (decisione del
// 14/12: niente tabelle riassuntive). Le impostazioni «Statistiche» della
// persona (lib/impostazioniStatistiche.ts) dicono che cosa contare: le righe
// fuori dalle soglie di velocità, o di un lettore che non conta, restano sul
// server e qui si saltano.
//
// Le regole, una per una:
//   * **Che cosa conta.** Le righe `page` e `note` con una durata: le altre
//     (`open`, `close`, `suspend`, `resume`) segnano i confini, non il tempo.
//   * **La velocità di una riga** è caratteri / durata, in caratteri all'ora.
//     I caratteri sono quelli del server (`char_end - char_start`) quando la
//     riga è convertita, altrimenti quelli del lettore (`chars`). Una riga
//     senza caratteri (un PDF, una riga non ancora convertita) non ha
//     velocità: il suo tempo conta, e le soglie non la toccano.
//   * **La velocità media** è caratteri totali / tempo totale, sulle sole
//     righe che hanno caratteri (scelta tecnica della tappa P).
//   * **Il giorno finisce alle 4 del mattino** (D3): una lettura dalle 23:30
//     all'una resta nella sera in cui è cominciata. Il giorno è quello del
//     fuso di chi guarda.
//   * **Una sessione** è il numero di sessione che il lettore dà alle sue
//     righe (formato 2). Le righe senza (lo storico importato da KOReader, il
//     formato 1) fanno sessione finché fra una e l'altra passano meno di 15
//     minuti, sullo stesso lettore: la stessa pausa delle sessioni del
//     server (stats_service._SESSION_GAP_SECONDS, decisione del 23/11),
//     finche' c'erano (A7j, 26/12/2026). E una sessione finisce
//     anche **al cambio di libro** (1a, 23/12/2026): se fra due righe senza
//     numero lo stesso lettore ha letto un altro libro, sono due sessioni,
//     anche con pause brevi. Le righe degli altri libri le passa chi chiama
//     (`altriLibri`, vedi statisticheDalServer.altreLetture).
//   * **Le date** vanno dalla prima apertura alla fine: l'ultimo «finito»
//     della storia (GET /api/v1/readings/finished), o l'ultima lettura se il
//     libro non è finito. «Quanto ti ha conquistato» è il tempo letto diviso
//     tutto quel periodo (D2 (b)).
//   * **L'avanzamento** di un giorno è il punto più avanti raggiunto fino a
//     quel giorno: carattere di fine sul totale del libro, o pagina sul
//     totale delle pagine.
//   * **La curva della stanchezza** (A5): la velocità per minuti
//     dall'inizio della sessione, in cinque fasce (0–5, 5–10, 10–20, 20–30,
//     30 e oltre). In ogni fascia caratteri / tempo, sulle righe con
//     caratteri. Una fascia con meno di 5 minuti di letture non ha un valore:
//     un numero fatto di due pagine dice più del campione che di chi legge.
//
// Niente qui importa dal resto del frontend: la prova
// `prove/le_statistiche_del_libro.ts` lo esegue con node.

export interface RigaDiLettura {
  id: number
  source_id: number
  book_id?: number | null
  session: number | null
  type: string
  at: string
  duration: number
  chars: number | null
  page: number | null
  pages: number | null
  origin: string
  format: number
  char_start: number | null
  char_end: number | null
  book_chars: number | null
  conversion_status: string | null
}

export interface FonteDiLetturaMinima {
  id: number
  type: string
}

export interface FinitoMinimo {
  day: string
}

export interface ImpostazioniDeiConti {
  minSpeed: number
  maxSpeed: number
  excludedSources: number[]
  webReaderCounts: boolean
}

/** Il giorno finisce alle 4 (D3). */
export const ORA_DI_FINE_GIORNO = 4
/** Fra due righe senza numero di sessione, da questa pausa in su è un'altra
 * sessione. Era `_SESSION_GAP_SECONDS` delle sessioni del server, tolte con
 * A7j (26/12/2026). */
export const PAUSA_FRA_SESSIONI_SECONDI = 15 * 60

const TIPI_CHE_CONTANO = new Set(['page', 'note'])

function due(n: number): string {
  return String(n).padStart(2, '0')
}

/** Il giorno di lettura di un istante, `YYYY-MM-DD`, nel fuso di chi guarda, alle 4. */
export function giornoDiLettura(istante: Date): string {
  const spostato = new Date(istante.getTime() - ORA_DI_FINE_GIORNO * 3600 * 1000)
  return `${spostato.getFullYear()}-${due(spostato.getMonth() + 1)}-${due(spostato.getDate())}`
}

/** Lunedì = 0 … domenica = 6, del giorno di lettura. */
export function giornoDellaSettimana(giorno: string): number {
  const [a, m, g] = giorno.split('-').map(Number)
  return (new Date(a, m - 1, g).getDay() + 6) % 7
}

/** I giorni fra due date `YYYY-MM-DD`, estremi compresi. */
export function giorniFra(primo: string, ultimo: string): string[] {
  const [a1, m1, g1] = primo.split('-').map(Number)
  const [a2, m2, g2] = ultimo.split('-').map(Number)
  const fine = new Date(a2, m2 - 1, g2).getTime()
  const fuori: string[] = []
  // Mezzogiorno: un giorno col cambio dell'ora non salta né si ripete.
  for (let d = new Date(a1, m1 - 1, g1, 12); d.getTime() <= fine + 12 * 3600 * 1000; d.setDate(d.getDate() + 1)) {
    fuori.push(`${d.getFullYear()}-${due(d.getMonth() + 1)}-${due(d.getDate())}`)
    if (fuori.length > 20000) break
  }
  return fuori
}

/**
 * I caratteri di una riga: quelli del server se convertita, altrimenti del
 * lettore. Una nota non ne dà, in nessun formato (decisione D6 (a),
 * 23/12/2026): il testo del popup non è testo letto del libro, e alzerebbe
 * la velocità. Senza caratteri la nota resta fuori anche dalla velocità e
 * dalle sue soglie; il suo tempo lo dice secondiDellaRiga.
 */
export function caratteriDellaRiga(r: RigaDiLettura): number | null {
  if (r.type === 'note') return null
  if (r.conversion_status === 'exact' && r.char_start != null && r.char_end != null && r.char_end >= r.char_start) {
    return r.char_end - r.char_start
  }
  return r.chars != null && r.chars >= 0 ? r.chars : null
}

/**
 * I secondi di lettura di una riga. Nei formati 1 e 2 il plugin non fermava
 * la pagina quando si apriva un popup: la riga della pagina comprende già il
 * tempo delle note aperte sopra di lei, e una nota lì dà zero (sommarla lo
 * conterebbe due volte). Dal formato 3 (plugin 1.3.2) la pagina si ferma
 * finché la nota è aperta, e la nota conta la sua durata. Per le righe
 * vecchie il totale è giusto; la velocità della pagina comprende la pausa
 * (accettato il 23/12/2026). I caratteri delle note: caratteriDellaRiga.
 */
export const FORMATO_CON_LE_NOTE_A_PARTE = 3

export function secondiDellaRiga(r: RigaDiLettura): number {
  return r.type === 'note' && !(r.format >= FORMATO_CON_LE_NOTE_A_PARTE) ? 0 : r.duration
}

/** Caratteri all'ora, o null senza caratteri o senza durata. */
export function velocitaDellaRiga(r: RigaDiLettura): number | null {
  const c = caratteriDellaRiga(r)
  if (c == null || !(r.duration > 0)) return null
  return (c / r.duration) * 3600
}

export type MotivoDelloScarto = 'not_reading' | 'source' | 'too_slow' | 'too_fast'

/** Perché una riga non conta, o null se conta. */
export function motivoDelloScarto(
  r: RigaDiLettura,
  tipoDellaFonte: Map<number, string>,
  imp: ImpostazioniDeiConti
): MotivoDelloScarto | null {
  if (!TIPI_CHE_CONTANO.has(r.type) || !(r.duration > 0)) return 'not_reading'
  const tipo = tipoDellaFonte.get(r.source_id)
  if (tipo === 'web' && !imp.webReaderCounts) return 'source'
  if (imp.excludedSources.includes(r.source_id)) return 'source'
  const v = velocitaDellaRiga(r)
  if (v != null && v < imp.minSpeed) return 'too_slow'
  if (v != null && v > imp.maxSpeed) return 'too_fast'
  return null
}

/** Le righe che contano, nell'ordine in cui sono state lette. */
export function righeCheContano(
  righe: RigaDiLettura[],
  fonti: FonteDiLetturaMinima[],
  imp: ImpostazioniDeiConti
): RigaDiLettura[] {
  const tipoDellaFonte = new Map(fonti.map((f) => [f.id, f.type]))
  return righe
    .filter((r) => motivoDelloScarto(r, tipoDellaFonte, imp) == null)
    .sort((a, b) => Date.parse(a.at) - Date.parse(b.at) || a.id - b.id)
}

/** Le fasce della curva della stanchezza, in minuti dall'inizio della sessione. */
export const FASCE_DELLA_STANCHEZZA: [number, number][] = [[0, 5], [5, 10], [10, 20], [20, 30], [30, Infinity]]
/** Sotto questi secondi di letture una fascia non ha un valore. */
export const MINIMO_PER_FASCIA_SECONDI = 5 * 60

export interface FasciaDellaStanchezza {
  da: number
  a: number
  secondi: number
  caratteri: number
  /** Caratteri all'ora, o null con troppo poche letture. */
  velocita: number | null
}

export interface Sessione {
  fonte: number
  /** Gli id delle sue righe, nell'ordine in cui sono state lette. */
  idRighe: number[]
  inizio: Date
  fine: Date
  secondi: number
  caratteri: number
  secondiConCaratteri: number
  giorno: string
}

export interface StatisticheDelLibro {
  righeContate: number
  righeScartate: Record<MotivoDelloScarto, number>
  secondi: number
  caratteri: number
  /** Caratteri all'ora, sulle righe con caratteri; null se nessuna li ha. */
  velocita: number | null
  sessioni: Sessione[]
  durataMediaSessione: number
  caratteriPerSessione: number
  velocitaMediaDelleSessioni: number | null
  primoGiorno: string | null
  ultimoGiorno: string | null
  /** Il libro è finito (c'è un «finito» nella storia, dopo la prima lettura). */
  finito: boolean
  giorni: string[]
  giorniConLettura: number
  /** Il tempo letto diviso tutto il periodo, fra 0 e 1. */
  conquista: number | null
  /** Per ogni giorno del periodo: secondi letti, caratteri, sessioni, avanzamento (0-1). */
  perGiorno: { giorno: string; secondi: number; caratteri: number; sessioni: number; avanzamento: number | null }[]
  giornoDOro: { giorno: string; secondi: number; caratteri: number; sessioni: number } | null
  /** Minuti per ora del giorno (0-23), dall'ora d'inizio della riga. */
  minutiPerOra: number[]
  /** Minuti per giorno della settimana, da lunedì. */
  minutiPerGiornoDellaSettimana: number[]
  /** Le posizioni sono tutte esatte (righe dei formati 2 e 3 convertite): altrimenti la mappa è stimata. */
  posizioniEsatte: boolean
  stanchezza: FasciaDellaStanchezza[]
}

/** Una lettura di un altro libro: chi l'ha letta e quando (A7k). */
export interface LetturaAltrove {
  source_id: number
  at: string
}

/** Gli istanti delle letture altrove, per lettore, in ordine. */
function istantiPerFonte(altriLibri: LetturaAltrove[]): Map<number, number[]> {
  const per = new Map<number, number[]>()
  for (const l of altriLibri) {
    const t = Date.parse(l.at)
    if (Number.isNaN(t)) continue
    const v = per.get(l.source_id)
    if (v) v.push(t)
    else per.set(l.source_id, [t])
  }
  for (const v of per.values()) v.sort((a, b) => a - b)
  return per
}

/** C'è un istante di `ordinati` strettamente fra `da` e `a`? */
function qualcunoFra(ordinati: number[] | undefined, da: number, a: number): boolean {
  if (!ordinati || !ordinati.length) return false
  let basso = 0
  let alto = ordinati.length
  while (basso < alto) {
    const mezzo = (basso + alto) >> 1
    if (ordinati[mezzo] <= da) basso = mezzo + 1
    else alto = mezzo
  }
  return basso < ordinati.length && ordinati[basso] < a
}

export function statisticheDelLibro(
  righe: RigaDiLettura[],
  fonti: FonteDiLetturaMinima[],
  imp: ImpostazioniDeiConti,
  finiti: FinitoMinimo[] = [],
  altriLibri: LetturaAltrove[] = []
): StatisticheDelLibro {
  const altrove = istantiPerFonte(altriLibri)
  const tipoDellaFonte = new Map(fonti.map((f) => [f.id, f.type]))
  const scartate: Record<MotivoDelloScarto, number> = { not_reading: 0, source: 0, too_slow: 0, too_fast: 0 }
  const contate: RigaDiLettura[] = []
  for (const r of righe) {
    const motivo = motivoDelloScarto(r, tipoDellaFonte, imp)
    if (motivo) scartate[motivo] += 1
    else contate.push(r)
  }
  contate.sort((a, b) => Date.parse(a.at) - Date.parse(b.at) || a.id - b.id)

  // Le sessioni.
  const sessioni: Sessione[] = []
  // Per la curva della stanchezza: la sessione di ogni riga.
  const sessioneDellaRiga = new Map<number, Sessione>()
  const aperte = new Map<string, Sessione>()
  const ultimaDellaFonte = new Map<number, Sessione>()
  // L'inizio dell'ultima riga senza numero di ogni lettore: il cambio di
  // libro si cerca fra lei e la riga nuova.
  const ultimoInizioDellaFonte = new Map<number, number>()
  for (const r of contate) {
    const inizio = new Date(r.at)
    const fine = new Date(inizio.getTime() + r.duration * 1000)
    const c = caratteriDellaRiga(r)
    let s: Sessione | undefined
    if (r.session != null) {
      s = aperte.get(`${r.source_id}:${r.session}`)
    } else {
      const ultima = ultimaDellaFonte.get(r.source_id)
      // `ultimaDellaFonte` tiene solo sessioni di righe senza numero: una
      // riga numerata in mezzo la chiude (vedi sotto).
      const cambioDiLibro =
        ultima != null &&
        qualcunoFra(altrove.get(r.source_id), ultimoInizioDellaFonte.get(r.source_id) ?? 0, inizio.getTime())
      if (ultima && !cambioDiLibro && (inizio.getTime() - ultima.fine.getTime()) / 1000 < PAUSA_FRA_SESSIONI_SECONDI) {
        s = ultima
      }
    }
    if (!s) {
      s = { fonte: r.source_id, idRighe: [], inizio, fine, secondi: 0, caratteri: 0, secondiConCaratteri: 0, giorno: giornoDiLettura(inizio) }
      sessioni.push(s)
      if (r.session != null) aperte.set(`${r.source_id}:${r.session}`, s)
    }
    if (fine > s.fine) s.fine = fine
    sessioneDellaRiga.set(r.id, s)
    s.idRighe.push(r.id)
    s.secondi += secondiDellaRiga(r)
    if (c != null) {
      s.caratteri += c
      s.secondiConCaratteri += secondiDellaRiga(r)
    }
    if (r.session == null) {
      ultimaDellaFonte.set(r.source_id, s)
      ultimoInizioDellaFonte.set(r.source_id, inizio.getTime())
    } else ultimaDellaFonte.delete(r.source_id)
  }

  let secondi = 0
  let caratteri = 0
  let secondiConCaratteri = 0
  const perGiornoMappa = new Map<string, { secondi: number; caratteri: number }>()
  const minutiPerOra = Array.from({ length: 24 }, () => 0)
  const minutiPerGiornoDellaSettimana = Array.from({ length: 7 }, () => 0)
  const avanzamentoDelGiorno = new Map<string, number>()
  for (const r of contate) {
    const inizio = new Date(r.at)
    const giorno = giornoDiLettura(inizio)
    const c = caratteriDellaRiga(r)
    secondi += secondiDellaRiga(r)
    if (c != null) {
      caratteri += c
      secondiConCaratteri += secondiDellaRiga(r)
    }
    const g = perGiornoMappa.get(giorno) ?? { secondi: 0, caratteri: 0 }
    g.secondi += secondiDellaRiga(r)
    g.caratteri += c ?? 0
    perGiornoMappa.set(giorno, g)
    minutiPerOra[inizio.getHours()] += secondiDellaRiga(r) / 60
    minutiPerGiornoDellaSettimana[giornoDellaSettimana(giorno)] += secondiDellaRiga(r) / 60
  }
  // L'avanzamento guarda anche le righe scartate per velocità o per lettore:
  // dove si è arrivati è un fatto, anche se quel tratto non è lettura.
  for (const r of righe) {
    if (r.type !== 'page' && r.type !== 'note') continue
    let frazione: number | null = null
    if (r.conversion_status === 'exact' && r.char_end != null && r.book_chars) frazione = r.char_end / r.book_chars
    else if (r.page != null && r.pages) frazione = r.page / r.pages
    if (frazione == null) continue
    const giorno = giornoDiLettura(new Date(r.at))
    avanzamentoDelGiorno.set(giorno, Math.max(avanzamentoDelGiorno.get(giorno) ?? 0, Math.min(1, frazione)))
  }

  const giorniLetti = [...perGiornoMappa.keys()].sort()
  const primoGiorno = giorniLetti[0] ?? null
  const fineLettura = giorniLetti[giorniLetti.length - 1] ?? null
  const finitiDopo = finiti.map((f) => f.day).filter((d) => primoGiorno != null && d >= primoGiorno).sort()
  const finito = finitiDopo.length > 0
  let ultimoGiorno = fineLettura
  if (finito && fineLettura != null) {
    const ultimoFinito = finitiDopo[finitiDopo.length - 1]
    ultimoGiorno = ultimoFinito > fineLettura ? ultimoFinito : fineLettura
  }
  const giorni = primoGiorno && ultimoGiorno ? giorniFra(primoGiorno, ultimoGiorno) : []
  const sessioniPerGiorno = new Map<string, number>()
  for (const s of sessioni) sessioniPerGiorno.set(s.giorno, (sessioniPerGiorno.get(s.giorno) ?? 0) + 1)

  let avanti = 0
  let visto = false
  const perGiorno = giorni.map((giorno) => {
    if (avanzamentoDelGiorno.has(giorno)) {
      avanti = Math.max(avanti, avanzamentoDelGiorno.get(giorno) ?? 0)
      visto = true
    }
    const g = perGiornoMappa.get(giorno)
    return {
      giorno,
      secondi: g?.secondi ?? 0,
      caratteri: g?.caratteri ?? 0,
      sessioni: sessioniPerGiorno.get(giorno) ?? 0,
      avanzamento: visto ? avanti : null,
    }
  })

  let giornoDOro: StatisticheDelLibro['giornoDOro'] = null
  for (const g of perGiorno) {
    if (g.secondi > 0 && (!giornoDOro || g.secondi > giornoDOro.secondi)) {
      giornoDOro = { giorno: g.giorno, secondi: g.secondi, caratteri: g.caratteri, sessioni: g.sessioni }
    }
  }

  // La curva della stanchezza: ogni riga con caratteri nella fascia dei suoi
  // minuti dall'inizio della sessione.
  const stanchezza: FasciaDellaStanchezza[] = FASCE_DELLA_STANCHEZZA.map(([da, a]) => ({
    da, a, secondi: 0, caratteri: 0, velocita: null,
  }))
  for (const r of contate) {
    const c = caratteriDellaRiga(r)
    const s = sessioneDellaRiga.get(r.id)
    if (c == null || !s) continue
    const minuti = (Date.parse(r.at) - s.inizio.getTime()) / 60000
    const fascia = stanchezza.find((f) => minuti >= f.da && minuti < f.a)
    if (!fascia) continue
    fascia.secondi += secondiDellaRiga(r)
    fascia.caratteri += c
  }
  for (const f of stanchezza) {
    f.velocita = f.secondi >= MINIMO_PER_FASCIA_SECONDI ? (f.caratteri / f.secondi) * 3600 : null
  }

  const sessioniConCaratteri = sessioni.filter((s) => s.secondiConCaratteri > 0)
  return {
    righeContate: contate.length,
    righeScartate: scartate,
    secondi,
    caratteri,
    velocita: secondiConCaratteri > 0 ? (caratteri / secondiConCaratteri) * 3600 : null,
    sessioni,
    durataMediaSessione: sessioni.length ? secondi / sessioni.length : 0,
    caratteriPerSessione: sessioni.length ? caratteri / sessioni.length : 0,
    velocitaMediaDelleSessioni: sessioniConCaratteri.length
      ? sessioniConCaratteri.reduce((a, s) => a + (s.caratteri / s.secondiConCaratteri) * 3600, 0) /
        sessioniConCaratteri.length
      : null,
    primoGiorno,
    ultimoGiorno,
    finito,
    giorni,
    giorniConLettura: giorniLetti.length,
    conquista: giorni.length ? secondi / (giorni.length * 86400) : null,
    perGiorno,
    giornoDOro,
    minutiPerOra,
    minutiPerGiornoDellaSettimana,
    posizioniEsatte:
      contate.length > 0 &&
      contate.every((r) => r.format >= 2 && r.origin !== 'koreader_import' && r.conversion_status === 'exact'),
    stanchezza,
  }
}
