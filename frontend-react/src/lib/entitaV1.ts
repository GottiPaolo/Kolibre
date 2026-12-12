// La pagina Entita' sulle rotte v1 (tappa 3 del piano API, parte 3b).
//
// **Da zero.** La pagina Entita' cura i quattro tipi di valori che i libri
// portano (autori, serie, tag, editori): li elenca, trova le grafie che si
// somigliano, le unisce. Le rotte vecchie (`/api/kolibre/entita/{tipo}`)
// parlavano italiano (`autori`, `valore`, `libri`, `dove`...); quelle di v1
// (`/api/v1/entities/{entity_type}`) inglese (`authors`, `value`,
// `book_count`, `library_slugs`...). La pagina e' lunga e ragiona coi nomi
// italiani in ogni riga: invece di riscriverla, le risposte di v1 si
// traducono qui nella forma che la pagina conosce. E' una traduzione interna
// al sito, non una seconda strada verso il server.
//
// Niente import: la prova `prove/autori_e_note_v1.ts` carica questo file
// direttamente dal sorgente.

/** I tipi della pagina (restano nell'interfaccia e nelle chiavi di cache). */
export type TipoDellaPagina = 'autori' | 'serie' | 'tag' | 'editori'

/** Il tipo della pagina → il tipo di v1. */
export const TIPI_V1: Record<TipoDellaPagina, 'authors' | 'series' | 'tags' | 'publishers'> = {
  autori: 'authors',
  serie: 'series',
  tag: 'tags',
  editori: 'publishers',
}

export type StatoDati = 'mai_cercato' | 'non_trovato' | 'parziale' | 'completo'

/** Lo stato della scheda di un autore: v1 → la pagina. */
export const STATI_DA_V1: Record<string, StatoDati> = {
  never_searched: 'mai_cercato',
  not_found: 'non_trovato',
  partial: 'parziale',
  complete: 'completo',
}

/** Un valore come la pagina lo legge. */
export interface ValoreDellaPagina {
  /** Il valore stesso: e' la chiave della riga. */
  id: string
  valore: string
  libri: number
  dove: string[]
  conosciuto: boolean
  dati: {
    stato: StatoDati
    bio: boolean | null
    immagine: boolean | null
    anagrafica: boolean | null
    esito: string | null
    cercato_il: string | null
  } | null
}

export interface GruppoDellaPagina {
  suggerito: string
  valori: ValoreDellaPagina[]
  libri: number
}

export interface CoppiaDistinta {
  valori: string[]
  deciso_da: string | null
  deciso_il: string | null
}

/** I pezzi di v1 che servono (la forma intera sta nello schema). */
export interface ValoreV1 {
  value: string
  book_count: number
  library_slugs: string[]
  known: boolean
  data?: {
    status: string
    has_bio: boolean | null
    has_image: boolean | null
    has_facts: boolean | null
    scrape_status: string | null
    last_scraped_at: string | null
  } | null
}

export function valoreDaV1(v: ValoreV1): ValoreDellaPagina {
  const d = v.data
  return {
    id: v.value,
    valore: v.value,
    libri: v.book_count,
    dove: v.library_slugs,
    conosciuto: v.known,
    dati: d
      ? {
          stato: STATI_DA_V1[d.status] ?? 'mai_cercato',
          bio: d.has_bio,
          immagine: d.has_image,
          anagrafica: d.has_facts,
          esito: d.scrape_status,
          cercato_il: d.last_scraped_at,
        }
      : null,
  }
}

export function gruppoDaV1(g: { suggested_target: string; values: ValoreV1[]; book_count: number }): GruppoDellaPagina {
  return { suggerito: g.suggested_target, valori: g.values.map(valoreDaV1), libri: g.book_count }
}

export function coppiaDaV1(c: { values: string[]; decided_by: string | null; decided_at: string | null }): CoppiaDistinta {
  return { valori: c.values, deciso_da: c.decided_by, deciso_il: c.decided_at }
}

/** Il riepilogo per stato degli autori (`data_summary`), con le chiavi della
 *  pagina; vuoto per gli altri tipi. */
export function riepilogoDaV1(r: Record<string, number> | null | undefined): Partial<Record<StatoDati, number>> {
  const fuori: Partial<Record<StatoDati, number>> = {}
  for (const [k, n] of Object.entries(r ?? {})) {
    const stato = STATI_DA_V1[k]
    if (stato) fuori[stato] = n
  }
  return fuori
}

/** Il valore di «tutte le biblioteche» nella pagina. */
export const OVUNQUE = '*'

/** Il filtro della biblioteca per v1: niente per «tutte», lo slug altrimenti. */
export function filtroBiblioteca(library: string): { library_slug?: string } {
  return library && library !== OVUNQUE ? { library_slug: library } : {}
}
