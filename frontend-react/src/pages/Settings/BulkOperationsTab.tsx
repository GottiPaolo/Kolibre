import { useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Hash, Loader2, RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { LibraryPickerButton } from '@/components/LibraryPickerButton'
import { LavoroInCoda } from '@/components/LavoroInCoda'
import { avviaUnLavoro } from '@/lib/avviaUnLavoro'
import {
  SettingsFeedback,
  SettingsRow,
  SettingsSection,
} from '@/components/settings/SettingsPrimitives'
import { useLibraries } from '@/lib/queries'
import { rescanLibrary, recomputeLibraryHashes } from '@/lib/libraryToolsActions'
import { recomputeLibraryPageCounts } from '@/lib/librarySettingsActions'
import { useLavoriAttiviDellaBiblioteca, type Job } from '@/lib/jobQueries'
import { risultatoDelLavoro } from '@/lib/lavoriInCoda'
import { BookPathsSection } from './BookPathsSection'
import { useLingua } from '@/lib/i18n'
import {
  comandoOccupato,
  conIlLavoro,
  lavoriDelComando,
  lavoroDi,
  senzaIlLavoro,
  type Comando,
  type LavoriDeiComandi,
  type LavoroDelComando,
} from '@/lib/lavoriDeiComandi'

// "Operazioni di massa" — azioni che toccano molti libri insieme.
//
// Stava nella pagina Importa come seconda tab accanto allo staging dei file
// nuovi: due lavori diversi nello stesso posto, che non c'entrano fra loro.
// Qui sta con le altre azioni sulla libreria. Rispetto alla vecchia ToolsTab
// arriva anche il ricalcolo delle pagine stimate, che prima viveva dentro
// Impostazioni ▸ Librerie mescolato alle IMPOSTAZIONI di conteggio: là resta
// la configurazione (come contare), qui l'azione (ricontale adesso, per
// un'intera libreria).
//
// **Dalla tappa 3 del piano API (gruppo 2)** i tre comandi non aspettano
// piu' la fine: il server mette in coda un lavoro e risponde subito. Sotto
// il comando compare il lavoro (components/LavoroInCoda.tsx), con quanti su
// quanti e «Ferma»; alla fine il messaggio di sempre, letto dal risultato
// del lavoro. Un lavoro uguale gia' in corso per la stessa biblioteca non si
// raddoppia: si dice, e se ne mostra l'avanzamento.
//
// **Per biblioteca e per comando** (ROADMAP 7.14, 21/12/2026): un lavoro in
// corso spegne il suo pulsante solo per la sua biblioteca. Le regole stanno
// in lib/lavoriDeiComandi.ts.

/** Il kind del lavoro in coda di ogni comando (services/library_maintenance.py). */
const KIND_DEL_COMANDO: Record<Comando, string> = {
  rescan: 'library.rescan',
  hashes: 'library.recompute_fingerprints',
  pages: 'library.recompute_pages',
}

export function BulkOperationsTab() {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data: libraries = [] } = useLibraries()

  const [libraryId, setLibraryId] = useState<number | null>(null)
  const library = useMemo(
    () => libraries.find((l) => l.id === libraryId) ?? libraries[0],
    [libraries, libraryId]
  )

  const [starting, setStarting] = useState<Comando | null>(null)
  const [lavori, setLavori] = useState<LavoriDeiComandi>({})
  const [message, setMessage] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null)

  // Tornando sulla pagina, i lavori ancora in corso sulla biblioteca scelta
  // (avviati prima, o da un'altra scheda) ricompaiono sotto il loro comando.
  // `chiusi`: i lavori gia' finiti qui, che l'elenco (riletto ogni cinque
  // secondi) puo' ancora dare per attivi per un giro: non tornano.
  const { data: attivi = [] } = useLavoriAttiviDellaBiblioteca(library?.slug)
  const chiusi = useRef(new Set<number>())
  useEffect(() => {
    if (!library || attivi.length === 0) return
    setLavori((l) => {
      let nuovi = l
      for (const kind of Object.keys(KIND_DEL_COMANDO) as Comando[]) {
        if (lavoroDi(nuovi, library.slug, kind)) continue
        const job = attivi.find((j) => j.kind === KIND_DEL_COMANDO[kind] && !chiusi.current.has(j.id))
        if (!job) continue
        nuovi = conIlLavoro(nuovi, { jobId: job.id, slug: library.slug, name: library.name, kind })
      }
      return nuovi
    })
  }, [attivi, library])

  async function run(kind: Comando, action: (slug: string) => Promise<number>, fallbackError: string) {
    if (!library) return
    setStarting(kind)
    setMessage(null)
    const { slug, name } = library
    const jobId = await avviaUnLavoro(() => action(slug), fallbackError)
    setStarting(null)
    if (jobId != null) setLavori((l) => conIlLavoro(l, { jobId, slug, name, kind }))
  }

  /** Il lavoro di un comando e' finito: il messaggio di sempre, dal risultato. */
  async function finito(kind: Comando, lavoro: LavoroDelComando, job: Job) {
    chiusi.current.add(lavoro.jobId)
    setLavori((l) => senzaIlLavoro(l, lavoro))
    if (job.status === 'cancelled') {
      setMessage({ kind: 'ok', text: t('settings.bulkOperations.stopped') })
      return
    }
    if (job.status !== 'succeeded') {
      const fallback = {
        rescan: t('settings.bulkOperations.rescan.error'),
        hashes: t('settings.bulkOperations.hashes.error'),
        pages: t('settings.bulkOperations.pages.error'),
      }[kind]
      setMessage({ kind: 'error', text: job.error_message || fallback })
      return
    }
    const risultato = risultatoDelLavoro(job)
    const n = Number(risultato.imported ?? risultato.updated ?? 0) || 0
    if (kind !== 'hashes') {
      await queryClient.invalidateQueries({ queryKey: ['books', lavoro.slug] })
      await queryClient.invalidateQueries({ queryKey: ['libraries'] })
    }
    setMessage({
      kind: 'ok',
      text:
        kind === 'rescan'
          ? n > 0
            ? t('settings.bulkOperations.rescan.success', { count: n, n })
            : t('settings.bulkOperations.rescan.none')
          : kind === 'hashes'
            ? t('settings.bulkOperations.hashes.success', { count: n, n })
            : t('settings.bulkOperations.pages.success', { n }),
    })
  }

  function avanzamento(kind: Comando, label: string) {
    const delComando = lavoriDelComando(lavori, kind)
    if (delComando.length === 0) return null
    return (
      <div className="flex flex-col gap-2 pb-3">
        {delComando.map((lavoro) => (
          <LavoroInCoda
            key={lavoro.jobId}
            jobId={lavoro.jobId}
            label={`${label} — ${lavoro.name}`}
            onDone={(job) => void finito(kind, lavoro, job)}
          />
        ))}
      </div>
    )
  }

  const handleRescan = () => run('rescan', rescanLibrary, t('settings.bulkOperations.rescan.error'))
  const handleHashes = () => run('hashes', recomputeLibraryHashes, t('settings.bulkOperations.hashes.error'))
  const handlePages = () => run('pages', recomputeLibraryPageCounts, t('settings.bulkOperations.pages.error'))
  const occupato = (kind: Comando) => comandoOccupato(lavori, library?.slug, kind, starting !== null)

  return (
    <>
      {/* Riordinata il 28/09/2026 perché l'ordine risultasse intuitivo.
          Prima era un elenco unico chiamato "Manutenzione libreria" dove
          quattro azioni molto diverse stavano in fila: cosa facesse ciascuna
          si capiva solo leggendole tutte. Ora sono raggruppate per la
          DOMANDA a cui rispondono —
          "manca qualcosa?", "i conti tornano?", "i file sono al loro
          posto?" — che è il modo in cui ci si arriva davvero, partendo da un
          sintomo e non dal nome dell'operazione.

          Quello che NON sta qui sta in Interventi, ed è la regola fissata
          il 23/09: là ciò che aspetta una decisione, qui i ricalcoli — cose
          che si possono rifare all'infinito senza che nessuno debba
          scegliere niente. */}
      <SettingsSection label={t('settings.bulkOperations.scope.label')}>
        <SettingsRow
          name={t('settings.bulkOperations.scope.library')}
          description={t('settings.bulkOperations.scope.description')}
          last
        >
          <LibraryPickerButton libraries={libraries} value={library} onChange={setLibraryId} />
        </SettingsRow>
      </SettingsSection>

      <SettingsSection
        label={t('settings.bulkOperations.missing.label')}
        description={t('settings.bulkOperations.missing.description')}
      >
        <SettingsRow
          name={t('settings.bulkOperations.rescan.name')}
          description={t('settings.bulkOperations.rescan.description')}
          last
        >
          <Button variant="outline" size="sm" disabled={occupato('rescan')} onClick={() => void handleRescan()}>
            {starting === 'rescan' ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />}
            {t('settings.bulkOperations.rescan.button')}
          </Button>
        </SettingsRow>
        {avanzamento('rescan', t('settings.bulkOperations.rescan.name'))}
      </SettingsSection>

      <SettingsSection
        label={t('settings.bulkOperations.mismatch.label')}
        description={t('settings.bulkOperations.mismatch.description')}
      >
        <SettingsRow
          name={t('settings.bulkOperations.hashes.name')}
          description={t('settings.bulkOperations.hashes.description')}
        >
          <Button variant="outline" size="sm" disabled={occupato('hashes')} onClick={() => void handleHashes()}>
            {starting === 'hashes' ? <Loader2 className="size-3.5 animate-spin" /> : <Hash className="size-3.5" />}
            {t('settings.bulkOperations.recalculate')}
          </Button>
        </SettingsRow>
        {avanzamento('hashes', t('settings.bulkOperations.hashes.name'))}

        <SettingsRow
          name={t('settings.bulkOperations.pages.name')}
          description={t('settings.bulkOperations.pages.description')}
          last
        >
          <Button variant="outline" size="sm" disabled={occupato('pages')} onClick={() => void handlePages()}>
            {starting === 'pages' ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />}
            {t('settings.bulkOperations.recalculate')}
          </Button>
        </SettingsRow>
        {avanzamento('pages', t('settings.bulkOperations.pages.name'))}

        {message && <SettingsFeedback kind={message.kind}>{message.text}</SettingsFeedback>}
      </SettingsSection>

      <BookPathsSection />

      {/* La ricerca duplicati stava qui e se n'e' andata il 27/09/2026: da
          quando esiste il motore vero (affinita' sui metadati, poi hash, poi
          qualita') vive nella pagina Interventi, dove si possono anche
          confrontare i due file e decidere. Questa era la versione vecchia —
          confronto testuale, nessuna azione possibile — e tenerne due voleva
          dire far scegliere all'utente fra una buona e una peggiore. */}
    </>
  )
}
