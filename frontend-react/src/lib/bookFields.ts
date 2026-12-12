// I campi del libro di `/api/v1/books` letti come li mostra il sito.
//
// **Perche' questo modulo.** Fino alla tappa 3 del piano API il sito
// leggeva il libro della rotta vecchia (`LibroInElenco`): l'autore come una
// stringa sola, le colonne personalizzate come chiavi `#etichetta` sul libro
// stesso, la copertina sempre valorizzata, le date gia' tagliate al giorno
// locale. Il libro di v1 (`Book`, backend/app/schemas_v1.py) dice le stesse
// cose in un'altra forma: `authors` e' un elenco, le colonne stanno in
// `custom_fields`, «Letto» e le pagine hanno un campo loro, la miniatura e'
// nulla senza copertina vera, le date sono istanti UTC con la Z.
//
// Qui stanno le letture che riportano quella forma a cio' che la pagina
// mostrava prima, in un posto solo: tabella, griglia, pannello, Navigatore
// e ordinamento leggono da qui, cosi' lo stesso libro si vede uguale
// dappertutto. Funzioni pure, senza import di React o del client: le prova
// `prove/il_libro_v1.ts`.
import type { Book } from '@/types/library'
import { isoLocale } from './format'

/** L'etichetta della colonna «Letto», che dalla 6.9 e' per persona. */
const READ_LABEL = 'letto'
/** L'etichetta della colonna delle pagine, che dalla tappa 2 e' un campo vero. */
const PAGES_LABEL = 'pages'

/**
 * Gli autori in una stringa, come la mandava la rotta vecchia: separati da
 * « & », con un «&» dentro un nome scritto «&&» (la regola di Calibre,
 * backend/app/calibre/functions.py::authors_to_string). Cosi' la stringa
 * torna nell'elenco con `splitAuthorNames` senza perdere niente.
 */
export function bookAuthor(book: Pick<Book, 'authors'>): string {
  return (book.authors ?? []).map((a) => a.replace(/&/g, '&&')).join(' & ')
}

/** I formati del libro, solo i nomi (`EPUB`, `PDF`...). */
export function bookFormats(book: Pick<Book, 'formats'>): string[] {
  return (book.formats ?? []).map((f) => f.format)
}

/** Quanto pesano tutti i file del libro, in byte (la colonna «Dimensione»). */
export function bookSize(book: Pick<Book, 'formats'>): number {
  return (book.formats ?? []).reduce((somma, f) => somma + (f.size_bytes ?? 0), 0)
}

/** La prima lingua del libro, o null: la rotta vecchia ne mandava una sola. */
export function bookLanguage(book: Pick<Book, 'languages'>): string | null {
  return book.languages?.[0] ?? null
}

/**
 * La miniatura da mostrare. `cover_thumbnail_url` e' nulla per un libro
 * senza copertina vera; il sito pero' una copertina la mostra sempre, quella
 * costruita da titolo e autore, che la stessa rotta della miniatura
 * risponde da sola. Chi deve sapere se la copertina e' vera guarda
 * `has_cover`.
 */
export function bookCoverUrl(book: Pick<Book, 'id' | 'cover_thumbnail_url'>): string {
  return book.cover_thumbnail_url ?? `/api/v1/books/${book.id}/cover/thumbnail`
}

/**
 * Il valore di una colonna personalizzata, per chiave `#etichetta`, nella
 * forma in cui la ricerca del server lo confronta come testo
 * (backend/app/catalog/door_query.py, `CUSTOM_VALUE_AS_TEXT`).
 *
 * **Perche' quella forma.** Sotto la soglia di impaginazione il browser
 * filtra da se' (lib/libraryQuery.ts), sopra lo fa il server: la stessa
 * ricerca deve dare lo stesso risultato da tutte e due le parti (la prova
 * `ricerca_fedele`). Il server confronta una spunta come `1`/`0` e una data
 * come il giorno (a mezzanotte) o «AAAA-MM-GG HH:MM:SS+00:00»; v1 le manda
 * come `true`/`false` e come istante con la Z. Qui si riportano alla forma
 * del confronto, che e' anche quella che la tabella e il Navigatore
 * mostravano con la rotta vecchia.
 *
 * Due colonne non stanno piu' in `custom_fields`: le pagine (`page_count`)
 * e «Letto» (`read`, di chi guarda). Per «Letto» un libro letto vale `1` e
 * uno non letto `null`, non `0`: la tabella mostrava «—», e il Navigatore
 * non aveva una voce per «non letto».
 */
export function bookCustomValue(book: Book, key: string): unknown {
  const label = key.startsWith('#') ? key.slice(1) : key
  if (label === READ_LABEL) return book.read ? 1 : null
  if (label === PAGES_LABEL) return book.page_count ?? null
  return comeNelConfronto(book.custom_fields?.[label] ?? null)
}

const ISTANTE_Z = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})Z$/

function comeNelConfronto(valore: unknown): unknown {
  if (typeof valore === 'boolean') return valore ? 1 : 0
  if (typeof valore === 'string') {
    const m = ISTANTE_Z.exec(valore)
    if (m) return m[2] === '00:00:00' ? m[1] : `${m[1]} ${m[2]}+00:00`
  }
  return valore
}

/**
 * Il giorno di calendario LOCALE (`AAAA-MM-GG`) di un istante del server.
 *
 * Le date «aggiunto» e «modificato» la rotta vecchia le mandava gia' come
 * giorno nel fuso del server; v1 manda l'istante con la Z. Tagliarlo ai
 * primi dieci caratteri darebbe il giorno UTC: un libro aggiunto alle 00:30
 * in Italia risulterebbe aggiunto il giorno prima. Un testo che e' gia' un
 * giorno (le date di pubblicazione) resta com'e'.
 */
export function localDay(value: string | null | undefined): string | null {
  if (!value) return null
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value
  const istante = new Date(value)
  if (Number.isNaN(istante.getTime())) return value
  return isoLocale(istante)
}
