"""
Lo scrittore del file delle note senza libro (`DATA_DIR/note-senza-libro-<data>.txt`).

**Perche' esiste** (cambio dell'id, blocco D10, piano 8.14). Due migrazioni
mettono in un file di testo le note che non possono piu' stare nel
database: la 28 quelle orfane (note di file che Kolibre non ha mai
riconosciuto), la 30 quelle che non portano a nessun libro. Fino a D10
ciascuna aveva il suo scrittore, copiato: qui ce n'e' uno solo. Il testo
del file e' lo stesso di prima, riga per riga.

Dal cestino delle biblioteche (Q13 b) lo usa anche la cancellazione per
sempre di una biblioteca (services/library_trash.py), che ci salva le note di
tutti i suoi libri prima di toglierli; per lei la testa di una nota dice anche
di chi e' (`user`), perche' le note di piu' persone finiscono nello stesso
file.

Il file e' in inglese, come ogni testo che il server scrive per chi
amministra.
"""

import os
from datetime import datetime
from typing import Iterable, Optional

from .. import config


def nuovo_percorso(data_dir: Optional[str] = None) -> str:
    """Un file che non c'e' ancora: `note-senza-libro-<oggi>.txt`, poi
    `-2`, `-3`... se il giorno ne ha gia' uno."""
    base = os.path.join(data_dir or config.DATA_DIR, f"note-senza-libro-{datetime.now().date().isoformat()}")
    percorso, n = base + ".txt", 1
    while os.path.exists(percorso):
        n += 1
        percorso = f"{base}-{n}.txt"
    return percorso


def _testa(nota: dict) -> list:
    """La riga di testa di una nota: i campi che ci sono, in quest'ordine."""
    testa = []
    for chiave, forma in (("user", "user: {}"), ("device", "device: {}"), ("chapter", "chapter: {}"),
                          ("page", "page {}"),
                          ("colour", "colour {}"), ("created", "created {}"),
                          ("deleted", "in the bin since {}"), ("durable_id", "id {}")):
        if nota.get(chiave):
            testa.append(forma.format(nota[chiave]))
    return testa


def scrivi(intestazione: Iterable[str], gruppi: Iterable[tuple]) -> str:
    """
    Scrive il file e torna il suo percorso.

    `intestazione`: le righe in cima (una riga vuota dopo e' a carico di
    chi chiama, come prima). `gruppi`: (righe del titolo del gruppo, note),
    dove ogni nota e' un dizionario con `text`, `comment` e i campi della
    testa (`user`, `device`, `chapter`, `page`, `colour`, `created`,
    `deleted`, `durable_id`), tutti facoltativi.
    """
    percorso = nuovo_percorso()
    L = list(intestazione)
    for titolo, note in gruppi:
        L += ["=" * 72, *titolo, ""]
        for nota in note:
            testa = _testa(nota)
            L.append("- " + "; ".join(testa) if testa else "-")
            L += ["  " + r for r in (nota.get("text") or "").splitlines() or [""]]
            if nota.get("comment"):
                L.append("  Note:")
                L += ["    " + r for r in nota["comment"].splitlines()]
            L.append("")
    os.makedirs(os.path.dirname(percorso), exist_ok=True)
    with open(percorso, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
    return percorso


def raggruppa(righe: Iterable, chiave, titolo, nota) -> list:
    """Da righe ordinate ai gruppi di `scrivi`: un gruppo nuovo a ogni cambio
    di `chiave(riga)`, col titolo `titolo(riga)` e le note `nota(riga)`."""
    gruppi, corrente = [], object()
    for r in righe:
        k = chiave(r)
        if k != corrente:
            corrente = k
            gruppi.append((titolo(r), []))
        gruppi[-1][1].append(nota(r))
    return gruppi
