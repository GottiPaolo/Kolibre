// La rotta di una nota, `/{biblioteca}/{id del libro}/n/{id della nota}`, e
// la spiegazione di un indirizzo che non porta più dove portava.
//
// **Gli indirizzi, da zero** (Kolibre 2.0, decisioni Q7 e Q9 del
// 03/12/2026). Un libro è `/{biblioteca}/{id}`, una biblioteca
// `/{biblioteca}`, una nota `/{biblioteca}/{id}/n/{id della nota}`, un autore
// `/autori/{id}`. Sono gli indirizzi del sito e insieme quelli che finiscono
// dentro un appunto di Obsidian e ci restano per anni (vedi
// lib/indirizzi.ts). I vecchi `/k/...` della 1.x non si aprono più.
//
// **Una nota non si guarda nel sito: si apre nel lettore**, che è un'altra
// pagina HTML. Questa pagina chiede al server dove porta l'indirizzo
// (`GET /api/v1/links/resolve`, backend/app/api/links_v1.py) e ci va. È deliberato che lo chieda: capire a
// cosa punta un indirizzo — quella nota esiste ancora, è di chi guarda, il
// suo libro si vede, e in mancanza cosa si apre al posto suo — è una regola
// sui dati, e vale identica per il browser, per il plugin Obsidian e per
// qualunque client futuro.
//
// **Il caso che merita una pagina e non un salto.** Quando la cosa indicata
// non c'è più, il server risponde comunque con un ripiego — nota sparita
// apre il libro, libro sparito apre la biblioteca. Mandare lì direttamente
// sarebbe disorientante: si è cliccato un link a un passo preciso e si
// finisce su una scheda, senza sapere perché. Quindi si spiega
// (`SpiegazioneDelLinkRotto`, usata anche dalla pagina di un libro e da
// quella di un autore), e si lascia aprire il ripiego con un clic.

import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { useLingua } from '@/lib/i18n'
import type { components } from '@/api/schema'

type Risolto = components['schemas']['ResolvedLink']

// I motivi che il server può dare (`reason`) e i ripieghi che può proporre
// (`fallback`), coi nomi di v1 (backend/app/api/links_v1.py). Sono
// elenchi chiusi e scritti qui di proposito: `t()` non ha un ripiego, quindi
// una chiave che manca si vedrebbe come il suo nome dentro la pagina. Un
// motivo nuovo lato server, finché non ha la sua frase, cade su quella
// generica invece di stampare `link.broken.pippo`. La prova
// prove/motivi_dei_link.py confronta questo elenco con quello del server.
const MOTIVI = [
  'highlight_missing', 'book_missing', 'library_missing', 'author_missing',
] as const
const RIPIEGHI = ['book', 'library'] as const

function chiaveDelMotivo(motivo: string | null | undefined): string {
  return (MOTIVI as readonly string[]).includes(motivo ?? '')
    ? `link.broken.${motivo}`
    : 'link.broken.generico'
}

function chiaveDelRipiego(ripiego: string | null | undefined): string {
  return (RIPIEGHI as readonly string[]).includes(ripiego ?? '')
    ? `link.broken.apri.${ripiego}`
    : 'link.broken.apri.generico'
}

/** Il lettore è un'altra pagina HTML, non una rotta di questa applicazione:
 *  ci si va cambiando indirizzo, non navigando. */
function eIlLettore(dove: string): boolean {
  return dove.startsWith('/reader.html') || dove.startsWith('/pdf-reader.html')
}

/** L'indirizzo da mostrare, leggibile: `%20` torna uno spazio. Un pezzo mal
 *  codificato si mostra com'è invece di far cadere la pagina. */
function leggibile(percorso: string): string {
  try {
    return decodeURIComponent(percorso)
  } catch {
    return percorso
  }
}

/** Che cosa è successo a un indirizzo che non si apre più, e il ripiego. */
export function SpiegazioneDelLinkRotto({ risolto }: { risolto: Risolto }) {
  const { t } = useLingua()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  return (
    <div className="flex flex-col items-start gap-3">
      <h2 className="text-lg font-medium">{t('link.broken.title')}</h2>
      <p className="text-sm text-muted-foreground">{t(chiaveDelMotivo(risolto.reason))}</p>
      <p className="font-mono text-[13px] text-muted-foreground">{leggibile(pathname)}</p>
      {risolto.target_path && risolto.fallback && (
        <Button
          onClick={() => {
            const dove = risolto.target_path as string
            if (eIlLettore(dove)) window.location.assign(dove)
            else navigate(dove, { replace: true })
          }}
        >
          {t(chiaveDelRipiego(risolto.fallback))}
        </Button>
      )}
    </div>
  )
}

export function ApriIndirizzo() {
  const { t } = useLingua()
  const location = useLocation()
  const navigate = useNavigate()
  const [esito, setEsito] = useState<{ stato: 'chiedo' } | { stato: 'rotto'; risolto: Risolto } | { stato: 'nostro-no' }>(
    { stato: 'chiedo' },
  )

  // Solo il percorso, senza l'eventuale query: un indirizzo condivisibile non
  // ne ha una, e quello che qualcuno ci attacca (un `?utm=` incollato
  // insieme) non è parte dell'identità. Il server lo butterebbe comunque.
  const percorso = location.pathname

  useEffect(() => {
    let annullato = false
    ;(async () => {
      const { data, error } = await api.GET('/api/v1/links/resolve', {
        params: { query: { path: percorso } },
      })
      if (annullato) return
      if (error || !data) {
        setEsito({ stato: 'nostro-no' })
        return
      }
      if (data.found && data.target_path) {
        // Una nota si apre nel lettore. `replace` perché l'indirizzo della
        // nota non resti nella cronologia: il tasto «indietro» ci tornerebbe
        // sopra, e questa pagina rimanderebbe avanti di nuovo.
        if (eIlLettore(data.target_path)) window.location.replace(data.target_path)
        else navigate(data.target_path, { replace: true })
        return
      }
      setEsito({ stato: 'rotto', risolto: data })
    })()
    return () => {
      annullato = true
    }
  }, [percorso, navigate])

  if (esito.stato === 'chiedo') {
    return <p className="text-muted-foreground">{t('link.resolving')}</p>
  }

  if (esito.stato === 'nostro-no') {
    return (
      <div className="flex flex-col items-start gap-2">
        <h2 className="text-lg font-medium">{t('link.notOurs.title')}</h2>
        <p className="text-sm text-muted-foreground">{t('link.notOurs.hint')}</p>
        <p className="font-mono text-[13px] text-muted-foreground">{leggibile(percorso)}</p>
      </div>
    )
  }

  return <SpiegazioneDelLinkRotto risolto={esito.risolto} />
}
