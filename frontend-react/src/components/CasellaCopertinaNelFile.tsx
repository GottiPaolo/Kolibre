// La casella «Scrivi la copertina anche nel file EPUB» (piano dei metadati,
// M7b, corretta il 23/12/2026). Una domanda del momento, come
// sostituire l'autore scaricato: spenta a ogni apertura, vale per la
// copertina che si sta applicando e per quella volta sola, e Kolibre non
// se la ricorda (lib/copertinaNelFile.ts). Senza una copertina da
// applicare non si può spuntare. Sta nei due posti da cui una copertina si
// applica (la modifica dei metadati e il confronto dei candidati). Per un
// PDF o un libro senza file non compare.
import { useLingua } from '@/lib/i18n'
import type { StatoCopertinaNelFile } from '@/lib/copertinaNelFile'

export function CasellaCopertinaNelFile({
  stato,
  copertinaDaApplicare,
}: {
  stato: StatoCopertinaNelFile
  copertinaDaApplicare: boolean
}) {
  const { t } = useLingua()
  if (!stato.disponibile) return null
  return (
    <label className="flex items-center gap-1.5 text-[12px]" data-copertina-nel-file>
      <input
        type="checkbox"
        checked={stato.accesa && copertinaDaApplicare}
        disabled={!copertinaDaApplicare}
        onChange={(e) => stato.setAccesa(e.target.checked)}
      />
      <span className={copertinaDaApplicare ? undefined : 'text-muted-foreground'}>{t('library.metadata.coverInFile')}</span>
      <span className="text-[11px] text-muted-foreground">
        {copertinaDaApplicare ? t('library.metadata.coverInFileHint') : t('library.metadata.coverInFileNoCover')}
      </span>
    </label>
  )
}
