// La casella «Scrivi la copertina anche nel file EPUB» (piano dei metadati,
// tappa M7b): per libro, spenta di base, ricordata dal server
// (`cover_in_file` del libro). Accesa, la copertina di Kolibre va anche
// nell'EPUB, ora e a ogni cambio; spenta, il file tiene quella che ha. Sta
// nei due posti da cui una copertina si cambia (la modifica dei metadati e
// il confronto dei candidati), con lo stesso stato: lo legge dal libro
// ogni volta. Per un PDF o un libro senza file non compare.
import { useLingua } from '@/lib/i18n'
import type { StatoCopertinaNelFile } from '@/lib/copertinaNelFile'

export function CasellaCopertinaNelFile({ stato }: { stato: StatoCopertinaNelFile }) {
  const { t } = useLingua()
  if (!stato.disponibile) return null
  return (
    <label className="flex items-center gap-1.5 text-[12px]" data-copertina-nel-file>
      <input
        type="checkbox"
        checked={stato.accesa}
        onChange={(e) => stato.setAccesa(e.target.checked)}
      />
      <span>{t('library.metadata.coverInFile')}</span>
      <span className="text-[11px] text-muted-foreground">{t('library.metadata.coverInFileHint')}</span>
    </label>
  )
}
