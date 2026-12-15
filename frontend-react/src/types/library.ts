// Domain types per la pagina Libreria.
//
// **Dal 05/11/2026 i tipi delle risposte di books/libraries NON sono più
// scritti a mano**: arrivano dallo schema generato. Prima lo erano, perché il
// backend non dichiarava la forma di quelle risposte (nello schema
// risultavano `unknown`), e un tipo scritto a mano contro un server che tace
// è una supposizione che invecchia da sola: l'ha dimostrato
// `FulltextStatus`, a cui mancava un campo su quattro — e quel campo il
// server lo mandava da sempre.
//
// Quello che resta scritto a mano qui sotto è deliberato, e di due specie:
// tipi che il server non produce affatto (stato della pagina, forme del
// lettore), e restringimenti che il client sa e lo schema non può dire
// (`format: 'EPUB' | 'PDF'`) — vedi i commenti
// sui singoli casi.
import type { components } from '@/api/schema'

/**
 * Una biblioteca come la vede **chi sta guardando**, da `GET /api/v1/libraries`
 * (tappa 3 del piano API, gruppo 2): `slug` e' la cartella (il pezzo
 * d'indirizzo del sito e il `library_slug` delle altre rotte), `is_default`
 * la prima dell'ordine. I campi `can_*` non descrivono la biblioteca ma il
 * permesso di chi ha fatto la richiesta. Il percorso sul disco del server
 * non arriva piu'.
 */
export type Library = components['schemas']['Library']

export type CustomColumnDatatype = 'text' | 'enumeration' | 'datetime' | 'float' | 'rating' | 'int' | 'bool'

export interface CustomColumn {
  id: number
  label: string
  name: string
  datatype: CustomColumnDatatype
  display: Record<string, unknown>
}

/**
 * Un libro come arriva da `/api/v1/books` (tappa 3 del piano API).
 *
 * `authors` e `languages` sono elenchi; le colonne personalizzate stanno in
 * `custom_fields` ({etichetta senza #: valore}), tranne le pagine
 * (`page_count`) e «Letto» (`read`, di chi guarda), che hanno un campo
 * loro. `cover_thumbnail_url` e' nullo senza copertina vera; le date
 * `*_at` sono istanti UTC con la Z. Come leggerli per mostrarli lo dice
 * lib/bookFields.ts, in un posto solo.
 */
export type Book = components['schemas']['Book']

/** Il libro col dettaglio: in piu' la descrizione, gia' ripulita. */
export type BookDetail = components['schemas']['BookDetail']

/**
 * Le letture di un libro.
 *
 * Due campi si somigliano e non sono la stessa cosa: `fraction_read` è
 * **quanto** si è letto (rileggendo supera 1), `coverage` è **fin dove** si è
 * arrivati (non supera mai 1).
 */
export type BookStats = components['schemas']['BookReadingStats']

export type TocEntry = components['schemas']['TocEntry']

/**
 * `format` qui è ristretto a mano: il server manda una stringa, e sono
 * sempre questi due perché l'indice si legge solo da un EPUB o da un PDF
 * (`_resolve_toc_target`). Il restringimento serve a far scegliere al
 * compilatore fra le due forme delle destinazioni, qui sotto.
 */
export type TocResponse = components['schemas']['BookToc'] & {
  format: 'EPUB' | 'PDF'
}

export interface TocDestinationsEpub {
  format: 'EPUB'
  files: { href: string; anchors: string[] }[]
}
export interface TocDestinationsPdf {
  format: 'PDF'
  page_count: number
}
export type TocDestinations = TocDestinationsEpub | TocDestinationsPdf

/**
 * Un candidato della ricerca dei metadati (`/api/v1/books/{id}/metadata-candidates`).
 * `level` e' `work` quando i valori sono dell'OPERA (Wikidata) e non
 * dell'edizione posseduta; `candidate_id` si passa ad `apply-metadata`.
 */
export type MetadataCandidate = components['schemas']['MetadataCandidate']

// La forma v1 di `/api/v1/books/{id}/convert-info` (fino allo stacco della 7a
// qui c'era quella della rotta vecchia, `InfoConversione`).
export type ConvertInfo = components['schemas']['ConvertInfo']

// Una riga per libro con almeno una posizione di lettura registrata.
// `progress` (da 0 a 1) è già la posizione "vincente" tra tutti i dispositivi
// (l'ultimo che ha scritto, stile kosync): nessuna combinazione
// multi-dispositivo da fare lato client.
export type ReadingProgressEntry = components['schemas']['ReadingProgressItem']

// Un risultato di GET /api/v1/fulltext/search. `snippet_html` è già
// sicuro da renderizzare direttamente (il backend fa html.escape() sul testo
// grezzo PRIMA di reintrodurre solo i tag <b>/</b> letterali per
// l'evidenziazione — vedi backend/app/services/fulltext_index.py,
// snippet_to_html): nessun contenuto del libro può iniettare markup arbitrario.
export type FulltextSearchResult = components['schemas']['FulltextHit']
