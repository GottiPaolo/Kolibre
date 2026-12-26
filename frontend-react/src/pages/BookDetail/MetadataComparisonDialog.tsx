// Un candidato aperto: i valori di adesso accanto a quelli trovati, da
// scegliere campo per campo, e la griglia delle copertine (piano dei
// metadati, tappa M5, D8, D9, D15).
//
// **Campo per campo.** Ogni riga ha il valore di adesso, quello trovato e
// la sua fonte. Sono gia' spuntati solo i campi che il candidato ha e il
// libro no: un campo pieno non si sovrascrive senza chiedere (D9 (c)), lo
// si spunta a mano (lib/sceltaDeiMetadati.ts).
//
// **Le copertine (D15).** La prima casella e' la copertina di adesso, poi
// quelle dei candidati e quelle trovate per l'ISBN, che arrivano man mano;
// ogni casella dice le sue dimensioni e si apre in grande. Nessuna e'
// scelta da sola: la copertina si sceglie sempre a mano.
import { useEffect, useMemo, useState } from 'react'
import { Maximize2 } from 'lucide-react'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { useLingua } from '@/lib/i18n'
import type { MetadataCandidate } from '@/types/library'
import { messaggioErrore } from '@/lib/messaggiErrore'
import type { BersaglioDeiMetadati } from '@/lib/bersagliDeiMetadati'
import {
  CAMPI,
  type Campo,
  campiDelCandidato,
  copertineDaiCandidati,
  corpoDaApplicare,
  fonteDelCampo,
  mostra,
  preselezionati,
} from '@/lib/sceltaDeiMetadati'
import { MetadataWizardBar, type MetadataWizardControls } from './MetadataWizardBar'
import { ImmagineAutenticata } from '@/components/ImmagineAutenticata'
import { CasellaCopertinaNelFile } from '@/components/CasellaCopertinaNelFile'
import { copertinaNelFileNelCorpo, useCopertinaNelFile } from '@/lib/copertinaNelFile'

interface MetadataComparisonDialogProps {
  bersaglio: BersaglioDeiMetadati
  candidate: MetadataCandidate
  allCandidates: MetadataCandidate[]
  onClose: () => void
  /** `inAttesa`: i campi che aspettano l'importazione (una voce in ingest). */
  onApplied: (inAttesa: string[]) => void
  // Solo dalla procedura guidata per più libri. Lì «Annulla» diventa
  // «Indietro» (torna ai risultati dello stesso libro): uscire dalla
  // procedura è «Interrompi», ed è un'altra cosa.
  wizard?: MetadataWizardControls
}

const ETICHETTE: Record<Campo, string> = {
  title: 'library.field.title',
  subtitle: 'library.metadata.field.subtitle',
  authors: 'library.field.author',
  contributors: 'library.metadata.field.contributors',
  publisher: 'library.field.publisher',
  collection: 'library.metadata.field.collection',
  collection_number: 'library.metadata.field.collectionNumber',
  pub_date: 'library.field.published',
  first_published: 'library.metadata.field.firstPublished',
  language: 'library.field.language',
  original_title: 'library.metadata.field.originalTitle',
  original_language: 'library.metadata.field.originalLanguage',
  identifiers: 'library.field.identifiers',
  description: 'library.field.description',
  tags: 'library.field.tags',
}

const RUOLI = ['trl', 'edt', 'wpr', 'aui', 'aft', 'ann', 'ill']

export function MetadataComparisonDialog({
  bersaglio,
  candidate,
  allCandidates,
  onClose,
  onApplied,
  wizard,
}: MetadataComparisonDialogProps) {
  const { t } = useLingua()
  const [attuali, setAttuali] = useState<Partial<Record<Campo, unknown>> | null>(null)
  const [scelti, setScelti] = useState<Set<Campo>>(new Set())
  const [copertina, setCopertina] = useState<string | null>(null)
  const [perIsbn, setPerIsbn] = useState<{ cover_url: string; source?: string | null }[]>([])
  const copertinaNelFile = useCopertinaNelFile(bersaglio.bookId ?? null)
  const [grande, setGrande] = useState<string | null>(null)
  const [dimensioni, setDimensioni] = useState<Record<string, string>>({})
  const [applying, setApplying] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const ruoli = useMemo(
    () => Object.fromEntries(RUOLI.map((r) => [r, t(`library.metadata.role.${r}`)])),
    [t]
  )

  useEffect(() => {
    let annullato = false
    bersaglio
      .valoriAttuali()
      .then((v) => {
        if (annullato) return
        setAttuali(v)
        setScelti(preselezionati(candidate, v))
      })
      .catch(() => !annullato && setAttuali({}))
    // Le copertine per l'ISBN arrivano quando arrivano: la griglia si
    // riempie man mano.
    bersaglio
      .copertinePerIsbn?.()
      .then((c) => !annullato && setPerIsbn(c))
      .catch(() => undefined)
    return () => {
      annullato = true
    }
    // La chiave e non l'oggetto: il bersaglio si ricrea a ogni disegno di
    // chi apre il dialogo, e con l'oggetto qui la lettura ripartirebbe
    // all'infinito.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bersaglio.chiave, candidate])

  const copertine = useMemo(() => copertineDaiCandidati(allCandidates, perIsbn), [allCandidates, perIsbn])
  const presenti = campiDelCandidato(candidate)

  function inverti(k: Campo) {
    setScelti((s) => {
      const n = new Set(s)
      if (n.has(k)) n.delete(k)
      else n.add(k)
      return n
    })
  }

  async function handleApply() {
    setApplying(true)
    setError(null)
    try {
      const { inAttesa } = await bersaglio.applica({
        ...corpoDaApplicare(candidate, scelti, copertina),
        ...copertinaNelFileNelCorpo(copertinaNelFile, copertina !== null),
      })
      onApplied(inAttesa)
    } catch (err) {
      setError(messaggioErrore(err, t('library.metadata.applyFailed')))
      setApplying(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-4xl">
        <DialogHeader>
          <DialogTitle>{t('library.metadata.compareTitle', { title: bersaglio.titolo })}</DialogTitle>
        </DialogHeader>

        {wizard && <MetadataWizardBar wizard={wizard} />}

        <div className="max-h-[50vh] overflow-auto rounded-md border border-border">
          <table className="w-full text-left text-[12.5px]" data-confronto>
            <thead className="sticky top-0 bg-background text-[11px] text-muted-foreground">
              <tr>
                <th className="w-6" />
                <th className="px-2 py-1.5 font-medium">{t('library.metadata.fieldColumn')}</th>
                <th className="px-2 py-1.5 font-medium">{t('library.metadata.currentValues')}</th>
                <th className="px-2 py-1.5 font-medium">{t('library.metadata.foundColumn')}</th>
              </tr>
            </thead>
            <tbody>
              {CAMPI.filter((k) => presenti.includes(k)).map((k) => (
                <tr key={k} className="border-t border-border align-top" data-campo={k}>
                  <td className="px-2 py-1.5">
                    <input
                      type="checkbox"
                      aria-label={t('library.metadata.takeField', { field: t(ETICHETTE[k]) })}
                      checked={scelti.has(k)}
                      disabled={attuali === null}
                      onChange={() => inverti(k)}
                    />
                  </td>
                  <td className="px-2 py-1.5 text-muted-foreground">{t(ETICHETTE[k])}</td>
                  <td className="max-w-[16rem] px-2 py-1.5">{attuali === null ? '…' : mostra(k, attuali[k], ruoli)}</td>
                  <td className="max-w-[20rem] px-2 py-1.5">
                    <span>{mostra(k, candidate[k as keyof MetadataCandidate], ruoli)}</span>
                    <span className="ml-1.5 rounded border border-border px-1 py-px text-[10px] text-muted-foreground">
                      {fonteDelCampo(candidate, k)}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="space-y-1.5">
          <h4 className="text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">
            {t('library.metadata.coversTitle')}
          </h4>
          <div className="flex gap-2 overflow-x-auto pb-1" data-copertine>
            <Casella
              etichetta={t('library.metadata.currentCover')}
              scelta={copertina === null}
              onScegli={() => setCopertina(null)}
              dimensione={null}
            >
              {bersaglio.copertinaAttuale ? (
                <ImmagineAutenticata src={bersaglio.copertinaAttuale} alt="" className="h-28 w-auto rounded" />
              ) : (
                <span className="flex h-28 w-20 items-center justify-center text-[11px] text-muted-foreground">
                  {t('library.metadata.noneCover')}
                </span>
              )}
            </Casella>
            {copertine.map(({ url, fonte }) => (
              <Casella
                key={url}
                etichetta={fonte}
                scelta={copertina === url}
                onScegli={() => setCopertina(url)}
                onIngrandisci={() => setGrande(url)}
                dimensione={dimensioni[url] ?? null}
              >
                <img
                  src={url}
                  alt=""
                  className="h-28 w-auto rounded"
                  onLoad={(e) => {
                    const i = e.currentTarget
                    setDimensioni((d) => ({ ...d, [url]: `${i.naturalWidth}×${i.naturalHeight}` }))
                  }}
                />
              </Casella>
            ))}
          </div>
          <p className="text-[11px] text-muted-foreground">{t('library.metadata.coverChooseHint')}</p>
          <CasellaCopertinaNelFile stato={copertinaNelFile} copertinaDaApplicare={copertina !== null} />
        </div>

        {grande && (
          <button
            type="button"
            className="fixed inset-0 z-[100] flex items-center justify-center bg-black/70"
            onClick={() => setGrande(null)}
            aria-label={t('common.close')}
          >
            <img src={grande} alt="" className="max-h-[90vh] max-w-[90vw] rounded shadow-lg" />
          </button>
        )}

        {error && <p className="text-[12.5px] text-destructive">{error}</p>}

        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            {wizard ? t('library.metadata.wizardBack') : t('common.cancel')}
          </Button>
          <Button onClick={handleApply} disabled={applying || attuali === null || (scelti.size === 0 && !copertina)}>
            {applying ? t('library.metadata.applying') : t('library.metadata.apply')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function Casella({
  etichetta,
  scelta,
  onScegli,
  onIngrandisci,
  dimensione,
  children,
}: {
  etichetta: string
  scelta: boolean
  onScegli: () => void
  onIngrandisci?: () => void
  dimensione: string | null
  children: React.ReactNode
}) {
  return (
    <div className={`relative shrink-0 rounded-md border-2 p-1 ${scelta ? 'border-primary' : 'border-transparent'}`}>
      <button type="button" onClick={onScegli} className="block" aria-pressed={scelta}>
        {children}
      </button>
      <p className="mt-0.5 max-w-[7rem] truncate text-[10.5px] text-muted-foreground">{etichetta}</p>
      {dimensione && <p className="text-[10px] text-muted-foreground tabular-nums">{dimensione}</p>}
      {onIngrandisci && (
        <button
          type="button"
          onClick={onIngrandisci}
          className="absolute top-1.5 right-1.5 rounded bg-background/80 p-0.5"
          aria-label="zoom"
        >
          <Maximize2 className="size-3" />
        </button>
      )}
    </div>
  )
}
