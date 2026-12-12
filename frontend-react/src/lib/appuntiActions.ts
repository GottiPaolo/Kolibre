// Gli appunti fuori da Kolibre: cosa c'è nel vault, e le tre decisioni.
//
// **Da zero.** Il plugin Obsidian tiene un file per libro, e chi legge ci scrive
// attorno. Il server non può guardare dentro quel vault né scriverci: il
// plugin sincronizza quando glielo si chiede. Quindi quello che si decide in
// questa pagina **non è un'azione, è un'istruzione**: il plugin la riceve al
// prossimo giro e la esegue, e fino a quel momento il libro resta «in
// attesa». La pagina lo deve dire, altrimenti chi blocca un libro si aspetta
// che succeda subito.
//
// Il calcolo degli stati sta sul server (`services/appunti_nel_vault.py`,
// quarantasei prove): qui non si ricalcola niente, si mostra.
import { api } from './api'
import {
  clienteDaV1, corpoDelConflitto, dettaglioDaV1, statoDaV1,
  type ClienteDegliAppunti, type DettaglioDiUnLibro, type LibroNegliAppunti, type SceltaDellaPagina,
  type StatoDegliAppunti,
} from './appuntiV1'

// Le forme stanno in lib/appuntiV1.ts, che traduce le risposte di
// `/api/v1/vault-notes` (tappa 3 del piano API, parte 3b) in quelle che la
// pagina conosce: le pagine le importano da qui come prima.
export type {
  ClienteDegliAppunti, ConflittoDiAppunti, DettaglioDiUnLibro, LibroNegliAppunti, NotaNegliAppunti,
  RiassuntoDegliAppunti, StatoDegliAppunti,
} from './appuntiV1'

/** La chiave della cache: la pagina rilegge da qui dopo ogni decisione. */
export const CHIAVE_APPUNTI = ['appunti', 'stato'] as const

/** Gli stati, dal più urgente al più tranquillo: lo stesso ordine del server. */
export const STATI = ['conflitto', 'non_creato', 'non_aggiornato', 'in_attesa', 'in_pari', 'cancellato_da_te', 'bloccato'] as const
export type StatoDiUnLibro = (typeof STATI)[number]

/**
 * I tre stati che hanno bisogno di una decisione o di un giro del plugin: li
 * conta il server in `riassunto.da_guardare`, e la tabella li ordina per
 * primi.
 *
 * `cancellato_da_te` e `bloccato` non ci sono di proposito: sono **quiete
 * voluta**, decisioni da ricordare e non cose da fare.
 */
export const DA_GUARDARE: StatoDiUnLibro[] = ['conflitto', 'non_creato', 'non_aggiornato']

/**
 * Lo stato di una singola nota dentro il vault — quello che mostra la pagina
 * di un libro, riga per riga.
 *
 * La coppia che conta è `mai_consegnata` / `togliata_da_te`: tutte due
 * vogliono dire «non è nel file», ma la prima chiede di essere scritta e la
 * seconda chiede di essere lasciata in pace.
 */
export const STATI_DI_UNA_NOTA = ['conflitto', 'mai_consegnata', 'da_portare',
  'modificata_da_te', 'togliata_da_te', 'in_pari'] as const
export type StatoDiUnaNota = (typeof STATI_DI_UNA_NOTA)[number]

/**
 * L'indirizzo della pagina di un libro negli appunti: `/appunti/libro?id=`.
 *
 * Dalla 2.0 il libro e' il suo id (`books.id`), unico in tutto Kolibre: la
 * biblioteca non serve piu', e un file senza libro (id nullo) non ha una
 * pagina — con N2 non ce ne sono, ma una riga del genere resta senza link
 * invece di portare a una pagina vuota.
 */
export function indirizzoDelLibro(l: LibroNegliAppunti): string | null {
  return l.book_id != null ? `/appunti/libro?id=${l.book_id}` : null
}

/** Le note di un libro, una per una, con lo stato di ognuna nel vault. */
export async function fetchLibroDegliAppunti(
  bookId: number,
  cliente?: number | null
): Promise<DettaglioDiUnLibro> {
  const { data, error } = await api.GET('/api/v1/vault-notes/books/{book_id}', {
    params: { path: { book_id: bookId }, query: cliente != null ? { client_id: cliente } : {} },
  })
  if (error) throw error
  return dettaglioDaV1(data)
}

/**
 * Lo stato di un vault. Senza `cliente` si guarda quello che ha raccontato
 * più di recente.
 *
 * **La fotografia è dell'account, non del token con cui la si chiede**: qui
 * legge il browser, non il plugin. Il 06/11/2026 non era così, e la pagina
 * non vedeva nessun client — il server cercava il client del token della
 * richiesta, che per il browser è un token di sessione, mentre la
 * fotografia l'aveva raccontata il plugin col suo.
 */
export async function fetchStatoDegliAppunti(cliente?: number | null): Promise<StatoDegliAppunti> {
  const { data, error } = await api.GET('/api/v1/vault-notes/status', {
    params: { query: cliente != null ? { client_id: cliente } : {} },
  })
  if (error) throw error
  return statoDaV1(data)
}

/**
 * Solo «c'è un client». La chiede la barra laterale a ogni pagina, ed è una
 * rotta a parte dal server proprio per questo: far calcolare lo stato di
 * tutti i libri per sapere se mostrare una voce di menu sarebbe lavoro
 * buttato.
 */
export async function fetchClienteDegliAppunti(): Promise<ClienteDegliAppunti | null> {
  const { data, error } = await api.GET('/api/v1/vault-notes/clients')
  if (error) throw error
  return data.client ? clienteDaV1(data.client) : null
}

export async function cambiaIlBlocco(libro: {
  book_id: number
  titolo?: string | null
  bloccato: boolean
}): Promise<void> {
  const { error } = await api.PUT('/api/v1/vault-notes/books/{book_id}/lock', {
    params: { path: { book_id: libro.book_id } },
    body: { locked: libro.bloccato, title: libro.titolo ?? null },
  })
  if (error) throw error
}

export async function chiediIlRifacimento(libro: {
  book_id: number
  titolo?: string | null
  annulla?: boolean
}): Promise<void> {
  const { error } = await api.PUT('/api/v1/vault-notes/books/{book_id}/rebuild', {
    params: { path: { book_id: libro.book_id } },
    body: { cancel: !!libro.annulla, title: libro.titolo ?? null },
  })
  if (error) throw error
}

/**
 * Chi vince nel conflitto di una nota: `kolibre` o `mio` (in v1 `server` e
 * `vault`), o null per ritirare la decisione. In v1 la nota si indica col
 * suo id (`highlight_id`), non col nome durevole.
 */
export async function decidiIlConflitto(highlightId: number | null, scelta: SceltaDellaPagina | null): Promise<void> {
  if (highlightId == null) throw new Error('This highlight has no id')
  const { error } = await api.PUT('/api/v1/vault-notes/conflicts/{highlight_id}', {
    params: { path: { highlight_id: highlightId } },
    body: corpoDelConflitto(scelta),
  })
  if (error) throw error
}
