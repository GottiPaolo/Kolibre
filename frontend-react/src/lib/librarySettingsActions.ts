// Azioni per la tab Impostazioni → Librerie (Fase 8, parte 2) — porting da
// frontend/src/App.vue (createNewLibrary/verifyAndImportCalibreLibrary/
// moveLibrary/confirmDeleteLibrary/saveLibraryDetails/addCustomColumn/
// deleteCustomColumn/repairDateCustomColumns/savePageCountSettings/
// recomputePageCounts, righe ~6196-8020 e ~7402-7441). File separato da
// queries.ts (non toccabile: condiviso con altre pagine/fasi già in
// produzione) per evitare conflitti di merge con l'agente in lavorazione in
// parallelo sulle altre tab di Impostazioni.
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import { messaggioErrore } from './messaggiErrore'
import type { CustomColumnDatatype } from '@/types/library'
import type { components } from '@/api/schema'

/**
 * Come si **stimano** le pagine di un libro che non è un PDF.
 *
 * **Dal 05/11/2026 arriva dallo schema**, e con una differenza che conta:
 * `mode` è `string`, non `'words' | 'chars'`. Non è una perdita di
 * precisione — è la realtà. Il server quei due valori **non li valida**
 * (misurato: un `mode: "banana"` viene salvato e riletto tale e quale,
 * a differenza delle tre paginazioni che scartano un modo che non
 * conoscono), quindi dichiararli due sarebbe una promessa che nessuno
 * mantiene. La tendina qui accanto offre solo i due che il contatore
 * capisce, ed è l'unica cosa che oggi li tiene insieme.
 */
export type PageCountSettings = components['schemas']['ImpostazioneContoPagine']

export async function createLibrary(name: string): Promise<void> {
  const { error } = await api.POST('/api/kolibre/libraries', { body: { name } })
  if (error) throw error
}

// Zero-copy: il backend punta a `path` con un symlink, non copia nulla —
// vedi backend/app/api/libraries.py::import_library. Nessun endpoint di
// filesystem-browsing esiste (verificato: nessuna occorrenza di
// os.listdir/browse in nessun altro api/*.py) — il "Navigatore Cartelle del
// Server" del Vue esistente era client-side mock (mockSubdirectories,
// nessuna vera lettura del filesystem), quindi qui il percorso è un campo di
// testo semplice, non un browser fittizio (vedi ImportLibraryDialog e il
// report della fase).
export async function importLibrary(name: string, path: string): Promise<void> {
  const { error } = await api.POST('/api/kolibre/libraries/import', { body: { name, path } })
  if (error) throw error
}

export async function reorderLibraries(order: number[]): Promise<void> {
  const { error } = await api.PUT('/api/kolibre/libraries/order', { body: { order } })
  if (error) throw error
}

export async function deleteLibrary(folderName: string): Promise<void> {
  const { error } = await api.DELETE('/api/kolibre/libraries/{name}', { params: { path: { name: folderName } } })
  if (error) throw error
}

export async function recomputeLibraryPageCounts(folderName: string): Promise<{ status: string; updated: number }> {
  const { data, error } = await api.POST('/api/kolibre/libraries/{name}/recompute-pages', {
    params: { path: { name: folderName } },
  })
  if (error) throw error
  return data
}

export async function recomputeBookPageCount(bookId: number): Promise<{ status: string; pages: number }> {
  const { data, error } = await api.POST('/api/kolibre/books/{id}/recompute-pages', {
    params: { path: { id: bookId } },
  })
  if (error) throw error
  return data
}

// Impostazioni globali (non per-libreria) — backend/app/api/settings.py.
export async function getPageCountSettings(): Promise<PageCountSettings> {
  const { data, error } = await api.GET('/api/kolibre/settings/page-count')
  if (error) throw error
  return data
}

export async function savePageCountSettings(settings: PageCountSettings): Promise<PageCountSettings> {
  const { data, error } = await api.PUT('/api/kolibre/settings/page-count', { body: { ...settings } })
  if (error) throw error
  return data
}

// Hook di lettura, definito qui (non in queries.ts, non toccabile) seguendo
// lo stesso schema con cui DevicesPage.tsx già usa useQuery con una queryFn
// inline per dati non ancora coperti da un hook condiviso.
export function usePageCountSettings() {
  return useQuery({ queryKey: ['page-count-settings'], queryFn: getPageCountSettings })
}

// L'unica impostazione del vecchio modale "Impostazioni libreria" che sia
// mai stata davvero persistita server-side (vedi saveLibraryDetails nel Vue
// esistente, che confronta wasFulltextEnabled/isNowFulltextEnabled prima di
// chiamare questo endpoint) — nome/icona/accesso utenti nello stesso modale
// restano solo locali anche lì, non è una regressione di questo porting
// (dettagli nel report).
export async function setLibraryFulltextEnabled(folderName: string, enabled: boolean): Promise<void> {
  const { error } = await api.PUT('/api/kolibre/fulltext/settings', {
    params: { query: { library: folderName } },
    body: { enabled },
  })
  if (error) throw error
}

export async function createCustomColumn(
  folderName: string,
  label: string,
  name: string,
  datatype: CustomColumnDatatype,
  enumValues?: string[]
): Promise<void> {
  const { error } = await api.POST('/api/kolibre/custom-columns', {
    params: { query: { library: folderName } },
    body: {
      label,
      name,
      datatype,
      display: enumValues ? { enum_values: enumValues } : undefined,
    },
  })
  if (error) throw error
}

export async function deleteCustomColumnFor(folderName: string, label: string): Promise<void> {
  const { error } = await api.DELETE('/api/kolibre/custom-columns/{label}', {
    params: { path: { label }, query: { library: folderName } },
  })
  if (error) throw error
}

// Il cestino delle biblioteche (Q13 b; services/library_trash.py nel server):
// una biblioteca eliminata resta nel cestino con tutto, finche' il proprietario
// la ripristina o un amministratore la cancella per sempre. Le rotte prendono
// l'id della biblioteca (fino alla migrazione 31 era il nome della cartella
// spostata in `_trash_libraries`).
export type TrashedLibrary = components['schemas']['BibliotecaNelCestino']
export type RestoredLibrary = components['schemas']['BibliotecaRipristinata']
export type LibraryDeletionImpact = components['schemas']['CosaSparisceConLaBiblioteca']
export type LibraryDeletedForever = components['schemas']['BibliotecaCancellataDavvero']

export async function getTrashedLibraries(): Promise<TrashedLibrary[]> {
  const { data, error } = await api.GET('/api/kolibre/libraries/trash')
  if (error) throw error
  return data.items
}

export function useTrashedLibraries() {
  return useQuery({ queryKey: ['libraries-trash'], queryFn: getTrashedLibraries })
}

/**
 * Quante biblioteche nel cestino su cui chi guarda puo' fare qualcosa: la
 * barra laterale la chiede su ogni pagina (vedi
 * `voceDelCestinoConLeBiblioteche`). Una rotta che conta e basta: l'elenco
 * misura le cartelle, e su ogni pagina costerebbe troppo.
 */
export function useQuanteBibliotecheNelCestino() {
  return useQuery({
    queryKey: ['libraries-trash', 'count'],
    queryFn: async (): Promise<number> => {
      const { data, error } = await api.GET('/api/kolibre/libraries/trash/count')
      if (error) throw error
      return data.count
    },
    retry: false,
  })
}

export async function restoreTrashedLibrary(id: number): Promise<RestoredLibrary> {
  const { data, error, response } = await api.POST('/api/kolibre/libraries/trash/{library_id}/restore', {
    params: { path: { library_id: id } },
  })
  if (error) throw { error, stato: response.status }
  return data
}

export async function getLibraryDeletionImpact(id: number): Promise<LibraryDeletionImpact> {
  const { data, error } = await api.GET('/api/kolibre/libraries/trash/{library_id}/deletion-impact', {
    params: { path: { library_id: id } },
  })
  if (error) throw error
  return data
}

export async function deleteTrashedLibraryForever(id: number): Promise<LibraryDeletedForever> {
  const { data, error, response } = await api.DELETE('/api/kolibre/libraries/trash/{library_id}', {
    params: { path: { library_id: id } },
  })
  if (error) throw { error, stato: response.status }
  return data
}

// Delega al modulo unico dei messaggi (lib/messaggiErrore.ts): il nome resta
// perché lo usano una ventina di punti, ma la regola su cosa dire sta in un
// posto solo — compresa quella sui permessi, che prima non c'era.
export function errorDetail(err: unknown, fallback: string, stato?: number): string {
  return messaggioErrore(err, fallback, stato)
}
