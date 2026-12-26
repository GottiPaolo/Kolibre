// I comandi del sito che il server riserva all'amministratore.
//
// **Da zero.** Alcune azioni valgono per tutto il server, non per chi le
// chiede: installare o togliere un dizionario (lo usano tutti), controllare
// i conflitti dei lettori di tutti. Le rotte v1 le rifiutano a chi non è
// amministratore con un 403 `admin_required`
// (backend/app/api/dictionaries_v1.py, interventions_v1.py). Fino ad A7j
// (26/12/2026) c'era anche il ricalcolo delle statistiche di tutti. Il sito lo sa prima, e le mostra spente con una riga
// che dice perché (come le impostazioni del server della parte 3a): un
// pulsante che si preme e risponde «non puoi» è peggio di uno che lo dice
// da sé.
//
// Le regole sono quelle del server, una per comando, e la prova
// prove/statistiche_e_lettori_v1.ts le confronta coi sorgenti del backend.
// File senza client e senza React: la prova lo carica dal sorgente.

/** I comandi riservati, coi nomi dei lavori o delle rotte che li fanno. */
export type ComandoRiservato =
  | 'dictionary.install'
  | 'dictionary.remove'
  | 'interventions.scan_device_conflicts'

/** Quello che serve sapere di chi guarda (da `GET /api/v1/users/me`). */
export interface ChiGuarda {
  is_admin?: boolean
  is_founder?: boolean
}

/**
 * Se chi guarda può usare il comando. Finché non si sa chi è (la richiesta
 * di `users/me` in volo), no: un pulsante che si accende un istante dopo è
 * meglio di uno che si spegne quando lo si è già premuto.
 *
 * Oggi tutti solo a `is_admin`: il comando resta nella firma perché chi
 * chiama dice quale pulsante sta accendendo, e una regola diversa per un
 * comando nuovo si aggiunge qui.
 */
export function puoUsare(_comando: ComandoRiservato, utente: ChiGuarda | null | undefined): boolean {
  if (!utente) return false
  return utente.is_admin === true
}
