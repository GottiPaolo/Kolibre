// Impostazioni → Integrazioni → Dizionari: elenco/installazione dizionari
// StarDict locali (stardict_service.py) — vedi anche dictionaryActions per il
// perché (offline, nella lingua vera della parola, non l'inglese di Wiktionary).
//
// Dalla tappa 3 del piano API (parte 3c) le rotte sono quelle di v1
// (`/api/v1/dictionaries`, backend/app/api/dictionaries_v1.py): `language`
// al posto di `lang`, `book_name` e `word_count`. L'installazione scarica da
// internet, e in v1 è un lavoro della coda (202, `dictionary.install`):
// torna l'id del lavoro, che la pagina segue col riquadro del lavoro.
// Installare e togliere sono dell'amministratore (lib/comandiRiservati.ts).
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import { messaggioErrore } from './messaggiErrore'
import type { components } from '@/api/schema'
import type { JobAccepted } from './jobQueries'

export type DictionaryInfo = components['schemas']['Dictionary']

export async function getDictionaries(): Promise<DictionaryInfo[]> {
  const { data, error } = await api.GET('/api/v1/dictionaries')
  if (error) throw error
  return data.items
}

export function useDictionaries() {
  return useQuery({ queryKey: ['dictionaries'], queryFn: getDictionaries })
}

/** Mette in coda l'installazione e torna l'id del lavoro. */
export async function installDictionary(language: string): Promise<number> {
  const { data, error } = await api.POST('/api/v1/dictionaries/{language}/install', {
    params: { path: { language } },
  })
  if (error) throw error
  return (data as JobAccepted).job.id
}

export async function uninstallDictionary(language: string): Promise<void> {
  const { error } = await api.DELETE('/api/v1/dictionaries/{language}', {
    params: { path: { language } },
  })
  if (error) throw error
}

export interface WordLookupResult {
  definition: string
  source: string
}

// Usata dal popup di selezione testo del reader web (ReaderPage.tsx) per
// mostrare la definizione di una parola PRIMA che l'utente scelga se
// aggiungerla al vocabolario — endpoint senza side-effect (non crea/aggiorna
// nessuna riga), a differenza di /api/v1/vocabulary/{entry_id}/fetch-definition
// che invece opera su una entry già salvata. Ritorna null sia per "non
// trovata" (404) sia per un errore di rete: è solo un'anteprima, non deve
// mai bloccare la lettura.
export async function lookupWord(word: string): Promise<WordLookupResult | null> {
  try {
    const { data, error } = await api.GET('/api/v1/dictionaries/lookup', { params: { query: { word } } })
    if (error) return null
    return data
  } catch {
    return null
  }
}

// Terza copia dello stesso estrattore: anche lei delega al modulo unico.
export function dictionaryErrorDetail(err: unknown, fallback: string, stato?: number): string {
  return messaggioErrore(err, fallback, stato)
}
