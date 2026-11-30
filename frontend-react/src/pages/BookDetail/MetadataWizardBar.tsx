import { Button } from '@/components/ui/button'
import { useLingua } from '@/lib/i18n'

// Quello che le due finestre dei metadati (ricerca e confronto) ricevono
// quando sono aperte dalla procedura guidata per più libri (vedi
// lib/metadataWizard.ts e bookActionsContext). Senza, sono le finestre del
// libro singolo di sempre.
export interface MetadataWizardControls {
  current: number
  total: number
  onSkip: () => void
  onStop: () => void
}

// «Libro 3 di 12», «Salta questo libro», «Interrompi»: la stessa striscia in
// cima a tutte e due le finestre, perché si veda sempre a che punto si è e
// come uscirne.
export function MetadataWizardBar({ wizard }: { wizard: MetadataWizardControls }) {
  const { t } = useLingua()
  return (
    <div className="flex items-center gap-2 rounded-md border border-border bg-muted/40 px-2.5 py-1.5 text-[12px]">
      <span className="font-medium">
        {t('library.metadata.wizardPosition', { current: wizard.current, total: wizard.total })}
      </span>
      <span className="flex-1" />
      <Button variant="ghost" size="sm" onClick={wizard.onSkip}>
        {t('library.metadata.wizardSkip')}
      </Button>
      <Button variant="ghost" size="sm" onClick={wizard.onStop}>
        {t('library.metadata.wizardStop')}
      </Button>
    </div>
  )
}
