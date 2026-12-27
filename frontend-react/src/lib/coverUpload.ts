// La copertina caricata a mano (piano dei metadati, M8, 27/12/2026): un
// file (PUT /api/v1/books/{book_id}/cover) o un indirizzo incollato
// (apply-metadata con `cover_url`), dal dialogo «Modifica metadati».
//
// Qui solo le regole, senza chiamate al server (le prova
// prove/la_copertina_a_mano.ts): che cosa si controlla prima di mandare, e
// quale testo mostrare per ogni rifiuto. Il server controlla di nuovo
// tutto (il tipo dal contenuto, i 5 MB, i 40 milioni di pixel): questi
// controlli servono solo a dirlo subito, senza aspettare l'invio.
//
// I testi sono chiavi del catalogo (it e en). Un rifiuto non cambia mai la
// copertina di prima: lo dice ogni messaggio.

/** Il limite del server (backend/app/services/immagini_remote.py). */
export const MAX_COVER_BYTES = 5_000_000

/** I tipi che il selettore propone; il server decide comunque dal contenuto. */
export const COVER_FILE_ACCEPT = 'image/jpeg,image/png,image/webp,image/gif'

const MESSAGGI: Record<string, string> = {
  cover_too_large: 'library.metadata.coverErrorTooLarge',
  image_too_many_pixels: 'library.metadata.coverErrorTooManyPixels',
  unsupported_image_format: 'library.metadata.coverErrorNotImage',
  invalid_image_url: 'library.metadata.coverErrorAddress',
  image_download_failed: 'library.metadata.coverErrorDownload',
}

/** La chiave del testo per il codice di un rifiuto della copertina; per un
 *  codice che non e' di questi, il messaggio generico. */
export function coverErrorKey(code: string | null | undefined): string {
  return (code && MESSAGGI[code]) || 'library.metadata.coverErrorGeneric'
}

/** Prima di mandare un file: troppo grande, o non un'immagine. Null se va. */
export function checkCoverFile(file: { size: number; type: string }): string | null {
  if (file.size > MAX_COVER_BYTES) return MESSAGGI.cover_too_large
  // Un tipo vuoto (alcuni sistemi non lo danno) non si rifiuta: decide il server.
  if (file.type && !file.type.startsWith('image/')) return MESSAGGI.unsupported_image_format
  if (file.type === 'image/svg+xml') return MESSAGGI.unsupported_image_format
  return null
}

/** Un indirizzo incollato: l'indirizzo ripulito, o la chiave del motivo per
 *  cui non va (vuoto, non https). La rete di casa la rifiuta il server. */
export function checkCoverAddress(testo: string): { url: string } | { errorKey: string } {
  const url = testo.trim()
  if (!url) return { errorKey: 'library.metadata.coverErrorAddressEmpty' }
  let letto: URL
  try {
    letto = new URL(url)
  } catch {
    return { errorKey: 'library.metadata.coverErrorAddressHttps' }
  }
  if (letto.protocol !== 'https:' || !letto.hostname) return { errorKey: 'library.metadata.coverErrorAddressHttps' }
  return { url }
}

/** Da dove viene l'anteprima, come si legge accanto: il nome del file, o
 *  il sito dell'indirizzo. */
export function coverPreviewSource(origine: { fileName: string } | { url: string }): string {
  if ('fileName' in origine) return origine.fileName
  try {
    return new URL(origine.url).hostname
  } catch {
    return origine.url
  }
}
