// Le impostazioni del server: una lettura sola, condivisa da tutte le pagine.
//
// **Da zero.** Fino alla tappa 3 del piano API ogni impostazione aveva la sua
// coppia di rotte (`/api/kolibre/settings/...`), e la pagina Impostazioni ne
// faceva dieci letture all'apertura, ognuna nel suo `useEffect`. Adesso sono
// un oggetto solo (`GET /api/v1/settings`, backend/app/api/settings_v1.py), e
// qui ce n'e' una query sola (`['server-settings']`): Impostazioni, la pagina
// Autori (la sua paginazione) e la scheda di un autore (le lingue di
// Wikipedia) la leggono insieme, e react-query la chiede una volta.
//
// **Cambiare.** `useCambiaImpostazioni` manda `PATCH /api/v1/settings` coi
// soli campi diversi da quelli letti (`soloICambi`, lib/impostazioniCambi.ts),
// poi invalida la query: chi la legge vede i valori che il server ha salvato
// davvero (che puo' averli riportati nei limiti). Un errore arriva nella
// busta di v1 e si legge con `messaggioErrore`, come gli altri.
//
// **Chi.** Leggere: chiunque sia entrato. Cambiare: solo l'amministratore
// (403 `admin_required`); `puoCambiare` lo dice prima, per disattivare i
// controlli invece di lasciarli fallire.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './api'
import { useMe } from './settingsActions'
import { puoCambiareLeImpostazioni, soloICambi, type DeepPartial } from './impostazioniCambi'
import type { components } from '@/api/schema'

export type ImpostazioniDelServer = components['schemas']['Settings']
export type CambiImpostazioni = DeepPartial<ImpostazioniDelServer>
/** Da quanti elementi in su una pagina si divide in pagine, e quanto grandi:
 * la stessa forma per Libreria, Arretrati e Autori. */
export type Paginazione = components['schemas']['PaginationSettings']
/** Come si stimano le pagine di un libro che non e' un PDF. */
export type ContoPagine = components['schemas']['PageCountSettings']

export const CHIAVE_IMPOSTAZIONI = ['server-settings'] as const

async function leggiImpostazioni(): Promise<ImpostazioniDelServer> {
  const { data, error } = await api.GET('/api/v1/settings')
  if (error) throw error
  return data
}

export function useImpostazioniDelServer() {
  return useQuery({ queryKey: CHIAVE_IMPOSTAZIONI, queryFn: leggiImpostazioni, staleTime: 60_000 })
}

/**
 * `cambia(voluti)`: manda solo quello che in `voluti` e' diverso da quello
 * che si sa, e torna le impostazioni come le ha salvate il server (o quelle
 * di prima, senza chiamare nessuno, se non cambia niente). Su errore lancia
 * il corpo dell'errore, da passare a `messaggioErrore`.
 *
 * `puoCambiare`: se chi guarda e' amministratore.
 */
export function useCambiaImpostazioni() {
  const queryClient = useQueryClient()
  const { data: me } = useMe()

  async function cambia(voluti: CambiImpostazioni): Promise<ImpostazioniDelServer> {
    const attuali = await queryClient.ensureQueryData({ queryKey: CHIAVE_IMPOSTAZIONI, queryFn: leggiImpostazioni })
    const cambi = soloICambi(attuali, voluti)
    if (!cambi) return attuali
    const { data, error } = await api.PATCH('/api/v1/settings', { body: cambi })
    if (error) {
      // Quello che si sapeva puo' essere vecchio (un altro amministratore,
      // un'altra scheda): si rilegge, e chi mostra il valore di prima mostra
      // quello vero.
      void queryClient.invalidateQueries({ queryKey: CHIAVE_IMPOSTAZIONI })
      throw error
    }
    queryClient.setQueryData(CHIAVE_IMPOSTAZIONI, data)
    void queryClient.invalidateQueries({ queryKey: CHIAVE_IMPOSTAZIONI })
    return data
  }

  return { cambia, puoCambiare: puoCambiareLeImpostazioni(me) }
}
