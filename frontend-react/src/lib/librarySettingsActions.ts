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
import type { JobAccepted } from './jobQueries'

// Dalla tappa 3 del piano API (gruppo 2) le biblioteche passano da
// `/api/v1/libraries`: una biblioteca si indica col suo `slug` (la cartella).

export async function createLibrary(name: string): Promise<void> {
  const { error } = await api.POST('/api/v1/libraries', { body: { name } })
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
//
// Risponde 202: la biblioteca e' nata, e il ricalcolo di pagine e impronte
// dei suoi libri e' un lavoro in coda (`job`); `follow_up_jobs` sono la
// qualita' e la ricerca nel testo, se accese.
export type LibraryImportAccepted = components['schemas']['LibraryImportAccepted']

export async function importLibrary(name: string, path: string): Promise<LibraryImportAccepted> {
  const { data, error } = await api.POST('/api/v1/libraries/import', { body: { name, path } })
  if (error) throw error
  return data as LibraryImportAccepted
}

export async function reorderLibraries(order: number[]): Promise<void> {
  const { error } = await api.PUT('/api/v1/libraries/order', { body: { order } })
  if (error) throw error
}

export async function deleteLibrary(folderName: string): Promise<void> {
  const { error } = await api.DELETE('/api/v1/libraries/{library_slug}', {
    params: { path: { library_slug: folderName } },
  })
  if (error) throw error
}

/** Il ricalcolo delle pagine di tutta la biblioteca: un lavoro in coda (202).
 * Torna l'id del lavoro. */
export async function recomputeLibraryPageCounts(folderName: string): Promise<number> {
  const { data, error } = await api.POST('/api/v1/libraries/{library_slug}/recompute-pages', {
    params: { path: { library_slug: folderName } },
  })
  if (error) throw error
  return (data as JobAccepted).job.id
}

// Il libro singolo passa da v1 (`page_count` e' il nome di v1 per le pagine).
export async function recomputeBookPageCount(bookId: number): Promise<{ book_id: number; page_count: number }> {
  const { data, error } = await api.POST('/api/v1/books/{book_id}/recompute-pages', {
    params: { path: { book_id: bookId } },
  })
  if (error) throw error
  return data as { book_id: number; page_count: number }
}

// Le impostazioni globali della stima delle pagine (`reading.page_count`)
// dalla tappa 3 del piano API stanno con le altre impostazioni del server:
// lib/impostazioniDelServer.ts.

// La ricerca nel testo accesa o spenta per la biblioteca: il `PATCH` della
// biblioteca (`fulltext_enabled`).
export async function setLibraryFulltextEnabled(folderName: string, enabled: boolean): Promise<void> {
  const { error } = await api.PATCH('/api/v1/libraries/{library_slug}', {
    params: { path: { library_slug: folderName } },
    body: { fulltext_enabled: enabled },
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
  const { error } = await api.POST('/api/v1/libraries/{library_slug}/custom-columns', {
    params: { path: { library_slug: folderName } },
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
  const { error } = await api.DELETE('/api/v1/libraries/{library_slug}/custom-columns/{label}', {
    params: { path: { library_slug: folderName, label } },
  })
  if (error) throw error
}

// Il cestino delle biblioteche (Q13 b; services/library_trash.py nel server):
// una biblioteca eliminata resta nel cestino con tutto, finche' il proprietario
// la ripristina o un amministratore la cancella per sempre. Le rotte prendono
// l'id della biblioteca (fino alla migrazione 31 era il nome della cartella
// spostata in `_trash_libraries`).
export type TrashedLibrary = components['schemas']['TrashedLibrary']
export type RestoredLibrary = components['schemas']['LibraryRestored']
export type LibraryDeletionImpact = components['schemas']['LibraryDeletionImpact']
export type LibraryDeletedForever = components['schemas']['LibraryPurged']

export async function getTrashedLibraries(): Promise<TrashedLibrary[]> {
  const { data, error } = await api.GET('/api/v1/libraries/trash')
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
      const { data, error } = await api.GET('/api/v1/libraries/trash/count')
      if (error) throw error
      return data.count
    },
    retry: false,
  })
}

export async function restoreTrashedLibrary(id: number): Promise<RestoredLibrary> {
  const { data, error, response } = await api.POST('/api/v1/libraries/trash/{library_id}/restore', {
    params: { path: { library_id: id } },
  })
  if (error) throw { error, stato: response.status }
  return data
}

export async function getLibraryDeletionImpact(id: number): Promise<LibraryDeletionImpact> {
  const { data, error } = await api.GET('/api/v1/libraries/trash/{library_id}/deletion-impact', {
    params: { path: { library_id: id } },
  })
  if (error) throw error
  return data
}

export async function deleteTrashedLibraryForever(id: number): Promise<LibraryDeletedForever> {
  const { data, error, response } = await api.DELETE('/api/v1/libraries/trash/{library_id}', {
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
