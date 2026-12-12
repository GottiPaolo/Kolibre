// Il cestino dei libri: le regole della pagina, senza React.
//
// **Da zero** (Kolibre 2.0, blocco D10 nel server, piano 8.9 e 8.11).
// «Elimina» su un libro non lo cancella piu': lo mette nel cestino della sua
// biblioteca per 30 giorni. Il libro e' ancora la stessa riga, con letture,
// note e posizioni intatte ma nascoste; le copie sui lettori invece si tolgono
// subito. Dal cestino si puo':
//
//   - **ripristinarlo**: tornano letture, note e posizioni. La copia sui
//     lettori NON torna da sola: la risposta del server elenca i lettori che
//     la avevano (`devices_that_had_it`), e la pagina propone di rimandarla;
//   - **eliminarlo definitivamente**: la cancellazione vera, con i file;
//   - **svuotare il cestino**: la cancellazione vera di tutti.
//
// Dopo 30 giorni il server lo cancella da se' (`expires_at`).
//
// Qui solo le parti che si possono sbagliare senza accorgersene: quanti
// giorni restano, a quali lettori proporre di rimandare la copia, e come si
// riassume uno svuotamento. Niente import: la prova
// (`prove/il_cestino_dei_libri.ts`) carica questo file dal sorgente.

/**
 * Se la barra laterale mostra la voce del cestino (D7b): solo quando il
 * server ha detto che dentro c'e' almeno un libro. Al contrario di
 * «Appunti» (lib/vociNascoste.ts), nel dubbio NON si mostra: finche' il conto
 * non e' arrivato, o se la domanda fallisce, la voce non c'e' — una porta su
 * un cestino vuoto e' proprio quello che questa regola deve evitare, e il
 * cestino resta raggiungibile dalla Libreria e da `/libri/cestino`.
 */
export function voceDelCestinoVisibile(conto: number | null | undefined): boolean {
  return typeof conto === 'number' && conto > 0
}

/** Un lettore che aveva la copia quando il libro e' andato nel cestino. */
export interface LettoreCheLoAveva {
  device_id: number
  device_name?: string | null
  format?: string | null
}

/** Che cosa rimandare dopo un ripristino: una riga per lettore e formato. */
export interface DaRimandare {
  deviceId: number
  deviceName: string
  format: string
}

/**
 * Quanti giorni restano prima della cancellazione vera, da `expires_at`.
 *
 * Si arrotonda per eccesso: a 30 ore dalla scadenza «resta 1 giorno» sarebbe
 * una promessa falsa, «restano 2 giorni» no — il libro c'e' ancora domani.
 * Mai sotto zero (una scadenza passata e non ancora eseguita dal giro
 * giornaliero vale «oggi»); `null` se il server non dice la scadenza.
 */
export function giorniRimasti(expiresAt: string | null | undefined, adesso: Date): number | null {
  if (!expiresAt) return null
  const scadenza = Date.parse(expiresAt)
  if (Number.isNaN(scadenza)) return null
  const ms = scadenza - adesso.getTime()
  if (ms <= 0) return 0
  return Math.ceil(ms / 86_400_000)
}

/**
 * I lettori a cui proporre di rimandare la copia, dalla risposta del
 * ripristino: uno per (lettore, formato), senza doppioni, in ordine di nome.
 * Un lettore senza nome si mostra col suo numero.
 */
export function daRimandare(lettori: LettoreCheLoAveva[] | null | undefined): DaRimandare[] {
  const visti = new Map<string, DaRimandare>()
  for (const l of lettori ?? []) {
    const formato = (l.format || 'EPUB').toUpperCase()
    const chiave = `${l.device_id}:${formato}`
    if (visti.has(chiave)) continue
    visti.set(chiave, {
      deviceId: l.device_id,
      deviceName: l.device_name || `#${l.device_id}`,
      format: formato,
    })
  }
  return [...visti.values()].sort(
    (a, b) => a.deviceName.localeCompare(b.deviceName) || a.format.localeCompare(b.format),
  )
}

/** I nomi dei lettori, una volta sola ciascuno: per la frase «lo avevano…». */
export function nomiDeiLettori(righe: DaRimandare[]): string[] {
  return [...new Set(righe.map((r) => r.deviceName))]
}

/**
 * Il riassunto di «Svuota il cestino»: quanti cancellati, quanti no e il
 * motivo del primo che non e' riuscito (quasi sempre lo stesso per tutti,
 * per esempio un disco in sola lettura).
 */
export function esitoDelloSvuotamento(risposta: {
  deleted?: number[] | null
  failed?: { id: number; title?: string | null; reason: string }[] | null
}): { cancellati: number; falliti: number; motivo: string | null } {
  const falliti = risposta.failed ?? []
  return {
    cancellati: (risposta.deleted ?? []).length,
    falliti: falliti.length,
    motivo: falliti.length > 0 ? falliti[0].reason : null,
  }
}

/**
 * Che cosa rinfrescare dopo un gesto su una BIBLIOTECA intera (D8b): eliminarla
 * (va nel cestino delle biblioteche), ripristinarla da li', o cancellarla per
 * sempre (Q13 b).
 *
 * **Perche' anche il cestino dei libri.** Il conto della barra laterale
 * (`useQuantiNelCestino`, chiave `['book-trash', null, 'count']`) conta i libri
 * nel cestino delle biblioteche che chi guarda vede: una biblioteca che sparisce
 * o torna porta via o riporta i suoi. Fino a D8b il conto si rinfrescava solo
 * dopo i gesti sui libri, e dopo questi restava quello vecchio fino al
 * ricaricamento della pagina. Si invalida `['book-trash']` intero (anche gli
 * elenchi), per prefisso come fa react-query.
 *
 * Il `queryClient` arriva da fuori, con il solo metodo che serve: cosi' questo
 * file resta senza import e la prova lo carica dal sorgente.
 */
export type GestoSullaBiblioteca = 'eliminata' | 'ripristinata' | 'cancellata'

/**
 * Dal cestino delle biblioteche (Q13 b) anche eliminarla tocca
 * `['libraries-trash']` (ci entra); cancellarla per sempre tocca solo quello
 * (la biblioteca non era gia' fra le vive, ne' i suoi libri nel conto).
 */
export function chiaviDopoUnaBiblioteca(gesto: GestoSullaBiblioteca): string[][] {
  if (gesto === 'cancellata') return [['libraries-trash']]
  return [['libraries-trash'], ['libraries'], ['book-trash']]
}

export async function rinfrescaDopoUnaBiblioteca(
  queryClient: { invalidateQueries(filtro: { queryKey: readonly unknown[] }): Promise<unknown> },
  gesto: GestoSullaBiblioteca,
): Promise<void> {
  for (const queryKey of chiaviDopoUnaBiblioteca(gesto)) {
    await queryClient.invalidateQueries({ queryKey })
  }
}
