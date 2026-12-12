// Gli appunti del vault sulle rotte v1 (tappa 3 del piano API, parte 3b).
//
// **Da zero.** La pagina Appunti mostra che cosa c'e' nel vault di Obsidian
// di chi legge e le decisioni da prendere (non mandare un libro, rifarlo da
// zero, chi vince in un conflitto). Le rotte vecchie
// (`/api/kolibre/appunti/...`) rispondevano coi nomi italiani, e gli stati
// erano parole italiane (`conflitto`, `non_creato`...) che la pagina usa
// come chiavi delle sue frase (`appunti.stato.conflitto`) e dei suoi colori.
// Quelle di v1 (`/api/v1/vault-notes/...`) rispondono in inglese
// (`conflict`, `not_created`...). Qui le risposte di v1 si traducono nella
// forma che la pagina conosce, cosi' le pagine e le loro frasi non cambiano;
// e le decisioni della pagina si traducono nei corpi di v1.
//
// Una differenza che non e' di nomi: in v1 un conflitto si decide con l'id
// della nota (`PUT /api/v1/vault-notes/conflicts/{highlight_id}`), non col
// nome durevole. Per questo ogni nota e ogni conflitto tradotti portano
// anche `highlight_id`.
//
// Le scelte di un conflitto in v1 sono `server` (vince il testo di Kolibre)
// e `vault` (vince quello del vault); nella pagina restano `kolibre` e `mio`.
//
// Solo un import di tipi, che sparisce compilando: la prova
// `prove/autori_e_note_v1.ts` carica questo file direttamente dal sorgente.

import type { components } from '@/api/schema'

/** Lo stato di un libro nel vault: v1 → la pagina (vault_notes_v1.BOOK_STATUS). */
export const STATO_DEL_LIBRO_DA_V1: Record<string, string> = {
  conflict: 'conflitto',
  not_created: 'non_creato',
  outdated: 'non_aggiornato',
  pending: 'in_attesa',
  in_sync: 'in_pari',
  deleted_by_you: 'cancellato_da_te',
  locked: 'bloccato',
}

/** Lo stato di una nota nel vault: v1 → la pagina (vault_notes_v1.NOTE_STATUS). */
export const STATO_DELLA_NOTA_DA_V1: Record<string, string> = {
  conflict: 'conflitto',
  never_delivered: 'mai_consegnata',
  to_update: 'da_portare',
  edited_by_you: 'modificata_da_te',
  removed_by_you: 'togliata_da_te',
  in_sync: 'in_pari',
}

export type SceltaDellaPagina = 'kolibre' | 'mio'
export type SceltaV1 = 'server' | 'vault'

/** La scelta di un conflitto: la pagina → v1 (vault_notes_v1.CHOICE). */
export const SCELTA_V1: Record<SceltaDellaPagina, SceltaV1> = { kolibre: 'server', mio: 'vault' }
/** E il contrario. */
export const SCELTA_DA_V1: Record<SceltaV1, SceltaDellaPagina> = { server: 'kolibre', vault: 'mio' }

function sceltaDaV1(c: string | null | undefined): SceltaDellaPagina | null {
  return c === 'server' || c === 'vault' ? SCELTA_DA_V1[c] : null
}

/** Il corpo di `PUT /api/v1/vault-notes/conflicts/{highlight_id}`: una
 *  scelta della pagina, o null per ritirare la decisione. */
export function corpoDelConflitto(scelta: SceltaDellaPagina | null): { choice?: SceltaV1; cancel: boolean } {
  return scelta == null ? { cancel: true } : { choice: SCELTA_V1[scelta], cancel: false }
}

// ── Le forme ─────────────────────────────────────────────────────────────
//
// Le forme della pagina sono quelle delle rotte vecchie (lo schema le
// dichiara ancora: le rotte restano montate per il plugin), con in piu'
// `highlight_id` su note e conflitti.

type S = components['schemas']

export type ClienteDegliAppunti = S['ClienteDegliAppunti']
export type RiassuntoDegliAppunti = S['RiassuntoDegliAppunti']
export type ConflittoDiAppunti = S['ConflittoDiAppunti'] & { highlight_id: number | null }
export type LibroNegliAppunti = S['LibroNegliAppunti'] & { conflitti: ConflittoDiAppunti[] }
export type NotaNegliAppunti = S['NotaNegliAppunti'] & { highlight_id: number | null }
export interface StatoDegliAppunti {
  cliente: ClienteDegliAppunti | null
  clienti: ClienteDegliAppunti[]
  riassunto: RiassuntoDegliAppunti
  libri: LibroNegliAppunti[]
}
export interface DettaglioDiUnLibro {
  libro: LibroNegliAppunti
  note: NotaNegliAppunti[]
}

export function clienteDaV1(c: S['VaultClient']): ClienteDegliAppunti {
  return {
    id: c.id,
    nome: c.name,
    visto_il: c.last_seen_at,
    file_visti: c.files_seen,
    note_viste: c.highlights_seen,
  }
}

export function riassuntoDaV1(r: S['VaultSummary']): RiassuntoDegliAppunti {
  const perStato: Record<string, number> = {}
  for (const [k, n] of Object.entries(r.by_status)) perStato[STATO_DEL_LIBRO_DA_V1[k] ?? k] = n
  return {
    libri: r.books,
    da_guardare: r.needs_attention,
    per_stato: perStato,
    note_totali: r.highlights_total,
    note_nel_vault: r.highlights_in_vault,
    conflitti: r.conflicts,
    da_decidere: r.undecided,
    mai_consegnate: r.never_delivered,
    togliate_da_te: r.removed_by_you,
    da_portare: r.to_update,
    modificate_da_te: r.edited_by_you,
    istruzioni_in_attesa: r.pending_instructions,
  }
}

export function conflittoDaV1(c: S['VaultConflict']): ConflittoDiAppunti {
  return {
    id_durevole: c.durable_id,
    highlight_id: c.highlight_id,
    nel_vault: c.vault_text,
    nel_server: c.server_text,
    link: c.link,
    impronta_nel_vault: c.vault_hash,
    impronta_base: c.base_hash,
    scelta: sceltaDaV1(c.choice),
  }
}

export function libroDaV1(b: S['VaultBook']): LibroNegliAppunti {
  return {
    library: b.library_slug,
    titolo: b.title,
    autore: b.author,
    book_id: b.book_id,
    percorso: b.path,
    stato: (STATO_DEL_LIBRO_DA_V1[b.status] ?? b.status) as LibroNegliAppunti['stato'],
    note_totali: b.highlights_total,
    nel_vault: b.in_vault,
    mai_consegnate: b.never_delivered,
    togliate_da_te: b.removed_by_you,
    conflitti: b.conflicts.map(conflittoDaV1),
    da_decidere: b.undecided,
    da_portare: b.to_update,
    da_rifare: b.rebuild_requested,
    modificate_da_te: b.edited_by_you,
  }
}

export function statoDaV1(s: S['VaultStatus']): StatoDegliAppunti {
  return {
    cliente: s.client ? clienteDaV1(s.client) : null,
    clienti: s.clients.map(clienteDaV1),
    riassunto: riassuntoDaV1(s.summary),
    libri: s.books.map(libroDaV1),
  }
}

export function notaDaV1(n: S['VaultNote']): NotaNegliAppunti {
  return {
    id_durevole: n.durable_id,
    highlight_id: n.highlight_id,
    stato: (STATO_DELLA_NOTA_DA_V1[n.status] ?? n.status) as NotaNegliAppunti['stato'],
    testo: n.text,
    nota: n.note,
    page: n.page,
    capitolo: n.chapter,
    link: n.link,
    percorso: n.path,
    nel_vault: n.vault_text,
    scelta: sceltaDaV1(n.choice),
  }
}

export function dettaglioDaV1(d: S['VaultBookDetail']): DettaglioDiUnLibro {
  return { libro: libroDaV1(d.book), note: d.highlights.map(notaDaV1) }
}