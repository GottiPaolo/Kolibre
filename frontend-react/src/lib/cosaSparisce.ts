// Che cosa sparisce eliminando dei libri, detto prima di eliminarli.
//
// **Perché esiste** (Paolo, F1, 30/11/2026). Eliminare un libro toglie tutto
// quello che gli appartiene: le note vanno nel cestino, le sessioni di
// lettura e le posizioni spariscono, i lettori che hanno il file lo tolgono
// alla prossima Sync. La finestra di conferma lo dice PRIMA, coi numeri —
// «12 note (nel cestino), 30 sessioni, 2 dispositivi» — dalla risposta di
// `POST /api/kolibre/books/deletion-impact`.
//
// Qui solo la parte che si può sbagliare senza accorgersene: quali voci si
// dicono e in che ordine. Una voce a zero non si dice («0 note» è rumore), e
// tutto a zero vuol dire che non c'è niente da aggiungere. Niente import,
// così la prova `prove/avvisi_prima_di_eliminare_e_traslocare.ts` carica
// questo file direttamente dal sorgente.

export interface ImpactCounts {
  notes: number
  sessions: number
  positions: number
  devices: number
}

export type ImpactKey = keyof ImpactCounts

/** L'ordine in cui si dicono: prima quello che una persona ha scritto. */
const ORDER: ImpactKey[] = ['notes', 'sessions', 'positions', 'devices']

/** Le voci da dire, nell'ordine, senza quelle a zero. */
export function impactParts(counts: ImpactCounts | null | undefined): { key: ImpactKey; n: number }[] {
  if (!counts) return []
  return ORDER.filter((k) => (counts[k] ?? 0) > 0).map((k) => ({ key: k, n: counts[k] }))
}
