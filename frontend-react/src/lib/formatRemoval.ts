// «Elimina un formato» per più libri insieme (menu multiplo della Libreria,
// 26/11/2026).
//
// Due regole, che si decidono qui e non nel componente:
//
//   * il sottomenu offre i formati presenti in ALMENO UN libro della
//     selezione, ciascuno una volta sola (EPUB e epub sono lo stesso);
//   * un libro per cui quel formato è l'UNICO si salta SEMPRE: togliergli
//     l'ultimo file vorrebbe dire lasciare una scheda senza libro. Lo
//     rifiuta anche il server (CalibreLibrary.remove_format), ma il conto
//     della conferma deve dirlo PRIMA, e la richiesta non deve nemmeno
//     partire.
//
// Niente import: la prova in `prove/elimina_un_formato_in_blocco.ts` importa
// questo file direttamente dal sorgente.

// I formati come li porta il libro di `/api/v1/books`: `{format, size_bytes}`.
interface WithFormats {
  formats: readonly { format: string }[]
}

/** I formati della selezione, maiuscoli, senza ripetizioni, in ordine alfabetico. */
export function formatsInSelection(books: readonly WithFormats[]): string[] {
  const all = new Set<string>()
  for (const b of books) for (const f of b.formats ?? []) all.add(f.format.toUpperCase())
  return [...all].sort()
}

/**
 * Chi perde `format` e chi no:
 *   - `losing`: lo hanno e hanno almeno un altro formato;
 *   - `onlyFormat`: è il loro unico formato, si saltano;
 *   - `without`: non lo hanno, non c'è niente da fare.
 * Ciascuno nell'ordine della selezione.
 */
export function planFormatRemoval<T extends WithFormats>(books: readonly T[], format: string) {
  const wanted = format.toUpperCase()
  const losing: T[] = []
  const onlyFormat: T[] = []
  const without: T[] = []
  for (const b of books) {
    const formats = new Set((b.formats ?? []).map((f) => f.format.toUpperCase()))
    if (!formats.has(wanted)) without.push(b)
    else if (formats.size <= 1) onlyFormat.push(b)
    else losing.push(b)
  }
  return { losing, onlyFormat, without }
}
