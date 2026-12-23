"""
Le forme delle risposte di `/api/v1/system` e `/api/v1/plugins` (tappa 3
del piano API, sezione 4.1): la versione del server, gli indirizzi pubblici,
il registro, e tutto quello che serve a scaricare e aggiornare i tre plugin
(Calibre, Obsidian, KOReader) e le userpatch di KOReader.

**Da zero.** Fino alla 7a le rotte vecchie (`/api/kolibre/version`,
`/api/tools/...`) rispondevano con chiavi in parte italiane (`client_minimo`,
`novita`, le patch
con `nome`, `descrizione`, `dimensione`...). Queste sono le stesse risposte
con le chiavi inglesi della convenzione (sezione 3.3): le dimensioni con
l'unita' nel nome (`size_bytes`), gli istanti con la Z (`*_at`), gli elenchi
nella busta `{items, pagination}`. I file (gli zip, i sorgenti dei plugin,
le patch) restano file: non hanno una forma qui.
"""

from typing import Literal, Optional

from .schemas_v1 import Pagination, _Base


# ── Sistema ───────────────────────────────────────────────────────────────

class SystemVersion(_Base):
    """
    Chi e' questo server. `version` e' il deploy (cambia a ogni rilascio),
    `api` il contratto (cambia solo quando una rotta si rompe per i client
    scritti prima): un client guarda `api`. `commit` e' nullo quando non si
    sa. `min_client_version` e' la versione minima di client che il server
    dichiara di servire (era `client_minimo`).
    """
    version: str
    commit: Optional[str]
    api: int
    min_client_version: str


class PublicEndpoints(_Base):
    """
    Come si raggiunge questa installazione da fuori: le due porte pubbliche
    (quella dell'API, a cui parlano i plugin, e quella del sito) e, quando
    si ricavano, i due indirizzi interi. Le porte sono testo perche' arrivano
    da variabili d'ambiente che nessuno converte.
    Gli indirizzi sono nulli quando dalla richiesta non si ricavano.
    `instance_id` e' il numero di questa installazione (non un segreto): un
    client che cambia indirizzo lo confronta prima di mandare il suo token
    (services/identita_istanza.py).
    """
    api_port: str
    web_port: str
    api_base_url: Optional[str]
    web_base_url: Optional[str]
    instance_id: str


class LogPage(_Base):
    """Una pagina del registro del server: le righe in ordine di tempo, senza
    l'a capo finale. `offset` si conta dalla fine (0 = le piu' recenti)."""
    items: list[str]
    pagination: Pagination


# ── Plugin ────────────────────────────────────────────────────────────────

class PluginVersion(_Base):
    """La versione di un plugin come sta sul server; nulla se il file del
    plugin non si legge (meglio «non lo so» di un numero inventato)."""
    version: Optional[str]


class KOReaderPluginVersion(_Base):
    """La versione del plugin KOReader e che cosa cambia in quella versione
    (`release_notes`, in inglese; nullo se nessuno l'ha scritto)."""
    version: Optional[str]
    release_notes: Optional[str]


class FileChecksum(_Base):
    """L'impronta di un file del plugin e quanto pesa: servono ad accorgersi
    di uno scaricamento troncato."""
    sha256: str
    size_bytes: int


class PluginManifest(_Base):
    """Che cosa scaricare per aggiornare un plugin file per file: l'elenco
    dei file e, per ognuno, impronta e dimensione."""
    version: Optional[str]
    files: list[str]
    checksums: dict[str, FileChecksum]


class KOReaderPatch(_Base):
    """
    Una userpatch di KOReader che il server offre. `priority` e' il numero
    in testa al nome del file (KOReader le applica in quell'ordine);
    `release_notes` dice che cosa cambia, in inglese, o e' nullo.
    """
    filename: str
    name: str
    description: str
    version: str
    priority: int
    size_bytes: int
    sha256: str
    release_notes: Optional[str]


class KOReaderPatchPage(_Base):
    items: list[KOReaderPatch]
    pagination: Pagination


class PluginToken(_Base):
    """
    Un token d'applicazione vivo di chi chiede, con la versione del plugin
    che lo usa. `status`: `up_to_date`, `outdated` (la versione dichiarata
    e' piu' vecchia di quella distribuita) o `unknown` (il token non ha mai
    dichiarato un plugin; `version` e `declared_at` sono nulli).
    """
    id: int
    name: str
    version: Optional[str]
    declared_at: Optional[str]
    last_used_at: Optional[str]
    status: Literal["up_to_date", "outdated", "unknown"]


class DesktopPlugin(_Base):
    """Un plugin desktop: la versione che il server distribuisce, i token che
    hanno dichiarato quel plugin, e se almeno uno e' da aggiornare."""
    plugin: Literal["obsidian", "calibre"]
    distributed_version: Optional[str]
    outdated: bool
    tokens: list[PluginToken]


class PluginVersions(_Base):
    """I due plugin desktop e, a parte, i token che non hanno mai dichiarato
    un plugin."""
    plugins: list[DesktopPlugin]
    undeclared_tokens: list[PluginToken]


# ── Le fonti dei metadati (piano dei metadati, tappa M2) ─────────────────

class MetadataSourceHealthInfo(_Base):
    """Come sta una fonte: `ok`, `failing` (qualche fallimento di fila),
    `paused` (in pausa da se' fino a `paused_until`), `broken` (l'ultimo
    caso di prova non e' andato), `unknown` (mai usata)."""
    state: str
    consecutive_failures: int
    paused_until: Optional[str]
    last_ok_at: Optional[str]
    last_failure_at: Optional[str]
    last_failure: Optional[str]
    last_check_at: Optional[str]
    last_check_ok: Optional[bool]
    last_check_fields: Optional[int]


class MetadataSourceInfo(_Base):
    """Una fonte dei metadati: il suo contratto, se e' accesa, e come sta."""
    key: str
    name: str
    kind: str
    level: str
    languages: list[str]
    fields: list[str]
    needs_key: bool
    configured: bool
    enabled: bool
    position: int
    health: MetadataSourceHealthInfo


class MetadataSourceList(_Base):
    """Le fonti, nell'ordine delle impostazioni."""
    items: list[MetadataSourceInfo]


class MetadataSourceCheck(_Base):
    """Il caso di prova di una fonte, appena fatto."""
    key: str
    ok: bool
    fields: int
    health: MetadataSourceHealthInfo
