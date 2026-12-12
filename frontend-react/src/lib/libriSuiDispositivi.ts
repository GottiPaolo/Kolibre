// Su quali dispositivi stanno i libri che si stanno per eliminare.
//
// **Perché esiste** (26/11/2026). Eliminare un libro dalla biblioteca
// lo toglie anche dai lettori che lo hanno, alla loro prossima Sync, qualunque
// sia la loro regola di rimozione: un libro che non esiste più sul server non
// può restare su un lettore. La finestra di conferma deve dirlo, per un libro
// e per cento, prima che si prema «Elimina».
//
// Qui solo la parte che si può sbagliare senza accorgersene: dalla risposta
// del server (`POST /api/v1/books/device-presence`: per ogni libro i suoi
// dispositivi, un elenco) all'elenco per dispositivo che la finestra mostra. Niente import, così la prova `prove/avviso_prima_di_eliminare.ts`
// carica questo file direttamente dal sorgente.

export interface DeviceRef {
  device_id: number
  device_name: string
}

/** Un libro della risposta: i dispositivi che lo hanno (vuoto se nessuno). */
export interface BookDevicePresence {
  book_id: number
  devices: readonly DeviceRef[]
}

export interface BookRef {
  id: number
  title: string
}

export interface DeviceWithBooks {
  deviceId: number
  deviceName: string
  titles: string[]
}

/**
 * I dispositivi, ciascuno con i titoli dei libri selezionati che ha.
 *
 * Solo i libri della selezione (il server potrebbe rispondere di più, mai di
 * meno), nell'ordine della selezione; i dispositivi in ordine di nome. Un
 * dispositivo compare una volta sola anche se ha più libri.
 */
export function devicesWithBooks(
  books: readonly BookRef[],
  onDevices: readonly BookDevicePresence[]
): DeviceWithBooks[] {
  const perLibro = dispositiviPerLibro(onDevices)
  const perDispositivo = new Map<number, DeviceWithBooks>()
  for (const libro of books) {
    for (const d of perLibro.get(libro.id) ?? []) {
      let voce = perDispositivo.get(d.device_id)
      if (!voce) {
        voce = { deviceId: d.device_id, deviceName: d.device_name, titles: [] }
        perDispositivo.set(d.device_id, voce)
      }
      if (!voce.titles.includes(libro.title)) voce.titles.push(libro.title)
    }
  }
  return [...perDispositivo.values()].sort((a, b) => a.deviceName.localeCompare(b.deviceName))
}

/** Quanti libri della selezione stanno su almeno un dispositivo. */
export function booksOnSomeDevice(
  books: readonly BookRef[],
  onDevices: readonly BookDevicePresence[]
): number {
  const perLibro = dispositiviPerLibro(onDevices)
  return books.filter((b) => (perLibro.get(b.id) ?? []).length > 0).length
}

function dispositiviPerLibro(onDevices: readonly BookDevicePresence[]): Map<number, readonly DeviceRef[]> {
  return new Map(onDevices.map((b) => [b.book_id, b.devices]))
}
