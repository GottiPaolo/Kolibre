// Le forme delle note (evidenziazioni). Dalla tappa 3 del piano API sono
// quelle di v1 (backend/app/api/highlights_v1.py), per il sito e per il
// lettore web.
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

/** Un'evidenziazione su un libro della biblioteca, come la legge il lettore
 *  web (src/pages/Reader). Dalla parte 3c del piano API e' la forma di v1,
 *  la stessa delle pagine del sito (`HighlightV1` qui sotto): il lettore e'
 *  passato a `/api/v1/highlights`. I due nomi restano perche' il lettore li
 *  usa ovunque; dicono la stessa cosa. */
export type RealHighlight = components['schemas']['Highlight']
/** Le evidenziazioni del lettore: tutte su un libro della biblioteca. */
export type Highlight = RealHighlight

/**
 * Una nota nella forma di v1 (`/api/v1/highlights`, tappa 3 del piano API,
 * parte 3b): la usano le pagine del sito (Note, scheda di un libro,
 * Interventi). Rispetto alla vecchia: il commento e' `note` (non `notes`),
 * la biblioteca `library_slug`, gli stati della posizione in inglese
 * (`book_missing` per `libro_assente`), e il cestino dice `trashed_at`.
 */
export type HighlightV1 = components['schemas']['Highlight']

/**
 * Il dispositivo come lo porta `GET /api/v1/devices`.
 *
 * Era un'interfaccia di due campi scritta a mano «perché solo quelli
 * servono». Dal 05/11/2026 l'elenco dichiara la sua forma, e questo è un
 * alias dello stesso tipo che usa la pagina Dispositivi: due copie dello
 * stesso dato diventano due dati diversi alla prima modifica.
 */
export type AnnotationDevice = components['schemas']['Device']
