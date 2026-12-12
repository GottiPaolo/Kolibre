// Funzioni pure e di scrittura per la pagina Annotazioni — porting 1:1 dei
// payload/endpoint reali usati da frontend/src/App.vue e
// frontend/src/utils/highlightHelpers.js. File separato da bookActions.ts
// per evitare conflitti di merge con altre pagine in lavorazione in
// parallelo.
//
// Dalla tappa 3 del piano API (parte 3b) le scritture vanno alle rotte v1
// (`/api/v1/highlights`) e le note hanno la forma di v1 (`HighlightV1`:
// `note`, `library_slug`, stati della posizione in inglese). Il lettore web
// ha le sue scritture, ancora sulle rotte vecchie, in
// pages/Reader/scrittureDelLettore.ts.
import JSZip from 'jszip'
import { api } from './api'
import { formatDateTime } from './deviceFormat'
import { t, type Valori } from './i18n'
import type { HighlightV1 as Highlight } from '@/types/annotation'
import type { JobAccepted } from './jobQueries'
import type { components } from '@/api/schema'

type HighlightColor = NonNullable<components['schemas']['HighlightPatch']['color']>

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
    (hl.position_status === 'failed' || hl.position_status === 'book_missing')
  )
}

// Una sola frase per i due casi. Fino alla 1.x `libro_assente` (in v1
// `book_missing`) aveva la sua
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

export async function updateHighlightColor(hl: Highlight, color: string): Promise<void> {
  const { error } = await api.PATCH('/api/v1/highlights/{highlight_id}', {
    params: { path: { highlight_id: hl.id } },
    body: { color: color as HighlightColor, manual_reposition: false },
  })
  if (error) throw error
}

/** Il commento della nota (in v1 `note`). */
export async function updateHighlightNotes(hl: Highlight, note: string): Promise<void> {
  const { error } = await api.PATCH('/api/v1/highlights/{highlight_id}', {
    params: { path: { highlight_id: hl.id } },
    body: { note, manual_reposition: false },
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
  const { error } = await api.DELETE('/api/v1/highlights/{highlight_id}', {
    params: { path: { highlight_id: hl.id } },
  })
  if (error) throw error
}

export async function restoreHighlight(hl: Highlight): Promise<void> {
  const { error } = await api.POST('/api/v1/highlights/{highlight_id}/restore', {
    params: { path: { highlight_id: hl.id } },
  })
  if (error) throw error
}

export async function purgeHighlight(hl: Highlight): Promise<void> {
  const { error } = await api.DELETE('/api/v1/highlights/{highlight_id}', {
    params: { path: { highlight_id: hl.id }, query: { permanent: true } },
  })
  if (error) throw error
}

/** Il tipo del lavoro che ritenta le posizioni (services/system_jobs.py). */
export const RECOMPUTE_POSITIONS_KIND = 'annotations.recompute_positions'

// "Ritenta conversioni CFI fallite" — position_status='failed' non è mai
// ritentato automaticamente (vedi il docstring del backend), quindi questo
// è l'unico modo per rimettere in coda quelle righe dopo aver corretto
// l'EPUB sottostante. Dalla tappa 3 del piano API e' un lavoro della coda:
// `POST /api/v1/highlights/recompute-positions` risponde 202 col lavoro, e
// qui si torna il suo id da seguire (components/LavoroInCoda.tsx). Il
// risultato del lavoro dice quante ne ha rimesse in coda (`reset`). Il 409
// `job_already_running` si solleva: lo legge `avviaUnLavoro`.
export async function retryFailedPositions(): Promise<number> {
  const { data, error } = await api.POST('/api/v1/highlights/recompute-positions', { body: {} })
  if (error) throw error
  return (data as JobAccepted).job.id
}

// ── Export client-side (Markdown/HTML) ──
// L'esportazione del server (`GET /api/v1/highlights/export`, e la vecchia
// che usa il plugin Obsidian) raggruppa diversamente, sempre e comunque per
// libro; la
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
    if (h.note) out += `**${t('annotations.export.noteLabel')}:** ${h.note}\n\n`
    const meta = [highlightSourceBadge(h, t).label, h.chapter, formatDateTime(h.created_at)].filter(Boolean).join(' · ')
    out += `_${meta}_\n\n---\n\n`
  }
  return out
}

function exportGroupToHtml(g: ExportGroup): string {
  let out = `<h1>${escapeHtml(g.title)}</h1><p><em>${escapeHtml(g.author)}</em></p>`
  for (const h of g.items) {
    out += `<blockquote>${escapeHtml(h.text)}</blockquote>`
    if (h.note) out += `<p><strong>${escapeHtml(t('annotations.export.noteLabel'))}:</strong> ${escapeHtml(h.note)}</p>`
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
