import { useState } from 'react'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { useLingua } from '@/lib/i18n'
import type { Book } from '@/types/library'
import { bookFormats } from '@/lib/bookFields'
import { downloadFormatLink, pickPreferredFormat } from '@/lib/bookActions'
import { scaricaIndirizzi } from '@/lib/scarica'
import { toast } from '@/lib/toast'

interface FormatPickerDialogProps {
  book: Book
  onClose: () => void
}

export function FormatPickerDialog({ book, onClose }: FormatPickerDialogProps) {
  const { t } = useLingua()
  const formats = bookFormats(book)
  const [selected, setSelected] = useState<Set<string>>(new Set([pickPreferredFormat(formats)]))

  function toggle(format: string) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(format)) next.delete(format)
      else next.add(format)
      return next
    })
  }

  function handleDownload() {
    // Un token per ogni link, chiesto adesso (S5, passo P3).
    void scaricaIndirizzi([...selected].map((format) => () => downloadFormatLink(book.id, format)))
      .then((nonPartiti) => {
        if (nonPartiti > 0) toast.error(t('common.download.someFailed', { n: nonPartiti }))
      })
    onClose()
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-xs">
        <DialogHeader>
          <DialogTitle>{t('library.formatPicker.title', { title: book.title })}</DialogTitle>
        </DialogHeader>

        <div className="flex flex-col gap-1.5">
          {formats.map((format) => (
            <label key={format} className="flex items-center gap-2 rounded-md px-1.5 py-1 hover:bg-accent">
              <input type="checkbox" checked={selected.has(format)} onChange={() => toggle(format)} />
              <span className="text-[13px]">{format}</span>
            </label>
          ))}
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            {t('common.cancel')}
          </Button>
          <Button onClick={handleDownload} disabled={selected.size === 0}>
            {t('library.formatPicker.download')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
