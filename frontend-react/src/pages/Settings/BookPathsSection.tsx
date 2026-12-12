import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { FolderTree, Loader2, Search } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { LavoroInCoda } from '@/components/LavoroInCoda'
import { avviaUnLavoro } from '@/lib/avviaUnLavoro'
import type { Job } from '@/lib/jobQueries'
import { risultatoDelLavoro } from '@/lib/lavoriInCoda'
import {
  SettingsFeedback,
  SettingsHint,
  SettingsRow,
  SettingsSection,
} from '@/components/settings/SettingsPrimitives'
import {
  analyzeBookPaths,
  repairBookPaths,
  type EsitoAnalisiPercorsi,
  type LibroFuoriPosto,
} from '@/lib/libraryToolsActions'
import { errorDetail } from '@/lib/librarySettingsActions'
import { useLibraries } from '@/lib/queries'
import { useLingua } from '@/lib/i18n'

// Quanti esempi mostrare in tutto. Servono a far capire cosa sta per
// succedere ai file, non a elencare la biblioteca.
const ESEMPI = 8

interface PerBiblioteca {
  folder: string
  nome: string
  esito: EsitoAnalisiPercorsi
}

/** La riparazione di una biblioteca: un lavoro della coda, e come e' finito. */
interface Riparazione {
  folder: string
  nome: string
  jobId: number
  fine?: { moved: number; failed: number; ok: boolean }
}

// "Cartelle dei libri" — verifica della struttura e migrazione.
//
// Kolibre ora nomina cartelle e file esattamente come Calibre (cartella del
// PRIMO autore, nomi traslitterati e troncati, file "Titolo - Autore"). Le
// biblioteche esistenti pero' portano ancora la vecchia convenzione, e i
// libri a cui si e' cambiato l'autore prima di questo lavoro sono rimasti
// nella cartella del nome vecchio.
//
// A differenza delle altre azioni di questa pagina, guarda TUTTE le
// biblioteche e non quella scelta nel selettore: una migrazione che
// bisogna ricordarsi di lanciare una volta per biblioteca e' una
// migrazione che resta a meta'. Dalla tappa 3 del piano API (gruppo 2)
// guarda quelle che chi usa la pagina puo' modificare (`can_edit`): le
// rotte v1 dei percorsi chiedono quel permesso.
//
// La riparazione e' un lavoro della coda per biblioteca
// (`POST /api/v1/libraries/{slug}/repair-paths`): ognuno ha il suo
// avanzamento e il suo «Ferma»; quando sono finiti tutti, il riepilogo e
// una nuova analisi.
export function BookPathsSection() {
  const { t } = useLingua()
  const queryClient = useQueryClient()
  const { data: tutte = [] } = useLibraries()
  const libraries = tutte.filter((l) => l.can_edit)
  const [riparazioni, setRiparazioni] = useState<Riparazione[]>([])
  const [risultati, setRisultati] = useState<PerBiblioteca[] | null>(null)
  const [fase, setFase] = useState<'ferma' | 'analisi' | 'riparazione'>('ferma')
  const [inCorso, setInCorso] = useState('')
  const [sistemati, setSistemati] = useState(0)
  const [messaggio, setMessaggio] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null)

  const daSistemare = (risultati ?? []).reduce((n, r) => n + r.esito.movable, 0)
  const mancanti = (risultati ?? []).reduce((n, r) => n + r.esito.missing, 0)
  const esempi: { voce: LibroFuoriPosto; biblioteca: string }[] = []
  for (const r of risultati ?? []) {
    for (const voce of r.esito.sample) {
      if (esempi.length < ESEMPI) esempi.push({ voce, biblioteca: r.nome })
    }
  }

  async function analizza() {
    setFase('analisi')
    setMessaggio(null)
    setRisultati(null)
    setSistemati(0)
    const trovati: PerBiblioteca[] = []
    try {
      for (const lib of libraries) {
        setInCorso(lib.name)
        trovati.push({ folder: lib.slug, nome: lib.name, esito: await analyzeBookPaths(lib.slug) })
      }
      setRisultati(trovati)
    } catch (err) {
      setMessaggio({ kind: 'error', text: errorDetail(err, t('settings.bookPaths.error.check')) })
    } finally {
      setInCorso('')
      setFase('ferma')
    }
  }

  async function ripara() {
    if (!risultati) return
    setFase('riparazione')
    setMessaggio(null)
    const avviate: Riparazione[] = []
    for (const r of risultati) {
      if (r.esito.movable === 0) continue
      setInCorso(r.nome)
      const jobId = await avviaUnLavoro(() => repairBookPaths(r.folder), t('settings.bookPaths.error.fix'))
      if (jobId != null) avviate.push({ folder: r.folder, nome: r.nome, jobId })
    }
    setInCorso('')
    setRiparazioni(avviate)
    if (avviate.length === 0) setFase('ferma')
  }

  /** Una riparazione e' finita; quando lo sono tutte, il riepilogo. */
  function riparazioneFinita(jobId: number, job: Job) {
    const risultato = risultatoDelLavoro(job)
    const fine = {
      moved: Number(risultato.moved ?? 0) || 0,
      failed: Array.isArray(risultato.failed) ? risultato.failed.length : 0,
      ok: job.status === 'succeeded',
    }
    setRiparazioni((prima) => prima.map((r) => (r.jobId === jobId ? { ...r, fine } : r)))
  }

  useEffect(() => {
    if (riparazioni.length > 0 && riparazioni.every((r) => r.fine)) void tutteFinite(riparazioni)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [riparazioni])

  async function tutteFinite(fatte: Riparazione[]) {
    const fatti = fatte.reduce((n, r) => n + (r.fine?.moved ?? 0), 0)
    const falliti = fatte.reduce((n, r) => n + (r.fine?.failed ?? 0), 0)
    const nonRiuscite = fatte.filter((r) => !r.fine?.ok).length
    for (const r of fatte) await queryClient.invalidateQueries({ queryKey: ['books', r.folder] })
    setSistemati(fatti)
    setRiparazioni([])
    setFase('ferma')
    await analizza()
    setMessaggio({
      kind: falliti > 0 || nonRiuscite > 0 ? 'error' : 'ok',
      text:
        falliti > 0
          ? t('settings.bookPaths.result.partial', { fixed: fatti, failed: falliti })
          : nonRiuscite > 0
            ? t('settings.bookPaths.error.fix')
            : fatti > 0
              ? t('settings.bookPaths.result.done', { fixed: fatti })
              : t('settings.bookPaths.result.none'),
    })
  }

  return (
    <SettingsSection label={t('settings.bookPaths.label')}>
      <SettingsRow
        name={t('settings.bookPaths.verifyStructure.name')}
        description={t('settings.bookPaths.verifyStructure.description')}
        last={!risultati}
      >
        <Button variant="outline" size="sm" disabled={fase !== 'ferma' || libraries.length === 0} onClick={() => void analizza()}>
          {fase === 'analisi' ? <Loader2 className="size-3.5 animate-spin" /> : <Search className="size-3.5" />}
          {fase === 'analisi' ? t('settings.bookPaths.checking', { name: inCorso }) : t('settings.bookPaths.check')}
        </Button>
      </SettingsRow>

      {risultati && daSistemare === 0 && mancanti === 0 && (
        <SettingsFeedback kind="ok">
          {libraries.length > 1
            ? t('settings.bookPaths.allLibrariesOk', { count: libraries.length })
            : t('settings.bookPaths.allBooksOk')}
        </SettingsFeedback>
      )}

      {risultati && daSistemare > 0 && (
        <SettingsRow
          name={t('settings.bookPaths.toFix.title', { n: daSistemare })}
          description={t('settings.bookPaths.toFix.description')}
          last={mancanti === 0}
        >
          <Button size="sm" disabled={fase !== 'ferma'} onClick={() => void ripara()}>
            {fase === 'riparazione' ? <Loader2 className="size-3.5 animate-spin" /> : <FolderTree className="size-3.5" />}
            {fase === 'riparazione'
              ? t('settings.bookPaths.fixingProgress', { name: inCorso, count: sistemati })
              : t('settings.bookPaths.fixButton', { n: daSistemare })}
          </Button>
        </SettingsRow>
      )}

      {riparazioni.length > 0 && (
        <div className="flex flex-col gap-1.5 pt-3">
          {riparazioni.map((r) => (
            <LavoroInCoda
              key={r.jobId}
              jobId={r.jobId}
              label={t('settings.bookPaths.jobLabel', { name: r.nome })}
              onDone={(job) => riparazioneFinita(r.jobId, job)}
            />
          ))}
        </div>
      )}

      {/* Il dettaglio per biblioteca solo quando ce n'è più d'una e c'è
          qualcosa da dire: con una sola, il totale qui sopra basta. */}
      {risultati && libraries.length > 1 && daSistemare > 0 && (
        <div className="flex flex-col gap-0.5 pt-3.5 text-[12px]">
          {risultati.map((r) => (
            <div key={r.folder} className="flex justify-between gap-3">
              <span className={r.esito.movable > 0 ? '' : 'text-muted-foreground'}>{r.nome}</span>
              <span className="text-muted-foreground">
                {r.esito.movable > 0
                  ? t('settings.bookPaths.perLibrary.toFix', { n: r.esito.movable })
                  : t('settings.bookPaths.perLibrary.ok')}
              </span>
            </div>
          ))}
        </div>
      )}

      {esempi.length > 0 && (
        <div className="flex flex-col gap-1 pt-3.5">
          {esempi.map(({ voce, biblioteca }) => (
            <div key={`${biblioteca}-${voce.book_id}`} className="rounded-md border border-[var(--border-soft)] px-2.5 py-1.5 text-[12px]">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="font-medium">{voce.title}</span>
                <span className="text-[11px] text-muted-foreground">{voce.reason}</span>
              </div>
              {/* Il percorso vecchio e quello nuovo uno sopra l'altro: è la
                  sola cosa che dice davvero cosa sta per succedere ai file. */}
              <div className="mt-0.5 font-mono text-[11px] break-all text-muted-foreground">
                {voce.path}
                {voce.new_path !== voce.path && (
                  <>
                    <br />→ {voce.new_path}
                  </>
                )}
              </div>
              {voce.rename_files && (
                <div className="mt-0.5 text-[11px] text-muted-foreground">
                  {t('settings.bookPaths.example.alsoRenames', {
                    title: voce.title,
                    author: voce.author.split('&')[0].trim(),
                  })}
                </div>
              )}
            </div>
          ))}
          {daSistemare > esempi.length && (
            <p className="text-[11.5px] text-muted-foreground">
              {t('settings.bookPaths.example.andMore', { n: daSistemare - esempi.length })}
            </p>
          )}
        </div>
      )}

      {risultati && mancanti > 0 && (
        <SettingsFeedback kind="error">{t('settings.bookPaths.missing', { n: mancanti })}</SettingsFeedback>
      )}

      {messaggio && <SettingsFeedback kind={messaggio.kind}>{messaggio.text}</SettingsFeedback>}

      <SettingsHint>
        {t('settings.bookPaths.hint.before')}
        <em>{t('settings.bookPaths.hint.emphasis')}</em>
        {t('settings.bookPaths.hint.after')}
      </SettingsHint>
    </SettingsSection>
  )
}
