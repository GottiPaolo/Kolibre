import os

# Absolute, not relative: watchdog's file-system events report absolute paths
# regardless of what path you hand its Observer, so a relative DATA_DIR here
# made the ingest watcher and the poll-based fallback scan disagree on the
# "same" file's path string (one absolute, one relative) and both stage it as
# a separate IngestedBook row — the file got queued for import twice.
DATA_DIR = os.path.abspath(os.environ.get("DATA_DIR", "./data"))
LIBRARIES_DIR = os.path.join(DATA_DIR, "libraries")
PLUGINS_DIR = os.path.join(DATA_DIR, "plugins")
INGEST_DIR = os.path.join(DATA_DIR, "ingest")
# Copertine estratte dai file EPUB in staging (services/metadata_parser.py,
# services/watcher.py::stage_ingest_file) — cache separata da INGEST_DIR
# stesso così il watcher/poll fallback (che scansiona INGEST_DIR) non la
# scambia mai per un nuovo file da mettere in staging.
INGEST_COVERS_DIR = os.path.join(DATA_DIR, "ingest_covers")
AUTHORS_DIR = os.path.join(DATA_DIR, "authors")
BACKUPS_DIR = os.path.join(DATA_DIR, "backups")
USERS_DIR = os.path.join(DATA_DIR, "users")
# Dizionari StarDict installati (Impostazioni → Integrazioni) — vedi
# services/stardict_service.py. Un dizionario è una sottocartella per lingua
# (es. "it/") con i file .ifo/.idx/.dict(.dz)/.syn dentro.
DICTIONARIES_DIR = os.path.join(DATA_DIR, "dictionaries")
LOGS_FILE = os.path.join(DATA_DIR, "server.log")
# I registri di diagnostica che i dispositivi mandano a richiesta (il
# `crash.log` di KOReader, ripulito dal plugin: vedi
# kolibre_diagnostica.lua). **Cartella separata dai backup, e non e' un
# dettaglio**: i backup sono dati che si possono RIMETTERE su un lettore, e
# un registro finito li' in mezzo entrerebbe in un elenco di cose
# ripristinabili dove non c'entra niente.
DIAGNOSTICS_DIR = os.path.join(DATA_DIR, "diagnostics")

# The port a client on the LAN (KOReader, Calibre, Obsidian — none go through
# the frontend's nginx proxy) must use to reach this backend directly. Inside
# a container this is ALWAYS 8081 (see Dockerfile's EXPOSE/CMD) regardless of
# which host port docker-compose maps it to — so the actual value has to be
# handed in explicitly. docker-compose.yml sets this to the same BACKEND_PORT
# it uses for the host-side mapping, so the two can never drift apart.
PUBLIC_BACKEND_PORT = os.environ.get("PUBLIC_BACKEND_PORT", "8081")

# The reverse of PUBLIC_BACKEND_PORT: a client that only knows the backend's
# own address (any plugin — Calibre's "Naviga su Kolibre" is the first to
# need this) has no way to derive the frontend's port, since the two are
# independently mapped host ports with no fixed arithmetic relationship
# (docker-compose.yml's BACKEND_PORT/FRONTEND_PORT can be customized
# separately). Handed in the same way as PUBLIC_BACKEND_PORT.
PUBLIC_FRONTEND_PORT = os.environ.get("PUBLIC_FRONTEND_PORT", "8080")

# L'indirizzo con cui si raggiunge QUESTA installazione dall'esterno, se chi
# l'ha installata ne ha uno vero da dichiarare: un dominio, un nome interno,
# un proxy su una porta diversa. Serve a comporre i link condivisibili (vedi
# `services/link_condivisibile.indirizzo_base`), che finiscono dentro gli
# appunti di qualcuno e devono valere fra un anno.
#
# **Vuoto e' il caso normale, non un difetto**: senza, l'indirizzo si ricava
# dalla richiesta — il nome della macchina con cui ci si e' arrivati, piu' la
# porta del frontend — e questo basta a una installazione di casa, che e' il
# caso tipico di un'installazione di casa su un indirizzo di rete locale. Si
# dichiara solo quando il server, da dentro, non puo' sapere come lo si chiama
# da fuori.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").strip()

# L'indirizzo intero con cui i client raggiungono il BACKEND da fuori, quando
# sta dietro un proxy con un nome suo (piano della sicurezza, Q70: per esempio
# `https://kolibre-backend.casa.gopol.space`). Dietro il proxy il backend non
# sa come lo si chiama: ricostruirlo dalla richiesta darebbe `http://` e la
# porta interna. E' quello che il frontend propone nelle finestre dei plugin
# (`GET /api/v1/system/public-endpoints`, `api_base_url`). Vuoto, come prima:
# il nome della richiesta con la porta pubblica del backend.
PUBLIC_API_URL = os.environ.get("PUBLIC_API_URL", "").strip().rstrip("/")


def ensure_directories() -> None:
    for d in (LIBRARIES_DIR, PLUGINS_DIR, INGEST_DIR, INGEST_COVERS_DIR, AUTHORS_DIR, BACKUPS_DIR, USERS_DIR, DICTIONARIES_DIR, DIAGNOSTICS_DIR):
        os.makedirs(d, exist_ok=True)


def library_path(name: str) -> str:
    return os.path.join(LIBRARIES_DIR, name)
