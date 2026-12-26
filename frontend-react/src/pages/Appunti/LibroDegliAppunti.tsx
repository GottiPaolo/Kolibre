// Un libro, e tutte le sue evidenziazioni una per una.
//
// **Cosa risponde questa pagina.** La tabella dice *come sta* un libro; qui
// si vede *perché*: quale nota non è mai arrivata nel vault, quale hai
// togliato a mano, quale è cambiata in Kolibre e sta per essere riportata,
// quale è in conflitto. È la vista «vedere le note una per una» che è stata
// scelta fra le tre azioni.
//
// Le note stanno **in ordine di pagina**, non di urgenza: qui il contesto è
// il libro, non l'elenco delle cose da fare, e una nota la si cerca per dove
// stava nel libro.
import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowUpRight, ChevronDown, ChevronRight, EyeOff, RefreshCw, Search } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { toast } from '@/lib/toast'
import { useLingua } from '@/lib/i18n'
import { useSetPageHeader } from '@/lib/pageHeaderContext'
import { ListError } from '@/components/ListError'
import {
  CHIAVE_APPUNTI,
  cambiaIlBlocco,
  chiediIlRifacimento,
  decidiIlConflitto,
  fetchLibroDegliAppunti,
  type NotaNegliAppunti,
  type SceltaDelConflitto,
} from '@/lib/appuntiActions'
import { foldAccents } from '@/lib/foldAccents'
import { STATI_DI_UNA_NOTA, type StatoDiUnaNota } from '@/lib/appuntiActions'
import { COLORE_DELLO_STATO, COLORE_DI_UNA_NOTA } from './coloriDegliStati'
import { ConflittoDaDecidere } from './ConflittoDaDecidere'
import { ConfrontoDeiDueTesti } from './ConfrontoDeiDueTesti'
import { ConfermaIlRifacimento } from './ConfermaIlRifacimento'
import { idDallIndirizzo } from '@/lib/indirizzi'
import { IndirizzoSbagliato } from '@/pages/IndirizzoSbagliato'

export function LibroDegliAppunti() {
  const { t } = useLingua()
  const [params] = useSearchParams()
  const queryClient = useQueryClient()

  // `?id=` e' `books.id` (Kolibre 2.0): basta lui.
  const bookId = idDallIndirizzo(params.get('id'))

  const [cerca, setCerca] = useState('')
  const [chiedeIlRifacimento, setChiedeIlRifacimento] = useState(false)
  const [statiScelti, setStatiScelti] = useState<Set<StatoDiUnaNota>>(new Set())

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['appunti', 'libro', bookId],
    queryFn: () => fetchLibroDegliAppunti(bookId as number),
    enabled: bookId !== null,
  })

  // La ricerca guarda il brano, la tua nota del lettore e il capitolo, e
  // ignora accenti e maiuscole come quella della Libreria: in un libro di
  // duecento note, ritrovarne una vuol dire ricordarsi una parola.
  const noteMostrate = useMemo(() => {
    const righe = data?.highlights ?? []
    const ago = foldAccents(cerca.trim())
    return righe.filter((n) => {
      if (statiScelti.size > 0 && !statiScelti.has(n.status as StatoDiUnaNota)) return false
      if (!ago) return true
      const dove = `${n.text ?? ''} ${n.note ?? ''} ${n.chapter ?? ''}`
      return foldAccents(dove).includes(ago)
    })
  }, [data, cerca, statiScelti])

  // Vedi BookDetailPage: con un indirizzo sbagliato il titolo e' quello della pagina «non esiste».
  useSetPageHeader(bookId === null ? t('notFound.header') : (data?.book.title || t('appunti.pageTitle')))

  const decidi = useMutation({
    mutationFn: async (azione: () => Promise<void>) => azione(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['appunti', 'libro'] })
      queryClient.invalidateQueries({ queryKey: CHIAVE_APPUNTI })
    },
    onError: (err: unknown) => toast.error(t('appunti.errore.decisione', { message: messaggio(err) })),
  })

  if (bookId === null) return <IndirizzoSbagliato />
  if (isError) return <ListError what={t('appunti.pageTitle').toLowerCase()} onRetry={() => refetch()} />
  if (isLoading || !data) return <div className="p-4 text-[13px] text-muted-foreground">{t('nav.loading')}</div>

  const { book: libro, highlights: note } = data
  const accoppiato = libro.book_id != null

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button asChild size="sm" variant="ghost">
          <Link to="/appunti">
            <ArrowLeft className="size-3.5" />
            {t('appunti.libro.torna')}
          </Link>
        </Button>
        <Badge variant="outline" className={COLORE_DELLO_STATO[libro.status] ?? ''}>
          {t(`appunti.stato.${libro.status}`)}
        </Badge>
        <span className="text-[12px] text-muted-foreground">
          {t('appunti.riga.conti', { nel_vault: libro.in_vault, totali: libro.highlights_total })}
        </span>
        {accoppiato && (
          <div className="ml-auto flex items-center gap-1">
            <Button size="sm" variant="ghost" disabled={decidi.isPending}
              onClick={() => {
                if (!libro.rebuild_requested) { setChiedeIlRifacimento(true); return }
                decidi.mutate(() =>
                  chiediIlRifacimento({
                    book_id: libro.book_id as number,
                    titolo: libro.title,
                    annulla: true,
                  })
                )
              }}>
              <RefreshCw className={'size-3.5 ' + (libro.rebuild_requested ? 'text-primary' : '')} />
              {libro.rebuild_requested ? t('appunti.azione.annullaRifacimento') : t('appunti.azione.rifallo')}
            </Button>
            <Button size="sm" variant="ghost" disabled={decidi.isPending}
              onClick={() =>
                decidi.mutate(() =>
                  cambiaIlBlocco({
                    book_id: libro.book_id as number,
                    titolo: libro.title,
                    bloccato: libro.status !== 'locked',
                  })
                )
              }>
              <EyeOff className={'size-3.5 ' + (libro.status === 'locked' ? 'text-primary' : '')} />
              {libro.status === 'locked' ? t('appunti.azione.riprendi') : t('appunti.azione.nonMandarlo')}
            </Button>
          </div>
        )}
      </div>

      {libro.path ? (
        <div className="text-[12px] text-muted-foreground">
          {t('appunti.riga.file')} <code className="rounded bg-muted px-1 py-0.5">{libro.path}</code>
        </div>
      ) : (
        <div className="text-[12px] text-muted-foreground">{t('appunti.riga.nessunFile')}</div>
      )}

      <FiltriDelleNote
        note={note}
        cerca={cerca}
        onCerca={setCerca}
        statiScelti={statiScelti}
        onStato={(stato) =>
          setStatiScelti((v) => {
            const nuovo = new Set(v)
            if (nuovo.has(stato)) nuovo.delete(stato)
            else nuovo.add(stato)
            return nuovo
          })
        }
        mostrate={noteMostrate.length}
      />

      <ConfermaIlRifacimento
        titoloDelLibro={libro.title}
        aperta={chiedeIlRifacimento}
        onChiudi={() => setChiedeIlRifacimento(false)}
        onConferma={() =>
          decidi.mutate(() =>
            chiediIlRifacimento({
              book_id: libro.book_id as number,
              titolo: libro.title,
              annulla: false,
            })
          )
        }
      />

      <div className="flex flex-col gap-1.5">
        {noteMostrate.length === 0 && (
          <p className="rounded-lg border border-border bg-card p-3 text-[13px] text-muted-foreground">
            {t('appunti.libro.nessunaNota')}
          </p>
        )}
        {noteMostrate.map((n) => (
          <RigaDiUnaNota
            key={n.durable_id}
            nota={n}
            inCorso={decidi.isPending}
            onScegli={(scelta) =>
              decidi.mutate(() =>
                decidiIlConflitto(n.highlight_id, scelta)
              )
            }
          />
        ))}
      </div>
    </div>
  )
}

/**
 * La barra della pagina: cerca nel brano, nella tua nota e nel capitolo, e
 * filtra per stato.
 *
 * I filtri mostrano i conteggi, quindi fanno anche da riassunto: con
 * duecento note in un libro, «quante ne ho modificate io» è una domanda che
 * si fa guardando, non contando.
 */
function FiltriDelleNote({
  note,
  cerca,
  onCerca,
  statiScelti,
  onStato,
  mostrate,
}: {
  note: NotaNegliAppunti[]
  cerca: string
  onCerca: (v: string) => void
  statiScelti: Set<StatoDiUnaNota>
  onStato: (s: StatoDiUnaNota) => void
  mostrate: number
}) {
  const { t } = useLingua()
  const perStato = useMemo(() => {
    const conti = new Map<string, number>()
    for (const n of note) conti.set(n.status, (conti.get(n.status) ?? 0) + 1)
    return conti
  }, [note])

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <div className="relative">
        <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <input
          id="appunti-cerca-nota"
          value={cerca}
          onChange={(e) => onCerca(e.target.value)}
          placeholder={t('appunti.libro.cerca')}
          className="h-8 w-60 rounded-md border border-border bg-background pl-7 pr-2 text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-ring"
        />
      </div>
      {STATI_DI_UNA_NOTA.filter((s) => (perStato.get(s) ?? 0) > 0).map((s) => {
        const attivo = statiScelti.has(s)
        return (
          <button
            key={s}
            type="button"
            onClick={() => onStato(s)}
            className={
              'rounded-full border px-2 py-0.5 text-[12px] transition-colors ' +
              (attivo ? COLORE_DI_UNA_NOTA[s] : 'border-border text-muted-foreground hover:text-foreground')
            }
          >
            {t(`appunti.nota.${s}`)} <span className="opacity-70">{perStato.get(s)}</span>
          </button>
        )
      })}
      <span className="ml-auto text-[12px] text-muted-foreground">
        {t('appunti.tabella.conto', { mostrati: mostrate, totali: note.length })}
      </span>
    </div>
  )
}

function RigaDiUnaNota({
  nota,
  inCorso,
  onScegli,
}: {
  nota: NotaNegliAppunti
  inCorso: boolean
  onScegli: (scelta: SceltaDelConflitto | null) => void
}) {
  const { t } = useLingua()
  const [apertoIlConfronto, setApertoIlConfronto] = useState(false)

  // **Due versioni da confrontare ci sono solo quando il vault ne ha una
  // sua.** Il plugin manda il testo del file solo dove diverge da quello
  // che Kolibre ci aveva scritto, quindi `nel_vault` c'è esattamente per le
  // note che hai toccato tu — e sono quelle per cui un confronto vuol dire
  // qualcosa. Per una nota «cambiata in Kolibre» il vault ha ancora il
  // brano vecchio, ma quel testo il server non ce l'ha: ha solo la sua
  // impronta, e un'impronta non si legge.
  const haDueVersioni = !!nota.vault_text && nota.status !== 'conflict'

  return (
    <div className="rounded-lg border border-border bg-card p-2.5">
      <div className="mb-1.5 flex flex-wrap items-center gap-2 text-[12px] text-muted-foreground">
        {nota.page != null && <span className="tabular-nums">{t('appunti.nota.pagina', { page: nota.page })}</span>}
        {nota.chapter && (
          <span className="truncate" title={nota.chapter}>
            {nota.chapter}
          </span>
        )}
        <Badge variant="outline" className={COLORE_DI_UNA_NOTA[nota.status] ?? ''}>
          {t(`appunti.nota.${nota.status}`)}
        </Badge>
        {haDueVersioni && (
          <button
            type="button"
            onClick={() => setApertoIlConfronto((v) => !v)}
            className="inline-flex items-center gap-1 underline-offset-2 hover:text-foreground hover:underline"
          >
            {apertoIlConfronto ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
            {apertoIlConfronto ? t('appunti.confronto.chiudi') : t('appunti.confronto.apri')}
          </button>
        )}
        {nota.link && (
          <a
            href={nota.link}
            className="ml-auto inline-flex items-center gap-1 underline-offset-2 hover:text-foreground hover:underline"
          >
            {t('appunti.conflitto.apriInKolibre')}
            <ArrowUpRight className="size-3.5" />
          </a>
        )}
      </div>

      {/* Un conflitto si guarda affiancato e si decide qui; tutti gli altri
          stati hanno una versione sola da mostrare, e mostrarne due uguali
          sarebbe rumore. */}
      {nota.status === 'conflict' ? (
        <ConflittoDaDecidere
          conflitto={{
            durable_id: nota.durable_id,
            highlight_id: nota.highlight_id,
            vault_text: nota.vault_text,
            server_text: nota.text,
            link: null,
            vault_hash: null,
            base_hash: null,
            choice: nota.choice,
          }}
          inCorso={inCorso}
          onScegli={onScegli}
        />
      ) : apertoIlConfronto ? (
        <ConfrontoDeiDueTesti inKolibre={nota.text} nelVault={nota.vault_text} />
      ) : (
        <blockquote className="whitespace-pre-wrap border-l-2 border-border pl-2 text-[13px] leading-relaxed">
          {nota.text}
        </blockquote>
      )}

      {nota.note && (
        <p className="mt-1.5 text-[12.5px]">
          <span className="text-muted-foreground">{t('appunti.nota.tuaNota')} </span>
          {nota.note}
        </p>
      )}
    </div>
  )
}

function messaggio(err: unknown): string {
  if (err && typeof err === 'object' && 'detail' in err) return String((err as { detail: unknown }).detail)
  return err instanceof Error ? err.message : String(err)
}
