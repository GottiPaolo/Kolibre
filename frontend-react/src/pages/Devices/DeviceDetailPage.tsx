import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Save, Settings, Smartphone, Star } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useDevices } from '@/lib/deviceQueries'
import {
  cancelDeviceRestore,
  confirmDeviceRestore,
  deviceErrorDetail,
  downloadDeviceBackups,
  pairDeviceBookRow,
  setDefaultDevice,
} from '@/lib/deviceActions'
import { deletePolicyLabel, formatDateTime, pickPreferredDeviceFormat, relativeTimeFrom } from '@/lib/deviceFormat'
import { formatBytes } from '@/lib/format'
import { useSetPageHeader } from '@/lib/pageHeaderContext'
import type { Device, DeviceBookRow } from '@/types/device'
import { PatchElenco } from './PatchInfo'
import { VersioneNelDettaglio } from './VersionePlugin'
import { DizionariDaMandare } from './DizionariDaMandare'
import type { Book } from '@/types/library'
import { bookFormats } from '@/lib/bookFields'
import { DeviceBooksTable } from './DeviceBooksTable'
import { DeviceHistoryTable } from './DeviceHistoryTable'
import { DeviceEditDialog } from './DeviceEditDialog'
import { DiagnosticaDelLettore, InventarioDelLettore } from './InventarioEDiagnostica'
import { BookPickerDialog } from './BookPickerDialog'
import { toast } from '@/lib/toast'
import { useLingua } from '@/lib/i18n'

// Il dialog di scelta del libro si apre solo per «Accoppia manualmente» una
// copia della tabella principale. Fino al 12/12/2026 serviva anche alla
// scheda «Libri non accoppiati» (i «da rivedere»: accoppia, elimina e
// reinvia), tolta con le sue rotte nella tappa 4 del piano API.
type PickerState = null | { kind: 'pair-device-book'; row: DeviceBookRow }

// Pagina di dettaglio dispositivo — porting di activePage === 'device-detail'
// nel Vue esistente (frontend/src/App.vue, righe 1323-1547): header con
// stato/badge, tab Libri/Cronologia, footer con backup e azioni.
// Dalla parte 3c del piano API anche Inventario e Diagnostica, in sola
// lettura (InventarioEDiagnostica.tsx).
// Il dispositivo non ha un GET singolo lato backend (verificato: solo /me,
// device-token) — come nel Vue esistente, si trova nell'elenco già caricato
// da useDevices() (selectedDevice = devices.find(...)).
export function DeviceDetailPage() {
  const { t } = useLingua()
  const { id } = useParams()
  const deviceId = Number(id)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { data: devices = [], isLoading } = useDevices()
  const device = devices.find((d) => d.id === deviceId) ?? null

  const [tab, setTab] = useState('books')
  const [showEdit, setShowEdit] = useState(false)
  const [picker, setPicker] = useState<PickerState>(null)

  useSetPageHeader(device?.name ?? t('devices.detailFallbackTitle'))

  if (isLoading) return <p className="text-muted-foreground">{t('common.loading')}</p>
  if (!device) {
    return (
      <div className="flex flex-col gap-3">
        <p className="text-muted-foreground">{t('devices.detail.notFound')}</p>
        <Button variant="outline" size="sm" onClick={() => navigate('/dispositivi')} className="self-start">
          <ArrowLeft className="size-3.5" /> {t('devices.detail.backButton')}
        </Button>
      </div>
    )
  }

  function invalidateDevices() {
    queryClient.invalidateQueries({ queryKey: ['devices'] })
  }

  async function handleSetDefault() {
    try {
      await setDefaultDevice(device!.id)
    } catch (e) {
      toast.error(deviceErrorDetail(e, t('devices.detail.setDefaultError')))
    } finally {
      invalidateDevices()
    }
  }

  async function handleConfirmRestore(requestId: number) {
    if (!window.confirm(t('devices.detail.confirmRestoreConfirm'))) return
    try {
      await confirmDeviceRestore(device!.id, requestId)
    } catch (e) {
      toast.error(deviceErrorDetail(e, t('devices.detail.confirmRestoreError')))
    } finally {
      invalidateDevices()
    }
  }

  async function handleCancelRestore() {
    if (!window.confirm(t('devices.detail.cancelRestoreConfirm'))) return
    try {
      await cancelDeviceRestore(device!.id)
    } catch (e) {
      toast.error(deviceErrorDetail(e, t('devices.detail.cancelRestoreError')))
    } finally {
      invalidateDevices()
    }
  }

  function openPairManually(_dev: Device, row: DeviceBookRow) {
    setPicker({ kind: 'pair-device-book', row })
  }

  // La scelta del BookPickerDialog: ri-accoppia la copia della tabella
  // principale al libro scelto.
  async function handlePickerSelect(book: Book) {
    if (!picker) return
    const current = picker
    setPicker(null)
    try {
      if (current.kind === 'pair-device-book') {
        const format = pickPreferredDeviceFormat(bookFormats(book)) || current.row.format
        const result = await pairDeviceBookRow(device!.id, current.row.id, {
          book_id: book.id,
          format,
        })
        const migrated = result.migrated_highlights || 0
        if (migrated > 0) toast.success(t('devices.detail.pairedNotesMigrated', { count: migrated, n: migrated }))
        invalidateDevices()
      }
    } catch (e) {
      toast.error(deviceErrorDetail(e, t('devices.error.pairOnServer')))
    }
  }

  const pickerTitle = t('devices.detail.pairPickerTitle')

  return (
    <div className="flex flex-col gap-4">
      <Button variant="ghost" size="sm" onClick={() => navigate('/dispositivi')} className="self-start">
        <ArrowLeft className="size-3.5" /> {t('devices.detail.backButton')}
      </Button>

      <div className="flex flex-col gap-2">
        <div className="flex items-center gap-2.5">
          <Smartphone className={device.is_default ? 'size-5 text-[var(--positive)]' : 'size-5 text-primary'} />
          <h1 className="font-serif text-[20px] font-semibold">{device.name}</h1>
          {device.last_seen_at && (
            <span className="text-[11px] text-muted-foreground" title={t('devices.lastSeenTitle', { time: device.last_seen_at })}>
              {t('devices.seenPrefix', { time: relativeTimeFrom(device.last_seen_at, t) })}
            </span>
          )}
          {device.is_default && (
            <span className="inline-flex items-center gap-1 text-[10px] font-bold text-[var(--positive)]">
              <Star className="size-3 fill-current" /> {t('devices.badge.default')}
            </span>
          )}
        </div>
        <div className="flex flex-wrap gap-5 text-[13px] text-muted-foreground">
          <span>{t('devices.detail.syncLine', { value: device.last_sync_at ? formatDateTime(device.last_sync_at) : t('devices.never') })}</span>
          <span>{t('devices.detail.backupLine', { value: device.last_backup_at ? formatDateTime(device.last_backup_at) : t('devices.never') })}</span>
          <span>{t('devices.bookCount', { count: device.copies.length, n: device.copies.length })}</span>
        </div>
      </div>

      <div className="flex flex-col gap-1.5 border-b border-border pb-4 text-[12px] text-muted-foreground">
        {/* Lo spazio arriva dal plugin (v0.6.15+), misurato sul volume che
            ospita i libri e non su quello di sistema: la domanda vera è "ci
            sta un altro libro?". Un plugin più vecchio non lo manda, e il
            messaggio torna a essere "non riportato" — che per tutta la vita
            precedente del campo era l'unica cosa che si vedeva. */}
        <div>
          <strong className="text-foreground">{t('devices.detail.storageLabel')}</strong>{' '}
          {device.storage_total_bytes ? (
            <>
              <b className="tabular-nums text-foreground">{formatBytes(device.storage_available_bytes ?? 0)}</b>{' '}
              {t('devices.detail.storageFreeSuffix', { total: formatBytes(device.storage_total_bytes) })}
              <span className="ml-2 inline-flex h-1.5 w-24 overflow-hidden rounded-full bg-muted align-middle">
                <span
                  className="h-full rounded-full bg-primary"
                  style={{ width: `${Math.min(100, Math.round(((device.storage_used_bytes ?? 0) / device.storage_total_bytes) * 100))}%` }}
                />
              </span>
            </>
          ) : (
            t('devices.detail.storageUnknown')
          )}
        </div>
        <div>
          <strong className="text-foreground">{t('devices.detail.deletePolicyLabel')}</strong> {deletePolicyLabel(device.delete_policy, t)}
        </div>
        {/* La versione del plugin, con lo stato: era una pastiglia grigia
            accanto al nome, e diceva soltanto un numero. Dal 17/11/2026 sta
            qui, nella stessa forma della riga delle patch — perche' e' la
            stessa domanda, «che cosa sa fare questo lettore?» — e dice anche
            se e' indietro, che e' la parte che prima stava in un riquadro in
            cima all'elenco dei dispositivi. Vedi `VersionePlugin.tsx`. */}
        <VersioneNelDettaglio device={device} />
        <PatchElenco device={device} />
        <DizionariDaMandare device={device} onChange={invalidateDevices} />
      </div>

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList>
          <TabsTrigger value="books">{t('devices.detail.tabBooks', { n: device.copies.length })}</TabsTrigger>
          <TabsTrigger value="history">{t('devices.detail.tabHistory')}</TabsTrigger>
          <TabsTrigger value="inventory">{t('devices.detail.tabInventory')}</TabsTrigger>
          <TabsTrigger value="diagnostics">{t('devices.detail.tabDiagnostics')}</TabsTrigger>
        </TabsList>

        <TabsContent value="books">
          <DeviceBooksTable device={device} onPairManually={openPairManually} />
        </TabsContent>
        <TabsContent value="history">
          <DeviceHistoryTable deviceId={device.id} />
        </TabsContent>
        {/* Sola lettura, e si chiedono al server solo quando la scheda si
            apre: l'inventario si ricalcola a ogni richiesta. */}
        <TabsContent value="inventory">
          <InventarioDelLettore deviceId={device.id} attivo={tab === 'inventory'} />
        </TabsContent>
        <TabsContent value="diagnostics">
          <DiagnosticaDelLettore deviceId={device.id} attivo={tab === 'diagnostics'} />
        </TabsContent>
      </Tabs>

      {device.pending_restore_request && (
        <div className="flex flex-wrap items-center gap-3 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[12px]">
          {device.pending_restore_request.status === 'pending_admin' ? (
            <>
              <span>
                {t('devices.detail.restoreRequestFromPrefix')}{' '}
                <strong>{device.pending_restore_request.source_device_name ?? t('devices.detail.unknownDevice')}</strong>
                {device.pending_restore_request.requested_at &&
                  ` ${t('devices.detail.requestedOnSuffix', { date: formatDateTime(device.pending_restore_request.requested_at) })}`}
                .
              </span>
              <Button size="sm" onClick={() => void handleConfirmRestore(device.pending_restore_request!.id)}>
                {t('devices.detail.confirmButton')}
              </Button>
              <Button variant="outline" size="sm" onClick={() => void handleCancelRestore()}>
                {t('common.cancel')}
              </Button>
            </>
          ) : (
            <>
              <span>
                {t('devices.detail.restoreConfirmedFromPrefix')}{' '}
                <strong>{device.pending_restore_request.source_device_name ?? t('devices.detail.unknownDevice')}</strong>{' '}
                {t('devices.detail.restoreConfirmedWaitingSuffix')}
              </span>
              <Button variant="outline" size="sm" onClick={() => void handleCancelRestore()}>
                {t('common.cancel')}
              </Button>
            </>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-3 border-t border-border pt-4 text-[12px] text-muted-foreground">
        <span>
          <strong className="text-foreground">{t('devices.detail.backupFooterLabel')}</strong>{' '}
          {device.last_backup_at
            ? t('devices.detail.backupFooterInfo', {
                date: formatDateTime(device.last_backup_at),
                count: device.backup_file_count,
                n: device.backup_file_count,
              })
            : t('devices.detail.noBackupFooter')}
        </span>
        {device.last_backup_at && (
          <Button variant="outline" size="sm" onClick={() => void downloadDeviceBackups(device.id)}>
            <Save className="size-3.5" /> {t('devices.detail.downloadBackupButton')}
          </Button>
        )}
      </div>

      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" onClick={() => setShowEdit(true)}>
          <Settings className="size-3.5" /> {t('devices.detail.editButton')}
        </Button>
        {!device.is_default && (
          <Button variant="outline" size="sm" onClick={handleSetDefault}>
            <Star className="size-3.5" /> {t('devices.detail.setDefaultButton')}
          </Button>
        )}
      </div>

      {showEdit && (
        <DeviceEditDialog
          device={device}
          onClose={() => setShowEdit(false)}
          onDeleted={() => {
            setShowEdit(false)
            navigate('/dispositivi')
          }}
        />
      )}

      {picker && (
        <BookPickerDialog title={pickerTitle} onClose={() => setPicker(null)} onSelect={handlePickerSelect} />
      )}
    </div>
  )
}
