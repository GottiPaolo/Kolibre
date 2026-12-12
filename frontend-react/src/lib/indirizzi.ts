// Gli indirizzi del sito per un libro, una biblioteca, una nota, un autore.
//
// **Da zero.** Dalla 2.0 ogni libro ha un id unico in tutto Kolibre
// (`books.id`), e l'indirizzo di un libro e' quello (decisioni Q7 e Q9 del
// 03/12/2026):
//
//     /libreria                    una biblioteca (la sua cartella)
//     /libreria/1033               un libro
//     /libreria/1033/n/58211       una nota
//     /autori/412                  un autore
//
// Sono gli stessi indirizzi che il pulsante «Copia il link» mette negli
// appunti: l'indirizzo interno e quello condivisibile coincidono. La forma
// la decide il server (`backend/app/services/link_condivisibile.py`); qui
// c'e' solo il modo di scriverla per navigare senza chiedergliela ogni
// volta, e la regola di che cosa fare quando la biblioteca nell'indirizzo
// non e' quella del libro.
//
// **L'id decide.** La biblioteca nell'indirizzo e' un pezzo di gerarchia
// per chi legge, non serve a trovare il libro. Se non coincide (un libro
// traslocato in un'altra biblioteca, un link scritto a mano) la pagina
// mostra il libro e sostituisce l'indirizzo con quello giusto, senza
// aggiungere un passo alla cronologia.
//
// Niente import: le prove (`prove/indirizzi_dei_libri.ts`) caricano questo
// file direttamente dal sorgente.

/**
 * Il nome della cartella **cosi' com'e'**, in forma percentuale, come lo
 * scrive il server (`quote(cartella, safe="")` in Python): oltre a quello
 * che codifica `encodeURIComponent`, anche `!'()*`. Cosi' l'indirizzo che il
 * sito compone e quello che il server restituisce sono la stessa stringa.
 */
export function pezzoDellaBiblioteca(cartella: string): string {
  return encodeURIComponent(cartella).replace(
    /[!'()*]/g,
    (c) => '%' + c.charCodeAt(0).toString(16).toUpperCase(),
  )
}

export function percorsoDellaBiblioteca(cartella: string): string {
  return `/${pezzoDellaBiblioteca(cartella)}`
}

export function percorsoDelLibro(cartella: string, id: number): string {
  return `${percorsoDellaBiblioteca(cartella)}/${id}`
}

export function percorsoDellaNota(cartella: string, idLibro: number, idNota: number): string {
  return `${percorsoDelLibro(cartella, idLibro)}/n/${idNota}`
}

export function percorsoDellAutore(id: number): string {
  return `/autori/${id}`
}

/** Un id scritto in un indirizzo: un intero positivo, cifre e basta. */
export function idDallIndirizzo(pezzo: string | undefined | null): number | null {
  if (!pezzo || !/^[0-9]+$/.test(pezzo)) return null
  const n = Number(pezzo)
  return Number.isSafeInteger(n) && n > 0 ? n : null
}

/** Che cosa deve fare la pagina di un libro con l'indirizzo che ha. */
export type DecisioneSullIndirizzo =
  /** L'indirizzo e' gia' quello giusto: si mostra il libro e basta. */
  | { azione: 'mostra' }
  /** Il libro c'e' ma in un'altra biblioteca: si mostra e si sostituisce
   *  l'indirizzo (`replace`, niente passo nella cronologia). */
  | { azione: 'sostituisci'; percorso: string; cartella: string }
  /** Non si sa ancora: bisogna chiedere al server (links/resolve). */
  | { azione: 'chiedi' }
  /** Il server ha risposto che il libro non c'e' (o non si vede). */
  | { azione: 'sparito'; motivo: string | null }

/**
 * La regola della pagina di un libro, senza React per poterla provare.
 *
 * - `cartellaNellIndirizzo`: il primo pezzo dell'indirizzo, gia' decodificato;
 * - `cartellaDelLibro`: la biblioteca del libro, se la si sa gia' (il libro
 *   e' stato trovato nell'elenco della biblioteca dell'indirizzo, oppure la
 *   risposta del server l'ha detta); `undefined` se non la si sa ancora;
 * - `risolto`: la risposta di `GET /api/v1/links/resolve`, se c'e' (coi
 *   nomi di v1: `found`, `library_slug`, `book_id`, `reason`).
 *
 * Il libro trovato nella biblioteca dell'indirizzo vince subito; altrimenti
 * decide il server, che conosce la biblioteca di ogni id e i permessi.
 */
export function decidiIndirizzoDelLibro(args: {
  cartellaNellIndirizzo: string
  id: number
  trovatoNellaBibliotecaDellIndirizzo: boolean
  risolto?: { found: boolean; library_slug?: string | null; book_id?: number | null; reason?: string | null } | null
}): DecisioneSullIndirizzo {
  const { cartellaNellIndirizzo, id, trovatoNellaBibliotecaDellIndirizzo, risolto } = args
  if (trovatoNellaBibliotecaDellIndirizzo) return { azione: 'mostra' }
  if (!risolto) return { azione: 'chiedi' }
  if (!risolto.found || !risolto.library_slug || risolto.book_id !== id) {
    return { azione: 'sparito', motivo: risolto.reason ?? null }
  }
  if (risolto.library_slug === cartellaNellIndirizzo) return { azione: 'mostra' }
  return {
    azione: 'sostituisci',
    cartella: risolto.library_slug,
    percorso: percorsoDelLibro(risolto.library_slug, id),
  }
}
