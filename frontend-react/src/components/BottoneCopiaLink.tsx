// «Copia il link»: un bottone solo, per libri, autori, note e biblioteche.
//
// **Perché è un componente e non tre bottoni.** Il gesto è identico in tre
// posti (la scheda di un libro, quella di un autore, una nota) e ha quattro
// pezzi che è facile scrivere in modo diverso ogni volta: chiedere
// l'indirizzo al server, copiarlo con il ripiego che serve su una rete di
// casa in http, confermare che è andata, e dire che cosa è andato storto
// quando non si può fare. Scritti tre volte diventano tre comportamenti
// diversi alla prima modifica — è lo stesso difetto che altrove ha prodotto
// la stessa regola in tre punti del frontend.
//
// **Perché l'indirizzo lo chiede al server e non lo compone qui.** È la
// regola di casa: la forma (`/{biblioteca}/{id}`, `/autori/{id}`, la nota
// dentro il suo libro) e con quale nome questa installazione si raggiunge
// da fuori sono cose del server, e un secondo client (il plugin Obsidian, un
// client Windows) deve ottenere lo stesso indirizzo senza riscriverle.
//
// **Perché chiede al clic e non all'apertura della pagina.** Un bottone che
// quasi nessuno premerà non deve costare un giro di rete a ogni scheda
// aperta.

import { useState } from 'react'
import { Check, Share2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { copiaNegliAppunti } from '@/lib/appunti'
import { useLingua } from '@/lib/i18n'

export type SorgenteDelLink =
  | { tipo: 'libro'; id: number }
  | { tipo: 'nota'; id: number }
  | { tipo: 'autore'; id: number }
  | { tipo: 'biblioteca'; library: string }

/** La risposta di `/api/v1/links/...`: `path` vale su ogni installazione,
 *  `url` e' l'indirizzo intero di questa. */
type Risposta = { path: string; base_url?: string | null; url?: string | null }

async function chiediIlLink(sorgente: SorgenteDelLink): Promise<{ dato?: Risposta; stato?: number }> {
  // Quattro indirizzi distinti invece di uno con un parametro `tipo`: il
  // client tipizzato vuole percorsi letterali, e quattro chiamate chiare si
  // leggono meglio di una condizionale che costruisce una stringa.
  if (sorgente.tipo === 'libro') {
    const { data, response } = await api.GET('/api/v1/links/books/{book_id}', {
      params: { path: { book_id: sorgente.id } },
    })
    return { dato: data, stato: response?.status }
  }
  if (sorgente.tipo === 'nota') {
    const { data, response } = await api.GET('/api/v1/links/highlights/{highlight_id}', {
      params: { path: { highlight_id: sorgente.id } },
    })
    return { dato: data, stato: response?.status }
  }
  if (sorgente.tipo === 'autore') {
    const { data, response } = await api.GET('/api/v1/links/authors/{author_id}', {
      params: { path: { author_id: sorgente.id } },
    })
    return { dato: data, stato: response?.status }
  }
  const { data, response } = await api.GET('/api/v1/links/libraries/{library_slug}', {
    params: { path: { library_slug: sorgente.library } },
  })
  return { dato: data, stato: response?.status }
}

export function BottoneCopiaLink({
  sorgente,
  variant = 'outline',
  size = 'sm',
  soloIcona = false,
  className,
}: {
  sorgente: SorgenteDelLink
  variant?: 'default' | 'outline' | 'ghost'
  size?: 'default' | 'sm' | 'icon'
  soloIcona?: boolean
  className?: string
}) {
  const { t } = useLingua()
  const [stato, setStato] = useState<'fermo' | 'chiedo' | 'fatto' | 'errore'>('fermo')
  const [perche, setPerche] = useState('')

  async function copia() {
    setStato('chiedo')
    setPerche('')
    const { dato, stato: codice } = await chiediIlLink(sorgente)
    if (!dato) {
      setStato('errore')
      // 409 vuol dire «esiste ma non ha un indirizzo»: una nota di un libro
      // non ancora accoppiato. È una spiegazione diversa da «non trovato», e
      // la differenza serve — una si risolve accoppiando il libro.
      setPerche(codice === 409 ? t('link.copy.noBook') : t('link.copy.notFound'))
      return
    }
    // `url` manca solo se il server non ha potuto ricavare con quale nome lo
    // si raggiunge: allora si copia il percorso, che è comunque l'unica
    // parte che vale su ogni installazione.
    const daCopiare = dato.url || dato.path
    if (await copiaNegliAppunti(daCopiare)) {
      setStato('fatto')
      setTimeout(() => setStato('fermo'), 2000)
    } else {
      setStato('errore')
      setPerche(t('link.copy.failed'))
    }
  }

  const etichetta =
    stato === 'fatto' ? t('link.copy.done') : stato === 'chiedo' ? t('link.copy.working') : t('link.copy.label')

  return (
    <span className="inline-flex items-center gap-2">
      <Button
        variant={variant}
        size={soloIcona ? 'icon' : size}
        className={className}
        onClick={copia}
        disabled={stato === 'chiedo'}
        title={t('link.copy.hint')}
        aria-label={t('link.copy.label')}
      >
        {stato === 'fatto' ? <Check /> : <Share2 />}
        {!soloIcona && etichetta}
      </Button>
      {stato === 'errore' && perche && (
        <span className="text-[13px] text-destructive">{perche}</span>
      )}
    </span>
  )
}
