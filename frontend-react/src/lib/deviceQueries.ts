// Hook di lettura per la pagina Dispositivi.
//
// Dal 05/11/2026 **nessuna asserzione**: le quattro risposte dichiarano la
// loro forma nello schema, quindi il tipo di `data` e' gia' quello giusto e
// non c'e' niente da affermare. Erano quattro `as unknown as`.
//
// Dalla tappa 3 del piano API (parte 3c) le rotte sono quelle di v1
// (`/api/v1/devices`, backend/app/api/devices_v1.py), con gli elenchi nella
// busta `{items, pagination}`: qui si restituisce `items`, che e' quello
// che le pagine leggevano. I file «da rivedere»
// (`/api/devices/{id}/flagged-books`), che erano l'eccezione rimasta sulla
// rotta vecchia, si sono ritirati nella tappa 4 (12/12/2026) senza una
// versione v1.
import { useQuery } from '@tanstack/react-query'
import { api } from './api'

export function useDevices() {
  return useQuery({
    queryKey: ['devices'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/devices')
      if (error) throw error
      return data.items
    },
  })
}

// limit=30 fisso: stesso default usato dal Vue esistente (nessun controllo
// di paginazione nella UI, il backend ne accetta comunque uno più alto se
// servisse in futuro).
export function useDeviceSyncHistory(deviceId: number | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ['device-sync-history', deviceId],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/devices/{device_id}/sync-history', {
        params: { path: { device_id: deviceId! }, query: { limit: 30 } },
      })
      if (error) throw error
      return data.items
    },
    enabled: !!deviceId && enabled,
  })
}

export function useDeviceBackups(deviceId: number | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ['device-backups', deviceId],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/devices/{device_id}/backups', {
        params: { path: { device_id: deviceId! } },
      })
      if (error) throw error
      return data.items
    },
    enabled: !!deviceId && enabled,
  })
}

// La diagnostica e l'inventario di un lettore (sola lettura): i registri
// che il lettore ha mandato (il `crash.log` di KOReader ripulito) e la
// cartella dei suoi libri confrontata con quello che il server sa. Erano
// rotte senza pulsante nel sito; la tappa 3 del piano API le collega.
export function useDeviceDiagnostics(deviceId: number | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ['device-diagnostics', deviceId],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/devices/{device_id}/diagnostics', {
        params: { path: { device_id: deviceId! } },
      })
      if (error) throw error
      return data.items
    },
    enabled: !!deviceId && enabled,
  })
}

export function useDeviceInventory(deviceId: number | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ['device-inventory', deviceId],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/devices/{device_id}/inventory', {
        params: { path: { device_id: deviceId! } },
      })
      if (error) throw error
      return data
    },
    enabled: !!deviceId && enabled,
  })
}
