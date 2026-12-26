import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { riassuntoDellAutore } from '@/lib/riassuntiDelleLetture'
import { fontiDiLettura, impostazioniDelleStatistiche, righeDelLibro } from '@/lib/statisticheDalServer'
import { formatDate } from '@/lib/format'
import { numeroCompatto, useLingua } from '@/lib/i18n'

// Quanto e' stato letto di questo autore, in una riga sola.
//
// La scheda di un autore non conteneva un solo dato di lettura, mentre
// quella di un libro ne ha un pannello intero: si sapeva tutto della sua
// vita e niente del tempo passato insieme.
//
// Resta pero' una scelta discussa: la scheda di un autore vuole essere
// informativa e oggettiva, non personalizzata sulle letture di chi la
// guarda. Sta qui a una condizione: che resti UNA STRISCIA SOBRIA,
// dichiaratamente removibile o spostabile. Per questo vive in un file suo
// con un endpoint suo: toglierla e' cancellare due file, non districare del
// codice da due pagine.
//
// Sobria vuol dire anche che sparisce quando non ha niente da dire: di un
// autore mai letto non mostra una fila di zeri.
//
// Il tempo, i caratteri e le date (A7c) vengono dalle righe di lettura dei
// libri dell'autore, con le stesse regole e impostazioni della pagina delle
// statistiche di un libro (lib/riassuntiDelleLetture.ts); dal server
// arrivano i libri, le spunte «letto», le evidenziazioni e gli id dei libri.

//: Quante richieste di righe insieme: un autore con molti libri non ne
//: apre cinquanta in un colpo.
const LIBRI_INSIEME = 6

async function righeDeiLibri(ids: number[]) {
  const tutte: Awaited<ReturnType<typeof righeDelLibro>>[] = []
  for (let i = 0; i < ids.length; i += LIBRI_INSIEME) {
    tutte.push(...(await Promise.all(ids.slice(i, i + LIBRI_INSIEME).map((id) => righeDelLibro(id)))))
  }
  return tutte
}

function durata(secondi: number): string {
  const ore = Math.floor(secondi / 3600)
  if (ore >= 1) return `${ore} h`
  const minuti = Math.round(secondi / 60)
  return `${minuti} min`
}

function caratteri(n: number): string {
  return numeroCompatto(n)
}

function Voce({ etichetta, valore }: { etichetta: string; valore: string }) {
  return (
    <span className="whitespace-nowrap">
      <span className="tabular-nums text-foreground">{valore}</span>
      <span className="text-muted-foreground"> {etichetta}</span>
    </span>
  )
}

export function AuthorReadingStrip({ authorId, library }: { authorId: number; library?: string | null }) {
  const { t } = useLingua()
  const { data } = useQuery({
    queryKey: ['author-reading-stats', authorId, library ?? null],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/authors/{author_id}/reading-stats', {
        params: { path: { author_id: authorId }, query: library ? { library_slug: library } : {} },
      })
      if (error) throw error
      const [righe, fonti, impostazioni] = await Promise.all([
        righeDeiLibri(data.book_ids), fontiDiLettura(), impostazioniDelleStatistiche(),
      ])
      return { ...data, letture: riassuntoDellAutore(righe, fonti, impostazioni) }
    },
  })

  if (!data) return null
  const { letture } = data
  const maiLetto = letture.secondi === 0 && data.books_marked_read === 0 && data.highlights_count === 0
  if (maiLetto) return null

  const voci: { etichetta: string; valore: string }[] = []
  if (letture.secondi > 0) voci.push({ etichetta: t('authors.readingStrip.readingTime'), valore: durata(letture.secondi) })
  // "letti" e' la spunta umana quando c'e', altrimenti i libri con almeno
  // una lettura che conta: due domande diverse, e non ha senso mostrarle
  // entrambe.
  if (data.books_marked_read > 0) {
    voci.push({
      etichetta: t('authors.readingStrip.markedRead', { count: data.books_marked_read, total: data.books_owned }),
      valore: String(data.books_marked_read),
    })
  } else if (letture.libriAperti > 0) {
    voci.push({
      etichetta: t('authors.readingStrip.opened', { count: letture.libriAperti, total: data.books_owned }),
      valore: String(letture.libriAperti),
    })
  }
  if (letture.caratteri > 0) voci.push({ etichetta: t('authors.readingStrip.charactersRead'), valore: caratteri(letture.caratteri) })
  if (data.highlights_count > 0) {
    voci.push({
      etichetta: t('authors.readingStrip.highlights', { count: data.highlights_count, n: data.highlights_count }),
      valore: String(data.highlights_count),
    })
  }

  return (
    <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 border-y border-border py-2 text-[12.5px]">
      {voci.map((v) => (
        <Voce key={v.etichetta} etichetta={v.etichetta} valore={v.valore} />
      ))}
      {letture.primoGiorno && letture.ultimoGiorno && (
        <span className="whitespace-nowrap text-muted-foreground">
          {t('authors.readingStrip.dateRange', { from: formatDate(letture.primoGiorno), to: formatDate(letture.ultimoGiorno) })}
        </span>
      )}
    </div>
  )
}
