import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { BookCheck, ClipboardCheck, Library as LibraryIcon, Loader2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { toast } from '@/lib/toast'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { api } from '@/lib/api'
import type { components } from '@/api/schema'
import { bulkUpdateBooksMetadata } from '@/lib/bookActions'
import { useCustomColumns, useLibraries } from '@/lib/queries'
import { useForeignReadings } from '@/lib/statsQueries'
import { useSetPageHeader } from '@/lib/pageHeaderContext'
import { READ_FLAG_COLUMN, READ_FLAG_FIELD } from '@/lib/readFlag'
import { Activity, BookDashed, Copy, EyeOff, MapPinOff, Smartphone, Gauge, GitCompareArrows, TriangleAlert, Unlink } from 'lucide-react'
import { DuplicatesSection, useQuantiDoppioni } from './DuplicatesSection'
import { QualitaPanel, useQuantiLibriDaGuardare } from './QualitaPanel'
import { ForeignReadingsPanel, useQuanteLettureFuori } from './ForeignReadingsPanel'
import { NotesWithoutPositionPanel, useQuanteSenzaPosizione } from './NotesWithoutPositionPanel'
import { LibriScomparsiPanel, useQuantiLibriScomparsi } from './LibriScomparsiPanel'
import { SaluteDeiLettoriPanel, useSaluteDeiLettori } from './SaluteDeiLettoriPanel'
import { ConflittiPanel, useQuantiConflitti } from './ConflittiPanel'
import { CoppieDiversePanel, useQuanteCoppieDiverse } from './CoppieDiversePanel'
import { SezionePieghevole } from './SezionePieghevole'
import { useLingua, type Valori } from '@/lib/i18n'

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

// **Dal 05/11/2026 arrivano dallo schema**, e la differenza è la cosa che
// questo lotto ha dichiarato: i due motivi sono **due forme diverse**, non
// una con dei campi facoltativi. Nella copertura `valore` è un numero (la
// frazione letta), nella colonna è una stringa (quello che c'è scritto), e
// `colonna` esiste solo nella seconda. Il tipo scritto a mano le univa in
// `valore: string | number` e `colonna?: string`, e da lì ogni uso doveva
// riconvertire a mano — `Number(m.valore)` anche dove era già un numero.
type Motivo = components['schemas']['MotivoDiCopertura'] | components['schemas']['MotivoDiColonna']
type Candidato = components['schemas']['DaSegnareLetto']

const NESSUNA_COLONNA = '__nessuna__'

function descriviMotivo(m: Motivo, t: (chiave: string, valori?: Valori) => string): string {
  // `m.tipo` è il discriminante, e dopo questo controllo il compilatore sa
  // quale delle due forme ha in mano: niente `Number()` sulla frazione, e
  // `colonna` c'è per certo nell'altro ramo.
  if (m.tipo === 'copertura') {
    return t('interventions.readBooks.reasonCoverage', { percent: Math.round(m.valore * 100) })
  }
  return t('interventions.readBooks.reasonColumnValue', { column: m.colonna, value: m.valore })
}

export function InterventionsPage() {
  const { t } = useLingua()
  useSetPageHeader(t('interventions.pageTitle'))
  const queryClient = useQueryClient()
  const { data: libraries } = useLibraries()
  const [libraryId, setLibraryId] = useState<number | null>(null)
  const library = useMemo(
    () => libraries?.find((l) => l.id === libraryId) ?? libraries?.[0],
    [libraries, libraryId]
  )
  const folder = library?.folder_name

  // Gli id dei libri sono id Calibre, cioè per biblioteca: gli stessi numeri
  // esistono anche nell'altra. Cambiando biblioteca senza svuotare, i
  // checkbox restavano spuntati su libri mai visti e «Segna come letti (5)»
  // ne marcava cinque sbagliati. Al cambio di COLONNA la selezione si
  // svuotava già; al cambio di biblioteca no.
  useEffect(() => {
    setScelti(new Set())
  }, [folder])

  const { data: customColumns = [] } = useCustomColumns(folder)
  // Le colonne da cui ha senso dedurre "letto": non quella di Kolibre (e'
  // la destinazione) e non quelle numeriche, che non dicono niente sul
  // fatto che un libro sia finito.
  const colonneUtili = customColumns.filter(
    (c) => c.label !== READ_FLAG_COLUMN && ['enumeration', 'text', 'datetime', 'bool'].includes(c.datatype)
  )

  const [colonna, setColonna] = useState<string>(NESSUNA_COLONNA)
  const [valori, setValori] = useState('')
  const [scelti, setScelti] = useState<Set<number>>(new Set())
  const quantiDoppioni = useQuantiDoppioni(folder)
  // Le biblioteche la cui cartella e' un nome riservato del sito (Kolibre
  // 2.0, piano 8.6): una versione nuova puo' aggiungere una pagina col nome
  // di una biblioteca che c'e' gia', e allora `/{quel nome}` aprirebbe la
  // pagina e non la biblioteca. Il server lo dice all'avvio; qui si mostra,
  // solo se ce n'e' una.
  const { data: cartelleRiservate = [] } = useQuery({
    queryKey: ['interventi', 'cartelle-riservate'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/kolibre/interventions/reserved-library-folders', {})
      if (error) throw error
      return data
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
  const quantiProblemiDiLegame = salute?.iniziato
    ? salute.da_ricalcolare.length + salute.non_riconoscibili.length + salute.senza_file.length
    : null
  const [salvando, setSalvando] = useState(false)
  const [esito, setEsito] = useState<string | null>(null)

  const { data, isLoading } = useQuery({
    queryKey: ['interventi-letti', folder, colonna, valori],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/kolibre/interventions/books-to-mark-read', {
        params: {
          query: {
            library: folder,
            ...(colonna !== NESSUNA_COLONNA ? { column: colonna } : {}),
            ...(valori.trim() ? { values: valori.trim() } : {}),
          },
        },
      })
      if (error) throw error
      return data
    },
    enabled: !!folder,
  })

  const candidati = data?.candidates ?? []

  // «Non suggerirmelo più». Si registra sul server, non nella pagina: questo
  // elenco si ricalcola a ogni apertura, e una decisione tenuta nel browser
  // sarebbe dimenticata al primo ricaricamento.
  async function rifiuta(c: Candidato) {
    if (!folder) return
    const { error } = await api.POST('/api/kolibre/interventions/books-to-mark-read/reject', {
      body: { book_id: c.id },
    })
    if (error) {
      toast.error(t('interventions.readBooks.rejectFailed'))
      return
    }
    // Il modo di disfare NON sta in questo messaggio: un messaggio svanisce, e
    // un «no» dato per sbaglio diventerebbe definitivo appena si guarda
    // altrove. Sta in una riga sotto l'elenco, che resta — vedi `nascosti`
    // più sotto.
    toast.success(t('interventions.readBooks.rejected', { title: c.title }))
    setNascosti((prima) => [...prima.filter((x) => x.id !== c.id), c])
    void queryClient.invalidateQueries({ queryKey: ['interventi-letti'] })
  }

  // Quelli nascosti in QUESTA sessione, per poterli rimettere. Non si leggono
  // dal server di proposito: l'elenco completo dei rifiutati è una cosa
  // diversa — una pagina di cose decise, che non c'è ancora — e mescolare le
  // due vorrebbe dire mostrare qui anche un «no» di tre mesi fa, che non è
  // quello che serve subito dopo aver cliccato.
  const [nascosti, setNascosti] = useState<Candidato[]>([])

  async function riprendi(c: Candidato) {
    if (!folder) return
    await api.POST('/api/kolibre/interventions/books-to-mark-read/unreject', {
      body: { book_id: c.id },
    })
    setNascosti((prima) => prima.filter((x) => x.id !== c.id))
    void queryClient.invalidateQueries({ queryKey: ['interventi-letti'] })
  }

  function commuta(id: number) {
    setScelti((s) => {
      const n = new Set(s)
      if (n.has(id)) n.delete(id)
      else n.add(id)
      return n
    })
  }

  async function confermaScelti() {
    if (!folder || scelti.size === 0) return
    setSalvando(true)
    setEsito(null)
    try {
      const quanti = scelti.size
      await bulkUpdateBooksMetadata([...scelti], { fields: { [READ_FLAG_FIELD]: true } })
      setScelti(new Set())
      setEsito(t('interventions.readBooks.markedAsRead', { count: quanti, n: quanti }))
      queryClient.invalidateQueries({ queryKey: ['interventi-letti'] })
      queryClient.invalidateQueries({ queryKey: ['books', folder] })
      queryClient.invalidateQueries({ queryKey: ['books-page', folder] })
    } catch {
      setEsito(t('interventions.readBooks.markFailed'))
    }
    setSalvando(false)
  }

  // Vale per la pagina intera: prima guardava solo i libri da spuntare, e
  // con note e doppioni in attesa diceva comunque "niente in sospeso".
  const nienteDaFare =
    !isLoading &&
    candidati.length === 0 &&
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
                <li key={b.folder_name}>
                  <span className="font-mono">{b.folder_name}</span>
                  {b.name && b.name !== b.folder_name && <span className="text-muted-foreground"> · {b.name}</span>}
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

      {/* La qualità sta fra i doppioni e i libri letti perché è la stessa
          domanda dei doppioni — quale file è fatto meglio — vista su tutta
          la biblioteca invece che su un gruppo di copie. */}
      <SezionePieghevole
        titolo={t('interventions.qualita.sectionTitle')}
        icona={Gauge}
        quante={quantiDaGuardare}
        descrizione={t('interventions.qualita.sectionDescription')}
      >
        <QualitaPanel libraryFolder={folder} />
      </SezionePieghevole>

      <SezionePieghevole
        titolo={t('interventions.readBooks.sectionTitle')}
        icona={BookCheck}
        quante={candidati.length}
        descrizione={t('interventions.readBooks.sectionDescription')}
      >
        <p className="mb-3 text-[12.5px] text-muted-foreground">
          {t('interventions.readBooks.explainIntro')}
          <em> {t('interventions.readBooks.explainEmphasis')}</em>
          {t('interventions.readBooks.explainOutro')}
        </p>

        {colonneUtili.length > 0 && (
          <div className="mb-3 flex flex-wrap items-center gap-2 rounded-md bg-muted/40 p-2.5">
            <span className="text-[12px] text-muted-foreground">{t('interventions.readBooks.deduceFromColumn')}</span>
            <Select value={colonna} onValueChange={(v) => { setColonna(v); setScelti(new Set()) }}>
              <SelectTrigger className="h-7 w-[240px] text-[12px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={NESSUNA_COLONNA}>{t('interventions.readBooks.noColumnOption')}</SelectItem>
                {colonneUtili.map((c) => (
                  <SelectItem key={c.label} value={c.label}>
                    {c.name} (#{c.label})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {colonna !== NESSUNA_COLONNA && (
              <input
                value={valori}
                onChange={(e) => setValori(e.target.value)}
                placeholder={t('interventions.readBooks.valuesPlaceholder')}
                className="h-7 min-w-[280px] flex-1 rounded-md border border-border bg-background px-2 text-[12px] outline-none focus:border-primary"
              />
            )}
          </div>
        )}

        {isLoading && <p className="text-[13px] text-muted-foreground">{t('common.loading')}</p>}

        {nienteDaFare && (
          <p className="text-[13px] text-muted-foreground">
            {t('interventions.readBooks.noneToConfirm')}
            {data?.already_marked
              ? ` ${t('interventions.readBooks.alreadyMarkedSuffix', { count: data.already_marked, n: data.already_marked })}`
              : '.'}
          </p>
        )}

        {candidati.length > 0 && (
          <>
            <div className="mb-2.5 flex flex-wrap items-center gap-2">
              <Button
                size="sm"
                onClick={() => void confermaScelti()}
                disabled={scelti.size === 0 || salvando}
              >
                {salvando ? <Loader2 className="size-3.5 animate-spin" /> : <BookCheck className="size-3.5" />}
                {t('interventions.readBooks.markAsReadButton', { n: scelti.size })}
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setScelti(new Set(candidati.map((c) => c.id)))}
              >
                {t('interventions.readBooks.selectAllButton', { n: candidati.length })}
              </Button>
              {scelti.size > 0 && (
                <Button variant="ghost" size="sm" onClick={() => setScelti(new Set())}>
                  {t('interventions.readBooks.deselectButton')}
                </Button>
              )}
            </div>

            <div className="flex max-h-[520px] flex-col gap-1 overflow-y-auto">
              {candidati.map((c) => (
                <div
                  key={c.id}
                  className="group flex items-start gap-2.5 rounded-md px-2 py-1.5 text-[13px] hover:bg-accent"
                >
                  <label className="flex min-w-0 flex-1 cursor-pointer items-start gap-2.5">
                    <input
                      type="checkbox"
                      checked={scelti.has(c.id)}
                      onChange={() => commuta(c.id)}
                      className="mt-1 shrink-0"
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium">{c.title}</span>
                      <span className="block truncate text-[12px] text-muted-foreground">
                        {c.author} · {c.reasons.map((r) => descriviMotivo(r, t)).join(' · ')}
                      </span>
                    </span>
                  </label>
                  {/* «Non suggerirmelo più»: senza, un suggerimento che non si
                      vuole resta lì per sempre, perché questo elenco si
                      ricalcola a ogni apertura e non ricorda niente. Non spunta
                      il libro come letto — sarebbe falso — lo toglie solo dai
                      suggerimenti. Fuori dalla <label>, o il clic finirebbe
                      sulla casella di spunta. */}
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    className="shrink-0 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                    title={t('interventions.readBooks.rejectTitle')}
                    aria-label={t('interventions.readBooks.rejectTitle')}
                    onClick={() => void rifiuta(c)}
                  >
                    <EyeOff className="size-3.5" />
                  </Button>
                </div>
              ))}
            </div>
          </>
        )}

        {nascosti.length > 0 && (
          <div className="mt-2.5 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-border pt-2.5 text-[12px] text-muted-foreground">
            <span>{t('interventions.readBooks.hiddenCount', { n: nascosti.length })}</span>
            {nascosti.map((c) => (
              <Button key={c.id} variant="ghost" size="sm" className="h-6 px-1.5 text-[12px]"
                onClick={() => void riprendi(c)}>
                {t('interventions.readBooks.bringBack', { title: c.title })}
              </Button>
            ))}
          </div>
        )}

        {esito && <p className="mt-2.5 text-[12.5px] text-muted-foreground">{esito}</p>}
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
