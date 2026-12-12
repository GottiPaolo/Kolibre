// Le forme dei lettori visti dal sito.
//
// **Dal 12/12/2026 sono quelle di v1** (`/api/v1/devices`,
// backend/app/api/devices_v1.py e schemas_v1_devices.py; tappa 3 del piano
// API, parte 3c): nomi inglesi, istanti con la Z, le copie in `copies`
// (prima `books`), lo spazio in `*_bytes`. I file «da rivedere»
// (`flagged-books`), rimasti sulle rotte vecchie, si sono ritirati nella
// tappa 4 (12/12/2026) senza una versione v1, coi loro due tipi.
//
// **Dal 05/11/2026 arrivano dallo schema** (`schemas_risposte.py`): prima
// erano scritte a mano leggendo il codice Python, perché quei quarantasei
// endpoint non dichiaravano niente e `schema.d.ts` li tipizzava `unknown`.
//
// Quel file di API ha **due pubblici** e due autenticazioni: `/api/devices`
// lo chiama il portale col token della persona, e `/api/kolibre/devices` lo
// chiama il plugin KOReader col token permanente del dispositivo. Qui ci
// sono solo le prime: le altre non passano mai per il browser — il loro
// client è scritto in Lua e vive su un e-reader.
import type { components } from '@/api/schema'

/** Una riga dello stato desiderato di un lettore, con titolo e avanzamento. */
export type DeviceBookRow = components['schemas']['DeviceCopy']

/**
 * Un lettore come lo vede il portale — **senza il token**, che si vede una
 * volta sola appena registrato.
 *
 * Tre coppie di campi dicono cose che sembrano uguali e non lo sono, e il
 * perché sta nello schema: `patches` con `patches_reported`, i tre
 * `storage_*_bytes` che sono `null` e non zero con un plugin che non li
 * misura, e `queued_dictionaries` che è una **coda** e non l'elenco degli
 * installati.
 */
export type Device = components['schemas']['Device']

/** Lo stato di una userpatch su un dispositivo. `missing` non è un errore. */
export type DevicePatchStato = Device['patches'][number]

/** «Rimetti su questo lettore il backup di quell'altro»: tre conferme. */
export type DeviceRestoreRequest = NonNullable<Device['pending_restore_request']>

/** Una sessione di sincronizzazione finita, o abbandonata dal server. */
export type DeviceSyncHistoryEntry = components['schemas']['SyncSession']

/** Un file del backup di un lettore, come sta sul server. */
export type DeviceBackup = components['schemas']['DeviceFile']

/**
 * L'esito dell'invio multiplo (21/11/2026): il server accoda SOLO i libri
 * che sul dispositivo mancano, e dice libro per libro cosa è partito
 * (`queued`) e cosa ha saltato e perché (`skipped`, con un codice motivo
 * da tradurre nel browser — vedi sendSkipReasonLabel).
 */
export type EsitoInvioMultiplo = components['schemas']['BulkQueueResult']

/** L'inventario della cartella dei libri di un lettore (sola lettura). */
export type DeviceInventory = components['schemas']['DeviceInventory']

/** Un lettore appena registrato: l'unica volta in cui si vede il suo token. */
export type DeviceRegistered = components['schemas']['DeviceRegistered']
