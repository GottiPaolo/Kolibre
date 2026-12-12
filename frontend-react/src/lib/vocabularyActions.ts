// Vocabulary Builder centralizzato (/api/v1/vocabulary — backend/app/api/vocabulary_v1.py):
// unisce le parole salvate da ogni dispositivo KOReader con quelle aggiunte
// dal reader web in un'unica lista, con id composito "device:N" / "web:N".
// Usata sia dal popup di selezione parola nel reader (ReaderPage.tsx) per
// l'azione "Aggiungi al vocabolario", sia dalla futura pagina centralizzata.
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import { tutteLePagine } from './tutteLePagine'
import type { components } from '@/api/schema'

// Dalla tappa 3 del piano API (parte 3c) le rotte sono quelle di v1
// (`/api/v1/vocabulary`, backend/app/api/vocabulary_v1.py): `created_at` con
// la Z, `library_slug`, l'elenco a pagine.
export type VocabularyItem = components['schemas']['VocabularyEntry']

/** Quante parole chiedere per volta: il massimo che v1 concede. */
const PAROLE_PER_PAGINA = 5000

// Tutte le parole, una pagina dopo l'altra: la pagina Vocabolario ordina e
// filtra nel browser, come faceva con l'elenco intero della rotta vecchia.
export function listVocabulary(): Promise<VocabularyItem[]> {
  return tutteLePagine(async (offset) => {
    const { data, error } = await api.GET('/api/v1/vocabulary', {
      params: { query: { limit: PAROLE_PER_PAGINA, offset } },
    })
    if (error) throw error
    return data
  })
}

export function useVocabulary() {
  return useQuery({ queryKey: ['vocabulary'], queryFn: listVocabulary })
}

export type AddWordPayload = components['schemas']['VocabularyEntryCreate']

export async function addWordToVocabulary(payload: AddWordPayload): Promise<VocabularyItem> {
  const { data, error } = await api.POST('/api/v1/vocabulary', { body: payload })
  if (error) throw error
  return data
}

export async function fetchVocabularyDefinition(id: string): Promise<VocabularyItem> {
  const { data, error } = await api.POST('/api/v1/vocabulary/{entry_id}/fetch-definition', {
    params: { path: { entry_id: id } },
  })
  if (error) throw error
  return data
}

// ── Vocabolari che sono la copia di un altro ─────────────────────────────
//
// KOReader tiene una riga per parola PER DISPOSITIVO, quindi due lettori
// possono legittimamente avere vocabolari propri e la sovrapposizione non è
// di per sé un difetto. Lo diventa quando i due hanno lo stesso
// vocabulary_builder.sqlite3 perché qualcuno li ha sincronizzati fra loro —
// ed è esattamente quello che ha già prodotto 743 sessioni di lettura mai
// avvenute su un dispositivo reale.
//
// Stava dentro la scheda di ogni singolo dispositivo, che è il posto
// sbagliato: la sovrapposizione è una relazione FRA due lettori, e
// chiedersela uno alla volta significava non vederla mai tutta.
export type SovrapposizioneDispositivo = components['schemas']['VocabularyOverlapDevice']

export function useSovrapposizioniVocabolario() {
  return useQuery({
    queryKey: ['vocabolario-sovrapposizioni'],
    queryFn: async (): Promise<SovrapposizioneDispositivo[]> => {
      const { data, error } = await api.GET('/api/v1/vocabulary/overlaps')
      if (error) throw error
      return data.devices
    },
  })
}
