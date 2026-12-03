// Che cosa sparisce eliminando dei libri, detto prima di eliminarli.
//
// **Perché esiste** (F1, 30/11/2026). Eliminare un libro tocca tutto
// quello che gli appartiene: note, sessioni di lettura, posizioni, mappe di
// copertura, letture di pagina, e le copie sui lettori. La finestra di
// conferma lo dice PRIMA, coi numeri — «12 note, 30 sessioni, 2
// dispositivi» — dalla risposta di `POST /api/kolibre/books/deletion-impact`.
//
// **I due momenti** (cestino dei libri, Kolibre 2.0, D10). «Elimina» mette
// il libro nel cestino per 30 giorni: i conti dicono che cosa si NASCONDE, e
// torna col ripristino. «Elimina definitivamente», dal cestino, e' la
// cancellazione vera: gli stessi conti dicono che cosa SPARISCE. La frase che
// lo spiega la scrive la finestra nella lingua di chi legge, dai conti
// (quella del server, `explanation`, e' in inglese come ogni suo testo).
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
  coverage: number
  page_reads: number
  devices: number
}

/** Quale dei due momenti: nel cestino, o per sempre. */
export type DeletionMode = 'trash' | 'forever'

export type ImpactKey = keyof ImpactCounts

/** L'ordine in cui si dicono: prima quello che una persona ha scritto. */
const ORDER: ImpactKey[] = ['notes', 'sessions', 'positions', 'coverage', 'page_reads', 'devices']

/**
 * Le voci da dire, nell'ordine, senza quelle a zero.
 *
 * Nel cestino (`mode` "trash") i dispositivi non si dicono fra i conti: la
 * copia sul lettore si toglie subito, non si «mette da parte» come note e
 * letture, e lo dice gia' l'avviso dei dispositivi, coi loro nomi. Nella
 * cancellazione vera si dicono: sono i lettori che ricevono l'ordine di
 * togliere le statistiche.
 */
export function impactParts(
  counts: ImpactCounts | null | undefined,
  mode: DeletionMode = 'forever',
): { key: ImpactKey; n: number }[] {
  if (!counts) return []
  return ORDER.filter((k) => !(mode === 'trash' && k === 'devices'))
    .filter((k) => (counts[k] ?? 0) > 0)
    .map((k) => ({ key: k, n: counts[k] }))
}
