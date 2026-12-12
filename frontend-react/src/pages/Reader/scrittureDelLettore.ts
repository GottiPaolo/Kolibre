// Le letture e le scritture del lettore web sulle note.
//
// **Da zero.** Il lettore web (reader.html, src/pages/Reader) disegna sul
// libro le note di chi legge e gli lascia crearne, colorarle, commentarle,
// spostarle e cestinarle. Fino alla parte 3b del piano API lo faceva sulle
// rotte vecchie (`/api/kolibre/annotations`), con le chiavi vecchie
// (`notes`, `library`); dalla parte 3c parla con `/api/v1/highlights`
// (backend/app/api/highlights_v1.py), come il resto del sito: il commento e'
// `note`, la modifica e' un PATCH coi soli campi mandati, e l'elenco si
// chiede gia' filtrato sul libro aperto invece di scaricare tutte le note di
// chi legge e filtrarle qui.
//
// Restano in un file del lettore (e non in lib/annotationActions.ts, che
// serve le pagine del sito) perche' sono le operazioni del lettore: il
// riposizionamento a mano e l'ancora ritrovata non hanno senso altrove.
import { api } from '@/lib/api'
import { tutteLePagine } from '@/lib/tutteLePagine'
import type { Highlight, RealHighlight } from '@/types/annotation'

/** Quante note chiedere per volta: il massimo di `GET /api/v1/highlights`. */
const NOTE_PER_PAGINA = 1000

/** I colori che v1 accetta (schemas_v1_highlights.HighlightColor). */
export type ColoreDellaNota = 'yellow' | 'green' | 'blue' | 'pink' | 'orange'

/** Tutte le note attive di chi legge su questo libro, una pagina dopo
 *  l'altra. */
export function leggiLeNoteDelLibro(bookId: number): Promise<RealHighlight[]> {
  return tutteLePagine(async (offset) => {
    const { data, error } = await api.GET('/api/v1/highlights', {
      params: { query: { book_id: bookId, limit: NOTE_PER_PAGINA, offset } },
    })
    if (error) throw error
    return data
  })
}

export async function updateHighlightColor(hl: Highlight, color: string): Promise<void> {
  const { error } = await api.PATCH('/api/v1/highlights/{highlight_id}', {
    params: { path: { highlight_id: hl.id } },
    body: { color: color as ColoreDellaNota, manual_reposition: false },
  })
  if (error) throw error
}

export async function updateHighlightNotes(hl: Highlight, note: string): Promise<void> {
  const { error } = await api.PATCH('/api/v1/highlights/{highlight_id}', {
    params: { path: { highlight_id: hl.id } },
    body: { note, manual_reposition: false },
  })
  if (error) throw error
}

/**
 * Riposiziona un'evidenziazione su una selezione fatta a mano.
 *
 * Diversa da `salvaAncoraRitrovata`: quella propone una posizione che il
 * programma ha indovinato cercando il testo, e il server la accetta solo se non
 * sta coprendo una conversione riuscita. Qui la posizione l'ha indicata una
 * persona selezionando il testo, quindi vince su tutto (`manual_reposition`)
 * — e porta anche il testo nuovo, perche' estendere o restringere cambia il
 * brano.
 */
export async function riposizionaAnnotazione(id: number, cfi: string, testo: string): Promise<void> {
  const { error } = await api.PATCH('/api/v1/highlights/{highlight_id}', {
    params: { path: { highlight_id: id } },
    body: { cfi_start: cfi, text: testo, manual_reposition: true },
  })
  if (error) throw error
}

/**
 * Salva l'ancora che il lettore ha ritrovato cercando il testo.
 *
 * Senza, quella ricerca — che percorre tutto il libro — si rifarebbe a OGNI
 * apertura della nota: e' la lentezza che si avvertiva aprendo una nota
 * nel lettore. Il server la scrive solo su una nota che un'ancora non ce
 * l'ha, quindi non puo' mai sovrascrivere una posizione esatta.
 */
export async function salvaAncoraRitrovata(id: number, cfi: string): Promise<void> {
  const { error } = await api.PATCH('/api/v1/highlights/{highlight_id}', {
    params: { path: { highlight_id: id } },
    body: { cfi_start: cfi, manual_reposition: false },
  })
  if (error) throw error
}

/** Nel cestino delle note (non per sempre: si puo' ripristinare). */
export async function trashHighlight(hl: Highlight): Promise<void> {
  const { error } = await api.DELETE('/api/v1/highlights/{highlight_id}', {
    params: { path: { highlight_id: hl.id } },
  })
  if (error) throw error
}

export interface NewAnnotationPayload {
  book_id: number
  text: string
  note?: string | null
  color: string | null
  cfi_start?: string | null
  chapter?: string | null
  page?: number | null
}

// Una nota nuova su un libro della biblioteca (201). Senza colore, il giallo
// di serie di v1.
export async function createAnnotation(payload: NewAnnotationPayload): Promise<RealHighlight> {
  const { color, ...resto } = payload
  const { data, error } = await api.POST('/api/v1/highlights', {
    body: { ...resto, color: (color || 'yellow') as ColoreDellaNota },
  })
  if (error) throw error
  return data
}
