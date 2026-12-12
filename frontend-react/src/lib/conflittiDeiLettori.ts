// I conflitti coi lettori: le regole che la pagina Interventi legge dalle
// righe del server, tenute qui e non nel componente perché si provano da
// sole (prove/conflitti_dei_lettori.ts) e perché sbagliate direbbero una
// cosa falsa proprio mentre si decide che fare di una copia con le note.
//
// **Il contesto, da zero.** Quando i metadati di un libro cambiano, il server
// riscrive il suo EPUB; le copie già consegnate ai lettori restano quelle di
// prima. Una copia diversa dal file del server è un «conflitto»
// (backend/app/services/device_conflicts.py). Il conflitto è
// un'informazione: la copia sul lettore funziona, e lasciarla com'è non è
// un'azione ma il difetto; la riga resta come promemoria finché il libro non
// lascia il lettore. Il server dice anche se la copia differisce solo nei
// dati del libro o anche nel testo (`text`: `same`, `different`, `unknown`).
// Le azioni sono solo quelle che il server propone (`proposed_actions`):
// togliere, togliere e rimandare, e per i conflitti «di nome» riprovare il
// nome. Sovrascrivere la copia non esiste più (Kolibre 2.0, «un'impronta
// sola»).
//
// **Il conflitto «di nome»** (Kolibre 2.0, piano 8.13). Dopo il cambio
// dell'id dei libri il server chiede a ogni lettore di rinominare le sue
// copie col numero nuovo; se un lettore non ci riesce (per esempio il nome
// è occupato), la copia resta col nome vecchio e nasce un conflitto con
// `kind` "name". Lì la prima proposta è «Riprova il cambio di nome»
// (`retry_rename`), poi le due rimozioni. Un problema di nomi non deve
// costare una copia sul lettore.
//
// Niente import a runtime: la prova carica questo file direttamente con
// node, che non conosce l'alias `@/`. I tipi spariscono alla compilazione.
import type { components } from '@/api/schema'

// Dalla tappa 3 del piano API (parte 3c) le righe sono quelle di v1
// (`GET /api/v1/interventions/device-conflicts`): `library_slug` al posto di
// `library`, gli istanti con la Z.
export type DeviceConflictRow = components['schemas']['DeviceConflict']

/** Le decisioni che una riga può proporre. */
export type ConflictAction = 'retry_rename' | 'remove' | 'remove_and_resend'

/** L'ordine in cui si mostrano: riprovare il nome (solo dove serve), poi le
 *  due rimozioni. */
const ORDINE: ConflictAction[] = ['retry_rename', 'remove', 'remove_and_resend']

/** Se la riga è un conflitto «di nome» (la copia ha ancora il nome vecchio). */
export function isNameConflict(row: Pick<DeviceConflictRow, 'kind'>): boolean {
  return row.kind === 'name'
}

/**
 * I pulsanti di una riga, nell'ordine in cui mostrarli: solo le decisioni che
 * il server propone (`proposed_actions`), nell'ordine «riprova il nome,
 * togli, togli e rimanda». Un valore che il sito non conosce (per esempio
 * l'«overwrite» di un server vecchio) non diventa un pulsante.
 */
export function rowActions(row: Pick<DeviceConflictRow, 'proposed_actions'>): ConflictAction[] {
  const proposte = new Set<string>(row.proposed_actions ?? [])
  return ORDINE.filter((a) => proposte.has(a))
}

/** Che cosa è cambiato fra la copia del lettore e il file del server: solo
 *  i dati del libro (`same`), anche il testo (`different`), o non si sa.
 *  Un valore assente o sconosciuto vale «non si sa»: è l'unica frase che non
 *  può dire una cosa falsa. */
export type TextChange = 'same' | 'different' | 'unknown'

export function textChange(row: Pick<DeviceConflictRow, 'text'>): TextChange {
  return row.text === 'same' || row.text === 'different' ? row.text : 'unknown'
}

/**
 * Dove sta una decisione già presa. Il server registra la decisione
 * (`decision`) e cambia lo stato della copia (`device_book_status`): è
 * l'insieme dei due che dice a che punto si è.
 *
 *  - `none`: nessuna decisione — la copia resta com'è;
 *  - `remove_waiting`: la rimozione aspetta il prossimo Sync (vale anche per
 *    «togli e rimanda», nella sua prima metà);
 *  - `resend_waiting`: tolta, e il file nuovo aspetta di arrivare;
 *  - `remove_declined`: sul lettore hanno detto di no alla rimozione;
 *  - `waiting`: una decisione presa con la copia in uno stato non previsto —
 *    si dice solo che si aspetta, invece di inventare a che punto si è.
 */
export type DecisionState =
  | 'none'
  | 'remove_waiting'
  | 'resend_waiting'
  | 'remove_declined'
  | 'waiting'

export function decisionState(row: Pick<DeviceConflictRow, 'decision' | 'device_book_status'>): DecisionState {
  const stato = row.device_book_status
  switch (row.decision) {
    case null:
    case undefined:
      return 'none'
    case 'remove':
    case 'remove_and_resend':
      if (stato === 'pending_delete') return 'remove_waiting'
      if (stato === 'delete_declined') return 'remove_declined'
      if (row.decision === 'remove_and_resend' && (stato === 'pending_send' || stato === 'send_failed')) {
        return 'resend_waiting'
      }
      return 'waiting'
    default:
      return 'waiting'
  }
}

export interface BookConflicts {
  key: string
  library: string | null
  bookId: number
  format: string
  title: string | null
  author: string | null
  rows: DeviceConflictRow[]
}

/**
 * Le righe raggruppate per libro (id, formato): è l'unità della
 * decisione «per libro, su tutti i lettori». In ordine di titolo, e dentro
 * ogni libro in ordine di lettore. Un libro senza titolo (non più in
 * biblioteca) va in fondo.
 */
export function groupByBook(rows: DeviceConflictRow[]): BookConflicts[] {
  const gruppi = new Map<string, BookConflicts>()
  for (const r of rows) {
    const key = `${r.book_id}:${r.format}`
    let g = gruppi.get(key)
    if (!g) {
      g = {
        key, library: r.library_slug, bookId: r.book_id, format: r.format,
        title: r.title, author: r.author, rows: [],
      }
      gruppi.set(key, g)
    }
    g.rows.push(r)
  }
  const elenco = [...gruppi.values()]
  for (const g of elenco) g.rows.sort((a, b) => a.device_name.localeCompare(b.device_name))
  elenco.sort((a, b) => {
    if (a.title == null || b.title == null) return a.title == null ? (b.title == null ? 0 : 1) : -1
    return a.title.localeCompare(b.title)
  })
  return elenco
}

/** Quante righe di un libro un'azione in blocco toccherebbe davvero:
 *  quelle che la propongono (per «Riprova il cambio di nome» di solito solo
 *  quelle «di nome»). */
export function rowsForBookAction(group: BookConflicts, action: ConflictAction): number {
  return group.rows.filter((r) => rowActions(r).includes(action)).length
}

/** Il tempo di lettura in ore e minuti, per la frase «2 h 15 min». */
export function readingTimeParts(seconds: number): { hours: number; minutes: number } {
  const minuti = Math.round(Math.max(0, seconds) / 60)
  return { hours: Math.floor(minuti / 60), minutes: minuti % 60 }
}
