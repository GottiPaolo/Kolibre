// Funzioni pure per le statistiche sugli autori (la scheda Libreria e i libri
// finiti della scheda Lettura) e la durata in parole. Dal 26/12/2026 (A7f)
// le funzioni che lavoravano sulle sessioni sono andate via con la scheda
// Lettura vecchia: la pagina nuova ha le sue in lib/.
import type { Valori } from '@/lib/i18n'
import type { components } from '@/api/schema'

type Traduci = (chiave: string, valori?: Valori) => string

export function formatDurationHuman(totalSeconds: number): string {
  const mins = Math.round((totalSeconds || 0) / 60)
  const h = Math.floor(mins / 60)
  const m = mins % 60
  return h > 0 ? `${h}h ${m}m` : `${m}m`
}

// Le statistiche di CATALOGO non si calcolano piu' qui: le conta il server
// (stats_service.panoramica_biblioteca, GET /stats/library-overview). Il
// browser le ricavava dai libri, e per farlo doveva scaricare il catalogo
// intero — quasi sei megabyte su una biblioteca da 5.843 libri, per un paio
// di chilobyte di conteggi. Sono state SPOSTATE, non duplicate: qui non ne
// resta nessuna copia.
//
// Resta invece tutto quello che sta sotto, che deriva dalle sessioni di
// lettura e non dal catalogo.

export interface CountDatum {
  label: string
  count: number
  percent: number
}

// ── Statistiche sugli autori (dati Wikidata) ─────────────────────────────
//
// Sono PESATE SUI LIBRI, non sul numero di autori. Le due cose rispondono a
// domande diverse e la seconda inganna: un autore con quindici volumi e uno
// con un opuscolo contano uguale, e "chi sta nella mia libreria" finisce per
// somigliare poco a "che cosa leggo". Misurato sulla biblioteca reale, la
// differenza è vistosa.
//
// Ogni funzione ignora gli autori senza il dato invece di contarli come
// "ignoto": la percentuale che restituisce è quindi calcolata SUL NOTO, e il
// chiamante mostra separatamente quanta parte della libreria è coperta —
// altrimenti "6% donne" e "6% donne, ma di un terzo non sappiamo nulla"
// avrebbero lo stesso aspetto.

export interface AuthorFacetSlice {
  label: string
  books: number
  percent: number
}

interface AuthorLike {
  book_count: number
  gender: string | null
  nationality: string[]
  birth_date: string | null
  death_date: string | null
  occupations: string[]
}

function facet(authors: AuthorLike[], valuesOf: (a: AuthorLike) => string[], limit?: number): AuthorFacetSlice[] {
  const byLabel = new Map<string, number>()
  let known = 0
  for (const a of authors) {
    const values = valuesOf(a)
    if (values.length === 0) continue
    known += a.book_count
    // Un autore con più cittadinanze conta per ciascuna: la somma delle fette
    // può superare il totale, ed è corretto così (Emma Goldman è russa E
    // statunitense, non mezza di ciascuna).
    for (const v of values) byLabel.set(v, (byLabel.get(v) ?? 0) + a.book_count)
  }
  const out = [...byLabel.entries()]
    .map(([label, books]) => ({ label, books, percent: known ? (books / known) * 100 : 0 }))
    .sort((x, y) => y.books - x.books)
  return limit ? out.slice(0, limit) : out
}

export function authorGenderShare(authors: AuthorLike[]): AuthorFacetSlice[] {
  return facet(authors, (a) => (a.gender ? [a.gender] : []))
}

export function authorNationalityShare(authors: AuthorLike[], limit = 10): AuthorFacetSlice[] {
  return facet(authors, (a) => a.nationality, limit)
}

export function authorOccupationShare(authors: AuthorLike[], limit = 10): AuthorFacetSlice[] {
  return facet(authors, (a) => a.occupations, limit)
}

/** Secolo di nascita, come "XIX secolo". Dice l'epoca di ciò che si legge. */
export function authorCenturyShare(authors: AuthorLike[], t: Traduci): AuthorFacetSlice[] {
  const romano = ['', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X', 'XI', 'XII',
    'XIII', 'XIV', 'XV', 'XVI', 'XVII', 'XVIII', 'XIX', 'XX', 'XXI']
  // I secoli vanno in ordine di tempo, e per saperlo bisogna ricordarsi il
  // NUMERO: ordinare le etichette come testo mette il IX prima del V e il
  // XVI prima del XX, perché in ordine alfabetico è così che stanno i
  // numeri romani. Difetto visto guardando il grafico.
  const numeroDi = new Map<string, number>()
  return facet(authors, (a) => {
    const m = a.birth_date?.match(/^(-?\d{1,4})/)
    if (!m) return []
    const anno = parseInt(m[1], 10)
    if (!Number.isFinite(anno) || anno <= 0) return []
    const secolo = Math.floor((anno - 1) / 100) + 1
    const etichetta = romano[secolo]
      ? t('stats.library.century', { roman: romano[secolo] })
      : t('stats.library.centuryOrdinal', { n: secolo })
    numeroDi.set(etichetta, secolo)
    return [etichetta]
  }).sort((x, y) => (numeroDi.get(x.label) ?? 0) - (numeroDi.get(y.label) ?? 0))
}

/** Quanta parte della libreria ha il dato: la percentuale sopra è calcolata su questa. */
export function authorDataCoverage(authors: AuthorLike[], field: 'gender' | 'nationality' | 'birth_date'): {
  booksKnown: number
  booksTotal: number
  percent: number
} {
  let known = 0
  let total = 0
  for (const a of authors) {
    total += a.book_count
    const ok = field === 'nationality' ? a.nationality.length > 0 : !!a[field]
    if (ok) known += a.book_count
  }
  return { booksKnown: known, booksTotal: total, percent: total ? (known / total) * 100 : 0 }
}

/** Autori nati e senza data di morte: viventi. Pesato sui libri. */
export function livingAuthorsShare(authors: AuthorLike[]): { books: number; percent: number } {
  let viventi = 0
  let noti = 0
  for (const a of authors) {
    if (!a.birth_date) continue
    noti += a.book_count
    if (!a.death_date) viventi += a.book_count
  }
  return { books: viventi, percent: noti ? (viventi / noti) * 100 : 0 }
}

// ── Dai libri finiti all'anagrafica di chi li ha scritti ──────────────────

/** Un libro spuntato come letto, come lo manda GET /api/v1/stats/completed-books. */
// Dallo schema: un libro spuntato come letto, con l'anagrafica del suo
// autore già attaccata — è quello che serve alle statistiche su chi si legge
// (secoli, nazionalità, mestieri) senza interrogare gli autori uno per uno.
export type LibroLetto = components['schemas']['CompletedBook']

/**
 * Raggruppa i libri finiti per autore, nella forma che le funzioni di facet
 * degli autori già sanno leggere.
 *
 * Perché riusarle invece di riscriverle: la scheda Libreria risponde già a
 * «chi c'è nella mia libreria» con queste stesse funzioni, e la domanda qui è
 * la stessa su un insieme diverso — «chi ho FINITO». Due implementazioni della
 * stessa misura su due insiemi diversi sarebbero due occasioni di divergere.
 */
export function autoriDeiLibriLetti(libri: LibroLetto[]) {
  const per = new Map<string, {
    book_count: number
    gender: string | null
    nationality: string[]
    birth_date: string | null
    death_date: string | null
    occupations: string[]
  }>()
  for (const b of libri) {
    const a = per.get(b.author)
    if (a) {
      a.book_count += 1
      continue
    }
    per.set(b.author, {
      book_count: 1,
      gender: b.author_gender,
      nationality: b.author_nationality ? [b.author_nationality] : [],
      // Le funzioni di facet leggono `birth_date` come testo e ne prendono
      // l'anno: si ricompone la forma che si aspettano.
      birth_date: b.author_birth_year != null ? String(b.author_birth_year) : null,
      death_date: b.author_death_year != null ? String(b.author_death_year) : null,
      occupations: b.author_occupations,
    })
  }
  return [...per.values()]
}

/** Quanti libri finiti per autore, i primi `quanti`. */
export function libriLettiPerAutore(libri: LibroLetto[], quanti = 10): CountDatum[] {
  const per = new Map<string, number>()
  for (const b of libri) per.set(b.author, (per.get(b.author) ?? 0) + 1)
  const ordinati = [...per.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  const massimo = ordinati[0]?.[1] || 1
  return ordinati.slice(0, quanti).map(([label, count]) => ({
    label, count, percent: Math.round((count / massimo) * 100),
  }))
}

/**
 * I libri finiti per decennio di nascita dell'autore.
 *
 * Il gemello a secoli è `authorCenturyShare`, già esistente. Qui a decenni
 * perché sui dati veri i secoli dicono poco: 43 libri nell'Ottocento e 66 nel
 * Novecento sono due barre, e tutto quello che c'è da vedere — che la lettura
 * si concentra sugli anni 1870 e 1900-1920 — sta dentro quelle due.
 */
export function libriPerDecennioDiNascita(libri: LibroLetto[], t: Traduci): AuthorFacetSlice[] {
  const per = new Map<number, number>()
  let noti = 0
  for (const b of libri) {
    if (b.author_birth_year == null) continue
    noti += 1
    const dec = Math.floor(b.author_birth_year / 10) * 10
    per.set(dec, (per.get(dec) ?? 0) + 1)
  }
  return [...per.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([dec, books]) => ({
      label: dec < 0 ? t('stats.reading.yearBC', { year: -dec }) : String(dec),
      books,
      percent: noti ? (books / noti) * 100 : 0,
    }))
}
