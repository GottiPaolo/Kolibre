// I conflitti coi lettori: le regole che la pagina Interventi legge dalle
// righe del server, tenute qui e non nel componente perché si provano da
// sole (prove/conflitti_dei_lettori.ts) e perché sbagliate direbbero una
// cosa falsa proprio mentre si decide che fare di una copia con le note.
//
// **Il contesto, da zero.** Quando i metadati di un libro cambiano, il server
// riscrive il suo EPUB; le copie già consegnate ai lettori restano quelle di
// prima. Una copia diversa dal file del server è un «conflitto»
// (backend/app/services/device_conflicts.py). Lasciarla com'è non è
// un'azione: è il difetto, e la riga resta come promemoria finché il libro
// non lascia il lettore. Le azioni sono tre: sovrascrivere tenendo la
// lettura, togliere, togliere e rimandare.
//
// **Il conflitto «di nome»** (Kolibre 2.0, piano 8.13). Dopo il cambio
// dell'id dei libri il server chiede a ogni lettore di rinominare le sue
// copie col numero nuovo; se un lettore non ci riesce (per esempio il nome
// è occupato), la copia resta col nome vecchio e nasce un conflitto con
// `kind` "name". Lì «Sovrascrivi» non c'è mai: la prima proposta è
// «Riprova il cambio di nome» (`retry_rename`), poi le due rimozioni. Un
// problema di nomi non deve costare una copia sul lettore.
//
// Niente import a runtime: la prova carica questo file direttamente con
// node, che non conosce l'alias `@/`. I tipi spariscono alla compilazione.
import type { components } from '@/api/schema'

export type DeviceConflictRow = components['schemas']['DeviceConflictRow']

/** Le decisioni che una riga può proporre. */
export type ConflictAction = 'retry_rename' | 'overwrite' | 'remove' | 'remove_and_resend'

/** L'ordine in cui si propongono: per un conflitto «di nome» la prima è
 *  riprovare il nome, per uno «di file» sovrascrivere. */
const ORDINE_DI_NOME: ConflictAction[] = ['retry_rename', 'remove', 'remove_and_resend']
const ORDINE_DI_FILE: ConflictAction[] = ['overwrite', 'remove', 'remove_and_resend']

/** Se la riga è un conflitto «di nome» (la copia ha ancora il nome vecchio). */
export function isNameConflict(row: Pick<DeviceConflictRow, 'kind'>): boolean {
  return row.kind === 'name'
}

/**
 * I pulsanti di una riga, nell'ordine in cui mostrarli.
 *
 * - **Di nome:** le decisioni che il server propone (`proposed_actions`),
 *   nell'ordine «riprova il nome, togli, togli e rimanda». «Sovrascrivi» non
 *   c'è mai, anche se un server sbagliato lo proponesse: la copia ha un nome
 *   che non è il suo, e sostituirle il file lascerebbe il nome sbagliato.
 * - **Di file:** i tre di sempre. «Sovrascrivi» resta visibile anche quando
 *   non si può (spento, col motivo: vedi `overwriteBlock`).
 */
export function rowActions(row: Pick<DeviceConflictRow, 'kind' | 'proposed_actions'>): ConflictAction[] {
  if (isNameConflict(row)) {
    const proposte = new Set(row.proposed_actions ?? [])
    return ORDINE_DI_NOME.filter((a) => proposte.has(a))
  }
  return ORDINE_DI_FILE
}

/**
 * Perché «Sovrascrivi» non si può, o null se si può. Specchio di
 * `can_overwrite` del server (capitoli uguali E lettore capace), che però
 * dice solo sì o no: il motivo si ricava da `chapters`. Se i capitoli sono
 * uguali e il server dice comunque no, l'unico motivo rimasto è il lettore,
 * cioè un plugin più vecchio della 1.0.6.
 */
export type OverwriteBlock = 'chapters_different' | 'chapters_unknown' | 'plugin_too_old'

export function overwriteBlock(row: Pick<DeviceConflictRow, 'can_overwrite' | 'chapters'>): OverwriteBlock | null {
  if (row.can_overwrite) return null
  if (row.chapters === 'different') return 'chapters_different'
  if (row.chapters === 'unknown') return 'chapters_unknown'
  return 'plugin_too_old'
}

/**
 * Dove sta una decisione già presa. Il server registra la decisione
 * (`decision`) e cambia lo stato della copia (`device_book_status`): è
 * l'insieme dei due che dice a che punto si è.
 *
 *  - `none`: nessuna decisione — la copia resta com'è;
 *  - `overwrite_waiting`: la sostituzione aspetta il prossimo Sync;
 *  - `remove_waiting`: la rimozione aspetta il prossimo Sync (vale anche per
 *    «togli e rimanda», nella sua prima metà);
 *  - `resend_waiting`: tolta, e il file nuovo aspetta di arrivare;
 *  - `remove_declined`: sul lettore hanno detto di no alla rimozione;
 *  - `waiting`: una decisione presa con la copia in uno stato non previsto —
 *    si dice solo che si aspetta, invece di inventare a che punto si è.
 */
export type DecisionState =
  | 'none'
  | 'overwrite_waiting'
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
    case 'overwrite':
      return stato === 'pending_replace' ? 'overwrite_waiting' : 'waiting'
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

/** Le righe di «Sovrascrivi tutti quelli che si possono»: le stesse che
 *  sceglie il server in /overwrite-all — ancora da decidere, e con
 *  `can_overwrite`. Una riga già decisa non si tocca: la decisione presa a
 *  mano vince sull'azione in blocco. */
export function overwritableNow(rows: DeviceConflictRow[]): DeviceConflictRow[] {
  return rows.filter((r) => r.decision == null && r.can_overwrite && !isNameConflict(r))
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
        key, library: r.library, bookId: r.book_id, format: r.format,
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

/** Quante righe di un libro un'azione in blocco toccherebbe davvero: per
 *  «Sovrascrivi» solo quelle che lo permettono (le altre il server le
 *  rifiuta col motivo), per «Riprova il cambio di nome» solo quelle «di
 *  nome», per le rimozioni quelle che le propongono. */
export function rowsForBookAction(group: BookConflicts, action: ConflictAction): number {
  return group.rows.filter((r) => {
    if (action === 'overwrite') return r.can_overwrite && !isNameConflict(r)
    return rowActions(r).includes(action)
  }).length
}

/** Il tempo di lettura in ore e minuti, per la frase «2 h 15 min». */
export function readingTimeParts(seconds: number): { hours: number; minutes: number } {
  const minuti = Math.round(Math.max(0, seconds) / 60)
  return { hours: Math.floor(minuti / 60), minutes: minuti % 60 }
}
