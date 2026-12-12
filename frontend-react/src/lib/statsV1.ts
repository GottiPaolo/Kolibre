// Le etichette delle statistiche di catalogo di v1, scritte per chi legge.
//
// **Da zero.** La scheda «Statistiche Libreria» chiede al server i conteggi
// della biblioteca (`GET /api/v1/stats/library-overview`,
// backend/app/api/stats_v1.py). Le rotte vecchie mandavano alcune etichette
// già scritte, e in italiano anche a chi usa il sito in inglese: le fasce di
// lunghezza («Corto (< 150 pag)»), la lingua mancante («Sconosciuta»), il
// voto mancante («Unrated»). v1 manda invece dei codici stabili — `short`,
// `medium`, `long`; `unknown`; `unrated` e i voti da `1` a `5` — e la
// traduzione si fa qui, nella lingua di chi guarda.
//
// File senza client e senza React: la prova prove/statistiche_e_lettori_v1.ts
// lo carica dal sorgente.

type Traduci = (chiave: string, valori?: Record<string, string | number>) => string

/** Le fasce di lunghezza che v1 conosce, nel loro ordine (stats_v1._PAGE_BUCKETS). */
export const FASCE_DI_LUNGHEZZA = ['short', 'medium', 'long'] as const

/** Una fascia di lunghezza (`short`, `medium`, `long`) per chi legge; un
 *  codice che il sito non conosce passa com'è, invece di sparire. */
export function etichettaFascia(codice: string, t: Traduci): string {
  return (FASCE_DI_LUNGHEZZA as readonly string[]).includes(codice) ? t(`stats.library.pageBucket.${codice}`) : codice
}

/** Una lingua del catalogo: `unknown` sono i libri senza lingua. */
export function etichettaLingua(codice: string, t: Traduci): string {
  return codice === 'unknown' ? t('stats.library.unknownLanguage') : codice
}

/** Un voto: `unrated`, o le stelle per `1`…`5`. Un codice che non è un voto
 *  passa com'è. */
export function etichettaVoto(codice: string, t: Traduci): string {
  if (codice === 'unrated') return t('stats.library.unrated')
  const n = Number(codice)
  return Number.isInteger(n) && n >= 1 && n <= 5 ? '★'.repeat(n) : codice
}
