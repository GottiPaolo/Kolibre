// Le immagini del backend chieste con l'intestazione (S5, passo P3).
//
// **Da zero.** Copertine e foto chiedono una credenziale. Un `<img src>` non
// puo' mandare l'intestazione `Authorization`, e fino a S5 la credenziale
// andava nell'indirizzo (`?token=`). Ma un token nell'indirizzo che cambia
// cambia anche l'indirizzo, e il browser riscarica ogni copertina: misurato
// il 15/12/2026, sulla biblioteca grande 220 MB e 4,6 minuti di CPU del server
// a ogni rinnovo. Ora l'immagine si chiede con `fetch` e l'intestazione, e si
// mostra come blob URL. L'indirizzo non porta credenziali e non cambia, quindi
// la cache del browser (max-age di un giorno, poi ETag e 304) funziona: anche
// in WebKit, misurato con un profilo persistente.
//
// Questo modulo e' il gestore, senza React: una richiesta sola per indirizzo
// anche se lo chiedono piu' componenti insieme (la stessa copertina in una
// lista e nel pannello), un conto dei riferimenti, e la revoca del blob
// quando l'ultimo lo lascia (una lista virtualizzata smonta le righe che
// escono dalla vista: i loro blob se ne vanno, e tornando indietro la fetch
// la serve la cache del browser). `ImmagineAutenticata` lo usa.

export interface Scaricatore {
  /** I byte dell'immagine, o null se non si possono avere (401, 404, rete). */
  scarica: (indirizzo: string) => Promise<Blob | null>
  creaUrl: (blob: Blob) => string
  revoca: (url: string) => void
}

interface Voce {
  promessa: Promise<string | null>
  url: string | null
  riferimenti: number
  finita: boolean
  /** Finita senza immagine (401, 404, rete): la prossima `prendi` riprova. */
  fallita: boolean
}

export interface GestoreDiImmagini {
  /** Il blob URL dell'immagine (o null), e un riferimento in piu'. */
  prendi: (indirizzo: string) => Promise<string | null>
  /** Un riferimento in meno; all'ultimo il blob si revoca. */
  lascia: (indirizzo: string) => void
  /** Quanti blob URL sono vivi (per le prove). */
  vivi: () => number
  /** Quante richieste sono partite in tutto (per le prove). */
  richieste: () => number
}

export function creaGestore(s: Scaricatore): GestoreDiImmagini {
  const voci = new Map<string, Voce>()
  let partite = 0

  // La richiesta di una voce. Dopo un errore la voce NON si cancella: chi
  // la teneva ha ancora il suo riferimento, e un `lascia` che arrivasse su
  // una voce nuova scalerebbe il conto di un altro (pm, 15/12/2026). Resta
  // con `url` nullo finche' i riferimenti arrivano a zero; una `prendi`
  // successiva la riprova.
  function avvia(indirizzo: string, voce: Voce): Promise<string | null> {
    partite += 1
    voce.finita = false
    voce.fallita = false
    voce.promessa = s.scarica(indirizzo).then(
      (blob) => {
        voce.finita = true
        if (voci.get(indirizzo) !== voce) return null
        if (voce.riferimenti <= 0) {
          // Lasciata mentre era in viaggio: niente blob.
          voci.delete(indirizzo)
          return null
        }
        if (!blob) {
          voce.fallita = true
          return null
        }
        voce.url = s.creaUrl(blob)
        return voce.url
      },
      () => {
        voce.finita = true
        if (voci.get(indirizzo) !== voce) return null
        if (voce.riferimenti <= 0) voci.delete(indirizzo)
        else voce.fallita = true
        return null
      },
    )
    return voce.promessa
  }

  function prendi(indirizzo: string): Promise<string | null> {
    const esistente = voci.get(indirizzo)
    if (esistente) {
      esistente.riferimenti += 1
      if (esistente.finita && esistente.fallita) return avvia(indirizzo, esistente)
      return esistente.promessa
    }
    const voce: Voce = { promessa: Promise.resolve(null), url: null, riferimenti: 1, finita: false, fallita: false }
    voci.set(indirizzo, voce)
    return avvia(indirizzo, voce)
  }

  function lascia(indirizzo: string): void {
    const voce = voci.get(indirizzo)
    if (!voce) return
    voce.riferimenti -= 1
    if (voce.riferimenti > 0) return
    // Ancora in viaggio: quando arriva, `avvia` vede zero riferimenti e non
    // crea il blob.
    if (!voce.finita) return
    voci.delete(indirizzo)
    if (voce.url) s.revoca(voce.url)
  }

  return {
    prendi,
    lascia,
    vivi: () => [...voci.values()].filter((v) => v.url !== null).length,
    richieste: () => partite,
  }
}
