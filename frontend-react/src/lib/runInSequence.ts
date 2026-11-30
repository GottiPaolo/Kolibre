// Un'azione ripetuta su N elementi, UNO ALLA VOLTA, che non si ferma al
// primo errore e alla fine dice chi è riuscito e chi no, col motivo.
//
// Perché in sequenza e non in parallelo (come fa l'eliminazione in blocco):
// le azioni che passano di qui — la copia in un'altra biblioteca, il
// ricalcolo delle pagine — leggono e scrivono file veri sul server, e la
// copia rilegge ogni volta l'intera biblioteca di origine. Venti richieste
// insieme sono venti letture complete in contemporanea per un risultato che
// arriva comunque in fila, perché le scritture su Calibre passano da una
// coda sola. Una alla volta, invece, l'avanzamento «3 di 20» è vero.
//
// Niente import: la prova in `prove/azioni_in_sequenza.ts` importa questo
// file direttamente dal sorgente.

export interface SequenceFailure<T> {
  item: T
  reason: string
}

export interface SequenceOutcome<T, R> {
  succeeded: { item: T; result: R }[]
  failed: SequenceFailure<T>[]
}

export async function runInSequence<T, R>(
  items: readonly T[],
  task: (item: T) => Promise<R>,
  options: {
    // Il motivo leggibile di un errore: chi chiama sa come parla il server.
    reasonOf: (error: unknown) => string
    // Chiamato dopo ogni elemento, riuscito o no: `done` va da 1 a `total`.
    onProgress?: (done: number, total: number) => void
  }
): Promise<SequenceOutcome<T, R>> {
  const outcome: SequenceOutcome<T, R> = { succeeded: [], failed: [] }
  let done = 0
  for (const item of items) {
    try {
      outcome.succeeded.push({ item, result: await task(item) })
    } catch (error) {
      outcome.failed.push({ item, reason: options.reasonOf(error) })
    }
    done++
    options.onProgress?.(done, items.length)
  }
  return outcome
}
