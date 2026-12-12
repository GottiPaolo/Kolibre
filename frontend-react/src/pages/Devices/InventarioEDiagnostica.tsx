// L'inventario e la diagnostica di un lettore, nella sua scheda: due schede
// in sola lettura (tappa 3 del piano API, parte 3c). Che cosa sono e perché
// li manda il lettore lo dice la testa di lib/lettoriV1.ts.
//
// Qui non si cancella e non si propone niente: l'inventario dice com'è la
// cartella dei libri del lettore, e chi guarda decide sul lettore stesso (o
// con le azioni della scheda «Libri»). I registri si leggono nella pagina,
// chiesti con l'intestazione della sessione: niente token nell'indirizzo, e
// niente finestra nuova (Safari blocca quelle aperte dopo un'attesa).
import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { useDeviceDiagnostics, useDeviceInventory } from '@/lib/deviceQueries'
import { formatDateTime } from '@/lib/deviceFormat'
import { formatBytes } from '@/lib/format'
import { inventarioPulito, nomeDelFile, vociDelRiassunto } from '@/lib/lettoriV1'
import { messaggioErrore } from '@/lib/messaggiErrore'
import { numero, useLingua } from '@/lib/i18n'
import type { components } from '@/api/schema'

type FileDellInventario = components['schemas']['InventoryFile']

function RigaDelFile({ file }: { file: FileDellInventario }) {
  const { t } = useLingua()
  return (
    <li className="flex flex-wrap items-baseline gap-x-2 text-[12px]">
      <span className="font-medium" title={file.local_path}>{nomeDelFile(file.local_path)}</span>
      <span className="text-muted-foreground">{file.format}</span>
      {file.highlights_count != null && file.highlights_count > 0 && (
        <span className="text-muted-foreground">
          · {t('devices.inventory.highlights', { count: file.highlights_count, n: file.highlights_count })}
        </span>
      )}
      {file.percent_finished != null && file.percent_finished > 0 && (
        <span className="text-muted-foreground">· {Math.round(file.percent_finished * 100)}%</span>
      )}
      <span className="block w-full truncate text-[11px] text-muted-foreground/80" title={file.local_path}>
        {file.local_path}
      </span>
    </li>
  )
}

function Sezione({ titolo, quanti, children }: { titolo: string; quanti: number; children: React.ReactNode }) {
  if (quanti === 0) return null
  return (
    <section className="flex flex-col gap-1.5">
      <h3 className="text-[12.5px] font-semibold">
        {titolo} <span className="tabular-nums text-muted-foreground">({quanti})</span>
      </h3>
      {children}
    </section>
  )
}

export function InventarioDelLettore({ deviceId, attivo }: { deviceId: number; attivo: boolean }) {
  const { t } = useLingua()
  const { data, isLoading, error } = useDeviceInventory(deviceId, attivo)

  if (isLoading) return <p className="py-3 text-[12.5px] text-muted-foreground">{t('common.loading')}</p>
  if (error) return <p className="py-3 text-[12.5px] text-destructive">{messaggioErrore(error, t('devices.inventory.loadError'))}</p>
  if (!data) return null
  if (!data.updated_at) return <p className="py-3 text-[12.5px] text-muted-foreground">{t('devices.inventory.never')}</p>

  return (
    <div className="flex flex-col gap-4 py-3">
      <p className="text-[12px] text-muted-foreground">
        {t('devices.inventory.intro')} {t('devices.inventory.updatedAt', { date: formatDateTime(data.updated_at) })}
      </p>
      <p className="flex flex-wrap gap-x-3 gap-y-1 text-[12.5px]">
        {vociDelRiassunto(data.summary).map((v) => (
          <span key={v.chiave} className="tabular-nums">
            {t(`devices.inventory.summary.${v.chiave}`, { count: v.n, n: numero(v.n) })}
          </span>
        ))}
      </p>
      {inventarioPulito(data.summary) && (
        <p className="text-[12.5px] text-muted-foreground">{t('devices.inventory.clean')}</p>
      )}

      <Sezione titolo={t('devices.inventory.duplicates')} quanti={data.duplicates.length}>
        <ul className="flex flex-col gap-2.5">
          {data.duplicates.map((g) => (
            <li key={`${g.library_slug}-${g.book_id}-${g.format}`} className="rounded-md border border-border px-2.5 py-2">
              <p className="text-[11.5px] text-muted-foreground">{t('devices.inventory.keep')}</p>
              <ul><RigaDelFile file={g.keep} /></ul>
              <p className="mt-1.5 text-[11.5px] text-muted-foreground">{t('devices.inventory.discard')}</p>
              <ul className="flex flex-col gap-1">
                {g.discard.map((f) => <RigaDelFile key={f.local_path} file={f} />)}
              </ul>
            </li>
          ))}
        </ul>
      </Sezione>

      <Sezione titolo={t('devices.inventory.toReview')} quanti={data.to_review.length}>
        <ul className="flex flex-col gap-2.5">
          {data.to_review.map((g) => (
            <li key={`${g.library_slug}-${g.book_id}-${g.format}`} className="rounded-md border border-border px-2.5 py-2">
              <ul className="flex flex-col gap-1">
                {g.files.map((f) => <RigaDelFile key={f.local_path} file={f} />)}
              </ul>
            </li>
          ))}
        </ul>
      </Sezione>

      <Sezione titolo={t('devices.inventory.toSave')} quanti={data.to_save.length}>
        <ul className="flex flex-col gap-1">
          {data.to_save.map((f) => <RigaDelFile key={f.local_path} file={f} />)}
        </ul>
      </Sezione>

      <Sezione titolo={t('devices.inventory.unknown')} quanti={data.unknown.length}>
        <ul className="flex max-h-[360px] flex-col gap-1 overflow-y-auto">
          {data.unknown.map((f) => <RigaDelFile key={f.local_path} file={f} />)}
        </ul>
      </Sezione>
    </div>
  )
}

export function DiagnosticaDelLettore({ deviceId, attivo }: { deviceId: number; attivo: boolean }) {
  const { t } = useLingua()
  const { data: registri = [], isLoading, error } = useDeviceDiagnostics(deviceId, attivo)
  const [aperto, setAperto] = useState<{ nome: string; testo: string | null; errore: string | null } | null>(null)

  async function leggi(nome: string) {
    setAperto({ nome, testo: null, errore: null })
    try {
      const { data, error: err } = await api.GET('/api/v1/devices/{device_id}/diagnostics/{filename}', {
        params: { path: { device_id: deviceId, filename: nome } },
        parseAs: 'text',
      })
      if (err) throw err
      setAperto({ nome, testo: String(data ?? ''), errore: null })
    } catch (e) {
      setAperto({ nome, testo: null, errore: messaggioErrore(e, t('devices.diagnostics.readError')) })
    }
  }

  if (isLoading) return <p className="py-3 text-[12.5px] text-muted-foreground">{t('common.loading')}</p>
  if (error) return <p className="py-3 text-[12.5px] text-destructive">{messaggioErrore(error, t('devices.diagnostics.loadError'))}</p>

  return (
    <div className="flex flex-col gap-3 py-3">
      <p className="text-[12px] text-muted-foreground">{t('devices.diagnostics.intro')}</p>
      {registri.length === 0 ? (
        <p className="text-[12.5px] text-muted-foreground">{t('devices.diagnostics.empty')}</p>
      ) : (
        <ul className="flex flex-col gap-1">
          {registri.map((r) => (
            <li key={r.filename} className="flex flex-wrap items-center gap-x-3 text-[12.5px]">
              <span className="font-medium">{r.filename}</span>
              <span className="tabular-nums text-muted-foreground">{formatBytes(r.size_bytes)}</span>
              <span className="text-muted-foreground">{formatDateTime(r.modified_at)}</span>
              <Button variant="outline" size="xs" onClick={() => void leggi(r.filename)}>
                {t('devices.diagnostics.read')}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {aperto && (
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center gap-2 text-[12.5px]">
            <span className="font-semibold">{aperto.nome}</span>
            <Button variant="ghost" size="xs" onClick={() => setAperto(null)}>
              {t('devices.diagnostics.close')}
            </Button>
          </div>
          {aperto.errore ? (
            <p className="text-[12px] text-destructive">{aperto.errore}</p>
          ) : aperto.testo == null ? (
            <Loader2 className="size-4 animate-spin text-muted-foreground" />
          ) : (
            <pre className="max-h-[480px] overflow-auto whitespace-pre-wrap rounded-md border border-border bg-muted/40 p-2.5 font-mono text-[11.5px]">
              {aperto.testo}
            </pre>
          )}
        </div>
      )}
    </div>
  )
}
