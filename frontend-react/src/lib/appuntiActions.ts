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
import type { components } from '@/api/schema'

// Le forme sono quelle di `/api/v1/vault-notes`, cosi' come le dichiara lo
// schema (VaultStatus e vicini): la pagina le legge direttamente, coi nomi e
// gli stati in inglese. Fino al 15/12/2026 lib/appuntiV1.ts le traduceva in
// forme scritte a mano coi nomi delle rotte vecchie (`titolo`, `conflitto`,
// le scelte `kolibre`/`mio`): due vocabolari da tenere allineati, e un campo
// nuovo del server la pagina non lo vedeva. I nomi qui sotto restano solo
// come nomi dei tipi, per le pagine che li importano.
type S = components['schemas']
export type ClienteDegliAppunti = S['VaultClient']
export type RiassuntoDegliAppunti = S['VaultSummary']
export type ConflittoDiAppunti = S['VaultConflict']
export type LibroNegliAppunti = S['VaultBook']
export type NotaNegliAppunti = S['VaultNote']
export type StatoDegliAppunti = S['VaultStatus']
export type DettaglioDiUnLibro = S['VaultBookDetail']
/** Chi vince in un conflitto: il testo di Kolibre (`server`) o quello del vault (`vault`). */
export type SceltaDelConflitto = 'server' | 'vault'

/** La chiave della cache: la pagina rilegge da qui dopo ogni decisione. */
export const CHIAVE_APPUNTI = ['appunti', 'stato'] as const

/** Gli stati, dal più urgente al più tranquillo: lo stesso ordine del server. */
export const STATI = ['conflict', 'not_created', 'outdated', 'pending', 'in_sync', 'deleted_by_you', 'locked'] as const
export type StatoDiUnLibro = (typeof STATI)[number]

/**
 * I tre stati che hanno bisogno di una decisione o di un giro del plugin: li
 * conta il server in `summary.needs_attention`, e la tabella li ordina per
 * primi.
 *
 * `deleted_by_you` e `locked` non ci sono di proposito: sono **quiete
 * voluta**, decisioni da ricordare e non cose da fare.
 */
export const DA_GUARDARE: StatoDiUnLibro[] = ['conflict', 'not_created', 'outdated']

/**
 * Lo stato di una singola nota dentro il vault — quello che mostra la pagina
 * di un libro, riga per riga.
 *
 * La coppia che conta è `never_delivered` / `removed_by_you`: tutte due
 * vogliono dire «non è nel file», ma la prima chiede di essere scritta e la
 * seconda chiede di essere lasciata in pace.
 */
export const STATI_DI_UNA_NOTA = ['conflict', 'never_delivered', 'to_update',
  'edited_by_you', 'removed_by_you', 'in_sync'] as const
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
  return data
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
  return data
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
  return data.client ?? null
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
 * Chi vince nel conflitto di una nota: `server` (il testo di Kolibre) o
 * `vault`, o null per ritirare la decisione. La nota si indica col suo id
 * (`highlight_id`), non col nome durevole.
 */
export async function decidiIlConflitto(highlightId: number | null, scelta: SceltaDelConflitto | null): Promise<void> {
  if (highlightId == null) throw new Error('This highlight has no id')
  const { error } = await api.PUT('/api/v1/vault-notes/conflicts/{highlight_id}', {
    params: { path: { highlight_id: highlightId } },
    body: scelta == null ? { cancel: true } : { choice: scelta, cancel: false },
  })
  if (error) throw error
}
