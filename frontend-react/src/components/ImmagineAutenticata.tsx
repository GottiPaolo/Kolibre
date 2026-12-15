// Un'immagine del backend (copertina, foto) chiesta con l'intestazione invece
// che col token nell'indirizzo (S5, passo P3): vedi src/lib/immaginiAutenticate.ts
// per il perche'.
//
// Si usa al posto di `<img src={withBackendUrl(...)}>`: `src` e' il percorso
// del backend (`/api/v1/books/12/cover/thumbnail`). Un indirizzo che non e' del
// backend (una copertina proposta da un sito esterno, `https://...`) si mostra
// com'e'. L'immagine si chiede quando si avvicina alla vista, come faceva
// `loading="lazy"`: una pagina con centinaia di autori non fa partire
// centinaia di richieste insieme. E si LASCIA quando se ne allontana molto:
// la griglia della biblioteca non e' virtualizzata (tutte le schede restano
// montate), e un blob tenuto per ogni copertina vista, sulla biblioteca da
// 5.692, sarebbero circa 220 MB nella pagina. Tornando indietro la fetch la
// serve la cache del browser, senza rete.
import { useEffect, useRef, useState, type ImgHTMLAttributes } from 'react'

import { authHeaders } from '@/lib/auth'
import { withBackendUrl } from '@/lib/backendUrl'
import { creaGestore } from '@/lib/immaginiAutenticate'

const gestore = creaGestore({
  scarica: async (indirizzo) => {
    try {
      const r = await fetch(withBackendUrl(indirizzo), { headers: await authHeaders() })
      return r.ok ? await r.blob() : null
    } catch {
      return null
    }
  },
  creaUrl: (blob) => URL.createObjectURL(blob),
  revoca: (url) => URL.revokeObjectURL(url),
})

/** Per le prove nel browser: quanti blob vivi, quante richieste partite. */
;(window as unknown as { __immaginiAutenticate?: unknown }).__immaginiAutenticate = {
  vivi: gestore.vivi,
  richieste: gestore.richieste,
}

/** Quanto prima della vista si chiede, e quanto dopo si lascia. */
const MARGINE = '600px'

function delBackend(src: string): boolean {
  return src.startsWith('/api/v1/')
}

type Props = Omit<ImgHTMLAttributes<HTMLImageElement>, 'src'> & { src: string | null | undefined }

export function ImmagineAutenticata({ src, loading: _loading, ...resto }: Props) {
  const ref = useRef<HTMLImageElement>(null)
  const [vicina, setVicina] = useState(false)
  const [url, setUrl] = useState<string | null>(null)
  const esterna = !!src && !delBackend(src)

  // Vicina: entro MARGINE dalla vista. L'osservatore resta acceso: entra e
  // si chiede, esce di molto e si lascia.
  useEffect(() => {
    if (!src || esterna) return
    const el = ref.current
    if (!el || typeof IntersectionObserver === 'undefined') {
      setVicina(true)
      return
    }
    const osservatore = new IntersectionObserver(
      (voci) => setVicina(voci[voci.length - 1].isIntersecting),
      { rootMargin: MARGINE },
    )
    osservatore.observe(el)
    return () => osservatore.disconnect()
  }, [src, esterna])

  // La richiesta, e il riferimento lasciato allo smontaggio o al cambio.
  useEffect(() => {
    if (!src || esterna || !vicina) return
    let attivo = true
    void gestore.prendi(src).then((u) => {
      if (attivo) setUrl(u)
    })
    return () => {
      attivo = false
      setUrl(null)
      gestore.lascia(src)
    }
  }, [src, esterna, vicina])

  if (esterna) return <img ref={ref} src={src ?? undefined} {...resto} />
  // Senza `src` finche' non c'e' il blob: l'elemento c'e' (per la misura
  // dell'osservatore e per lo spazio nella griglia), ma non chiede niente.
  return <img ref={ref} src={url ?? undefined} {...resto} />
}
