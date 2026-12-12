"""
Le richieste di ricreare da zero le note di Obsidian (7.9, Q41 e Q46).

**Da zero.** Il plugin di Obsidian scrive un file per libro con le note di
Kolibre, e dentro quel file la persona scrive anche cose sue. «Importa» e
«Reimporta tutto» rifanno il file tenendo quello che e' scritto a mano.
A volte serve di piu': buttare il file e rifarlo da capo. Deciso il 9/12:
lo chiede **un comando dell'istanza** sul server
(`python3 -m backend.app.ricrea_note_obsidian`), e il plugin, al giro dopo,
**sposta il file vecchio nel cestino del vault** e lo ricrea. Niente si
perde davvero: la versione vecchia sta nel cestino.

**Dove si tiene la richiesta.** In `app_settings`, una chiave per persona,
senza migrazione: una lista di richieste, ciascuna col suo numero che cresce,
il libro (o nessuno, cioe' tutti) e la data.

**Perche' un numero e non «eseguita».** Una persona puo' avere piu' vault
collegati. Se il primo che passa spegnesse la richiesta, gli altri non la
vedrebbero mai. Invece ogni vault ricorda nei suoi dati l'ultimo numero che
ha eseguito, ed esegue solo quelli piu' alti: tutti la eseguono, nessuno due
volte. Le richieste piu' vecchie di `GIORNI` si potano da sole (principio 4
del piano API: niente accumulo di cio' che non serve).
"""

from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from . import app_settings

#: Dopo quanti giorni una richiesta non si manda piu'. Un vault che non si
#: apre da un mese, alla riapertura, non butta file per una richiesta di cui
#: nessuno si ricorda piu'.
GIORNI = 30


def _chiave(user_id: int) -> str:
    return f"obsidian_ricrea:{int(user_id)}"


def _richieste(db: Session, user_id: int) -> dict:
    valore = app_settings.get_setting(db, _chiave(user_id), {"ultimo": 0, "richieste": []})
    if not isinstance(valore.get("richieste"), list):
        valore["richieste"] = []
    if not isinstance(valore.get("ultimo"), int):
        valore["ultimo"] = 0
    return valore


def _ancora_valide(richieste: list, adesso: datetime) -> list:
    limite = adesso - timedelta(days=GIORNI)
    tenute = []
    for r in richieste:
        try:
            quando = datetime.fromisoformat(r.get("chiesta_il"))
        except (TypeError, ValueError):
            continue
        if quando >= limite:
            tenute.append(r)
    return tenute


def chiedi(db: Session, user_id: int, book_id: Optional[int]) -> int:
    """Registra una richiesta; `book_id` None vuol dire tutti i libri.
    Torna il suo numero."""
    adesso = datetime.utcnow()
    valore = _richieste(db, user_id)
    numero = valore["ultimo"] + 1
    richieste = _ancora_valide(valore["richieste"], adesso)
    richieste.append({
        "numero": numero,
        "book_id": int(book_id) if book_id is not None else None,
        "chiesta_il": adesso.isoformat(timespec="seconds"),
    })
    app_settings.set_setting(db, _chiave(user_id), {"ultimo": numero, "richieste": richieste})
    return numero


def in_attesa(db: Session, user_id: int) -> list:
    """Le richieste ancora valide, in ordine di numero: le manda il server
    nelle istruzioni dell'inventario, e il vault esegue quelle con un numero
    piu' alto dell'ultimo che ha eseguito."""
    valore = _richieste(db, user_id)
    tenute = _ancora_valide(valore["richieste"], datetime.utcnow())
    return sorted(
        ({"numero": r["numero"], "book_id": r.get("book_id"), "chiesta_il": r.get("chiesta_il")}
         for r in tenute if isinstance(r.get("numero"), int)),
        key=lambda r: r["numero"],
    )
