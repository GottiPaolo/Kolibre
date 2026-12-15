// Il colore di ogni stato, in un posto solo.
//
// Gli stati sono quelli di v1, in inglese, come li manda il server (dal
// 15/12/2026: fino a li' la pagina li riceveva tradotti in italiano).
//
// Lo usano la tabella (etichette e filtri) e la pagina di un libro: due
// mappe separate si sarebbero scostate al primo stato nuovo, e uno stato
// senza colore non si vede male — si vede **senza bordo**, che è il modo più
// silenzioso di sbagliare. `prove/stati_degli_appunti.py` pretende che ogni
// stato del server abbia la sua voce qui.
export const COLORE_DELLO_STATO: Record<string, string> = {
  conflict: 'border-destructive/40 bg-destructive/10 text-destructive',
  not_created: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-400',
  outdated: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-400',
  pending: 'border-primary/40 bg-primary/10 text-primary',
  in_sync: 'border-border bg-muted/50 text-muted-foreground',
  deleted_by_you: 'border-border bg-muted/50 text-muted-foreground',
  locked: 'border-border bg-muted/50 text-muted-foreground',
}

/** Lo stato di una singola nota. Stessa ragione, stesso posto. */
export const COLORE_DI_UNA_NOTA: Record<string, string> = {
  conflict: 'border-destructive/40 bg-destructive/10 text-destructive',
  never_delivered: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-400',
  to_update: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-400',
  edited_by_you: 'border-primary/40 bg-primary/10 text-primary',
  removed_by_you: 'border-border bg-muted/50 text-muted-foreground',
  in_sync: 'border-border bg-muted/50 text-muted-foreground',
}
