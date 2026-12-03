// Gli indirizzi del lettore web: `reader.html` per l'EPUB, `pdf-reader.html`
// per il PDF.
//
// **Da zero.** Il lettore web e' una pagina a se' (non una rotta
// dell'applicazione), e legge quello che deve aprire dalla query string:
// `bookId` (l'id del libro, `books.id`), `format`, il titolo per la finestra
// e, per l'EPUB, dove andare (`cfi`, `searchTerm`, `notaTesto`, `notaId`).
// Un file ancora in attesa di importazione si apre con `ingestId` al posto
// di `bookId`.
//
// **Niente `library`** (D7b, Kolibre 2.0). Fino alla 1.7 un libro si
// trovava solo con la coppia biblioteca + id, e l'indirizzo del lettore li
// portava tutti e due. Dalla 2.0 l'id e' unico in tutto Kolibre e basta da
// solo: la biblioteca nell'indirizzo era un avanzo che il lettore non usava
// piu'. Tutti gli indirizzi del lettore si compongono qui, cosi' l'avanzo
// non rientra da un punto dimenticato.
//
// Niente import: la prova (`prove/indirizzi_del_lettore.ts`) carica questo
// file direttamente dal sorgente.

/** Che cosa aprire nel lettore. */
export type AperturaDelLettore =
  | { bookId: number; ingestId?: undefined }
  | { ingestId: number | string; bookId?: undefined }

/** Dove andare dentro il libro (solo EPUB: il lettore PDF non ha un CFI). */
export interface PuntoNelLibro {
  cfi?: string | null
  searchTerm?: string | null
  /** Il testo di una nota: il ripiego quando l'ancora non porta dove deve. */
  notaTesto?: string | null
  notaId?: string | number | null
}

/** La pagina del lettore per un formato: `reader.html` o `pdf-reader.html`. */
export function paginaDelLettore(format: string): 'reader.html' | 'pdf-reader.html' {
  return format.toUpperCase() === 'PDF' ? 'pdf-reader.html' : 'reader.html'
}

/**
 * L'indirizzo (relativo alla radice del sito) che apre un libro, o un file
 * da importare, nel lettore web.
 *
 * Il testo della nota si taglia a `maxTesto` caratteri (300 di norma): finisce
 * in una query string, e le prime frasi bastano a ritrovare il passo.
 */
export function indirizzoDelLettore(
  cosa: AperturaDelLettore,
  format: string,
  title: string,
  punto?: PuntoNelLibro,
  maxTesto = 300,
): string {
  const q = new URLSearchParams()
  if (cosa.bookId != null) q.set('bookId', String(cosa.bookId))
  else q.set('ingestId', String(cosa.ingestId))
  q.set('format', format)
  if (title) q.set('title', title)
  if (punto && format.toUpperCase() === 'EPUB') {
    if (punto.cfi) q.set('cfi', punto.cfi)
    if (punto.searchTerm) q.set('searchTerm', punto.searchTerm)
    if (punto.notaTesto) q.set('notaTesto', punto.notaTesto.slice(0, maxTesto))
    if (punto.notaId != null) q.set('notaId', String(punto.notaId))
  }
  return `/${paginaDelLettore(format)}?${q.toString()}`
}

/**
 * L'id del libro dalla query string del lettore: un intero positivo, o
 * `null`. Un indirizzo senza `bookId` (o con un `bookId` storto) non apre
 * niente, e il lettore lo dice invece di chiedere al server il libro 0.
 */
export function libroDallIndirizzo(search: string): number | null {
  const v = new URLSearchParams(search).get('bookId')
  if (!v || !/^\d+$/.test(v)) return null
  const n = Number(v)
  return n > 0 ? n : null
}
