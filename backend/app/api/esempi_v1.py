"""
Gli esempi di `/docs` per le operazioni della guida (tappa 7b, Q87).

**Da zero.** Le 27 operazioni che la guida `docs/api/` usa
(`testi_v1.GUIDA`) mostrano in `/docs` un esempio di richiesta e di
risposta. Gli esempi stanno qui, in un posto solo, e `applica_esempi` li
mette sullo schema generato.

**I dati sono inventati** (`DATI`): una persona, una biblioteca, due libri e
un lettore che non esistono, mai presi da una biblioteca vera. La prova
`gli_esempi_sono_veri` costruisce un database con questi dati, chiama le 27
operazioni e controlla che le risposte vere abbiano la forma degli esempi:
un esempio che dice un campo che non c'e' piu' la fa cadere.

**I token d'esempio** hanno la forma `kolibre_xxx_EXAMPLE_...`: si vede che
non sono veri, e il controllo dei segreti della pubblicazione non li prende
per token di un lettore.

Per ogni operazione: `status` (lo stato della risposta), `params` (i
parametri in query, facoltativi), `request` (il corpo JSON, se c'e'),
`response` (il corpo JSON della risposta) oppure `content_type` (per un
file).
"""

#: Il mondo degli esempi: tutto inventato.
DATI = {
    "username": "ada",
    "password": "example-password-1",
    "library_slug": "reading-room",
    "library_name": "Reading Room",
    "books": [
        {"title": "The Lighthouse Almanac", "author": "Mira Calloway", "filler": "tide "},
        {"title": "Notes from a Quiet Harbour", "author": "Mira Calloway", "filler": "harbour "},
    ],
}

ESEMPI: dict = {
    ("GET", "/api/v1/system/version"): {"status": 200},
    ("POST", "/api/v1/pairing/invites"): {"status": 201, "request": {"name": "Reading notes script"}},
    ("POST", "/api/v1/pairing/redeem"): {
        "status": 200,
        "request": {"code": "ABCDE-FGHJK", "name": "Reading notes script", "platform": "linux"},
    },
    ("POST", "/api/v1/users/me/tokens"): {"status": 201, "request": {"name": "Nightly backup"}},
    ("POST", "/api/v1/auth/media-token"): {"status": 200},
    ("POST", "/api/v1/devices"): {"status": 201, "request": {"name": "Kitchen Kobo", "model": "kobo"}},
    ("GET", "/api/v1/libraries"): {"status": 200},
    ("GET", "/api/v1/books"): {"status": 200, "params": {"library_slug": "reading-room", "limit": 20}},
    ("GET", "/api/v1/books/{book_id}"): {"status": 200},
    ("PATCH", "/api/v1/books/{book_id}"): {
        "status": 200,
        "request": {"series": "Harbour Tales", "series_index": 1, "tags": ["essays", "sea"],
                    "publisher": "Tidewater Press", "rating": 4.5,
                    "subtitle": "Notes from a year of reading", "contributors": [{"name": "Anna Bianchi", "role": "trl"}],
                    "collection": "Pocket Classics", "collection_number": "112", "first_published": 1911},
    },
    ("GET", "/api/v1/books/{book_id}/cover/thumbnail"): {"status": 200, "content_type": "image/jpeg"},
    ("GET", "/api/v1/books/{book_id}/download"): {"status": 200, "params": {"format": "EPUB"},
                                                  "content_type": "application/octet-stream"},
    ("GET", "/api/v1/highlights"): {"status": 200, "params": {"book_id": 42, "limit": 20}},
    ("POST", "/api/v1/highlights"): {
        "status": 201,
        "request": {"book_id": 42, "text": "The light turns, and the sea answers.",
                    "note": "The opening of chapter two.", "chapter": "Two: The Keeper", "page": 18,
                    "color": "yellow"},
    },
    ("GET", "/api/v1/books/{book_id}/reading-position"): {"status": 200},
    ("POST", "/api/v1/books/bulk-convert"): {"status": 202,
                                             "request": {"book_ids": [43], "target_format": "pdf"}},
    ("GET", "/api/v1/jobs/{job_id}"): {"status": 200},
    ("POST", "/api/v1/jobs/{job_id}/cancel"): {"status": 200},
    ("POST", "/api/v1/device-sync/handshake"): {
        "status": 200,
        "request": {"protocol": 2, "plugin_version": "1.0.14", "trigger": "manual",
                    "managed_books": [], "missing_books": []},
    },
    ("POST", "/api/v1/device-sync/books/delivered"): {
        "status": 200,
        "request": {"book_id": 42, "format": "EPUB",
                    "path": "/mnt/onboard/Books/Mira Calloway/The Lighthouse Almanac.epub"},
    },
    ("POST", "/api/v1/device-sync/ack"): {
        "status": 200,
        "request": {"session_id": "0c6f1d2e9a8b4c7d8e9f0a1b2c3d4e5f",
                    "downloads": [{"copy_id": 7, "ok": True,
                                   "path": "/mnt/onboard/Books/Mira Calloway/Notes from a Quiet Harbour.epub",
                                   "pages": 212}],
                    "deletions": [], "file_results": []},
    },
    ("POST", "/api/v1/device-sync/finish"): {
        "status": 200, "request": {"session_id": "0c6f1d2e9a8b4c7d8e9f0a1b2c3d4e5f", "outcome": "ok"},
    },
    ("PUT", "/api/v1/device-sync/progress"): {
        "status": 200,
        "request": {"book_id": 42, "format": "EPUB", "percentage": 0.42,
                    "progress": "/body/DocFragment[3]/body/p[12]/text().0",
                    "reading_status": "reading", "reading_status_date": "2026-12-01"},
    },
    ("GET", "/api/v1/device-sync/progress"): {"status": 200, "params": {"book_id": 42, "format": "EPUB"}},
    ("POST", "/api/v1/device-sync/highlights"): {
        "status": 200,
        "request": {"highlights": [{
            "book_id": 42, "format": "EPUB", "text": "Every harbour keeps one light awake.",
            "comment": "", "chapter": "Two: The Keeper", "page": 19,
            "pos0": "/body/DocFragment[3]/body/p[14]/text().0",
            "pos1": "/body/DocFragment[3]/body/p[14]/text().36",
            "color": "yellow", "datetime": "2026-12-01 21:14:05",
        }]},
    },
    ("GET", "/api/v1/device-sync/catalog"): {"status": 200, "params": {"library": "reading-room", "limit": 20}},
    ("GET", "/api/v1/device-sync/me"): {"status": 200},
}


# ── Le risposte ──────────────────────────────────────────────────────────

_ALMANAC = {
    "id": 42, "uuid": "5f1c2a8e-7b3d-4e9a-9c61-2d8f0b4a7e13", "library_slug": "reading-room",
    "library_name": "Reading Room", "title": "The Lighthouse Almanac", "title_sort": "Lighthouse Almanac, The",
    "authors": ["Mira Calloway"], "author_sort": "Calloway, Mira", "series": "Harbour Tales",
    "series_index": 1.0, "tags": ["essays", "sea"], "publisher": "Tidewater Press", "languages": [],
    "identifiers": {}, "rating": 4.5, "pub_date": None, "page_count": 212, "quality_score": None,
    "formats": [{"format": "EPUB", "size_bytes": 284311}], "has_cover": True,
    "cover_thumbnail_url": "/api/v1/books/42/cover/thumbnail?v=20261201211005",
    "read": False, "reading_progress": None, "last_read_at": None, "custom_fields": {},
    "created_at": "2026-11-28T18:02:11Z", "updated_at": "2026-12-01T21:10:05Z",
}
_HARBOUR = {
    **_ALMANAC, "id": 43, "uuid": "c2e94b70-1d5a-4f38-8a2b-6e0f93d1c457", "title": "Notes from a Quiet Harbour",
    "title_sort": "Notes from a Quiet Harbour", "series": None, "series_index": None, "tags": [],
    "publisher": None, "rating": None, "page_count": 198,
    "formats": [{"format": "EPUB", "size_bytes": 251907}],
    "cover_thumbnail_url": "/api/v1/books/43/cover/thumbnail?v=20261128180214",
    "updated_at": "2026-11-28T18:02:14Z",
}
_NOTA = {
    "id": 501, "durable_id": "k7q2m9xw4d", "book_id": 42, "library_slug": "reading-room",
    "book_title": "The Lighthouse Almanac", "book_author": "Mira Calloway", "book_formats": ["EPUB"],
    "text": "The light turns, and the sea answers.", "note": "The opening of chapter two.",
    "chapter": "Two: The Keeper", "page": 18, "cfi_start": None, "cfi_end": None, "position_status": None,
    "source": "web", "device_id": None, "device_name": None, "color": "yellow", "trashed": False,
    "trashed_at": None, "created_at": "2026-12-01T21:12:40Z", "updated_at": "2026-12-01T21:12:40Z",
    # Una nota del lettore web: i caratteri arrivano dopo (statistiche A2).
    "char_start": None, "char_end": None, "book_chars": None,
}
_LAVORO = {
    "id": 128, "kind": "book.bulk_convert", "lane": "bulk", "priority": 200, "trigger_source": "api",
    "created_by_user_id": 1, "library_id": 1, "book_id": None, "ingest_id": None, "status": "queued",
    "cancel_requested": False, "attempts": 0, "max_attempts": 1, "progress_current": None,
    "progress_total": None, "progress_message": None,
    "payload": {"book_ids": [43], "target_format": "pdf", "library": "reading-room"},
    "result": None, "error_code": None, "error_message": None, "run_after_at": "2026-12-01T21:20:00Z",
    "created_at": "2026-12-01T21:20:00Z", "started_at": None, "finished_at": None, "expires_at": None,
}
_PAGINA = {"total": 2, "limit": 20, "offset": 0, "has_more": False}


#: Il dettaglio dell'almanacco: la descrizione e i dati dell'edizione
#: (metadati M1). Nomi inventati.
_EDIZIONE_DELL_ALMANACCO = {
    "description": None,
    "subtitle": "Notes from a year of reading",
    "contributors": [{"name": "Anna Bianchi", "role": "trl"}],
    "collection": "Pocket Classics", "collection_number": "112",
    "original_title": None, "original_language": None, "first_published": 1911,
    "field_sources": {"subtitle": {"source": "hand", "by_hand": True, "set_at": "2026-12-01T21:10:05Z"}},
}

RISPOSTE = {
    ("GET", "/api/v1/system/version"): {"version": "v2.0.0", "commit": "3f9c2ab", "api": 3,
                                        "min_client_version": "1.0.0"},
    ("POST", "/api/v1/pairing/invites"): {"id": 4, "code": "ABCDE-FGHJK", "name": "Reading notes script",
                                          "expires_at": "2026-12-01T21:15:00Z", "expires_in_seconds": 900},
    ("POST", "/api/v1/pairing/redeem"): {"token": "kolibre_app_EXAMPLE_not_a_real_token", "username": "ada",
                                         "token_name": "Reading notes script"},
    ("POST", "/api/v1/users/me/tokens"): {"id": 6, "name": "Nightly backup",
                                          "token": "kolibre_app_EXAMPLE_another_one", "scopes": ["full"],
                                          "created_at": "2026-12-01T21:01:30Z"},
    ("POST", "/api/v1/auth/media-token"): {"media_token": "eyJhbGciOiJIUzI1NiJ9.EXAMPLE.EXAMPLE",
                                           "expires_at": "2026-12-01T21:06:30Z"},
    ("POST", "/api/v1/devices"): {
        "id": 3, "name": "Kitchen Kobo", "model": "kobo", "hardware_id": None, "is_default": False,
        "last_sync_at": None, "last_backup_at": None, "last_seen_at": None, "plugin_version": None,
        "delete_policy": "ask", "write_folder_cover": True, "patches": [], "patches_reported": False,
        "queued_dictionaries": [], "storage_used_bytes": None, "storage_total_bytes": None,
        "storage_available_bytes": None, "backup_file_count": 0, "pending_restore_request": None,
        "supported_formats": ["EPUB", "PDF", "MOBI", "AZW3", "TXT", "MD"], "copies": [], "device_token": "kolibre_tok_EXAMPLE_not_real",
    },
    ("GET", "/api/v1/libraries"): {
        "items": [{
            "id": 1, "slug": "reading-room", "name": "Reading Room", "owner": {"id": 1, "username": "ada"},
            "shared_with": [], "position": 0, "is_default": True, "can_edit": True, "can_share": True,
            "can_delete": True, "quality_enabled": True, "fulltext_enabled": True, "books_count": 2,
            "authors_count": 1, "size_bytes": 612480,
        }],
        "pagination": {"total": 1, "limit": 1, "offset": 0, "has_more": False},
    },
    ("GET", "/api/v1/books"): {"items": [_HARBOUR, _ALMANAC], "pagination": _PAGINA},
    ("GET", "/api/v1/books/{book_id}"): {**_ALMANAC, **_EDIZIONE_DELL_ALMANACCO},
    ("PATCH", "/api/v1/books/{book_id}"): {**_ALMANAC, **_EDIZIONE_DELL_ALMANACCO},
    ("GET", "/api/v1/highlights"): {"items": [_NOTA], "pagination": {**_PAGINA, "total": 1}},
    ("POST", "/api/v1/highlights"): _NOTA,
    ("GET", "/api/v1/books/{book_id}/reading-position"): {"progress": 0.42, "cfi": None,
                                                          "device_name": "Kitchen Kobo",
                                                          "updated_at": "2026-12-01T21:14:02Z"},
    ("POST", "/api/v1/books/bulk-convert"): {"job": _LAVORO},
    ("GET", "/api/v1/jobs/{job_id}"): _LAVORO,
    ("POST", "/api/v1/jobs/{job_id}/cancel"): {**_LAVORO, "status": "cancelled", "cancel_requested": True,
                                                "finished_at": "2026-12-01T21:20:03Z",
                                                "expires_at": "2026-12-31T21:20:03Z"},
    ("POST", "/api/v1/device-sync/handshake"): {
        "session_id": "0c6f1d2e9a8b4c7d8e9f0a1b2c3d4e5f", "library_token": "6a1e0b9c3d2f4e5a8b7c6d5e4f3a2b1c",
        "ids_epoch": "book-ids-2",
        "sends": [{"copy_id": 7, "book_id": 43, "format": "EPUB", "title": "Notes from a Quiet Harbour",
                   "author": "Mira Calloway", "download_url": "/api/v1/books/43/download?format=EPUB",
                   "folder_cover_url": None, "delivery_hash": "9e107d9d372bb6826bd81d3542a419d6",
                   "server_pages": 198}],
        "removes": [], "server_pages": {}, "delivered_at": {}, "moves": [], "stats_purges": [],
        "restore_request": None, "dictionaries": [],
        "settings": {"write_folder_cover": True, "delete_policy": "ask", "report_pages": True},
    },
    ("POST", "/api/v1/device-sync/books/delivered"): {"status": "ok", "copy_id": 8},
    ("POST", "/api/v1/device-sync/ack"): {"applied": 1, "skipped": 0},
    ("POST", "/api/v1/device-sync/finish"): {"outcome": "ok"},
    ("PUT", "/api/v1/device-sync/progress"): {"status": "ok"},
    ("GET", "/api/v1/device-sync/progress"): {
        "percentage": 0.42, "progress": "/body/DocFragment[3]/body/p[12]/text().0", "device_name": "Kitchen Kobo",
        "updated_at": "2026-12-01T21:14:02Z", "is_own_device": True, "reading_status": "reading",
        "reading_status_date": "2026-12-01",
    },
    ("POST", "/api/v1/device-sync/highlights"): {"status": "ok", "created": 1, "updated": 0, "unresolved": 0,
                                                 "not_collected": 0, "kept_deleted": 0, "orphan_paths": []},
    ("GET", "/api/v1/device-sync/catalog"): {
        "items": [
            {"book_id": 43, "title": "Notes from a Quiet Harbour", "author": "Mira Calloway", "author_id": 12,
             "formats": ["EPUB"], "series": None, "series_index": 1.0, "tags": [], "rating": None,
             "pub_date": None, "has_cover": True, "size_bytes": 251907, "server_pages": 198},
            {"book_id": 42, "title": "The Lighthouse Almanac", "author": "Mira Calloway", "author_id": 12,
             "formats": ["EPUB"], "series": "Harbour Tales", "series_index": 1.0, "tags": ["essays", "sea"],
             "rating": 4, "pub_date": None, "has_cover": True, "size_bytes": 284311, "server_pages": 212},
        ],
        "pagination": _PAGINA, "ids_epoch": "book-ids-2",
    },
    ("GET", "/api/v1/device-sync/me"): {
        "id": 3, "name": "Kitchen Kobo", "model": "kobo", "hardware_id": None, "is_default": False,
        "last_sync_at": "2026-12-01T21:13:58Z", "last_backup_at": None, "last_seen_at": "2026-12-01T21:13:57Z",
        "plugin_version": "1.0.14", "delete_policy": "ask", "write_folder_cover": True,
        "storage_used_bytes": 5368709120, "storage_total_bytes": 7516192768,
        "storage_available_bytes": 2147483648,
    },
}
for _chiave, _risposta in RISPOSTE.items():
    if _chiave in ESEMPI:   # una risposta senza la sua voce la trova la prova
        ESEMPI[_chiave]["response"] = _risposta

def applica_esempi(schema: dict) -> None:
    """Gli esempi di ESEMPI sullo schema generato: il corpo della richiesta
    e la risposta del loro stato."""
    for (metodo, percorso), voce in ESEMPI.items():
        op = schema.get("paths", {}).get(percorso, {}).get(metodo.lower())
        if op is None:
            continue
        if "request" in voce:
            contenuto = (op.get("requestBody") or {}).get("content", {}).get("application/json")
            if contenuto is not None:
                contenuto["example"] = voce["request"]
        if "response" in voce:
            contenuto = (op.get("responses", {}).get(str(voce["status"])) or {}).get("content", {}) \
                .get("application/json")
            if contenuto is not None:
                contenuto["example"] = voce["response"]
