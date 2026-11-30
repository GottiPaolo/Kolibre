// La copia in un'altra biblioteca e i doppioni (26/11/2026).
//
// Prima di copiare, il SERVER guarda se la destinazione ha già lo stesso
// file (SHA-256 identico per uno stesso formato: vedi
// backend/app/services/duplicates.py, gia_nella_biblioteca). Se c'è non
// copia niente e risponde 409 con questo corpo:
//
//     {"detail": "...", "code": "already_in_target",
//      "existing_book_id": 12, "existing_title": "...", "format": "EPUB"}
//
// Un 409 con un altro `code` (o senza) resta un errore come gli altri: lo si
// riconosce dal campo, non dallo stato, perché lo stato da solo non basta a
// distinguerlo da un rifiuto vero.
//
// Niente import: la prova in `prove/copia_e_doppioni.ts` importa questo file
// direttamente dal sorgente.

export type CopyResult =
  | { status: 'copied'; bookId: number; formats: string[] }
  | { status: 'skipped'; existingBookId: number; existingTitle: string; format: string }

/** Il corpo del 409 «già presente», o null se il corpo è un'altra cosa. */
export function alreadyInTarget(body: unknown): Extract<CopyResult, { status: 'skipped' }> | null {
  if (!body || typeof body !== 'object') return null
  const b = body as Record<string, unknown>
  if (b.code !== 'already_in_target') return null
  return {
    status: 'skipped',
    existingBookId: typeof b.existing_book_id === 'number' ? b.existing_book_id : 0,
    existingTitle: typeof b.existing_title === 'string' ? b.existing_title : '',
    format: typeof b.format === 'string' ? b.format : '',
  }
}

/**
 * Il conto del riepilogo della copia in massa: «N copiati, M già presenti
 * (saltati), K falliti». `results` sono gli esiti delle richieste riuscite
 * (copiato o saltato), `failedCount` quante sono fallite.
 */
export function countCopyResults(results: readonly CopyResult[], failedCount: number) {
  let copied = 0
  let skipped = 0
  for (const r of results) {
    if (r.status === 'skipped') skipped++
    else copied++
  }
  return { copied, skipped, failed: failedCount }
}
