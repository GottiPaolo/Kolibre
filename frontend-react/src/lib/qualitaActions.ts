// La qualità degli EPUB: leggere i punteggi, accendere la misura, chiederla.
//
// Il server misura ogni EPUB e risponde a DUE domande (vedi
// backend/app/services/qualita_epub.py): `pronto` dice se il lettore apre il
// file così com'è, `punteggio` dice quanto è fatto bene. Sono indipendenti —
// un libro sano impacchettato male ha 99 e non si apre — e qui dentro non si
// mescolano mai in un numero solo.
//
// **Le dimensioni e i difetti non sono elencati da nessuna parte nel
// frontend**, ed è voluto: la misura cambia (ogni risultato porta la sua
// `versione`), e un elenco scritto qui obbligherebbe a toccare il browser a
// ogni regola nuova. Si legge quello che arriva e si ignora quello che non si
// conosce; le etichette hanno una traduzione se c'è, altrimenti si mostra il
// nome che manda il server.
//
// **Dalla tappa 3 del piano API (gruppo 2)** tutto passa da `/api/v1`:
// lo stato e la tabella sotto `/api/v1/libraries/{slug}/quality/...`, la
// qualità di un libro in `/api/v1/books/{id}/quality`, l'interruttore nel
// `PATCH` della biblioteca. L'analisi è un lavoro della coda (202): il suo
// avanzamento lo mostra components/LavoroInCoda.tsx.
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { components } from '@/api/schema'
import type { JobAccepted } from './jobQueries'

export type QualitaStato = components['schemas']['QualityStatus']
export type QualitaRiga = components['schemas']['QualityBook']

/** Un difetto, così come lo scrive la misura. */
export interface DifettoDiQualita {
  codice: string
  dimensione?: string
  /** 3 grave, 2 media, 1 lieve. */
  gravita?: number
  /** Se il lettore NON apre il file per colpa di questo difetto. */
  blocca?: boolean
  /** «auto» uno script, «ia» serve leggere il testo, «no» non si sistema. */
  sistemabile?: string
  testo?: string
  /** Dove sta: file, voce d'indice, risorsa. Al massimo dieci. */
  dove?: string[]
}

/** Il risultato intero della misura (il documento che la misura scrive, con
 * le sue chiavi). Volutamente lasco: vedi sopra. */
export interface RisultatoQualita {
  versione?: string
  leggibile?: boolean
  pronto?: boolean
  si_sistema_da_solo?: boolean
  punteggio?: number
  dimensioni?: Record<string, number>
  misure?: Record<string, unknown>
  difetti?: DifettoDiQualita[]
  errore_analisi?: string | null
}

export function useQualitaStato(libraryFolder: string | undefined, attivo = true) {
  return useQuery({
    queryKey: ['qualita-stato', libraryFolder],
    enabled: attivo && !!libraryFolder,
    // Mentre un lavoro gira i conti cambiano da soli: senza questo, chi
    // guarda vede un numero fermo e crede che si sia impuntata.
    refetchInterval: (q) => ((q.state.data as QualitaStato | undefined)?.active_job_id != null ? 2000 : false),
    queryFn: async (): Promise<QualitaStato> => {
      const { data, error } = await api.GET('/api/v1/libraries/{library_slug}/quality/status', {
        params: { path: { library_slug: libraryFolder! } },
      })
      if (error) throw error
      return data
    },
  })
}

/** I filtri della tabella, coi nomi di v1. */
export type FiltroQualita = 'all' | 'not_ready' | 'errors'

/**
 * La tabella della qualità. `ordina` è la colonna coi nomi di v1 (`score`,
 * `title`, `author`, `defects`, `dimensions.<nome>`), `verso` `asc`/`desc`.
 * Le prime 200 righe, come prima: la tabella non ha pagine.
 */
export function useQualitaLibri(
  libraryFolder: string | undefined,
  opzioni: { ordina?: string; verso?: string; solo?: FiltroQualita } = {},
  attivo = true,
) {
  const { ordina = 'score', verso = 'asc', solo = 'all' } = opzioni
  return useQuery({
    queryKey: ['qualita-libri', libraryFolder, ordina, verso, solo],
    enabled: attivo && !!libraryFolder,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/libraries/{library_slug}/quality/books', {
        params: { path: { library_slug: libraryFolder! }, query: { sort: `${ordina}:${verso}`, filter: solo, limit: 200 } },
      })
      if (error) throw error
      return data
    },
  })
}

/**
 * La qualità di un libro, con i tre esiti distinti.
 *
 *   - `mai` — nessuno l'ha ancora misurato (404 `quality_not_found`, o un
 *     libro che chi guarda non vede). La scheda non dice niente.
 *   - `fallita` — misurato e non riuscito, con `motivo`.
 *   - `ok` — c'è il risultato.
 *
 * Sono due cose diverse, e trattarle uguale vorrebbe dire che un libro rotto
 * sembra uno non ancora guardato — la scheda direbbe «—» su un file che non
 * si apre.
 */
export type QualitaDiUnLibro =
  | { esito: 'mai' }
  | { esito: 'fallita'; motivo: string }
  | { esito: 'ok'; risultato: RisultatoQualita }

async function leggiQualitaDiUnLibro(bookId: number): Promise<QualitaDiUnLibro> {
  const { data, error, response } = await api.GET('/api/v1/books/{book_id}/quality', {
    params: { path: { book_id: bookId } },
  })
  if (response.status === 404) return { esito: 'mai' }
  if (error) throw error
  if (data.status !== 'ok' || !data.result) return { esito: 'fallita', motivo: data.error ?? '' }
  // `as unknown as`: lo schema dichiara il documento della misura come
  // oggetto libero (la misura può aggiungere campi).
  return { esito: 'ok', risultato: data.result as unknown as RisultatoQualita }
}

export function useQualitaDiUnLibro(libraryFolder: string | undefined, bookId: number | null) {
  return useQuery({
    queryKey: ['qualita-di-un-libro', libraryFolder, bookId],
    enabled: !!libraryFolder && bookId != null,
    queryFn: () => leggiQualitaDiUnLibro(bookId!),
    // Un 404 qui è una risposta, non un guasto: non si ritenta.
    retry: false,
  })
}

/** Il risultato intero di un libro (per il dettaglio della tabella): null se
 * non c'è (mai misurato, o analisi fallita). */
export function useQualitaDettaglio(libraryFolder: string | undefined, bookId: number | null) {
  return useQuery({
    queryKey: ['qualita-dettaglio', libraryFolder, bookId],
    enabled: !!libraryFolder && bookId != null,
    queryFn: async (): Promise<RisultatoQualita | null> => {
      const q = await leggiQualitaDiUnLibro(bookId!)
      return q.esito === 'ok' ? q.risultato : null
    },
    retry: false,
  })
}

/** L'interruttore della misura: `PATCH /api/v1/libraries/{slug}`. Accenderla
 * mette in coda un giro di misura, come prima. */
export async function accendiQualita(libraryFolder: string, acceso: boolean) {
  const { error } = await api.PATCH('/api/v1/libraries/{library_slug}', {
    params: { path: { library_slug: libraryFolder } },
    body: { quality_enabled: acceso },
  })
  if (error) throw error
}

/**
 * Chiede la misura della biblioteca (con `force`, rifà anche i libri già
 * misurati): un lavoro della coda, 202. Torna l'id del lavoro.
 */
export async function analizzaQualita(libraryFolder: string, force: boolean): Promise<number> {
  const { data, error } = await api.POST('/api/v1/libraries/{library_slug}/quality/analyze', {
    params: { path: { library_slug: libraryFolder } },
    body: { force },
  })
  if (error) throw error
  return (data as JobAccepted).job.id
}
