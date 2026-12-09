// Che cosa succede sui lettori se un libro si trasloca o si accorpa.
//
// **Perché esiste** (F2, 30/11/2026). «Copia ed elimina» verso
// un'altra biblioteca e l'accorpamento dei doppioni fanno sparire il numero
// del libro. Sui lettori che lo hanno, la copia RESTA (cambia solo nome, con
// posizione, note e statistiche) se il file di arrivo è lo stesso — stessa
// impronta, o stessi capitoli — e il lettore ha il plugin 1.0.6; altrimenti
// si toglie alla prossima Sync, come prima. La finestra di conferma lo dice
// per lettore, dalla risposta di `POST /api/kolibre/books/move-impact`.
//
// Qui la riduzione da «per copia» (un libro, un formato, un lettore) a «per
// lettore», che è quello che una persona vuole sapere. Un lettore con più
// copie (più libri accorpati, più formati) le somma. Niente import, così la
// prova `prove/avvisi_prima_di_eliminare_e_traslocare.ts` carica questo file
// direttamente dal sorgente.

export interface CopyCase {
  device_id: number
  device_name: string
  format: string
  case: string
  reason: string | null
}

export interface PlannedMove {
  target: { kind: string; library: string; book_id: number | null }
  devices: CopyCase[]
}

export interface ReaderOutcome {
  deviceId: number
  deviceName: string
  /** Copie che restano senza riscaricarle. */
  kept: number
  /** Di queste, quante solo per «stessi capitoli» (diventano un conflitto:
   *  una versione precedente che sul lettore funziona). */
  keptByChapters: number
  /** Copie che si tolgono alla prossima Sync. */
  removed: number
  /** Perché si tolgono, senza ripetizioni, nell'ordine in cui si incontrano. */
  reasons: string[]
}

export interface MoveSummary {
  readers: ReaderOutcome[]
  /** Quante operazioni la destinazione rifiuta (il libro c'è già, senza
   *  tutti i formati): non si fa niente, e va detto. */
  refused: number
}

export function summarizeMoves(operations: readonly PlannedMove[] | null | undefined): MoveSummary {
  const byDevice = new Map<number, ReaderOutcome>()
  let refused = 0
  for (const op of operations ?? []) {
    if (op.target?.kind === 'refused') {
      refused += 1
      continue
    }
    for (const c of op.devices ?? []) {
      let r = byDevice.get(c.device_id)
      if (!r) {
        r = { deviceId: c.device_id, deviceName: c.device_name, kept: 0, keptByChapters: 0, removed: 0, reasons: [] }
        byDevice.set(c.device_id, r)
      }
      if (c.case === 'same_file' || c.case === 'same_chapters') {
        r.kept += 1
        if (c.case === 'same_chapters') r.keptByChapters += 1
      } else {
        r.removed += 1
        if (c.reason && !r.reasons.includes(c.reason)) r.reasons.push(c.reason)
      }
    }
  }
  const readers = [...byDevice.values()].sort((a, b) => a.deviceName.localeCompare(b.deviceName))
  return { readers, refused }
}
