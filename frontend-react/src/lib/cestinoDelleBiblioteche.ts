// Il cestino delle biblioteche: le regole della sezione, senza React.
//
// **Da zero** (Kolibre 2.0, Q13 b e Q16; services/library_trash.py nel
// server). «Elimina biblioteca» non la cancella piu': la mette nel cestino.
// La biblioteca e' ancora la stessa, con i suoi libri, le note, le letture e
// i permessi, ma non si vede da nessuna parte; i suoi libri si tolgono dai
// lettori (che prima mandano note e posizione). Non scade da sola. Dal
// cestino:
//
//   - il proprietario (o il fondatore) la **ripristina**: torna tutto. Le
//     copie sui lettori non tornano da sole: la risposta del server elenca,
//     per libro, i lettori che le avevano (`devices_that_had_it`), e la
//     sezione propone di rimandarle;
//   - un amministratore (o il fondatore) la **cancella per sempre**, dopo un
//     riepilogo coi numeri (`deletion-impact`).
//
// Qui le parti che si possono sbagliare senza accorgersene: che cosa
// rimandare (un invio per libro, lettore e formato, senza doppioni), quando
// la voce «Cestino» della barra laterale si vede, e quali conti del
// riepilogo si dicono. Niente import: la prova
// (`prove/il_cestino_delle_biblioteche.ts`) carica questo file dal sorgente.

/** Una copia che un lettore aveva e ha gia' tolto, dalla risposta del ripristino. */
export interface CopiaTolta {
  book_id: number
  title?: string | null
  device_id: number
  device_name?: string | null
  format: string
}

/** Un invio da proporre: un libro, un lettore, un formato. */
export interface InvioDaProporre {
  bookId: number
  title: string
  deviceId: number
  deviceName: string
  format: string
}

/**
 * Gli invii da proporre dopo il ripristino di una biblioteca: uno per
 * (libro, lettore, formato), senza doppioni, in ordine di lettore e poi di
 * titolo. Un lettore senza nome si mostra col suo numero, un libro senza
 * titolo col suo.
 */
export function inviiDaProporre(copie: CopiaTolta[] | null | undefined): InvioDaProporre[] {
  const visti = new Map<string, InvioDaProporre>()
  for (const c of copie ?? []) {
    const formato = (c.format || 'EPUB').toUpperCase()
    const chiave = `${c.book_id}:${c.device_id}:${formato}`
    if (visti.has(chiave)) continue
    visti.set(chiave, {
      bookId: c.book_id,
      title: c.title || `#${c.book_id}`,
      deviceId: c.device_id,
      deviceName: c.device_name || `#${c.device_id}`,
      format: formato,
    })
  }
  return [...visti.values()].sort(
    (a, b) => a.deviceName.localeCompare(b.deviceName) || a.title.localeCompare(b.title)
      || a.format.localeCompare(b.format),
  )
}

/**
 * La frase «lettore: quanti libri», un pezzo per lettore, per dire chi aveva
 * che cosa senza elencare cento titoli.
 */
export function perLettore(invii: InvioDaProporre[]): { deviceName: string; libri: number }[] {
  const conti = new Map<string, Set<number>>()
  for (const i of invii) {
    if (!conti.has(i.deviceName)) conti.set(i.deviceName, new Set())
    conti.get(i.deviceName)!.add(i.bookId)
  }
  return [...conti.entries()].map(([deviceName, libri]) => ({ deviceName, libri: libri.size }))
}

/**
 * La chiave della domanda «che cosa sparisce» (`deletion-impact`) di una
 * biblioteca nel cestino, quella della finestra di «Elimina per sempre».
 *
 * **Perche' non sta sotto `['libraries-trash']`** (giro WebKit del
 * 03/12/2026). Dopo la cancellazione per sempre si rinfresca
 * `['libraries-trash']` (`chiaviDopoUnaBiblioteca('cancellata')` in
 * lib/cestinoDeiLibri.ts), e React Query rinfresca anche ogni chiave che
 * comincia cosi'. La finestra del riepilogo e' ancora montata in
 * quell'istante (si chiude al giro di disegno dopo), quindi la domanda
 * ripartiva per una biblioteca che non esiste piu': un 404 nella console a
 * ogni cancellazione, e una richiesta per niente. Con una chiave sua il
 * riepilogo non si rinfresca da solo (`staleTime: 0` lo rifa' a ogni
 * apertura).
 */
export function chiaveDelRiepilogo(id: number): (string | number)[] {
  return ['library-deletion-impact', id]
}

/**
 * Se la barra laterale mostra la voce «Cestino»: quando dentro c'e' almeno
 * un libro O almeno una biblioteca. Come per i soli libri
 * (`voceDelCestinoVisibile` in lib/cestinoDeiLibri.ts), nel dubbio no: un
 * conto che non e' arrivato vale zero, e se non ne e' arrivato nessuno la
 * voce non c'e'.
 */
export function voceDelCestinoConLeBiblioteche(
  libri: number | null | undefined,
  biblioteche: number | null | undefined,
): boolean {
  const n = (typeof libri === 'number' ? libri : 0) + (typeof biblioteche === 'number' ? biblioteche : 0)
  return n > 0
}

/**
 * Dopo il ripristino di una biblioteca: una finestra da chiudere a mano
 * quando c'e' qualcosa da decidere (copie da rimandare) o da non perdere
 * (libri del cestino gia' scaduti, che il compito giornaliero cancella al
 * prossimo giro); altrimenti basta un avviso breve. Un avviso di pochi
 * secondi, magari sotto un'altra finestra, si perde (giro WebKit,
 * 03/12/2026).
 */
export function dopoIlRipristino(invii: number, inScadenza: number): 'finestra' | 'avviso' {
  return invii > 0 || inScadenza > 0 ? 'finestra' : 'avviso'
}
