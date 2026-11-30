// «Scarica metadati e copertine» per più libri: una procedura guidata, un
// libro dopo l'altro (26/11/2026).
//
// Per ogni libro si apre la stessa ricerca del libro singolo
// (MetadataSearchResultsDialog → MetadataComparisonDialog → applica); dopo
// «applica» o «salta» si passa al successivo, e «interrompi» chiude tutto.
// Niente scelta automatica del candidato: decide sempre chi guarda, perché
// due edizioni dello stesso titolo si somigliano esattamente come il libro
// giusto e uno sbagliato.
//
// Qui sta solo il conto: a che libro si è («3 di 12»), quando è finita, e il
// riepilogo. Niente import: la prova in `prove/procedura_dei_metadati.ts`
// importa questo file direttamente dal sorgente.

export interface WizardState {
  total: number
  // Il libro aperto adesso, da 0. Uguale a `total` quando sono finiti.
  index: number
  applied: number
  skipped: number
  stopped: boolean
}

export function startWizard(total: number): WizardState {
  return { total, index: 0, applied: 0, skipped: 0, stopped: false }
}

export function wizardFinished(s: WizardState): boolean {
  return s.stopped || s.index >= s.total
}

/** Il libro corrente è stato applicato o saltato: si passa al successivo. */
export function advanceWizard(s: WizardState, outcome: 'applied' | 'skipped'): WizardState {
  // Una procedura finita non conta più niente: un doppio clic su «applica»
  // sull'ultimo libro non deve diventare un tredicesimo libro su dodici.
  if (wizardFinished(s)) return s
  return {
    ...s,
    index: s.index + 1,
    applied: s.applied + (outcome === 'applied' ? 1 : 0),
    skipped: s.skipped + (outcome === 'skipped' ? 1 : 0),
  }
}

export function stopWizard(s: WizardState): WizardState {
  return { ...s, stopped: true }
}

/** «libro 3 di 12»: la posizione da mostrare, contata da 1. */
export function wizardPosition(s: WizardState): { current: number; total: number } {
  return { current: Math.min(s.index + 1, s.total), total: s.total }
}

/**
 * Il riepilogo: applicati, saltati, e quelli a cui non si è arrivati perché
 * la procedura è stata interrotta (compreso quello che era aperto).
 */
export function wizardSummary(s: WizardState): { applied: number; skipped: number; notReached: number } {
  return { applied: s.applied, skipped: s.skipped, notReached: s.total - s.applied - s.skipped }
}
