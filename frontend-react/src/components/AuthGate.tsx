import { useEffect, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { ensureAuthToken, kolibreRisponde, loginConEsito, onSessionExpired, prendiAvvisoDiUscita, troppiTentativi } from '@/lib/auth'
import { indirizzoDelBackend } from '@/lib/backendUrl'
import { KolibreLogo } from '@/components/KolibreLogo'
import { useLingua } from '@/lib/i18n'

// Gate a livello di app: prova prima il login silenzioso (stesse
// credenziali placeholder del Vue esistente, se già presenti in
// localStorage per QUESTA origine); se fallisce — credenziali di default
// sbagliate, o nessuna credenziale salvata perché questo frontend vive su
// un'origine diversa (porta separata) e quindi NON condivide il
// localStorage del Vue esistente — mostra una schermata di login reale
// invece di un fallimento invisibile con app vuota.
export function AuthGate({ children }: { children: ReactNode }) {
  const { t } = useLingua()
  const [status, setStatus] = useState<'checking' | 'authenticated' | 'needs-login'>('checking')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  // Il logout di prima non e' arrivato al server (S6): si dice una volta.
  const [avvisoUscita] = useState(() => prendiAvvisoDiUscita())
  const queryClient = useQueryClient()

  useEffect(() => {
    ensureAuthToken().then((token) => setStatus(token ? 'authenticated' : 'needs-login'))
  }, [])

  // La sessione scade anche ad app aperta (il token dura 7 giorni): al primo
  // 401 si torna qui, invece di restare dentro un'app che non può più
  // chiedere niente al server.
  useEffect(() => onSessionExpired(() => setStatus('needs-login')), [])

  // Prima di chiedere la password: risponde Kolibre all'indirizzo del
  // backend? Se no, lo si dice subito, con l'indirizzo per esteso, invece di
  // lasciar scrivere una password che non puo' arrivare da nessuna parte.
  const [irraggiungibile, setIrraggiungibile] = useState(false)
  const controlla = () => {
    void kolibreRisponde().then((si) => setIrraggiungibile(!si))
  }
  useEffect(() => {
    if (status === 'needs-login') controlla()
  }, [status])

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setSubmitting(true)
    setError(null)
    const { token, attesaSecondi, irraggiungibile: nonRisponde } = await loginConEsito(username, password)
    setSubmitting(false)
    if (token) {
      // `login` ha già salvato il token: da qui non passa più nessuna
      // credenziale verso localStorage. Quello che era in cache prima della
      // scadenza si rilegge: sono risposte 401, o dati di chi c'era prima.
      void queryClient.invalidateQueries()
      setStatus('authenticated')
    } else if (nonRisponde) {
      setIrraggiungibile(true)
    } else if (attesaSecondi) {
      setError(troppiTentativi(attesaSecondi))
    } else {
      setError(t('common.auth.invalidCredentials'))
    }
  }

  if (status === 'checking') {
    return <div className="flex min-h-screen items-center justify-center bg-background text-muted-foreground">{t('common.auth.checking')}</div>
  }

  if (status === 'needs-login') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <form onSubmit={handleSubmit} className="w-full max-w-xs space-y-4 rounded-xl border border-border bg-card p-6">
          <div className="flex items-center gap-2">
            <KolibreLogo className="size-6" />
            <span className="font-serif text-[17px] font-semibold">Kolibre</span>
          </div>
          <div className="space-y-2">
            <input
              autoFocus
              placeholder={t('common.auth.username')}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full rounded-md border border-border bg-background px-2.5 py-1.5 text-[13px] outline-none focus:border-primary"
            />
            <input
              type="password"
              placeholder={t('common.auth.password')}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-md border border-border bg-background px-2.5 py-1.5 text-[13px] outline-none focus:border-primary"
            />
          </div>
          {irraggiungibile && (
            <div className="space-y-2 rounded-md border border-destructive/40 p-2.5 text-[12.5px] text-destructive" role="alert">
              <p>{t('common.auth.unreachable', { url: indirizzoDelBackend() })}</p>
              <button type="button" onClick={controlla} className="underline underline-offset-2">
                {t('common.auth.retry')}
              </button>
            </div>
          )}
          {avvisoUscita && (
            <p className="rounded-md border border-border p-2.5 text-[12.5px] text-muted-foreground" role="status">
              {t('common.auth.logoutNotReached')}
            </p>
          )}
          {error && !irraggiungibile && <p className="text-[12.5px] text-destructive">{error}</p>}
          <Button type="submit" className="w-full" disabled={submitting || !username || !password}>
            {submitting ? t('common.auth.loggingIn') : t('common.auth.login')}
          </Button>
        </form>
      </div>
    )
  }

  return <>{children}</>
}
