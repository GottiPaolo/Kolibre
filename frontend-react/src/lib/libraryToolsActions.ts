// Azioni di manutenzione per-libreria (Impostazioni ▸ Operazioni di massa).
//
// Dalla tappa 3 del piano API (gruppo 2) passano da
// `/api/v1/libraries/{slug}/...`, e i comandi che toccano tutta la
// biblioteca (scansione, impronte, riparazione dei percorsi) non lavorano
// piu' dentro la richiesta: rispondono subito, 202, con un lavoro della coda.
// Queste funzioni tornano l'id del lavoro; l'avanzamento, l'arresto e il
// risultato li mostra components/LavoroInCoda.tsx. L'analisi dei percorsi
// invece risponde subito: e' sola lettura.
import { api } from './api'
import type { components } from '@/api/schema'
import type { JobAccepted } from './jobQueries'

/** Mette nel catalogo i libri che sono nella cartella ma non nel catalogo.
 * Il risultato del lavoro dice quanti (`imported`). */
export async function rescanLibrary(folderName: string): Promise<number> {
  const { data, error } = await api.POST('/api/v1/libraries/{library_slug}/rescan', {
    params: { path: { library_slug: folderName } },
  })
  if (error) throw error
  return (data as JobAccepted).job.id
}

/** Ricalcola le impronte di tutti i file della biblioteca. Il risultato del
 * lavoro dice quanti formati (`updated`). */
export async function recomputeLibraryHashes(folderName: string): Promise<number> {
  const { data, error } = await api.POST('/api/v1/libraries/{library_slug}/recompute-fingerprints', {
    params: { path: { library_slug: folderName } },
  })
  if (error) throw error
  return (data as JobAccepted).job.id
}

// ── Cartelle dei libri ────────────────────────────────────────────────
//
// Una biblioteca Calibre tiene i file in `<primo autore>/<titolo> (<id>)`,
// col file di ogni formato chiamato `<titolo> - <primo autore>`. Il percorso
// vero pero' sta nel database: un libro a cui si e' cambiato l'autore
// continua a funzionare anche se resta nella cartella del nome vecchio.
// Continua a funzionare, ma la biblioteca sul disco smette di corrispondere
// ai metadati — e quella e' la cartella che uno apre quando non ha Kolibre
// davanti.

/** Un libro fuori posto: `path` dov'e', `new_path` dove andrebbe, `reason`
 * perche' in una riga, `missing` se la sua cartella non c'e' sul disco. */
export type LibroFuoriPosto = components['schemas']['PathIssue']

/** Quanti libri sono fuori posto (i conti veri) e alcuni esempi. */
export type EsitoAnalisiPercorsi = components['schemas']['PathIssues']

export async function analyzeBookPaths(folderName: string): Promise<EsitoAnalisiPercorsi> {
  const { data, error } = await api.GET('/api/v1/libraries/{library_slug}/path-issues', {
    params: { path: { library_slug: folderName } },
  })
  if (error) throw error
  return data
}

/** Porta nella cartella giusta tutti i libri fuori posto della biblioteca: un
 * lavoro della coda. Il risultato dice `moved`, `failed`, `remaining`. */
export async function repairBookPaths(folderName: string): Promise<number> {
  const { data, error } = await api.POST('/api/v1/libraries/{library_slug}/repair-paths', {
    params: { path: { library_slug: folderName } },
  })
  if (error) throw error
  return (data as JobAccepted).job.id
}
