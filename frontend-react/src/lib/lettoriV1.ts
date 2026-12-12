// L'inventario e la diagnostica di un lettore, letti dalle rotte v1.
//
// **Da zero.** Il plugin di Kolibre su un lettore KOReader manda al server,
// quando si sincronizza, due cose che il sito finora non mostrava:
//
//   * l'**inventario** della cartella dei libri: ogni file, con la sua
//     impronta, quanto se n'è letto e quante note ha. Il server lo
//     confronta con quello che sa (`GET /api/v1/devices/{id}/inventory`):
//     i libri che sul lettore stanno in più copie (e quale tenere), i
//     gruppi da guardare a mano, i file che non riconosce e, fra questi,
//     quelli con note da salvare;
//   * i **registri di diagnostica** (`GET /api/v1/devices/{id}/diagnostics`):
//     il `crash.log` di KOReader, ripulito, da leggere quando il lettore fa
//     qualcosa di strano.
//
// Le rotte c'erano, i pulsanti no: la tappa 3 del piano API le collega, in
// sola lettura (pages/Devices/InventarioEDiagnostica.tsx). Qui le funzioni
// pure che la scheda usa: quali conti del riassunto mostrare e in che
// ordine, e il nome di un file dal suo percorso sul lettore. File senza
// client e senza React: la prova prove/statistiche_e_lettori_v1.ts lo carica
// dal sorgente.

/** I conti del riassunto (schemas_v1_devices.InventorySummary). */
export interface RiassuntoInventario {
  files_read: number
  recognized: number
  books_in_multiple_copies: number
  extra_copies: number
  unknown: number
  to_save: number
  to_review: number
}

/** L'ordine in cui la scheda li legge: prima quanti file, poi i problemi. */
export const ORDINE_DEL_RIASSUNTO: (keyof RiassuntoInventario)[] = [
  'files_read', 'recognized', 'books_in_multiple_copies', 'extra_copies', 'to_review', 'unknown', 'to_save',
]

/**
 * Le voci del riassunto da mostrare: `files_read` e `recognized` sempre
 * (dicono quanto è grande la cartella), le altre solo se non sono zero — un
 * «0 file non riconosciuti» è rumore, e un elenco di zeri nasconde l'unico
 * numero che conta.
 */
export function vociDelRiassunto(r: RiassuntoInventario): { chiave: keyof RiassuntoInventario; n: number }[] {
  return ORDINE_DEL_RIASSUNTO
    .filter((k) => k === 'files_read' || k === 'recognized' || (r[k] ?? 0) > 0)
    .map((k) => ({ chiave: k, n: r[k] ?? 0 }))
}

/** Se l'inventario non ha niente da segnalare: nessun doppione, niente da
 *  guardare, nessun file sconosciuto. */
export function inventarioPulito(r: RiassuntoInventario): boolean {
  return r.books_in_multiple_copies === 0 && r.to_review === 0 && r.unknown === 0 && r.to_save === 0
}

/** Il nome di un file dal suo percorso sul lettore (`/mnt/onboard/x/Libro.epub`
 *  → `Libro.epub`); accetta anche le barre rovesciate. */
export function nomeDelFile(percorso: string): string {
  const pezzi = percorso.split(/[/\\]/).filter(Boolean)
  return pezzi.length ? pezzi[pezzi.length - 1] : percorso
}
