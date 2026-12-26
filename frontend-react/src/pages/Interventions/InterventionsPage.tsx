import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ClipboardCheck, Library as LibraryIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { api } from '@/lib/api'
import { useLibraries } from '@/lib/queries'
import { useForeignReadings } from '@/lib/statsQueries'
import { useSetPageHeader } from '@/lib/pageHeaderContext'
import { Activity, BookDashed, Copy, MapPinOff, Smartphone, Gauge, GitCompareArrows, TriangleAlert, Unlink } from 'lucide-react'
import { DuplicatesSection, useQuantiDoppioni } from './DuplicatesSection'
import { QualitaPanel, useQuantiLibriDaGuardare } from './QualitaPanel'
import { ForeignReadingsPanel, useQuanteLettureFuori } from './ForeignReadingsPanel'
import { NotesWithoutPositionPanel, useQuanteSenzaPosizione } from './NotesWithoutPositionPanel'
import { LibriScomparsiPanel, useQuantiLibriScomparsi } from './LibriScomparsiPanel'
import { SaluteDeiLettoriPanel, useSaluteDeiLettori } from './SaluteDeiLettoriPanel'
import { ConflittiPanel, useQuantiConflitti } from './ConflittiPanel'
import { CoppieDiversePanel, useQuanteCoppieDiverse } from './CoppieDiversePanel'
import { SezionePieghevole } from './SezionePieghevole'
import { useLingua } from '@/lib/i18n'

// La pagina delle cose che aspettano una persona.
//
// Nasce da un difetto riscontrato in uso: il pannello delle sessioni orfane
// (oggi: le letture fuori biblioteca) stava in cima alle Statistiche di lettura, cioe' davanti agli occhi ogni
// volta che si voleva vedere quanto si era letto. Una coda di lavoro dentro
// un cruscotto e' fastidiosa quando c'e' e invisibile quando serve davvero.
//
// Qui le voci stanno insieme e si vedono quando si e' deciso di occuparsene.
// Ogni sezione sparisce quando non ha niente in sospeso: una pagina vuota
// vuol dire che non c'e' niente da fare, che e' l'informazione principale.

// I «Libri da segnare come letti» non ci sono piu' (A7e, 23/12/2026): il
// pannello era nato prima che KOReader mandasse il «finito», che ora si
// salva da solo; gli altri libri si segnano a mano (il «Letto» della scheda).

export function InterventionsPage() {
  const { t } = useLingua()
  useSetPageHeader(t('interventions.pageTitle'))
  const { data: libraries } = useLibraries()
  const [libraryId, setLibraryId] = useState<number | null>(null)
  const library = useMemo(
    () => libraries?.find((l) => l.id === libraryId) ?? libraries?.[0],
    [libraries, libraryId]
  )
  const folder = library?.slug

  const quantiDoppioni = useQuantiDoppioni(folder)
  // Le biblioteche la cui cartella e' un nome riservato del sito (Kolibre
  // 2.0, piano 8.6): una versione nuova puo' aggiungere una pagina col nome
  // di una biblioteca che c'e' gia', e allora `/{quel nome}` aprirebbe la
  // pagina e non la biblioteca. Il server lo dice all'avvio; qui si mostra,
  // solo se ce n'e' una.
  const { data: cartelleRiservate = [] } = useQuery({
    queryKey: ['interventi', 'cartelle-riservate'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/interventions/reserved-library-slugs', {})
      if (error) throw error
      return data.items
    },
    staleTime: 60_000,
  })
  const quanteLettureFuori = useQuanteLettureFuori()
  const { data: lettureFuori } = useForeignReadings()
  const quanteSenzaPosizione = useQuanteSenzaPosizione()
  const quantiScomparsi = useQuantiLibriScomparsi()
  const quantiConflitti = useQuantiConflitti()
  // Le coppie «Sono diversi» non sono lavoro in sospeso — sono decisioni
  // gia' prese, da rileggere — quindi non entrano in `nienteDaFare` e il
  // numero sta nella descrizione, non nel distintivo di «quante aspettano».
  const quanteCoppieDiverse = useQuanteCoppieDiverse()
  // I libri che chiedono qualcosa: non si aprono sul lettore, o non si sono
  // potuti misurare. Un voto basso non entra nel conto — è un fatto, non un
  // lavoro in sospeso.
  const quantiDaGuardare = useQuantiLibriDaGuardare(folder)
  // Il numero sulla testa della sezione del legame: la somma di quello che
  // l'ultimo controllo ha trovato. `undefined` finché un controllo non è mai
  // stato fatto — che è diverso da zero, e la sezione lo dice a parole invece
  // di mostrare uno zero che sembrerebbe una buona notizia non verificata.
  const { data: salute } = useSaluteDeiLettori()
  const quantiProblemiDiLegame = salute?.started_at
    ? salute.fingerprints_to_recompute.length + salute.unrecognized_device_copies.length + salute.missing_files.length
    : null
  // Vale per la pagina intera: con note e doppioni in attesa non deve dire
  // "niente in sospeso".
  const nienteDaFare =
    (quantiDoppioni ?? 0) === 0 &&
    cartelleRiservate.length === 0 &&
    (quanteSenzaPosizione ?? 0) === 0 &&
    (quantiScomparsi ?? 0) === 0 &&
    (quantiConflitti ?? 0) === 0 &&
    (quanteLettureFuori ?? 0) === 0

  return (
    <div className="flex flex-col gap-5">
      {cartelleRiservate.length > 0 && (
        <div className="flex items-start gap-2 rounded-md border border-[var(--warning)]/40 bg-[var(--warning)]/5 p-3 text-[12.5px]"
             data-testid="cartelle-riservate">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-[var(--warning)]" />
          <div className="flex flex-col gap-1">
            <p className="font-medium">
              {t('interventions.reservedFolders.title', { count: cartelleRiservate.length, n: cartelleRiservate.length })}
            </p>
            <p className="text-muted-foreground">{t('interventions.reservedFolders.explain')}</p>
            <ul className="list-disc pl-4">
              {cartelleRiservate.map((b) => (
                <li key={b.library_slug}>
                  <span className="font-mono">{b.library_slug}</span>
                  {b.library_name && b.library_name !== b.library_slug && <span className="text-muted-foreground"> · {b.library_name}</span>}
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
      {libraries && libraries.length > 1 && library && (
        <div className="flex items-center gap-2">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="sm">
                <LibraryIcon className="size-3.5" />
                {library.name}
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start">
              {libraries.map((lib) => (
                <DropdownMenuItem key={lib.id} onSelect={() => setLibraryId(lib.id)}>
                  {lib.name}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      )}

      {/* Riordinata il 28/09/2026: le voci stanno per SOGGETTO — prima i
          libri, poi le annotazioni, poi le letture — invece che nell'ordine
          in cui sono nate. Chi apre questa pagina arriva da un sintomo ("ho
          visto un doppione", "una nota non si apre"), e il sintomo ha sempre
          un soggetto.

          Ogni voce resta chiusa e mostra quante cose aspettano: la pagina
          deve prima dire QUANTO lavoro c'e' e di che tipo, il dettaglio
          viene su richiesta. Con le sezioni aperte i doppioni occupavano da
          soli tutta la finestra e le altre voci non si vedevano nemmeno. */}
      <h2 className="text-[10.5px] font-semibold tracking-[0.09em] text-[var(--text-faint)] uppercase">
        {t('interventions.page.bookHeading')}
      </h2>
      <SezionePieghevole
        titolo={t('interventions.duplicates.sectionTitle')}
        icona={Copy}
        quante={quantiDoppioni}
        descrizione={t('interventions.duplicates.sectionDescription')}
      >
        <DuplicatesSection libraryFolder={folder} />
      </SezionePieghevole>

      {(quanteCoppieDiverse ?? 0) > 0 && (
        <SezionePieghevole
          titolo={t('interventions.distinctPairs.sectionTitle')}
          icona={Unlink}
          quante={null}
          descrizione={t('interventions.distinctPairs.sectionDescription', {
            count: quanteCoppieDiverse ?? 0, n: quanteCoppieDiverse ?? 0,
          })}
        >
          <CoppieDiversePanel />
        </SezionePieghevole>
      )}

      {/* La qualità sta dopo i doppioni perché è la stessa domanda — quale
          file è fatto meglio — vista su tutta la biblioteca invece che su un
          gruppo di copie. */}
      <SezionePieghevole
        titolo={t('interventions.qualita.sectionTitle')}
        icona={Gauge}
        quante={quantiDaGuardare}
        descrizione={t('interventions.qualita.sectionDescription')}
      >
        <QualitaPanel libraryFolder={folder} />
      </SezionePieghevole>

      <h2 className="mt-1 text-[10.5px] font-semibold tracking-[0.09em] text-[var(--text-faint)] uppercase">
        {t('interventions.page.annotationHeading')}
      </h2>
      {/* Niente piu' note VEDOVE (Kolibre 2.0): le note di un libro
          eliminato restano col libro nel cestino, e tornano col ripristino.
          Le ORFANE (mai avuto un libro) non ci sono piu' dal blocco C6 di
          F3: con N2 le note di un libro estraneo restano sul lettore. */}
      <SezionePieghevole
        titolo={t('interventions.notesWithoutPosition.sectionTitle')}
        icona={MapPinOff}
        quante={quanteSenzaPosizione}
        descrizione={t('interventions.notesWithoutPosition.sectionDescription')}
      >
        <NotesWithoutPositionPanel />
      </SezionePieghevole>


      {/* Il gruppo «I dispositivi» c'è se almeno una delle due voci ha
          qualcosa da dire. La seconda, a differenza di ogni altra voce di
          questa pagina, c'è SEMPRE: è un controllo che si chiede, e il posto
          dove chiederlo deve esistere anche quando non si sa ancora se ci sia
          un problema — altrimenti la funzione sarebbe raggiungibile solo dopo
          essersi accorti del guasto che serve a trovare. */}
      <h2 className="mt-1 text-[10.5px] font-semibold tracking-[0.09em] text-[var(--text-faint)] uppercase">
        {t('interventions.page.deviceHeading')}
      </h2>

      {(quantiScomparsi ?? 0) > 0 && (
        <SezionePieghevole
          titolo={t('interventions.devicesGone.sectionTitle')}
          icona={Smartphone}
          quante={quantiScomparsi}
          descrizione={t('interventions.devicesGone.sectionDescription')}
        >
          <LibriScomparsiPanel />
        </SezionePieghevole>
      )}

      {/* Come il legame qui sotto, c'e' sempre: anche a zero conflitti deve
          esistere il posto dove chiedere il controllo, e dove leggere che
          cos'e' un conflitto. */}
      <SezionePieghevole
        titolo={t('interventions.conflicts.sectionTitle')}
        icona={GitCompareArrows}
        quante={quantiConflitti}
        descrizione={t('interventions.conflicts.sectionDescription')}
      >
        <ConflittiPanel />
      </SezionePieghevole>

      <SezionePieghevole
        titolo={t('interventions.deviceLink.sectionTitle')}
        icona={Activity}
        quante={quantiProblemiDiLegame}
        descrizione={t('interventions.deviceLink.sectionDescription')}
      >
        <SaluteDeiLettoriPanel />
      </SezionePieghevole>

      {/* Le letture fuori biblioteca (N8, F3 blocchi C3 e C6), al posto
          delle sessioni orfane. Il gruppo c'e' solo se c'e' qualcosa — anche
          solo dei nascosti da rimettere: un'intestazione sopra il vuoto e'
          peggio dell'assenza del gruppo. */}
      {((quanteLettureFuori ?? 0) > 0 || (lettureFuori?.items.length ?? 0) > 0) && (
        <>
          <h2 className="mt-1 text-[10.5px] font-semibold tracking-[0.09em] text-[var(--text-faint)] uppercase">
            {t('interventions.page.readingHeading')}
          </h2>
          <SezionePieghevole
            titolo={t('interventions.foreignReadings.sectionTitle')}
            icona={BookDashed}
            quante={quanteLettureFuori}
            descrizione={t('interventions.foreignReadings.sectionDescription')}
          >
            <ForeignReadingsPanel />
          </SezionePieghevole>
        </>
      )}

      {nienteDaFare && (
        <div className="flex items-center gap-2 rounded-md border border-dashed border-border px-4 py-6 text-[13px] text-muted-foreground">
          <ClipboardCheck className="size-4" />
          {t('interventions.page.emptyState')}
        </div>
      )}
    </div>
  )
}
