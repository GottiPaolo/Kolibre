// Le forme degli autori, dalle rotte v1 (backend/app/api/authors_v1.py,
// schemi in backend/app/schemas_v1_authors.py).
//
// Dalla tappa 3 del piano API (parte 3b) un autore si indica col suo id
// (`author_id`, cioe' `authors.id` del catalogo) e le chiavi sono quelle di
// v1. L'anagrafica Wikidata (`gender`, `nationality`, `birth_date`,
// `death_date`, `occupations`, `wikidata_qid`) c'e' sempre, anche vuota, sia
// nell'elenco sia nella scheda.
import type { components } from '@/api/schema'

/** Un autore nell'elenco: quanto se ne possiede, la foto, l'anagrafica. */
export type AuthorSummary = components['schemas']['AuthorSummary']

/** La scheda di un autore. */
export type AuthorDetail = components['schemas']['AuthorDetail']

/** Un libro di quell'autore, da qualunque biblioteca. */
export type AuthorBook = components['schemas']['AuthorBook']

/** Una foto candidata, da Wikimedia Commons. */
export type AuthorImageResult = components['schemas']['ImageCandidate']
