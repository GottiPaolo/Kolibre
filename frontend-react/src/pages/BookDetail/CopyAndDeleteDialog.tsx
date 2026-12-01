import { ConfermaTraslocoDialog } from '@/components/ConfermaTraslocoDialog'
import { useLingua } from '@/lib/i18n'
import { copyBookToLibrary } from '@/lib/bookActions'
import { toast } from '@/lib/toast'
import type { Book } from '@/types/library'

// «Copia ed elimina dall'origine» per un libro (Paolo, F7, 30/11/2026): la
// conferma è la finestra di Kolibre, non quella grigia del browser, e dice
// che cosa succede sui lettori che hanno il libro (F2: vedi
// ConfermaTraslocoDialog). La copia la fa questa finestra, alla conferma.
export function CopyAndDeleteDialog({
  book, libraryFolder, targetFolder, targetName, onClose, onDone,
}: {
  book: Book
  libraryFolder: string
  targetFolder: string
  targetName: string
  onClose: () => void
  /** Dopo la copia: le viste delle due biblioteche vanno rinfrescate. */
  onDone: (changed: boolean) => void
}) {
  const { t } = useLingua()

  async function copia() {
    const result = await copyBookToLibrary(libraryFolder, book.id, targetFolder, true)
    // Il server non ha copiato perché la destinazione ha già lo stesso
    // file senza tutti i formati: l'originale è ancora qui. Va detto, o
    // sembrerebbe un trasloco riuscito.
    if (result.status === 'skipped') {
      toast.info(t('library.contextMenu.copySkippedNotDeleted', {
        name: targetName, title: result.existingTitle, format: result.format,
      }))
      onDone(false)
      return
    }
    onDone(true)
  }

  return (
    <ConfermaTraslocoDialog
      title={t('library.contextMenu.copyAndDeleteTitle')}
      operations={[{ library: libraryFolder, book_id: book.id, target_library: targetFolder }]}
      confirmLabel={t('library.contextMenu.copyAndDeleteConfirm')}
      busyLabel={t('library.contextMenu.copyAndDeleteBusy')}
      failedMessage={t('library.contextMenu.copyFailed')}
      onConfirm={copia}
      onClose={onClose}
    >
      <p className="text-[13px]">
        {t('library.contextMenu.confirmCopyAndDelete', { title: book.title, name: targetName })}
      </p>
    </ConfermaTraslocoDialog>
  )
}
