// Le forme restituite da backend/app/api/annotations.py.
//
// **Dal 05/11/2026 arrivano dallo schema** (`schemas_risposte.py`): prima
// erano scritte a mano leggendo il codice Python, perché quegli endpoint non
// dichiaravano niente e `schema.d.ts` li tipizzava `unknown`.
//
// Fino al blocco C6 di F3 l'elenco mescolava le evidenziazioni e le
// **orfane** (un file mai riconosciuto, con un `id` stringa "orphan-<n>").
// Con N2 le note di un libro estraneo restano sul lettore: la forma è una
// sola. `is_orphan` arriva ancora, sempre falso (debito del server, per il
// plugin di Obsidian), e qui non si legge più.
import type { components } from '@/api/schema'

export type HighlightSource = 'web' | 'device' | 'calibre'

/** Un'evidenziazione su un libro della biblioteca. */
export type RealHighlight = components['schemas']['Evidenziazione']
/** Quello che l'elenco restituisce: le evidenziazioni, tutte su un libro. */
export type Highlight = RealHighlight

/**
 * Il dispositivo come lo porta `GET /api/devices`.
 *
 * Era un'interfaccia di due campi scritta a mano «perché solo quelli
 * servono». Dal 05/11/2026 l'elenco dichiara la sua forma, e questo è un
 * alias dello stesso tipo che usa la pagina Dispositivi: due copie dello
 * stesso dato diventano due dati diversi alla prima modifica.
 */
export type AnnotationDevice = components['schemas']['DispositivoInElenco']
