// Funzioni pure e di scrittura per la pagina Annotazioni — porting 1:1 dei
// payload/endpoint reali usati da frontend/src/App.vue e
// frontend/src/utils/highlightHelpers.js. File separato da bookActions.ts
// per evitare conflitti di merge con altre pagine in lavorazione in
// parallelo.
import JSZip from 'jszip'
import { api } from './api'
import { formatDateTime } from './deviceFormat'
import { t, type Valori } from './i18n'
import type { Highlight, RealHighlight } from '@/types/annotation'

// Funzione e non una costante, come fixedColumnLabels in lib/libraryColumns.ts:
// le label sono testo visibile e devono ricalcolarsi al cambio lingua.
// "Calibre" è un nome di prodotto, non si traduce.
export function highlightSourceBadges(
  t: (chiave: string, valori?: Valori) => string
): Record<string, { icon: string; label: string }> {
  return {
    web: { icon: '🌐', label: t('annotations.source.web') },
    device: { icon: '📱', label: t('annotations.source.device') },
    calibre: { icon: '📚', label: 'Calibre' },
  }
}

// Un'evidenziazione 'device' porta con sé QUALE dispositivo (device_name,
// serializzato dal backend) — usarlo al posto della label generica
// "Dispositivo" quando c'è, così si vede a colpo d'occhio da quale device
// viene ogni nota invece di doverlo indovinare.
export function highlightSourceBadge(
  hl: Highlight,
  t: (chiave: string, valori?: Valori) => string
): { icon: string; label: string } {
  if (hl.source === 'device' && hl.device_name) {
    return { icon: '📱', label: hl.device_name }
  }
  const badges = highlightSourceBadges(t)
  return badges[hl.source] ?? badges.web
}

// Un highlight 'device' ottiene un cfi_start apribile solo dopo la
// conversione lazy del backend (services/highlight_position.py); quando è
// già stata tentata e fallita (position_status === 'failed') non c'è nessun
// punto a cui saltare. (Fino al blocco C6 c'erano anche le orfane, senza
// nessun libro: con N2 non arrivano più.)
export function highlightPositionUnavailable(hl: Highlight): boolean {
  return (
    hl.source === 'device' &&
    !hl.cfi_start &&
    (hl.position_status === 'failed' || hl.position_status === 'libro_assente')
  )
}

// Una sola frase per i due casi. Fino alla 1.x `libro_assente` aveva la sua
// («il libro non è più in biblioteca, ricollegala»), ma dalla 2.0 una nota
// senza libro non c'è più: le note di un libro eliminato restano col libro
// nel cestino, e `libro_assente` vuol dire solo che il libro non ha un EPUB
// in cui cercare la posizione.
export function highlightUnavailableReason(_hl: Highlight, t: (chiave: string, valori?: Valori) => string): string {
  return t('annotations.highlight.unresolvedPosition')
}

// I libri si raggruppano sull'id del libro (`books.id`), unico in tutto
// Kolibre dalla 2.0.
export function highlightGroupKey(hl: Highlight): string {
  return `book:${hl.book_id}`
}

function realId(hl: Highlight): number {
  return typeof hl.id === 'number' ? hl.id : Number(hl.id)
}

export async function updateHighlightColor(hl: Highlight, color: string): Promise<void> {
  const { error } = await api.PUT('/api/kolibre/annotations/{id}', { params: { path: { id: realId(hl) } }, body: { color } })
  if (error) throw error
}

export async function updateHighlightNotes(hl: Highlight, notes: string): Promise<void> {
  const { error } = await api.PUT('/api/kolibre/annotations/{id}', { params: { path: { id: realId(hl) } }, body: { notes } })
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
/**
 * Riposiziona un'evidenziazione su una selezione fatta a mano.
 *
 * Diversa da `salvaAncoraRitrovata`: quella propone una posizione che il
 * programma ha indovinato cercando il testo, e il server la accetta solo se non
 * sta coprendo una conversione riuscita. Qui la posizione l'ha indicata una
 * persona selezionando il testo, quindi vince su tutto — e porta anche il testo
 * nuovo, perche' estendere o restringere cambia il brano.
 */
export async function riposizionaAnnotazione(id: number, cfi: string, testo: string): Promise<void> {
  const { error } = await api.PUT('/api/kolibre/annotations/{id}', {
    params: { path: { id } },
    body: { cfi_start: cfi, text: testo, riposizionamento_manuale: true } as unknown as Record<string, unknown>,
  })
  if (error) throw error
}

export async function salvaAncoraRitrovata(id: number, cfi: string): Promise<void> {
  const { error } = await api.PUT('/api/kolibre/annotations/{id}', {
    params: { path: { id } },
    body: { cfi_start: cfi } as unknown as Record<string, unknown>,
  })
  if (error) throw error
}

/**
 * Chiede conferma prima di mandare un'evidenziazione nel Cestino.
 *
 * Il bottone diceva "Elimina" e partiva al primo clic. Che l'azione sia
 * reversibile — va nel Cestino, da dove si ripristina — non basta: su una
 * pagina che mostra centinaia di righe un clic sbagliato si deve prima
 * NOTARE, e poi si deve sapere dove andare a cercare. Chiesto il 01/10/2026,
 * in maiuscolo.
 *
 * Vive qui e non nelle due pagine che la chiamano perché due conferme scritte
 * separatamente diventano due conferme che dicono cose diverse.
 *
 * Il messaggio dice la verità, cioè che si recupera: una conferma che minaccia
 * l'irreparabile dove non c'è insegna a cliccare "ok" senza leggere, e il
 * giorno che la minaccia è vera non la si legge comunque. Riporta anche
 * l'inizio del testo, che è la cosa che fa accorgere di aver preso la riga
 * sbagliata.
 */
export function confermaCestino(hl: Highlight): boolean {
  const testo = (hl.text || '').replace(/\s+/g, ' ').trim()
  const anteprima = testo.length > 120 ? `${testo.slice(0, 120)}…` : testo
  return window.confirm(
    t('annotations.highlight.confirmTrash.question') +
      (anteprima ? `\n\n«${anteprima}»` : '') +
      '\n\n' +
      t('annotations.highlight.confirmTrash.hint')
  )
}

export async function trashHighlight(hl: Highlight): Promise<void> {
  const { error } = await api.DELETE('/api/kolibre/annotations/{id}', { params: { path: { id: realId(hl) } } })
  if (error) throw error
}

export async function restoreHighlight(hl: Highlight): Promise<void> {
  const { error } = await api.POST('/api/kolibre/annotations/{id}/restore', { params: { path: { id: realId(hl) } } })
  if (error) throw error
}

export async function purgeHighlight(hl: Highlight): Promise<void> {
  const { error } = await api.DELETE('/api/kolibre/annotations/{id}', {
    params: { path: { id: realId(hl) }, query: { permanent: true } },
  })
  if (error) throw error
}

export interface NewAnnotationPayload {
  book_id: number
  text: string
  comment?: string | null
  color: string | null
}

// `RealHighlight` e non `Highlight`: questo endpoint crea sempre
// un'evidenziazione su un libro della biblioteca (il payload porta
// `book_id`), mai un'orfana — quelle nascono solo da un
// dispositivo. Da quando il server dichiara le due forme separate, il tipo
// arriva dallo schema e l'asserzione non serve.
export async function createAnnotation(payload: NewAnnotationPayload): Promise<RealHighlight> {
  const { data, error } = await api.POST('/api/kolibre/annotations', { body: payload })
  if (error) throw error
  return data
}

// "Ritenta conversioni CFI fallite" — position_status='failed' non è mai
// ritentato automaticamente (vedi il docstring del backend), quindi questo
// è l'unico modo per rimettere in coda quelle righe dopo aver corretto
// l'EPUB sottostante. Ritorna il conteggio di righe rimesse in coda.
export async function retryFailedPositions(): Promise<number> {
  const { data, error } = await api.POST('/api/kolibre/annotations/retry-failed-positions', {})
  if (error) throw error
  return data.reset
}

// ── Export client-side (Markdown/HTML) ──
// GET /api/kolibre/annotations/export esiste lato backend ma serve solo al
// plugin Obsidian (raggruppa diversamente, sempre e comunque per libro); la
// pagina Annotazioni del Vue ha sempre generato il file lato browser dagli
// stessi highlight già filtrati/mostrati a schermo — portato 1:1 qui.
// **La data si formatta, non si stampa.** Qui finiva `h.created_at` cosi'
// come arriva dal server: prima "2026-11-04 21:00:00", cioe' un'ora UTC che
// nel file di appunti sembrava l'ora in cui avevi evidenziato — e non lo era,
// era un'ora (o due) prima. Da quando il server dichiara il fuso
// (`backend/app/istanti.py`) quella stringa e' giusta ma illeggibile
// ("...+00:00"), e un file di appunti non e' il posto per un timestamp
// tecnico. `formatDateTime` la porta nel fuso di chi legge e la scrive come
// si scrive una data.
function escapeHtml(s: string | null | undefined): string {
  const map: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }
  return String(s ?? '').replace(/[&<>"]/g, (c) => map[c])
}

function slugFilename(s: string | null | undefined): string {
  return String(s || 'annotazioni').replace(/[^a-z0-9\- _]/gi, '').trim().replace(/\s+/g, '_').slice(0, 80) || 'annotazioni'
}

function triggerBrowserDownload(filename: string, content: string, mime: string): void {
  const blob = new Blob([content], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

interface ExportGroup {
  title: string
  author: string
  items: Highlight[]
}

// Raggruppa sempre per libro (stessa chiave usata a schermo), indipendente
// dalla modalità di raggruppamento attualmente selezionata sulla pagina —
// l'export organizza sempre per libro, solo la vista in pagina varia.
function groupHighlightsForExport(list: Highlight[]): ExportGroup[] {
  const map = new Map<string, ExportGroup>()
  for (const h of list) {
    const key = highlightGroupKey(h)
    if (!map.has(key)) {
      map.set(key, {
        title: h.book_title || t('annotations.highlight.unknownTitle'),
        author: h.book_author || t('annotations.highlight.unknownAuthor'),
        items: [],
      })
    }
    map.get(key)!.items.push(h)
  }
  return Array.from(map.values())
}

function exportGroupToMarkdown(g: ExportGroup): string {
  let out = `# ${g.title}\n\n*${g.author}*\n\n`
  for (const h of g.items) {
    out += `> ${h.text}\n\n`
    if (h.notes) out += `**${t('annotations.export.noteLabel')}:** ${h.notes}\n\n`
    const meta = [highlightSourceBadge(h, t).label, h.chapter, formatDateTime(h.created_at)].filter(Boolean).join(' · ')
    out += `_${meta}_\n\n---\n\n`
  }
  return out
}

function exportGroupToHtml(g: ExportGroup): string {
  let out = `<h1>${escapeHtml(g.title)}</h1><p><em>${escapeHtml(g.author)}</em></p>`
  for (const h of g.items) {
    out += `<blockquote>${escapeHtml(h.text)}</blockquote>`
    if (h.notes) out += `<p><strong>${escapeHtml(t('annotations.export.noteLabel'))}:</strong> ${escapeHtml(h.notes)}</p>`
    const meta = [highlightSourceBadge(h, t).label, h.chapter, formatDateTime(h.created_at)].filter(Boolean).join(' · ')
    out += `<p><small>${escapeHtml(meta)}</small></p><hr/>`
  }
  return out
}

// "multi" produceva un download browser per libro (a.click() in loop): Chrome
// e Firefox permettono solo il primo download automatico di una sequenza e
// bloccano silenziosamente gli altri finché l'utente non concede un permesso
// esplicito — da qui il bug "scarica un solo file invece di tutti". Un unico
// file .zip aggira il limite: resta un solo download reale, un file per
// libro al suo interno.
export async function exportAnnotations(
  list: Highlight[],
  format: 'md' | 'html',
  scope: 'single' | 'multi'
): Promise<{ groupCount: number }> {
  const groups = groupHighlightsForExport(list)
  const isHtml = format === 'html'
  const ext = isHtml ? 'html' : 'md'
  const mime = isHtml ? 'text/html' : 'text/markdown'
  const render = isHtml ? exportGroupToHtml : exportGroupToMarkdown

  if (scope === 'multi') {
    const zip = new JSZip()
    const usedNames = new Set<string>()
    for (const g of groups) {
      const base = slugFilename(g.title)
      let name = `${base}.${ext}`
      let n = 2
      while (usedNames.has(name)) name = `${base}_${n++}.${ext}`
      usedNames.add(name)
      zip.file(name, render(g))
    }
    const blob = await zip.generateAsync({ type: 'blob' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'annotazioni_kolibre.zip'
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  } else {
    const combined = groups.map(render).join(isHtml ? '<hr/>' : '\n\n')
    triggerBrowserDownload('annotazioni_kolibre.' + ext, combined, mime)
  }
  return { groupCount: groups.length }
}
