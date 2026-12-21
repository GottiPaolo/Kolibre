// Le righe di lettura del lettore web (statistiche T4, 21/12/2026).
//
// **Da zero.** I lettori KOReader scrivono, mentre si legge, una riga per
// ogni pagina vista (quando, quanto, dove) e una per ogni apertura,
// chiusura, sospensione e ripresa: sono le «righe di lettura» del formato 2
// (docs/api/device-sync.md, «Reading rows»), da cui la fase di analisi
// ricaverà le statistiche. Questo modulo fa lo stesso nel lettore EPUB del
// frontend, e le manda a `POST /api/v1/readings`.
//
// **Quando scrive** (decisione P1 (a)): solo con l'opzione della persona
// accesa («Righe di lettura dal reader web», nelle impostazioni). Se è
// spento l'interruttore del server per il lettore web, il server rifiuta
// l'invio col motivo: allora la coda si svuota e non si scrive più niente
// fino al libro dopo.
//
// **Che cosa è una sessione** (P4 (a)): `open` quando si apre il libro,
// `suspend` quando la scheda va in secondo piano o il portatile si chiude,
// `resume` (con una sessione nuova) quando torna, `close` quando si chiude
// la pagina o si cambia libro. Così una scheda dimenticata aperta non conta
// le ore della notte.
//
// **Dove** (address_type `cfi`): l'inizio e la fine della pagina come li dà
// epub.js. Il server non li sa ancora convertire in caratteri, e li tiene
// grezzi (stato `unsupported_address`). I caratteri della pagina li misura
// il browser (P3 (b)), come `chars` del plugin: il testo fra i due CFI.
//
// **I numeri** (`n`). Ogni browser è una fonte sua sul server (il suo
// token), e il server conferma le righe per numero, finché la sequenza è
// continua. Il numero e la coda stanno in localStorage, per persona; se la
// memoria si svuota (finestra privata, dati del sito cancellati) si riparte
// da `last_n` del server. Con la coda vuota decide il server; con una coda
// che non attacca più a `last_n` (un token nuovo dopo un'uscita) le righe
// in attesa si rinumerano da `last_n + 1`: nessuna era stata confermata da
// questa fonte, e un buco fermerebbe la conferma per sempre.

export const PAGINA = 'page'
export const APERTURA = 'open'
export const CHIUSURA = 'close'
export const SOSPENSIONE = 'suspend'
export const RIPRESA = 'resume'

/** Oltre, la coda non cresce più: si smette di scrivere invece di buttare
 * le righe più vecchie, che lascerebbero un buco nella numerazione. */
export const MASSIMO_IN_CODA = 5000
/** Righe per invio. Alla chiusura la richiesta `keepalive` ha un tetto di
 * 64 KB per il corpo: lì se ne mandano meno. */
export const PER_INVIO = 500
export const PER_INVIO_ALLA_CHIUSURA = 150

export interface RigaWeb {
  n: number
  session: number
  type: string
  at: number
  duration: number
  book_id: number
  start?: string
  end?: string
  address_type?: string
  chars?: number
}

interface Salvato {
  n: number
  sessione: number
  coda: RigaWeb[]
}

export interface Memoria {
  leggi(chiave: string): string | null
  scrivi(chiave: string, valore: string): void
}

/** localStorage, senza mai sollevare: in una finestra privata o con i dati
 * del sito bloccati si legge vuoto e non si scrive. */
export const memoriaDelBrowser: Memoria = {
  leggi(chiave) {
    try {
      return window.localStorage.getItem(chiave)
    } catch {
      return null
    }
  },
  scrivi(chiave, valore) {
    try {
      window.localStorage.setItem(chiave, valore)
    } catch {
      // Memoria piena o bloccata: le righe di questa scheda si perdono.
    }
  },
}

interface PaginaAperta {
  at: number
  start: string
  end?: string
  chars?: number
}

/**
 * Le righe di un libro aperto. Non sa niente della rete: le righe si
 * scrivono in coda, `daMandare` le dà, `confermate` toglie quelle che il
 * server ha confermato.
 */
export class RigheDelLettoreWeb {
  private readonly chiave: string
  private readonly bookId: number
  private readonly memoria: Memoria
  private readonly adesso: () => number
  private aperta: PaginaAperta | null = null
  private sessione = 0
  private acceso = false

  constructor(
    userId: number,
    bookId: number,
    memoria: Memoria = memoriaDelBrowser,
    adesso: () => number = () => Math.floor(Date.now() / 1000),
  ) {
    this.chiave = `kolibre.righeWeb.${userId}`
    this.bookId = bookId
    this.memoria = memoria
    this.adesso = adesso
  }

  // Si rilegge a ogni scrittura: due schede dello stesso browser hanno lo
  // stesso token, quindi la stessa fonte e la stessa numerazione.
  private leggi(): Salvato {
    try {
      const s = JSON.parse(this.memoria.leggi(this.chiave) ?? '') as Partial<Salvato>
      return {
        n: Number.isInteger(s.n) ? (s.n as number) : 0,
        sessione: Number.isInteger(s.sessione) ? (s.sessione as number) : 0,
        coda: Array.isArray(s.coda) ? (s.coda as RigaWeb[]) : [],
      }
    } catch {
      return { n: 0, sessione: 0, coda: [] }
    }
  }

  private salva(s: Salvato): void {
    this.memoria.scrivi(this.chiave, JSON.stringify(s))
  }

  // Chi chiama ha gia' controllato che il libro sia aperto (`acceso`).
  private scrivi(riga: Omit<RigaWeb, 'n' | 'session' | 'book_id'>): boolean {
    const s = this.leggi()
    if (s.coda.length >= MASSIMO_IN_CODA) return false
    s.n += 1
    s.coda.push({ n: s.n, session: this.sessione, book_id: this.bookId, ...riga })
    this.salva(s)
    return true
  }

  private evento(tipo: string): boolean {
    return this.scrivi({ type: tipo, at: this.adesso(), duration: 0 })
  }

  private nuovaSessione(): void {
    const s = this.leggi()
    s.sessione += 1
    this.salva(s)
    this.sessione = s.sessione
  }

  get attivo(): boolean {
    return this.acceso
  }

  apriLibro(): boolean {
    this.acceso = true
    this.aperta = null
    this.nuovaSessione()
    return this.evento(APERTURA)
  }

  /** La pagina è cambiata: si chiude quella di prima, con la sua durata,
   * e si apre questa. La stessa pagina di prima non conta come nuova. */
  segnaPagina(start: string, end?: string, chars?: number): boolean {
    if (!this.acceso || !start) return false
    if (this.aperta && this.aperta.start === start) return false
    this.chiudiLaPagina()
    this.aperta = { at: this.adesso(), start, end, chars }
    return true
  }

  chiudiLaPagina(): boolean {
    const a = this.aperta
    if (!a || !this.acceso) return false
    this.aperta = null
    const durata = this.adesso() - a.at
    if (durata < 0) return false
    const riga: Omit<RigaWeb, 'n' | 'session' | 'book_id'> = {
      type: PAGINA, at: a.at, duration: durata, start: a.start, address_type: 'cfi',
    }
    if (a.end) riga.end = a.end
    if (a.chars != null) riga.chars = a.chars
    return this.scrivi(riga)
  }

  /** La scheda va in secondo piano: la pagina si chiude con la durata fino
   * a qui (il tempo nascosto non conta), poi `suspend`. La pagina su cui si
   * era fermi si ricorda, per riaprirla alla ripresa. */
  sospendi(): PaginaAperta | null {
    if (!this.acceso) return null
    const ferma = this.aperta
    this.chiudiLaPagina()
    this.evento(SOSPENSIONE)
    return ferma
  }

  /** La scheda torna davanti: sessione nuova, `resume`, e la pagina di
   * prima si riapre da adesso. */
  riprendi(ferma: { start: string; end?: string; chars?: number } | null): boolean {
    if (!this.acceso) return false
    this.nuovaSessione()
    this.evento(RIPRESA)
    if (ferma) this.segnaPagina(ferma.start, ferma.end, ferma.chars)
    return true
  }

  chiudiLibro(): boolean {
    if (!this.acceso) return false
    this.chiudiLaPagina()
    const ok = this.evento(CHIUSURA)
    this.acceso = false
    return ok
  }

  /** Il server non le prende (interruttore o opzione spenti): niente in
   * coda e niente più righe fino al prossimo libro. */
  spegni(lastN: number): void {
    this.acceso = false
    this.aperta = null
    const s = this.leggi()
    this.salva({ n: lastN, sessione: s.sessione, coda: [] })
  }

  /** Allinea la numerazione al `last_n` del server (vedi in cima). */
  allinea(lastN: number): void {
    const s = this.leggi()
    s.coda = s.coda.filter((r) => r.n > lastN)
    if (s.coda.length === 0) {
      s.n = lastN
    } else if (s.coda[0].n !== lastN + 1) {
      s.coda = s.coda.map((r, i) => ({ ...r, n: lastN + 1 + i }))
      s.n = lastN + s.coda.length
    }
    this.salva(s)
  }

  daMandare(quante: number = PER_INVIO): RigaWeb[] {
    return this.leggi().coda.slice(0, quante)
  }

  confermate(finoA: number): void {
    const s = this.leggi()
    s.coda = s.coda.filter((r) => r.n > finoA)
    if (s.n < finoA) s.n = finoA
    this.salva(s)
  }
}

/**
 * I caratteri fra due CFI della stessa sezione, contati nel documento
 * aperto (P3 (b)). `range` è la funzione di epub.js che dà il Range DOM di
 * un CFI (Contents.range). Se i due CFI non stanno nello stesso documento,
 * o uno non si risolve, `undefined`: la riga va senza caratteri.
 */
export function caratteriFra(
  documenti: { document: Document; range: (cfi: string) => Range | null | undefined }[],
  inizio: string,
  fine: string | undefined,
): number | undefined {
  if (!fine) return undefined
  for (const d of documenti) {
    try {
      const a = d.range(inizio)
      const b = d.range(fine)
      if (!a || !b || a.startContainer.ownerDocument !== b.startContainer.ownerDocument) continue
      const r = d.document.createRange()
      r.setStart(a.startContainer, a.startOffset)
      r.setEnd(b.endContainer, b.endOffset)
      // Come `chars` del plugin: il testo che si legge, senza contare gli
      // spazi ripetuti dell'impaginazione dell'HTML.
      return r.toString().replace(/\s+/g, ' ').trim().length
    } catch {
      // Un CFI di un'altra sezione: si prova il documento dopo.
    }
  }
  return undefined
}
