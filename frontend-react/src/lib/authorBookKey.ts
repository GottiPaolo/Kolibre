// La chiave di un libro nella pagina di un autore: biblioteca + id.
//
// L'id da solo non basta. La pagina mostra i libri di TUTTE le biblioteche,
// e Calibre numera i libri biblioteca per biblioteca: il libro 12 di una e
// il libro 12 di un'altra sono due libri diversi con lo stesso id. Con la
// selezione indicizzata per id, sceglierne uno selezionava anche l'altro, e
// la modifica in blocco li scriveva entrambi (trovato il 26/11/2026).
//
// Il separatore è `#` e l'id sta in fondo: un id è sempre un numero, quindi
// due coppie diverse non possono dare la stessa chiave nemmeno se il nome
// della cartella contiene un `#`.
//
// Niente import: la prova in `prove/azioni_in_sequenza.ts` importa questo
// file direttamente dal sorgente.

export interface AuthorBookRef {
  id: number
  library: string
}

export function authorBookKey(book: AuthorBookRef): string {
  return `${book.library}#${book.id}`
}

// I bersagli della modifica in blocco: solo i libri la cui chiave è
// selezionata, ciascuno con la propria biblioteca.
export function selectedAuthorBooks(books: readonly AuthorBookRef[], selected: ReadonlySet<string>): AuthorBookRef[] {
  return books.filter((b) => selected.has(authorBookKey(b))).map((b) => ({ id: b.id, library: b.library }))
}
