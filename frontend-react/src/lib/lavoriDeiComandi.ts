// I lavori avviati dalla pagina «Operazioni di massa», per biblioteca e per
// comando (ROADMAP 7.14, 21/12/2026).
//
// **Il guasto.** La pagina teneva un lavoro per comando, senza la
// biblioteca: ricontare le pagine di una biblioteca spegneva il pulsante
// «Ricalcola» di tutte le altre finche' il primo lavoro non finiva. Il
// server non lo chiede: un lavoro per un'altra biblioteca entra nella
// stessa corsia e aspetta il suo turno. Ora la chiave e' (biblioteca,
// comando): il pulsante si spegne solo per il comando gia' in corso sulla
// biblioteca scelta, e sotto ogni comando si vedono i suoi lavori di tutte
// le biblioteche, ciascuno col suo nome.

export type Comando = 'rescan' | 'hashes' | 'pages'

export interface LavoroDelComando {
  jobId: number
  slug: string
  name: string
  kind: Comando
}

export type LavoriDeiComandi = Readonly<Record<string, LavoroDelComando>>

/** La chiave di un lavoro: la biblioteca (slug) e il comando. */
export function chiaveDelLavoro(slug: string, kind: Comando): string {
  return `${slug}\u0000${kind}`
}

/** Il lavoro in corso per quel comando su quella biblioteca, se c'e'. */
export function lavoroDi(lavori: LavoriDeiComandi, slug: string | undefined, kind: Comando) {
  return slug ? lavori[chiaveDelLavoro(slug, kind)] : undefined
}

/** I lavori di un comando, di tutte le biblioteche, nell'ordine in cui sono partiti. */
export function lavoriDelComando(lavori: LavoriDeiComandi, kind: Comando): LavoroDelComando[] {
  return Object.values(lavori)
    .filter((l) => l.kind === kind)
    .sort((a, b) => a.jobId - b.jobId)
}

/**
 * Il pulsante del comando e' spento: mentre una richiesta di avvio e' in
 * volo, senza biblioteca, o se lo stesso comando gira gia' su QUESTA
 * biblioteca. Un lavoro su un'altra biblioteca non conta.
 */
export function comandoOccupato(
  lavori: LavoriDeiComandi,
  slug: string | undefined,
  kind: Comando,
  avviando: boolean
): boolean {
  return avviando || !slug || !!lavoroDi(lavori, slug, kind)
}

export function conIlLavoro(lavori: LavoriDeiComandi, lavoro: LavoroDelComando): LavoriDeiComandi {
  return { ...lavori, [chiaveDelLavoro(lavoro.slug, lavoro.kind)]: lavoro }
}

/** Toglie il lavoro finito, solo se la chiave porta ancora QUEL lavoro. */
export function senzaIlLavoro(lavori: LavoriDeiComandi, lavoro: LavoroDelComando): LavoriDeiComandi {
  const chiave = chiaveDelLavoro(lavoro.slug, lavoro.kind)
  if (lavori[chiave]?.jobId !== lavoro.jobId) return lavori
  const resto = { ...lavori }
  delete resto[chiave]
  return resto
}
