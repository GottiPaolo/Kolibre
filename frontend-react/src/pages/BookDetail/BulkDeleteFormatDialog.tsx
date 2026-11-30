import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { useLingua } from '@/lib/i18n'
import type { Book } from '@/types/library'
import { planFormatRemoval } from '@/lib/formatRemoval'

interface BulkDeleteFormatDialogProps {
  books: Book[]
  format: string
  onClose: () => void
  // Riceve solo i libri che lo PERDONO: quelli per cui è l'unico formato
  // sono già esclusi, e chi esegue non deve rifare il conto.
  onConfirm: (losing: Book[], skippedCount: number) => void
}

// La conferma di «Elimina un formato» su più libri (26/11/2026): dice prima
// QUANTI lo perderanno e quanti si salteranno perché è il loro unico
// formato. Una finestra vera e non un window.confirm, come l'eliminazione in
// blocco: è un'azione irreversibile, e il conto va letto. L'esecuzione non
// sta qui ma in bookActionsContext, con l'avanzamento in una notifica:
// la finestra si chiude subito, il lavoro continua.
export function BulkDeleteFormatDialog({ books, format, onClose, onConfirm }: BulkDeleteFormatDialogProps) {
  const { t } = useLingua()
  const { losing, onlyFormat, without } = planFormatRemoval(books, format)

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle>{t('library.bulkDeleteFormat.title', { format })}</DialogTitle>
        </DialogHeader>
        <div className="space-y-1.5 text-[13px]">
          {losing.length > 0 ? (
            <p>{t('library.bulkDeleteFormat.losing', { count: losing.length, n: losing.length, format })}</p>
          ) : (
            <p>{t('library.bulkDeleteFormat.nothing')}</p>
          )}
          {onlyFormat.length > 0 && (
            <p className="text-muted-foreground">
              {t('library.bulkDeleteFormat.onlyFormat', { count: onlyFormat.length, n: onlyFormat.length })}
            </p>
          )}
          {without.length > 0 && (
            <p className="text-muted-foreground">
              {t('library.bulkDeleteFormat.without', { count: without.length, n: without.length })}
            </p>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            {t('common.cancel')}
          </Button>
          <Button
            variant="destructive"
            disabled={losing.length === 0}
            onClick={() => onConfirm(losing, onlyFormat.length)}
          >
            {t('library.deleteBook.delete')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
