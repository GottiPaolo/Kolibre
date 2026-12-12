// "Letto": la colonna con cui Kolibre sa se un libro e' stato finito.
//
// Il nome vive qui e non sparso nelle pagine perche' e' una colonna
// personalizzata di Calibre come le altre — il backend la crea in ogni
// biblioteca (vedi connection.py::_ensure_read_flag_column) e da li' in poi
// e' modificabile, ordinabile e filtrabile dal codice generico che gia'
// gestisce le colonne personalizzate, senza casi speciali.
//
// Dalla 6.9 (11/12/2026) il valore e' PER PERSONA: il server tiene quello
// di chi guarda (tabella `user_books`), lo accende quando il lettore dichiara
// il libro finito, e scrive le modifiche fatte qui nella riga della persona,
// non nel libro. Il libro di `/api/v1/books` lo porta in `read`; per la
// tabella e le modifiche resta la colonna `#letto` (lib/bookFields.ts e
// lib/bookPatch.ts fanno la traduzione).
//
// Perche' esista una colonna invece di dedurlo dalle statistiche: nessuna
// misura automatica sa che un libro l'hai finito su carta, o che l'hai
// abbandonato e non lo riprenderai. La copertura puo' suggerire, non
// decidere.

import type { Book } from '@/types/library'

export const READ_FLAG_COLUMN = 'letto'

/** La chiave con cui il valore viaggia nei metadati: `#letto`. */
export const READ_FLAG_FIELD = `#${READ_FLAG_COLUMN}`

/**
 * Se il libro risulta letto, per chi guarda. Un valore mai impostato e'
 * "non letto": non c'e' un terzo stato, per scelta — la domanda e' una sola.
 * Il libro di `/api/v1/books` lo porta in un campo suo, `read` (tappa 3 del
 * piano API).
 */
export function risultaLetto(book: Pick<Book, 'read'> | undefined): boolean {
  return !!book?.read
}
