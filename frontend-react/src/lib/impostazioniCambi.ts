// Le due regole delle impostazioni del server che il sito decide da se'.
//
// **Da zero.** Le impostazioni globali di Kolibre (come si stimano le
// pagine, le tre paginazioni, Wikipedia, il tetto dell'indice, il feed OPDS,
// il lettore web, la soglia delle sessioni brevi) dalla tappa 3 del piano API
// sono un oggetto solo: si leggono tutte con `GET /api/v1/settings` e si
// cambiano con `PATCH /api/v1/settings`, mandando **solo i campi che
// cambiano** (backend/app/api/settings_v1.py). Prima erano dieci coppie di
// rotte `GET`/`PUT`, una per impostazione.
//
// Qui, senza import (cosi' la prova `prove/le_impostazioni_v1.ts` carica il
// file dal sorgente), le due cose che il sito decide prima di chiamare il
// server:
//
//   * `soloICambi`: dato quello che c'e' e quello che si vuole, il corpo del
//     PATCH con i soli campi diversi (o `null`, e allora non si chiama
//     nessuno). Un campo mandato uguale non sarebbe un errore, ma finirebbe
//     nel registro del server come «cambiato» e direbbe una cosa falsa;
//   * `puoCambiareLeImpostazioni`: chi le puo' cambiare. Il server risponde
//     403 `admin_required` a chiunque non sia amministratore, e il sito
//     mostra quei controlli disattivati invece di lasciar provare e fallire.

type Oggetto = Record<string, unknown>

function eOggetto(v: unknown): v is Oggetto {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

function uguali(a: unknown, b: unknown): boolean {
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((x, i) => uguali(x, b[i]))
  }
  if (eOggetto(a) && eOggetto(b)) {
    const chiavi = new Set([...Object.keys(a), ...Object.keys(b)])
    return [...chiavi].every((k) => uguali(a[k], b[k]))
  }
  return Object.is(a, b)
}

/**
 * Il corpo del PATCH: dei campi di `voluti` (anche solo una parte, a
 * qualunque profondita') quelli che differiscono da `attuali`. Le sezioni si
 * attraversano; un elenco (le lingue di Wikipedia) e' un valore solo, e si
 * manda intero se e' cambiato anche l'ordine. Un campo `undefined` non vuol
 * dire niente e si salta. `null` se non cambia niente.
 */
export function soloICambi<T>(attuali: T, voluti: DeepPartial<T>): DeepPartial<T> | null {
  const cambi = differenza(attuali, voluti)
  return cambi === undefined ? null : (cambi as DeepPartial<T>)
}

function differenza(attuale: unknown, voluto: unknown): unknown {
  if (voluto === undefined) return undefined
  if (eOggetto(voluto) && eOggetto(attuale)) {
    const fuori: Oggetto = {}
    for (const [k, v] of Object.entries(voluto)) {
      const d = differenza(attuale[k], v)
      if (d !== undefined) fuori[k] = d
    }
    return Object.keys(fuori).length > 0 ? fuori : undefined
  }
  return uguali(attuale, voluto) ? undefined : voluto
}

export type DeepPartial<T> = T extends readonly unknown[]
  ? T
  : T extends object
    ? { [K in keyof T]?: DeepPartial<T[K]> }
    : T

/**
 * Se chi guarda puo' cambiare le impostazioni del server: solo
 * l'amministratore, come decide il server (`patch_settings` guarda
 * `is_admin` e nient'altro). Finche' non si sa chi e' (la richiesta di
 * `users/me` in volo), no: un controllo che si accende un istante dopo e'
 * meglio di uno che si spegne quando si e' gia' cliccato.
 */
export function puoCambiareLeImpostazioni(utente: { is_admin?: boolean } | null | undefined): boolean {
  return utente?.is_admin === true
}
