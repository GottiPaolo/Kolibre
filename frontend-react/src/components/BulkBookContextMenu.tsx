import type { ReactNode } from 'react'
import { Copy, Download, FolderInput, Pencil, RefreshCw, Send, Smartphone, Trash2, XCircle } from 'lucide-react'
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuLabel,
  ContextMenuSeparator,
  ContextMenuSub,
  ContextMenuSubContent,
  ContextMenuSubTrigger,
  ContextMenuTrigger,
} from '@/components/ui/context-menu'
import type { Book, Library } from '@/types/library'
import type { Device } from '@/types/device'
import { useBookActions } from '@/lib/bookActionsContext'
import { copyBookToLibrary } from '@/lib/bookActions'
import { countCopyResults } from '@/lib/copyOutcome'
import { formatsInSelection } from '@/lib/formatRemoval'
import { errorDetail, recomputeBookPageCount } from '@/lib/librarySettingsActions'
import { runInSequence, type SequenceFailure } from '@/lib/runInSequence'
import { deviceErrorDetail, queueBookForDevice, queueBooksForDevice } from '@/lib/deviceActions'
import { deviceBookColumnState, pickPreferredDeviceFormat, sendBlockReason, sendSkipReasonLabel } from '@/lib/deviceFormat'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from '@/lib/toast'
import { useLingua } from '@/lib/i18n'

interface BulkBookContextMenuProps {
  books: Book[]
  children: ReactNode
}

// Menu contestuale per una selezione multipla di libri (Cmd/Shift-click
// nella tabella Libreria — vedi LibraryTable/LibraryPage). Porting ridotto
// di BookContextMenu.tsx: solo i comandi che hanno senso applicati a N libri
// insieme (modifica metadati comune, scarica, copia in un'altra biblioteca,
// ricalcola pagine, converti formato, invia/rimuovi dispositivo, elimina un formato,
// elimina). Niente "Libri
// simili"/"Leggi"/ecc., intrinsecamente single-book — per quelli l'utente
// può sempre deselezionare tutto tranne un libro.
//
// «Copia ed elimina dall'origine» qui NON c'è, di proposito (26/11/2026): in
// blocco è uno spostamento irreversibile di N libri che fa anche cancellare
// e riscaricare ogni copia sui dispositivi. Resta nel menu del libro singolo.

// Stessa funzione di BookContextMenu: le viste che mostrano un libro sono
// quattro, e invalidarne una sola lascia la tabella coi dati vecchi.
function invalidateViews(queryClient: ReturnType<typeof useQueryClient>, folder: string) {
  for (const key of ['books', 'books-page', 'books-pagination', 'valori-campi']) {
    queryClient.invalidateQueries({ queryKey: [key, folder] })
  }
}
export function BulkBookContextMenu({ books, children }: BulkBookContextMenuProps) {
  const { t } = useLingua()
  const actions = useBookActions()
  const queryClient = useQueryClient()
  const folder = actions.resolveFolder(books[0])

  // Stessa disciplina di lettura-cache-senza-sottoscrizione di
  // BookContextMenu: instanziato una volta per riga selezionata, un
  // useDevices() qui moltiplicherebbe le sottoscrizioni.
  const devices = queryClient.getQueryData<Device[]>(['devices']) ?? []
  // Le biblioteche dalla cache, per la stessa ragione. Tutti i libri
  // selezionati stanno nella biblioteca mostrata, quindi si escludono quelle
  // la cui cartella è `folder`.
  const libraries = queryClient.getQueryData<Library[]>(['libraries']) ?? []
  const otherLibraries = folder ? libraries.filter((l) => l.folder_name !== folder) : []
  // «Elimina formato…»: i formati presenti in almeno un libro della
  // selezione. Quanti lo perdono e quanti si saltano lo dice la conferma.
  const selectionFormats = formatsInSelection(books)

  // «Titolo: motivo; Titolo: motivo» — il riepilogo dice chi è fallito e
  // perché, non solo quanti: con venti libri «3 non copiati» e basta non
  // permette di sapere quali rifare.
  function failureDetails(failed: SequenceFailure<Book>[]) {
    return failed.map((f) => `${f.item.title}: ${f.reason}`).join('; ')
  }

  function statusFor(device: Device, book: Book) {
    if (!folder) return 'off'
    const row = device.books.find((b) => b.library === folder && b.calibre_book_id === book.id)
    return row ? deviceBookColumnState(row.status) : 'off'
  }
  function sendBlockFor(device: Device, book: Book) {
    if (!folder) return null
    const statuses = device.books
      .filter((b) => b.library === folder && b.calibre_book_id === book.id)
      .map((b) => b.status)
    return sendBlockReason(statuses)
  }
  // Un dispositivo compare come bersaglio "Invia" se ALMENO UNO dei libri
  // selezionati può davvero partire (21/11/2026, regola di Paolo: nella
  // selezione mista partono SOLO quelli che mancano) — e come bersaglio
  // "Rimuovi" se almeno uno ce l'ha sopra: non si nasconde il dispositivo
  // solo perché uno dei tanti libri scelti è già a posto, altrimenti
  // l'azione bulk sparirebbe per selezioni miste.
  const sendTargets = devices.filter((d) => books.some((b) => !sendBlockFor(d, b)))
  const removeTargets = devices.filter((d) => books.some((b) => statusFor(d, b) !== 'off'))

  async function handleBulkSendToDevice(device: Device) {
    if (!folder) return
    // UNA chiamata, non N (21/11/2026): il server accoda i mancanti e dice
    // chi ha saltato e perché — prima un libro già a bordo tornava in coda
    // come se niente fosse, e la clessidra compariva senza un invio dietro.
    // Al termine si dice cosa è partito e cosa no: un invio che tace sui
    // saltati farebbe credere che siano partiti tutti.
    try {
      const esito = await queueBooksForDevice(device.id, {
        library: folder,
        action: 'queued_download',
        books: books.map((book) => ({ calibre_book_id: book.id, format: pickPreferredDeviceFormat(book.formats) })),
      })
      const titleById = new Map(books.map((b) => [b.id, b.title]))
      if (esito.queued.length > 0) {
        toast.success(t('library.contextMenu.bulkSendQueued',
                        { count: esito.queued.length, n: esito.queued.length, name: device.name }))
      }
      if (esito.skipped.length > 0) {
        const details = esito.skipped
          .map((s) => `${titleById.get(s.calibre_book_id) ?? `#${s.calibre_book_id}`}: ${sendSkipReasonLabel(s.reason, t)}`)
          .join('; ')
        toast.info(t('library.contextMenu.bulkSendSkipped',
                     { count: esito.skipped.length, n: esito.skipped.length, details }))
      }
    } catch (e) {
      toast.error(deviceErrorDetail(e, t('library.contextMenu.sendToDeviceFailed')))
    } finally {
      queryClient.invalidateQueries({ queryKey: ['devices'] })
    }
  }

  async function handleBulkRemoveFromDevice(device: Device) {
    if (!folder) return
    const results = await Promise.allSettled(
      books.map((book) => {
        const format = pickPreferredDeviceFormat(book.formats)
        if (!format) return Promise.reject(new Error('nessun formato compatibile'))
        return queueBookForDevice(device.id, { calibre_book_id: book.id, library: folder, format, action: 'queued_delete' })
      })
    )
    const failed = results.filter((r) => r.status === 'rejected').length
    if (failed > 0) toast.error(t('library.contextMenu.bulkRemoveFailed', { n: failed, total: books.length, name: device.name }))
    queryClient.invalidateQueries({ queryKey: ['devices'] })
  }

  // Copia in un'altra biblioteca, un libro alla volta sulla stessa rotta
  // della copia singola, senza eliminare l'originale. I doppioni li ferma il
  // server (stesso file già nella destinazione → non copia e lo dice): qui si
  // contano a parte, «N copiati, M già presenti (saltati), K falliti».
  async function handleBulkCopy(target: Library) {
    if (!folder) return
    const progress = toast.progress(t('library.contextMenu.bulkCopyProgress', { name: target.name, done: 0, total: books.length }))
    const outcome = await runInSequence(
      books,
      (book) => copyBookToLibrary(folder, book.id, target.folder_name, false),
      {
        reasonOf: (e) => errorDetail(e, t('library.contextMenu.copyFailed')),
        onProgress: (done, total) =>
          progress.update(t('library.contextMenu.bulkCopyProgress', { name: target.name, done, total })),
      }
    )
    progress.close()
    const counts = countCopyResults(outcome.succeeded.map((s) => s.result), outcome.failed.length)
    const parts = [
      t('library.contextMenu.bulkCopyPartCopied', { count: counts.copied, n: counts.copied }),
      ...(counts.skipped > 0
        ? [t('library.contextMenu.bulkCopyPartSkipped', { count: counts.skipped, n: counts.skipped })] : []),
      ...(counts.failed > 0
        ? [t('library.contextMenu.bulkCopyPartFailed', { count: counts.failed, n: counts.failed })] : []),
    ].join(', ')
    // Un solo riepilogo, rosso se qualcosa è fallito: i tre numeri insieme
    // dicono più di tre notifiche separate.
    if (counts.failed > 0) {
      toast.error(t('library.contextMenu.bulkCopySummaryWithFailures',
                    { name: target.name, parts, details: failureDetails(outcome.failed) }))
    } else if (counts.copied > 0) {
      toast.success(t('library.contextMenu.bulkCopySummary', { name: target.name, parts }))
    } else {
      toast.info(t('library.contextMenu.bulkCopySummary', { name: target.name, parts }))
    }
    // Anche con qualche fallito: i copiati ci sono, e la destinazione deve
    // mostrarli.
    if (counts.copied > 0) invalidateViews(queryClient, target.folder_name)
  }

  // Ricalcolo delle pagine, un libro alla volta sulla rotta del libro
  // singolo. Scrive solo la colonna `pages`: il file non si tocca.
  async function handleBulkRecomputePages() {
    if (!folder) return
    const progress = toast.progress(t('library.contextMenu.bulkRecomputeProgress', { done: 0, total: books.length }))
    const outcome = await runInSequence(
      books,
      (book) => recomputeBookPageCount(book.id, folder),
      {
        reasonOf: (e) => errorDetail(e, t('library.contextMenu.recomputePagesFailed')),
        onProgress: (done, total) => progress.update(t('library.contextMenu.bulkRecomputeProgress', { done, total })),
      }
    )
    progress.close()
    const ok = outcome.succeeded.length
    if (ok > 0) toast.success(t('library.contextMenu.bulkRecomputeDone', { count: ok, n: ok }))
    if (outcome.failed.length > 0) {
      toast.error(t('library.contextMenu.bulkRecomputeFailed',
                    { count: outcome.failed.length, n: outcome.failed.length, details: failureDetails(outcome.failed) }))
    }
    invalidateViews(queryClient, folder)
  }

  // Il browser non dice quando un file e' arrivato, quindi non si puo'
  // annunciare «scaricati»: si annuncia quanti se ne sono CHIESTI, che e' la
  // sola cosa vera che si sappia. Un libro senza formati viene saltato, e se
  // ne vengono saltati si dice invece di far sparire la differenza.
  async function handleBulkDownload() {
    const chiesti = await actions.bulkDownloadFormat(books)
    if (chiesti === 0) {
      toast.error(t('library.contextMenu.bulkDownloadNothing'))
    } else if (chiesti < books.length) {
      toast.info(t('library.contextMenu.bulkDownloadPartial',
                   { n: chiesti, total: books.length }))
    } else {
      toast.success(t('library.contextMenu.bulkDownloadStarted', { n: chiesti }))
    }
  }

  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>{children}</ContextMenuTrigger>
      <ContextMenuContent>
        <ContextMenuLabel>{t('library.contextMenu.selectedCount', { n: books.length })}</ContextMenuLabel>
        <ContextMenuSeparator />

        <ContextMenuItem onSelect={() => actions.bulkEditMetadata(books)}>
          <Pencil /> {t('library.contextMenu.editMetadataEllipsis')}
        </ContextMenuItem>

        <ContextMenuItem onSelect={() => actions.bulkDownloadMetadataAndCovers(books)}>
          <Download /> {t('library.contextMenu.bulkDownloadMetadataEllipsis')}
        </ContextMenuItem>

        <ContextMenuItem onSelect={() => void handleBulkDownload()}>
          <Download /> {t('library.contextMenu.bulkDownload', { n: books.length })}
        </ContextMenuItem>

        <ContextMenuItem onSelect={() => void handleBulkRecomputePages()}>
          <RefreshCw /> {t('library.contextMenu.recomputePages')}
        </ContextMenuItem>

        {/* Non un ciclo qui come le due voci accanto: una conversione dura
            minuti, e il giro vive sul server (lib/bulkConvertJob.ts). */}
        <ContextMenuItem onSelect={() => actions.bulkConvert(books)}>
          <RefreshCw /> {t('library.contextMenu.convertFormat')}
        </ContextMenuItem>

        {otherLibraries.length > 0 && (
          <ContextMenuSub>
            <ContextMenuSubTrigger>
              <FolderInput /> {t('library.contextMenu.copyToLibrary')}
            </ContextMenuSubTrigger>
            <ContextMenuSubContent>
              {otherLibraries.map((lib) => (
                <ContextMenuItem key={lib.id} onSelect={() => void handleBulkCopy(lib)}>
                  <Copy /> {t('library.contextMenu.copyInto', { name: lib.name })}
                </ContextMenuItem>
              ))}
            </ContextMenuSubContent>
          </ContextMenuSub>
        )}

        {sendTargets.length > 0 && (
          <ContextMenuSub>
            <ContextMenuSubTrigger>
              <Send /> {t('library.contextMenu.sendToDevice')}
            </ContextMenuSubTrigger>
            <ContextMenuSubContent>
              {sendTargets.map((d) => (
                <ContextMenuItem key={d.id} onSelect={() => handleBulkSendToDevice(d)}>
                  <Smartphone /> {d.name}
                </ContextMenuItem>
              ))}
            </ContextMenuSubContent>
          </ContextMenuSub>
        )}

        {removeTargets.length > 0 && (
          <ContextMenuSub>
            <ContextMenuSubTrigger>
              <Smartphone /> {t('library.contextMenu.removeFromDevice')}
            </ContextMenuSubTrigger>
            <ContextMenuSubContent>
              {removeTargets.map((d) => (
                <ContextMenuItem key={d.id} variant="destructive" onSelect={() => handleBulkRemoveFromDevice(d)}>
                  <Trash2 /> {d.name}
                </ContextMenuItem>
              ))}
            </ContextMenuSubContent>
          </ContextMenuSub>
        )}

        {selectionFormats.length > 0 && (
          <ContextMenuSub>
            <ContextMenuSubTrigger>
              <XCircle /> {t('library.contextMenu.deleteFormatEllipsis')}
            </ContextMenuSubTrigger>
            <ContextMenuSubContent>
              {selectionFormats.map((format) => (
                <ContextMenuItem key={format} variant="destructive" onSelect={() => actions.confirmBulkDeleteFormat(books, format)}>
                  <XCircle /> {format}
                </ContextMenuItem>
              ))}
            </ContextMenuSubContent>
          </ContextMenuSub>
        )}

        <ContextMenuSeparator />
        <ContextMenuItem variant="destructive" onSelect={() => actions.confirmBulkDeleteBooks(books)}>
          <Trash2 /> {t('library.bulkDelete.title', { count: books.length, n: books.length })}
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  )
}
