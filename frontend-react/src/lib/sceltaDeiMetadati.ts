// Le regole della scelta dei metadati trovati online (piano dei metadati,
// tappa M5), senza React: la prova `prove/la_scelta_dei_metadati.ts` le
// importa dal sorgente.
//
// **Da zero.** «Cerca metadati» chiede il libro a delle fonti (SBN, BnF,
// Open Library, Google Books, Wikidata...) e propone dei candidati; la
// persona ne apre uno e sceglie campo per campo che cosa prendere (D8).
// Qui stanno le regole:
//
//   * quali campi si propongono gia' spuntati: quelli che il candidato ha e
//     il libro no. Un campo gia' pieno non si sovrascrive senza chiedere
//     (D9 (c)): resta da spuntare a mano;
//   * la copertina non si propone mai spuntata: si sceglie sempre a mano
//     (D15);
//   * come si mostra ogni fonte nella griglia (D8: il numero di campi che
//     ha trovato, o perche' non ne ha trovati);
//   * le copertine da mostrare, una per indirizzo.
//
// Niente import da '@/...': node lo deve poter leggere com'e'.

/** I campi che si possono prendere da un candidato, coi nomi di
 *  `apply-metadata`, nell'ordine in cui si mostrano. */
export const CAMPI = [
  'title',
  'subtitle',
  'authors',
  'contributors',
  'publisher',
  'collection',
  'collection_number',
  'pub_date',
  'first_published',
  'language',
  'original_title',
  'original_language',
  'identifiers',
  'description',
  'tags',
] as const

export type Campo = (typeof CAMPI)[number]

export interface Contributore {
  name: string
  role: string
}

/** Un candidato, solo nei campi che servono qui. */
export interface CandidatoMinimo {
  source: string
  cover_url?: string | null
  field_sources?: Record<string, string>
  [campo: string]: unknown
}

/** Il nome interno di un campo in `field_sources`, dove e' diverso. */
const NOME_INTERNO: Partial<Record<Campo, string>> = { authors: 'author', pub_date: 'pubdate' }

export function pieno(valore: unknown): boolean {
  if (valore === null || valore === undefined) return false
  if (typeof valore === 'string') return valore.trim().length > 0
  if (Array.isArray(valore)) return valore.length > 0
  if (typeof valore === 'object') return Object.keys(valore as object).length > 0
  return true
}

/** I campi che il candidato ha. */
export function campiDelCandidato(c: CandidatoMinimo): Campo[] {
  return CAMPI.filter((k) => pieno(c[k]))
}

/**
 * I campi da proporre spuntati: quelli che il candidato ha e il libro no
 * (D9 (c)). Gli identificatori si propongono se il candidato ne ha di un
 * tipo che il libro non ha; le etichette se il libro non ne ha.
 */
export function preselezionati(c: CandidatoMinimo, attuali: Partial<Record<Campo, unknown>>): Set<Campo> {
  const fuori = new Set<Campo>()
  for (const k of campiDelCandidato(c)) {
    if (k === 'identifiers') {
      const gia = Object.keys((attuali.identifiers as Record<string, string>) ?? {})
      if (Object.keys(c.identifiers as Record<string, string>).some((t) => !gia.includes(t))) fuori.add(k)
      continue
    }
    if (!pieno(attuali[k])) fuori.add(k)
  }
  return fuori
}

/** Da quale fonte viene un campo del candidato. */
export function fonteDelCampo(c: CandidatoMinimo, k: Campo): string {
  const fonti = c.field_sources ?? {}
  return fonti[NOME_INTERNO[k] ?? k] ?? c.source
}

/** Un valore da mostrare in una riga. */
export function mostra(k: Campo, valore: unknown, ruoli: Record<string, string> = {}): string {
  if (!pieno(valore)) return '—'
  if (k === 'contributors') {
    return (valore as Contributore[]).map((x) => `${x.name} (${ruoli[x.role] ?? x.role})`).join(', ')
  }
  if (k === 'identifiers') {
    return Object.entries(valore as Record<string, string>)
      .map(([t, v]) => `${t}:${v}`)
      .join(', ')
  }
  if (Array.isArray(valore)) return valore.join(k === 'authors' ? ' & ' : ', ')
  if (k === 'description') {
    const testo = String(valore).replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim()
    return testo.length > 140 ? `${testo.slice(0, 140)}…` : testo
  }
  return String(valore)
}

/** Il corpo di `apply-metadata` per i campi scelti e la copertina. */
export function corpoDaApplicare(
  c: CandidatoMinimo,
  scelti: Set<Campo>,
  copertina: string | null
): Record<string, unknown> {
  const corpo: Record<string, unknown> = {}
  for (const k of CAMPI) {
    if (scelti.has(k) && pieno(c[k])) corpo[k] = c[k]
  }
  if (copertina) corpo.cover_url = copertina
  return corpo
}

export interface EsitoMinimo {
  name: string
  status: string
  detail?: string | null
  fields_found?: number
  candidates_found?: number
}

/** Come si mostra una fonte nella griglia: il numero dei campi trovati
 *  quando ha risposto, il suo stato quando no. */
export function statoDellaFonte(f: EsitoMinimo): { tono: 'ok' | 'vuota' | 'avviso'; campi: number | null } {
  if (f.status === 'ok') {
    const campi = f.fields_found ?? 0
    return { tono: campi > 0 ? 'ok' : 'vuota', campi }
  }
  return { tono: 'avviso', campi: null }
}

/** Le copertine dei candidati, una per indirizzo, con la loro fonte. */
export function copertineDaiCandidati(
  candidati: CandidatoMinimo[],
  altre: { cover_url: string; source?: string | null }[] = []
): { url: string; fonte: string }[] {
  const viste = new Set<string>()
  const fuori: { url: string; fonte: string }[] = []
  for (const c of candidati) {
    const url = c.cover_url
    if (url && !viste.has(url)) {
      viste.add(url)
      fuori.push({ url, fonte: (c.field_sources ?? {}).cover_url ?? c.source })
    }
  }
  for (const a of altre) {
    if (a.cover_url && !viste.has(a.cover_url)) {
      viste.add(a.cover_url)
      fuori.push({ url: a.cover_url, fonte: a.source ?? '' })
    }
  }
  return fuori
}

/** L'anno di una data (`1867`, `1867-05-12`), o null. */
export function annoDi(data: unknown): string | null {
  const m = /^(\d{4})/.exec(typeof data === 'string' ? data : '')
  return m ? m[1] : null
}
