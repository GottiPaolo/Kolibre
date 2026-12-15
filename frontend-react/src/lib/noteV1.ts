// Le regole pure delle note in v1 (tappa 3 del piano API, parte 3b).
//
// **Da zero.** Le note (le evidenziazioni, coi loro commenti) sono passate
// dalle rotte vecchie (`/api/kolibre/annotations`) a quelle di v1
// (`/api/v1/highlights`). Il nuovo tentativo sulle posizioni fallite e'
// diventato un lavoro della coda: qui quello che il sito legge dal suo
// risultato, senza il client, cosi' la prova `prove/autori_e_note_v1.ts`
// lo carica dal sorgente. (Gli appunti del vault stanno in
// lib/appuntiActions.ts, con le forme di v1.)

/**
 * Quante note il lavoro `annotations.recompute_positions` ha rimesso in
 * coda: `reset` nel risultato del lavoro (services/system_jobs.py). Prima
 * lo diceva la risposta della rotta vecchia (`retry-failed-positions`).
 */
export function rimesseInCoda(job: { result?: unknown } | null | undefined): number {
  const r = job?.result
  if (!r || typeof r !== 'object' || Array.isArray(r)) return 0
  const n = (r as { reset?: unknown }).reset
  return typeof n === 'number' && Number.isFinite(n) ? n : 0
}
