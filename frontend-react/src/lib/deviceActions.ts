// Funzioni di scrittura per la Fase 5 (Dispositivi) — porting 1:1 dei
// payload/endpoint reali usati da frontend/src/App.vue (addDevice,
// saveDeviceDetails, confirmDeleteDevice, setAsDefaultDevice,
// _queueDeviceBookRow, _deviceBookRowAction, pairDeviceBookRow,
// downloadDeviceBackups) contro backend/app/api/devices.py. File separato da
// bookActions.ts per evitare conflitti di merge con altre pagine in
// lavorazione in parallelo.
//
// Dalla tappa 3 del piano API (parte 3c) tutte le scritture passano da
// `/api/v1/devices` (backend/app/api/devices_v1.py), che chiama le stesse
// funzioni delle rotte vecchie: il lettore riceve esattamente quello che
// riceveva. Le differenze sono di forma: la coda dice `send`/`remove` invece
// di `queued_download`/`queued_delete`, la modifica e' un PATCH, una copia si
// indica con `copies/{copy_id}`. Le tre azioni sui file «da rivedere»
// (`/api/devices/{id}/flagged-books...`), rimaste sulle rotte vecchie, si
// sono ritirate nella tappa 4 (12/12/2026) senza una versione v1.
import { api } from './api'
import { apriLink, indirizzoPerUnLink } from './linkConToken'
import { messaggioErrore } from './messaggiErrore'
import type { Device, DeviceRegistered, EsitoInvioMultiplo } from '@/types/device'

// Gli errori arrivano nella busta di v1 (`{error: {code, message}}`): stesso
// estrattore già introdotto per l'Ingest.
// La duplicazione citata qui sopra è finita: le tre copie dell'estrattore
// delegano tutte a lib/messaggiErrore.ts, dove sta anche la regola sui
// permessi — "non hai i permessi" invece di "errore" (28/09/2026).
export function deviceErrorDetail(err: unknown, fallback: string, stato?: number): string {
  return messaggioErrore(err, fallback, stato)
}

// La risposta porta il token da copiare nel plugin, **una volta sola**.
export async function registerDevice(name: string, model: string): Promise<DeviceRegistered> {
  const { data, error } = await api.POST('/api/v1/devices', {
    body: { name, model },
  })
  if (error) throw error
  return data
}

// `folder_layout` non c'è più (20/11/2026, punto B8): l'opzione è stata
// rimossa a tutto tondo — il server la ignora anche se una webapp vecchia
// in cache la mandasse ancora.
export interface DeviceUpdatePayload {
  name?: string
  model?: string
  write_folder_cover?: boolean
  delete_policy?: 'ask' | 'auto' | 'never'
}

// In v1 un PATCH coi soli campi mandati, che risponde il lettore intero.
export async function updateDevice(deviceId: number, payload: DeviceUpdatePayload): Promise<Device> {
  const { data, error } = await api.PATCH('/api/v1/devices/{device_id}', {
    params: { path: { device_id: deviceId } },
    body: payload,
  })
  if (error) throw error
  return data
}

export async function deleteDeviceApi(deviceId: number): Promise<void> {
  const { error } = await api.DELETE('/api/v1/devices/{device_id}', {
    params: { path: { device_id: deviceId } },
  })
  if (error) throw error
}

export async function setDefaultDevice(deviceId: number): Promise<void> {
  const { error } = await api.POST('/api/v1/devices/{device_id}/set-default', {
    params: { path: { device_id: deviceId } },
  })
  if (error) throw error
}

// "Resetta a stato di dispositivo" (task #266) — seconda delle tre conferme:
// l'admin approva qui la richiesta che il plugin ha creato sul device
// target. requestId nel body (non solo deviceId nel path) per evitare di
// confermare per sbaglio una richiesta già sostituita da una più recente
// (vedi devices.py::confirm_device_restore_request).
export async function confirmDeviceRestore(deviceId: number, requestId: number): Promise<void> {
  const { error } = await api.POST('/api/v1/devices/{device_id}/restore-request/confirm', {
    params: { path: { device_id: deviceId } },
    body: { request_id: requestId },
  })
  if (error) throw error
}

export async function cancelDeviceRestore(deviceId: number): Promise<void> {
  const { error } = await api.DELETE('/api/v1/devices/{device_id}/restore-request', {
    params: { path: { device_id: deviceId } },
  })
  if (error) throw error
}

// «Manda un dizionario a questo lettore». Non è un invio ma una coda: un
// server non può raggiungere un e-reader, è il lettore che si fa vivo quando
// è accesso e ha la rete (vedi accoda_dizionario_per_dispositivo). Il
// dizionario parte alla sua prima sincronizzazione completa.
export async function accodaDizionarioPerDispositivo(deviceId: number, lang: string): Promise<void> {
  const { error } = await api.POST('/api/v1/devices/{device_id}/dictionaries', {
    params: { path: { device_id: deviceId } },
    body: { language: lang },
  })
  if (error) throw error
}

// Toglie dalla coda un dizionario non ancora partito. Non disinstalla niente
// dal lettore: quello che è già là resta là.
export async function annullaDizionarioPerDispositivo(deviceId: number, lang: string): Promise<void> {
  const { error } = await api.DELETE('/api/v1/devices/{device_id}/dictionaries/{language}', {
    params: { path: { device_id: deviceId, language: lang } },
  })
  if (error) throw error
}

// Dalla 2.0 il libro e' il suo id (`books.id`), unico in tutto Kolibre:
// niente piu' `library` accanto al numero.
// `send` manda il libro alla prossima sincronizzazione, `remove` lo toglie
// (o annulla un invio non ancora partito). In v1 il corpo ha un modello
// (schemas_v1_devices.QueueRequest), che rifiuta i campi che non conosce.
export interface QueueBookForDevicePayload {
  book_id: number
  format: string
  action: 'send' | 'remove'
}

export async function queueBookForDevice(deviceId: number, payload: QueueBookForDevicePayload): Promise<void> {
  const { error } = await api.POST('/api/v1/devices/{device_id}/queue', {
    params: { path: { device_id: deviceId } },
    body: payload,
  })
  if (error) throw error
}

export interface QueueBooksBulkPayload {
  action: 'send'
  books: { book_id: number; format?: string }[]
}

// «Manda questi N libri a questo lettore», in UNA chiamata (21/11/2026).
// Il server accoda SOLO i libri che sul dispositivo mancano e risponde
// libro per libro cosa è partito e cosa ha saltato, con un codice motivo.
// Prima erano N chiamate a /queue in parallelo, e un libro già a bordo
// tornava «in coda» come se niente fosse: la clessidra, senza un
// invio vero dietro.
export async function queueBooksForDevice(deviceId: number, payload: QueueBooksBulkPayload): Promise<EsitoInvioMultiplo> {
  const { data, error } = await api.POST('/api/v1/devices/{device_id}/queue/bulk', {
    params: { path: { device_id: deviceId } },
    body: payload,
  })
  if (error) throw error
  return data
}

export async function cancelDeviceBookAction(deviceId: number, rowId: number): Promise<void> {
  const { error } = await api.POST('/api/v1/devices/{device_id}/copies/{copy_id}/cancel-pending', {
    params: { path: { device_id: deviceId, copy_id: rowId } },
  })
  if (error) throw error
}

export async function acknowledgeDeviceBookRemoval(deviceId: number, rowId: number): Promise<void> {
  const { error } = await api.POST('/api/v1/devices/{device_id}/copies/{copy_id}/acknowledge-removal', {
    params: { path: { device_id: deviceId, copy_id: rowId } },
  })
  if (error) throw error
}

export interface PairDeviceBookPayload {
  book_id: number
  format: string
}

export async function pairDeviceBookRow(
  deviceId: number,
  rowId: number,
  payload: PairDeviceBookPayload
) {
  const { data, error } = await api.POST('/api/v1/devices/{device_id}/copies/{copy_id}/pair', {
    params: { path: { device_id: deviceId, copy_id: rowId } },
    body: payload,
  })
  if (error) throw error
  return data
}

// Scarica lo zip dei backup del dispositivo. Non il blob-download "anti
// auto-estrazione Safari" usato per i plugin: qui il file è già un .zip vero e
// proprio destinato a essere aperto/estratto dall'utente, non un asset da
// servire "as-is". Il browser apre il link e non puo' mandare l'intestazione:
// in query va un token per i link di 5 minuti, chiesto adesso (S5, passo P3;
// prima era la sessione). Lo zip puo' essere grande: il token si controlla
// all'inizio della richiesta, e il trasferimento non si interrompe se scade.
// Era un window.open, che lasciava una finestra vuota aperta (vedi lib/scarica.ts).
export async function downloadDeviceBackups(deviceId: number): Promise<void> {
  await apriLink(() => indirizzoPerUnLink(`/api/v1/devices/${deviceId}/backups/download`))
}

/** Dimentica il vocabolario di UN dispositivo, tenendo tutto il resto. */
export async function dimenticaVocabolario(deviceId: number): Promise<number> {
  const { data, error } = await api.DELETE('/api/v1/devices/{device_id}/vocabulary', {
    params: { path: { device_id: deviceId } },
  })
  if (error) throw error
  return data.words_removed
}
