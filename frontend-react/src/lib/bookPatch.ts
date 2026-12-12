// I campi di una modifica di metadati, dal modulo del sito al corpo di
// `PATCH /api/v1/books/{id}` (e di `POST /api/v1/books/bulk-update`).
//
// **Perche' una traduzione.** I dialoghi dei metadati costruiscono i campi
// coi nomi della rotta vecchia, che erano anche i nomi del libro che il sito
// leggeva: `author` come una stringa sola («A & B»), `pubdate`, `language`
// (una lingua), le colonne personalizzate come `#etichetta`. v1 li chiama
// altrimenti (backend/app/api/books_v1.py, `_CAMPI`): `authors` e
// `languages` sono elenchi, `pub_date`, e le colonne stanno in
// `custom_fields` — tranne le pagine (`page_count`) e «Letto» (`read`, di chi
// guarda), che hanno un campo loro.
//
// **La regola della PATCH.** Un campo omesso non si tocca, un campo a `null`
// (o `[]`) si svuota: e' la stessa regola che i dialoghi seguivano con la
// rotta vecchia, quindi la traduzione porta solo le chiavi che riceve.
//
// Funzione pura: la prova `prove/la_modifica_dei_metadati.ts`.
import { splitAuthorNames } from './authorNames'

export interface V1BookFields {
  title?: unknown
  authors?: string[]
  series?: unknown
  series_index?: unknown
  tags?: unknown
  publisher?: unknown
  languages?: string[]
  pub_date?: unknown
  rating?: unknown
  description?: unknown
  identifiers?: unknown
  page_count?: unknown
  read?: boolean
  custom_fields?: Record<string, unknown>
  [altro: string]: unknown
}

/** I campi con lo stesso nome nelle due forme. */
const STESSO_NOME = new Set(['title', 'series', 'series_index', 'tags', 'publisher', 'rating', 'description', 'identifiers'])

export function toV1BookFields(fields: Record<string, unknown>): V1BookFields {
  const v1: V1BookFields = {}
  for (const [chiave, valore] of Object.entries(fields)) {
    if (STESSO_NOME.has(chiave)) {
      v1[chiave] = valore
    } else if (chiave === 'author') {
      // La stringa «A & B» (con «&&» per un «&» dentro un nome) torna
      // elenco; vuota o null svuota gli autori.
      v1.authors = typeof valore === 'string' ? splitAuthorNames(valore) : []
    } else if (chiave === 'pubdate') {
      v1.pub_date = valore
    } else if (chiave === 'language') {
      // Una lingua sola, al posto di tutte: come faceva la rotta vecchia.
      v1.languages = typeof valore === 'string' && valore.trim() ? [valore.trim()] : []
    } else if (chiave === '#letto') {
      v1.read = valore === true || valore === 1 || valore === 'true'
    } else if (chiave === '#pages') {
      v1.page_count = valore
    } else if (chiave.startsWith('#')) {
      ;(v1.custom_fields ??= {})[chiave.slice(1)] = valore
    } else {
      // Un nome che non si conosce passa com'e': v1 risponde 422 coi campi
      // ammessi, e il dialogo mostra il messaggio. Meglio di un campo
      // perso in silenzio.
      v1[chiave] = valore
    }
  }
  return v1
}
