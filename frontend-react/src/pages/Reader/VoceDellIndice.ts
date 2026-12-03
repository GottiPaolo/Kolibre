// La voce dell'indice in cui cade un punto del libro: la regola, senza epub.js.
//
// **Da zero** (Q22, modello (P), 03/12/2026). Il capitolo di una nota e' la
// voce dell'indice dell'EPUB in cui cade il suo punto. Il server la calcola
// dal CFI quando serve (backend/app/services/position_converter/
// chapter_resolver.py), e il lettore web, quando nasce una nota, ne salva il
// titolo come etichetta: un pezzo solo, niente piu' «Parte ▸ Capitolo».
//
// La regola e' la stessa del server:
//   - la voce e' l'ultima dell'indice che sta prima del punto, o al punto;
//   - una voce sta nel file a cui punta e, se ha un'ancora, sull'elemento con
//     quell'id: due voci nello stesso file si distinguono dall'ancora;
//   - a pari posizione vince quella che viene dopo nell'indice (la figlia,
//     piu' precisa della madre che punta allo stesso file);
//   - un id ripetuto vale dove c'e' il titolo della voce;
//   - prima della prima voce non c'e' voce.
// Una differenza dichiarata: il lettore conosce le posizioni delle ancore
// solo nel file del punto (quello aperto); per i file prima, a pari file
// decide l'ordine dell'indice.
//
// Sta in un modulo senza epub.js perche' si possa provare con tsx
// (prove/la_voce_dell_indice.ts).
import type { NavItem } from 'epubjs'

/** Una voce dell'indice, in ordine, con il suo href (file#ancora). */
export interface VoceDellIndice {
  titolo: string
  href: string
  ordine: number
}

/** Una voce collocata: il file dello spine e la posizione nel file (-1 se all'inizio o non nota). */
export interface VoceCollocata {
  titolo: string
  ordine: number
  spine: number
  posizione: number
}

/** L'indice di epub.js (annidato) come elenco piatto in ordine; le voci senza titolo non contano. */
export function vociDellIndice(items: NavItem[] | undefined): VoceDellIndice[] {
  const fuori: VoceDellIndice[] = []
  let ordine = 0
  const giro = (lista: NavItem[] | undefined) => {
    for (const item of lista || []) {
      const titolo = (item.label || '').replace(/\s+/g, ' ').trim()
      if (titolo) fuori.push({ titolo, href: item.href, ordine })
      ordine++
      if (item.subitems && item.subitems.length) giro(item.subitems)
    }
  }
  giro(items)
  return fuori
}

/** L'ancora di un href (`cap.xhtml#c3` -> `c3`), o null. */
export function ancoraDi(href: string): string | null {
  const i = href.indexOf('#')
  return i === -1 || i === href.length - 1 ? null : href.slice(i + 1)
}

const nudo = (s: string) => (s || '').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')

/** Lo stesso titolo detto dall'indice e dal testo? Come `_same_title` del server. */
export function stessoTitolo(a: string, b: string): boolean {
  const x = nudo(a)
  const y = nudo(b)
  if (!x || !y) return false
  if (x === y) return true
  const [corto, lungo] = x.length <= y.length ? [x, y] : [y, x]
  return corto.length >= 4 && lungo.startsWith(corto)
}

/** Fra gli elementi con lo stesso id, quello che porta il titolo della voce; se nessuno, il primo. */
export function sceltaFraIdRipetuti(testi: string[], titolo: string): number {
  const i = testi.findIndex((t) => stessoTitolo(t, titolo))
  return i === -1 ? 0 : i
}

/** La voce del punto (spine, posizione), o null prima della prima voce. */
export function scegliLaVoce(voci: VoceCollocata[], punto: { spine: number; posizione: number }): VoceCollocata | null {
  let scelta: VoceCollocata | null = null
  let dove: [number, number] | null = null
  const dopo = (a: [number, number], b: [number, number]) => (a[0] !== b[0] ? a[0] > b[0] : a[1] > b[1])
  for (const v of voci) {
    if (v.spine > punto.spine) continue
    const qui: [number, number] = [v.spine, v.posizione]
    if (dopo(qui, [punto.spine, punto.posizione])) continue
    if (dove === null || !dopo(dove, qui)) {
      scelta = v
      dove = qui
    }
  }
  return scelta
}
