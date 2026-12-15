# Writing a reader plugin

The routes under `/api/v1/device-sync/...` are the e-readers' side of
Kolibre: a plugin on the reader keeps its books, positions and highlights
in step with the server. They were made for KOReader, and the KOReader
plugin uses them every day: **stable for KOReader, experimental for other
readers**. If you write a plugin for another reader, expect to ask for
changes, and tell us what you need.

## The words

- **Device token**: the e-reader's own credential, `kolibre_tok_...`. It
  acts for the e-reader's owner, on the device-sync routes and on the
  book files and covers they point to.
- **Copy**: one book, in one format, on this e-reader. Its **key** is
  `"<book_id>:<FORMAT>"` (`"43:EPUB"`), and the server tracks each copy
  with a `copy_id`.
- **Manifest**: the plugin's own list of the copies it holds, with their
  key, path and fingerprint. The server never sees the reader's disk: it
  sees the manifest.
- **Fingerprint**: how a file is recognised, computed from its bytes (below).
- **Session**: one sync, from the handshake to `finish`.

## Pairing

1. The person registers the e-reader in the web interface
   (`POST /api/v1/devices`). The answer carries the `device_token`, shown
   once only.
2. The person types (or pastes) the token into the plugin, which keeps it.
3. The plugin checks it with `GET /api/v1/device-sync/me`: `200` with the
   e-reader as the server sees it, or `401` if the token is wrong or was
   revoked.

Every call sends `Authorization: Bearer kolibre_tok_...`.

## The fingerprint

A file is recognised by KOReader's «partial MD5»: an MD5 over at most twelve
blocks of 1024 bytes, read at fixed positions in the file. It never looks
inside the book, only at its bytes, so it is cheap on a slow device even for
a large file.

1. The positions are: 0, then 1024 × 4ⁿ for n = 0, 1, … 10 — that is 0,
   1024, 4096, 16384, 65536, 262144, 1048576, 4194304, 16777216,
   67108864, 268435456, 1073741824.
2. For each position in order, seek there and read up to 1024 bytes.
3. If nothing could be read (the file ends before that position), stop.
4. Otherwise add the bytes read to the MD5 — even if they are fewer than
   1024 (the block where the file ends counts).
5. The fingerprint is the MD5 in lowercase hexadecimal, 32 characters.

In Python:

```python
import hashlib

def fingerprint(path):
    md5 = hashlib.md5()
    with open(path, "rb") as f:
        for position in [0] + [1024 * 4 ** n for n in range(11)]:
            f.seek(position)
            block = f.read(1024)
            if not block:
                break
            md5.update(block)
    return md5.hexdigest()
```

The first position is 0, not 256: KOReader writes the positions as
`lshift(1024, 2*i)` for `i = -1 … 10`, and in LuaJIT `lshift(1024, -2)` is
0, not 1024 ÷ 4.

This is KOReader's `util.partialMD5`, in
[frontend/util.lua](https://github.com/koreader/koreader/blob/9192014d8bd82a91dc1012473be0f238dedfdb54/frontend/util.lua#L1111-L1128)
at release v2026.07.1 (commit `9192014d`). KOReader's own tests give two
files to check an implementation against: `leaves.epub` must give
`59d481d168cca6267322f150c5f6a2a3` and `tall.pdf`
`41cce710f34e5ec21315e19c99821415` (both in the
[test-data](https://github.com/koreader/test-data) repository). Kolibre's
server gives both, and KOReader e-readers in daily use are recognised by the
server with this fingerprint.

## One sync, from start to end

### 1. Handshake

`POST /api/v1/device-sync/handshake`, with:

```json
{
  "protocol": 2,
  "plugin_version": "1.0.14",
  "trigger": "manual",
  "library_token": "6a1e0b9c3d2f4e5a8b7c6d5e4f3a2b1c",
  "managed_books": [
    {"book_id": 42, "format": "EPUB", "hash": "83d5c57abe63fbc6e8f6379e8a29215a",
     "path": "/mnt/onboard/Books/Mira Calloway/The Lighthouse Almanac.epub", "pages": 212}
  ],
  "missing_books": []
}
```

- `managed_books` is the manifest: every copy the plugin holds. A copy the
  plugin cannot tie to a book yet goes without `book_id`, with its `hash`.
- `missing_books` are copies whose file is gone from the reader
  (`{book_id, format}`).
- `library_token` is the one of the last handshake. If nothing changed on
  the reader, send it back and leave out `managed_books`: when it still
  matches, the server skips comparing the whole list (a light sync).

The answer (see `/docs` for every field) says what to do:

- `sends`: books to download, each with its `copy_id` and `download_url`;
- `removes`: copies to remove; `forced` ones must go whatever the
  e-reader's `delete_policy`; the others follow it (`ask` the reader,
  `auto`, or `never`);
- `moves`: copies that stay but change key (from `from` to `to`);
- `settings`, `server_pages`, `delivered_at`, `dictionaries`,
  `stats_purges`, `restore_request`: extras a plugin can use or ignore.

Errors at this step:

- `426 plugin_too_old`: the plugin is older than this server accepts;
- `409 sync_session_open`: another sync of this e-reader is still open (for
  up to ten minutes); try again later, or close it with `finish`;
- `409 key_conversion_required`: the manifest still uses the keys of
  Kolibre 1.x (`library`, `calibre_book_id`). Convert it first with
  `POST /api/v1/device-sync/key-conversion` and
  `POST /api/v1/device-sync/key-conversion/ack`. A new plugin never meets
  this.

### 2. Download, remove, rename — and report

Download each book of `sends` from its `download_url` (with the device
token), save it, and report the outcomes to
`POST /api/v1/device-sync/ack`, a few at a time:

```json
{
  "session_id": "0c6f1d2e9a8b4c7d8e9f0a1b2c3d4e5f",
  "downloads": [{"copy_id": 7, "ok": true, "path": "/mnt/onboard/Books/Mira Calloway/Notes from a Quiet Harbour.epub",
                 "hash": "9e107d9d372bb6826bd81d3542a419d6", "pages": 198}],
  "deletions": [],
  "file_results": []
}
```

- `downloads`: `{copy_id, ok, path, hash, pages}`, or `{copy_id, ok: false,
  error}`. A download not acknowledged is offered again at the next sync.
- `deletions`: `{copy_id, result}`, with `result` `deleted` or `missing`
  (the copy is gone either way), `declined` (the reader said no) or
  `error` (with `error`).
- `file_results`: the renames, `{kind: "move", copy_id, result, path}`,
  with `result` `moved` or `failed`.

The answer counts what the server `applied` and `skipped`. Sending the same
outcome twice does no harm.

### 3. Positions and highlights

- `PUT /api/v1/device-sync/progress`: the position in a book, by key
  (`book_id` and `format`) or by fingerprint (`hash`), with `percentage`
  (0 to 1) and, optionally, the reader's own position and reading status.
  The last one written wins.
- `GET /api/v1/device-sync/progress`: where the same person got to, on any
  of their e-readers. With `is_own_device` false, offer it; do not jump
  there without asking.
- `POST /api/v1/device-sync/highlights`: the highlights read from the
  reader, each with the copy's key (or `hash` and `path`) and its text,
  note, chapter, page and position. One already received at the same place
  is updated, not doubled; highlights of files the server does not
  recognise stay on the reader (`not_collected`).

### 4. Finish

`POST /api/v1/device-sync/finish` with the `session_id` and `outcome`
(`ok`, `partial` or `error`; optional, the server works it out otherwise).

## The catalog

`GET /api/v1/device-sync/catalog?library=reading-room` lists a library's
books for browsing on the reader, in pages (`exclude_on_device=true` leaves
out what the reader has). `GET /api/v1/device-sync/libraries` lists the
libraries the owner can read. A book downloaded from the catalog is
reported with `POST /api/v1/device-sync/books/delivered`, so that the server
manages it from then on; one the reader no longer wants with
`POST /api/v1/device-sync/books/removed`.

## Required and optional

A plugin needs: `me`, `handshake`, the downloads, `ack`, `finish`. Positions,
highlights and the catalog are what make it useful.

The rest is KOReader's, and optional for any other reader:

- backups of the reader's settings (`GET /api/v1/device-sync/backups/state`,
  `POST /api/v1/device-sync/backups`) and restoring them on another reader
  (`POST /api/v1/device-sync/restore-requests`);
- KOReader's reading statistics (`GET /api/v1/device-sync/stats/state`,
  `POST /api/v1/device-sync/stats/incremental`) and readings measured in
  characters (`POST /api/v1/device-sync/reading-chars/incremental`);
- dictionaries (`GET /api/v1/device-sync/dictionaries/{language}/manifest`);
- diagnostics (`POST /api/v1/device-sync/diagnostics`), the books folder
  inventory (`POST /api/v1/device-sync/inventory`), page counts
  (`POST /api/v1/device-sync/pages`);
- recognising unknown files (`POST /api/v1/device-sync/scan-unmatched` by
  fingerprint, `POST /api/v1/device-sync/identify-file` by content) and
  adding one to a library (`POST /api/v1/device-sync/books/upload`).
