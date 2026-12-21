// Il lettore web manda le sue righe di lettura (statistiche T4): il ponte
// fra RigheDelLettoreWeb (lib/righeDelLettoreWeb.ts, che non sa niente
// della rete) e il server.
//
// **Il giro.** Aperto il libro, si leggono le preferenze: con l'opzione
// della persona spenta non succede niente. Accesa, si chiede al server da
// quale numero ripartire (`GET /api/v1/readings/state`) e solo DOPO si
// manda: le righe scritte prima dell'allineamento aspettano in coda, perché
// una riga numerata male lascerebbe un buco che ferma la conferma. Poi si
// manda ogni 30 secondi; quando la scheda va in secondo piano o si chiude,
// con una richiesta `keepalive` che sopravvive alla pagina.
//
// **Perché non sendBeacon.** sendBeacon non porta intestazioni, e il
// frontend si fa riconoscere con `Authorization` (il token del browser):
// `fetch(..., { keepalive: true })` fa la stessa cosa e il token lo porta.
// Le intestazioni si leggono all'apertura: alla chiusura della pagina non
// c'è tempo per un login silenzioso.
import { useCallback, useEffect, useRef } from 'react'
import { api, withBackendUrl } from '@/lib/api'
import { authHeaders } from '@/lib/auth'
import { leggiPreferenze } from '@/lib/preferenzeUtente'
import { useMe } from '@/lib/settingsActions'
import { PER_INVIO_ALLA_CHIUSURA, RigheDelLettoreWeb, type RigaWeb } from '@/lib/righeDelLettoreWeb'

const OGNI_QUANTO_MS = 30_000
const SPENTE = new Set(['web_reader_tracking_disabled', 'web_reading_rows_disabled'])

type Misura = () => number | undefined

interface Pagina {
  start: string
  end?: string
  misura?: Misura
}

function corpo(righe: RigaWeb[]) {
  return { format: 2, device_time: Math.floor(Date.now() / 1000), rows: righe }
}

/**
 * Torna `segnaPagina(start, end, misura)`, da chiamare a ogni `relocated`
 * di epub.js. `misura` conta i caratteri della pagina, e si chiama solo se
 * le righe sono accese.
 */
export function useRigheDelLettoreWeb(bookId: number, abilitato: boolean) {
  const { data: me } = useMe()
  const righeRef = useRef<RigheDelLettoreWeb | null>(null)
  const ultimaRef = useRef<Pagina | null>(null)

  const apri = useCallback((p: Pagina) => {
    const righe = righeRef.current
    if (!righe?.attivo) return
    righe.segnaPagina(p.start, p.end, p.misura?.())
  }, [])

  const segnaPagina = useCallback((start: string, end?: string, misura?: Misura) => {
    ultimaRef.current = { start, end, misura }
    apri(ultimaRef.current)
  }, [apri])

  const userId = me?.id
  useEffect(() => {
    if (!abilitato || !userId || !bookId) return
    let finito = false
    let allineato = false
    let inVolo = false
    let intestazioni: Record<string, string> = {}
    let ferma: { start: string; end?: string; chars?: number } | null = null
    const righe = new RigheDelLettoreWeb(userId, bookId)

    function esito(data: { confirmed_up_to: number; reason?: string | null }, prima: number) {
      if (data.reason && SPENTE.has(data.reason)) {
        righe.spegni(data.confirmed_up_to)
        righeRef.current = null
      } else if (!data.reason) {
        righe.confermate(data.confirmed_up_to)
        // Nessuna riga confermata: la numerazione non attacca più (un altro
        // browser con lo stesso token, una memoria tornata indietro). Si
        // riallinea prima del prossimo invio.
        if (data.confirmed_up_to < prima) allineato = false
      }
    }

    async function allinea(): Promise<boolean> {
      try {
        const { data, response } = await api.GET('/api/v1/readings/state')
        if (response.status === 409) {
          // Non è una sessione del browser: niente righe da questa scheda.
          righe.spegni(0)
          righeRef.current = null
          return false
        }
        if (!data) return false
        righe.allinea(data.last_n)
        allineato = true
        return true
      } catch {
        return false
      }
    }

    async function manda() {
      if (inVolo || finito) return
      if (!allineato && !(await allinea())) return
      const lotto = righe.daMandare()
      if (lotto.length === 0) return
      inVolo = true
      try {
        const { data } = await api.POST('/api/v1/readings', { body: corpo(lotto) })
        if (data) esito(data, lotto[0].n)
      } catch {
        // Senza rete: le righe restano in coda, e partono al giro dopo.
      } finally {
        inVolo = false
      }
    }

    function mandaAllaChiusura() {
      if (!allineato || !intestazioni.Authorization) return
      const lotto = righe.daMandare(PER_INVIO_ALLA_CHIUSURA)
      if (lotto.length === 0) return
      // La risposta non si legge (la pagina se ne va): le righe restano in
      // coda e alla prossima apertura il server le dà per doppie, cioè
      // confermate.
      void fetch(withBackendUrl('/api/v1/readings'), {
        method: 'POST', keepalive: true,
        headers: { ...intestazioni, 'Content-Type': 'application/json' },
        body: JSON.stringify(corpo(lotto)),
      }).catch(() => {})
    }

    function quandoCambiaLaVisibilita() {
      if (!righe.attivo) return
      if (document.visibilityState === 'hidden') {
        const p = righe.sospendi()
        ferma = p ? { start: p.start, end: p.end, chars: p.chars } : null
        mandaAllaChiusura()
      } else {
        righe.riprendi(ferma)
        ferma = null
      }
    }

    function quandoLaPaginaSeNeVa() {
      righe.chiudiLibro()
      mandaAllaChiusura()
    }

    // Safari rimette la pagina dalla cache (bfcache) senza ricaricarla:
    // il libro chiuso al pagehide si riapre, con una sessione nuova.
    function quandoLaPaginaTorna(e: PageTransitionEvent) {
      if (!e.persisted || righeRef.current !== righe || righe.attivo) return
      righe.apriLibro()
      if (ultimaRef.current) apri(ultimaRef.current)
    }

    void (async () => {
      const preferenze = await leggiPreferenze()
      if (finito || !preferenze?.righeDalLettoreWeb) return
      intestazioni = await authHeaders().catch(() => ({}))
      if (finito) return
      righeRef.current = righe
      righe.apriLibro()
      if (ultimaRef.current) apri(ultimaRef.current)
      await allinea()
      if (!finito) void manda()
    })()

    const giro = window.setInterval(() => void manda(), OGNI_QUANTO_MS)
    document.addEventListener('visibilitychange', quandoCambiaLaVisibilita)
    window.addEventListener('pagehide', quandoLaPaginaSeNeVa)
    window.addEventListener('pageshow', quandoLaPaginaTorna)
    return () => {
      window.clearInterval(giro)
      document.removeEventListener('visibilitychange', quandoCambiaLaVisibilita)
      window.removeEventListener('pagehide', quandoLaPaginaSeNeVa)
      window.removeEventListener('pageshow', quandoLaPaginaTorna)
      // Si cambia libro, o si esce dal lettore senza chiudere la pagina.
      righe.chiudiLibro()
      mandaAllaChiusura()
      finito = true
      if (righeRef.current === righe) righeRef.current = null
    }
  }, [abilitato, userId, bookId, apri])

  return segnaPagina
}
