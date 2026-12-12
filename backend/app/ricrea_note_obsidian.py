"""
Chiede ai vault di Obsidian di **ricreare da zero** le note di un libro, o di
tutti (7.9, Q41 e Q46).

    docker compose exec backend python3 -m backend.app.ricrea_note_obsidian --libro 123
    docker compose exec backend python3 -m backend.app.ricrea_note_obsidian --tutti
    docker compose exec backend python3 -m backend.app.ricrea_note_obsidian --utente anna --libro 123

**Da zero: che cosa fa.** Il plugin di Obsidian tiene un file per libro con le
note di Kolibre, e dentro ci si scrive anche a mano. «Importa» e «Reimporta
tutto» rifanno il file tenendo quello che e' scritto a mano. Questo comando
serve quando si vuole di piu': **buttare il file e rifarlo da capo**.

Il server non puo' scrivere nel vault. Il comando registra una **richiesta**, e
ogni vault collegato a quell'account, alla sua prossima importazione:

  1. sposta il file vecchio nel **cestino del vault** (la cartella `.trash`):
     niente si perde davvero, la versione vecchia si recupera da li';
  2. ricrea il file con tutte le note del server, come se fosse la prima
     volta: **quello che c'era scritto a mano in quel file non c'e' piu'**
     nel file nuovo.

Ogni vault esegue la richiesta una volta sola; un vault che non si apre per
30 giorni non la esegue piu'. Un libro bloccato dalla pagina degli appunti
(«non mandarlo») non si tocca.

Chi ha la riga di comando del server puo' gia' tutto (vedi invita.py):
nessun controllo in piu'.
"""

import argparse
import os
import sys


def _prepara_i_percorsi() -> None:
    """Per chi lo lancia per percorso invece che come modulo (vedi invita.py)."""
    qui = os.path.dirname(os.path.abspath(__file__))
    radice = os.path.dirname(os.path.dirname(qui))
    if radice not in sys.path:
        sys.path.insert(0, radice)


if __package__ in (None, ""):
    _prepara_i_percorsi()
    from backend.app import database                               # noqa: E402
    from backend.app.invita import _scegli_lutente                 # noqa: E402
    from backend.app.logging_utils import log_message              # noqa: E402
    from backend.app.services import book_records                  # noqa: E402
    from backend.app.services import ricrea_note_obsidian as R     # noqa: E402
else:
    from . import database
    from .invita import _scegli_lutente
    from .logging_utils import log_message
    from .services import book_records
    from .services import ricrea_note_obsidian as R


def main(argv=None) -> int:
    pezzi = argparse.ArgumentParser(
        prog="python3 -m backend.app.ricrea_note_obsidian",
        description="Chiede ai vault di Obsidian di spostare nel cestino del "
                    "vault il file delle note di un libro (o di tutti) e di "
                    "ricrearlo da zero alla prossima importazione.",
    )
    quale = pezzi.add_mutually_exclusive_group(required=True)
    quale.add_argument("--libro", type=int, default=None,
                       help="Il numero del libro in Kolibre (quello nell'indirizzo della sua pagina).")
    quale.add_argument("--tutti", action="store_true",
                       help="Tutti i libri. Va detto apposta: non e' il comportamento di difetto.")
    pezzi.add_argument("--utente", default=None,
                       help="A nome di quale account. Si puo' omettere solo se sul server "
                            "c'e' un account solo.")
    scelte = pezzi.parse_args(argv)

    db = database.SessionLocal()
    try:
        utente = _scegli_lutente(db, scelte.utente)
        if scelte.libro is not None:
            if book_records.library_of(db, scelte.libro) is None:
                raise SystemExit(f"Non c'e' nessun libro col numero {scelte.libro}.")
        numero = R.chiedi(db, utente.id, scelte.libro)
        nome = utente.username
    finally:
        db.close()

    cosa = f"book {scelte.libro}" if scelte.libro is not None else "all books"
    log_message("info", "appunti",
                f"Terminal: asked the Obsidian vaults of '{nome}' to trash and recreate the notes "
                f"of {cosa} (request {numero}).")
    print()
    print(f"    Richiesta {numero} registrata per l'account «{nome}».")
    print(f"    Libro: {scelte.libro if scelte.libro is not None else 'tutti'}")
    print("    Alla prossima importazione ogni vault collegato sposta il file nel")
    print("    suo cestino e lo ricrea da zero. Vale 30 giorni.")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
