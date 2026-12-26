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
  The last one written wins. The status is `reading_status` (`reading`,
  `complete`, `abandoned`) with `reading_status_date`, the day it was set
  (`YYYY-MM-DD`, the reader's own day). KOReader keeps only the day, so a
  plugin may also send `reading_status_seen_at`: the UTC instant
  (`2026-12-23T21:44:00Z`) at which it first saw that status, noted even
  offline and sent later. Send it only when the day of the status is today
  on the reader: for a status set on an earlier day the moment is not
  known, and the server works it out (see
  [Reading your rows](readings.md#when-you-finished-a-book)). A `complete`
  with a new day is a new entry in the history of finished books, also
  when the book was read before.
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
  characters (`POST /api/v1/device-sync/readings`, or format 1 at
  `POST /api/v1/device-sync/reading-chars/incremental`);
- dictionaries (`GET /api/v1/device-sync/dictionaries/{language}/manifest`);
- diagnostics (`POST /api/v1/device-sync/diagnostics`), the books folder
  inventory (`POST /api/v1/device-sync/inventory`), page counts
  (`POST /api/v1/device-sync/pages`);
- recognising unknown files (`POST /api/v1/device-sync/scan-unmatched` by
  fingerprint, `POST /api/v1/device-sync/identify-file` by content) and
  adding one to a library (`POST /api/v1/device-sync/books/upload`).

## Reading rows

A reader plugin can send **reading rows**: one row for each thing the
reader did while reading, written on the reader and sent later. The server
keeps them as they arrive and, in the background, turns the positions into
characters from the start of the book. This is the raw material of the
reading statistics: sessions, time and characters read are computed from
the rows, and can be computed again when the rules change.

Optional, and KOReader's today. The rest of this section is for anyone
writing a plugin for another reader.
To read the rows back, yours from every source, see
[Reading your rows](readings.md).

### Format 1 (KOReader plugin up to 1.2)

`GET /api/v1/device-sync/reading-chars/state` says where to start:

    {"since": 1765880000, "rows": 1471, "format_version": 1}

`since` is an epoch second: the newest row the server holds for **this**
reader, minus one day, or 0 when it holds none. The overlap is on purpose:
a row is written when a page is *left*, so a row can be written late with
an earlier time. Rows sent twice are dropped by the server. `rows` is how
many rows the server holds for this reader.

`POST /api/v1/device-sync/reading-chars/incremental` sends up to 2,000 rows:

    {"format_version": 1,
     "fields": ["genere", "istante", "durata", "pagina", "totale_pagine",
                "caratteri", "xp_inizio", "xp_fine", "impronta",
                "biblioteca", "libro"],
     "rows": [["p", 1765881234, 42, 12, 248, 1530,
               "/body/DocFragment[9]/body/p[10]/text().0",
               "/body/DocFragment[9]/body/p[14]/text().88",
               "4c1f0e…", "", 43]],
     "unreadable_rows": 0}

Rows are arrays in the order of `fields`, with `""` for a missing value.
`fields` and `unreadable_rows` (rows the reader could not read back from
its own file) are informative: the server does not use them. A
`format_version` the server does not know is refused as a whole. The
fields:

| field | meaning |
|---|---|
| `genere` | `p`, a page; `n`, a footnote popup; anything else is refused |
| `istante` | when the page (or popup) was opened, epoch seconds, reader's clock |
| `durata` | seconds on it; a missing or negative value is refused |
| `pagina`, `totale_pagine` | the reader's page and page count at that moment |
| `caratteri` | characters on the page, as the reader counts them |
| `xp_inizio`, `xp_fine` | where the page starts and where the next page starts (KOReader xpointers); for a note, the callout and where the note is (kept as the note's target, not as an end) |
| `impronta` | the file's fingerprint |
| `biblioteca` | always empty since plugin 1.1.0; format 2 drops it |
| `libro` | the book id; unused while `biblioteca` is empty |

The answer:

    {"status": "ok", "rows_added": 12, "duplicates": 3, "rejected": 0,
     "watermark": 1765881234, "rows_total": 1483, "reason": null}

The reader then deletes its rows older than `watermark`, the newest time
the server holds. `reason` is set only when the whole send was refused
(`unknown_format_version: ...`, `rows_not_a_list`); then `rows_total` is
null.

**Known limits of format 1**, which format 2 fixes:

- the reader deletes by **time**, not by row: a row the server refused is
  deleted anyway, and is lost;
- the book is found from the fingerprint only, because `biblioteca` is
  empty; a book the server did not send has neither a fingerprint nor a
  book id in its rows, and those rows are never matched to a book;
- one batch per sync: a reader that was offline for long sends 2,000 rows
  per sync;
- no sessions: opening, closing, suspend and resume are not recorded;
- PDFs and comics are not recorded (they have no xpointers).

### Format 2

The format for new plugins. Format 1 stays accepted while readers still run
a plugin that speaks it.

Each row has its own **number**, `n`, given by the reader: it always
grows and is never reused. The server confirms **by number**: "I have
everything up to `n`". The reader deletes only what is confirmed.

| field | meaning | required |
|---|---|---|
| `n` | row number on this reader | yes |
| `session` | session number on this reader | yes |
| `type` | `open`, `close`, `suspend`, `resume`, `page`, `note` | yes |
| `at` | start time, epoch seconds, reader's clock | yes |
| `duration` | seconds; 0 for `open`, `close`, `suspend`, `resume` | yes |
| `book_id` | the book in Kolibre | yes |
| `fingerprint` | the file's fingerprint | yes for KOReader |
| `start`, `end` | position in the text, in the reader's own address | if the reader knows it |
| `address_type` | `xpointer`, `cfi`, … | with `start` |
| `chars` | characters, as the reader counts them | if the reader knows it |
| `page`, `pages` | the reader's page and page count | only without a position (PDF, comics) |
| `target` | for a `note`: where the note itself is (the link's target); `start` is the callout in the text | only on `note` rows |

Not in the row: the reader, which the token says; the origin (`plugin`,
`web`, `koreader_import`), which the server adds; the library, which is
gone.

A session runs from an `open` (book opened, or reader woken up) to a
`close` (book closed, or reader suspended). If the battery dies, the
session ends with its last row.

The exchange:

- `GET /api/v1/device-sync/readings/state` answers `{"format": 3,
  "last_n": 1482, "server_time": 1766300000}`. A reader without its own
  counter, freshly installed or reset, starts from `last_n + 1`.
  `format` is the newest row format the server takes.
- `POST /api/v1/device-sync/readings` sends up to 2,000 rows,
  `{"format": 3, "device_time": 1766300004, "rows": [...]}`, and gets back
  `{"confirmed_up_to": 1490, "added": 8, "duplicates": 0,
  "rejected": [{"n": 1487, "reason": "unknown_type"}],
  "server_time": 1766300000, "reason": null}`.

A row, as an object:

    {"n": 1483, "session": 57, "type": "page", "at": 1766299001,
     "duration": 42, "book_id": 43, "fingerprint": "4c1f0e…",
     "start": "/body/DocFragment[9]/body/p[10]/text().0",
     "end": "/body/DocFragment[9]/body/p[14]/text().88",
     "address_type": "xpointer", "chars": 1530}

A field not in the table refuses the row (`unknown_field`), and so does
`target` on a row that is not a `note`. A note has no `end`: KOReader has
no way to give where a note ends, so `chars` (the characters shown in the
popup) is its measure. The other
reasons a row is refused: `unknown_type`, `missing_session`,
`invalid_time`, `invalid_duration` (also a non-zero duration on `open`,
`close`, `suspend`, `resume`), `negative_duration`, `missing_book`,
`unknown_book`, `missing_address_type`, `invalid_address`,
`invalid_number`, `invalid_fingerprint`, and `missing_n` (a row without a
positive `n`: it is kept, but cannot be confirmed).
- `confirmed_up_to` is the highest `n` such that every row up to it was
  taken, or refused **and kept** by the server with its reason. A missing
  row stops the confirmation there, and the reader sends it again.
- A row with an `n` already confirmed is a duplicate: it is dropped, not
  refused.
- The reader sends batch after batch in the same sync until nothing is
  left, or until a batch does not move the confirmation.
- `device_time` lets the server note how far the reader's clock is from
  its own. Nothing is corrected: the difference is stored with the rows.
  When `n` grows while `at` goes back, the server logs `clock_went_back`
  and keeps the rows as they are.
- `reason` is set only when the whole send is refused
  (`unknown_format: …`, `rows_not_a_list`, `too_many_rows`): nothing is
  taken, and the confirmation stays where it was.
- `book_id` is accepted only for a book this reader holds, or one its
  fingerprint points to.


### Format 3

The same rows and fields as format 2, sent with `"format": 3` (plugin
1.3.2 onwards). Only the meaning of a `page` row's `duration` changes:

- **format 2**: the page stays open while a footnote popup is open over
  it, so the page's `duration` includes the time of the `note` rows
  opened over it. Summing pages and notes counts that time twice;
- **format 3**: while a note is open, the page stops counting. A page
  open 120 s with a note open over it for 30 s gives a `page` row of
  90 s and a `note` row of 30 s. A page change, a suspend or closing the
  book while a note is still open closes the note too, so a popup that
  never reports its closing cannot leave the page stopped.

The server takes 2 and 3 the same way and stores the format on each row
(`format` in `GET /api/v1/readings`): whoever adds up time reads it to
know whether a page already includes its notes. Each send carries one
format; a reader with rows of both formats in its file sends them in
separate batches. A server that does not know format 3 refuses the whole
send (`unknown_format: 3`): nothing is confirmed, and the reader keeps
the rows and sends them again at the next sync.


### From the web reader

The EPUB reader in the frontend sends the same format 2 rows to
`POST /api/v1/readings`, with the browser's session token instead of a
reader token; `GET /api/v1/readings/state` gives `last_n`. Each browser
is a source of its own, with its own numbering. A request made with
something other than a browser session gets `409 web_session_required`.

- Rows are taken only when both are on: the server switch for the web
  reader (`reading.web_reader_tracking` in the settings) and the
  person's `web_reading_rows` preference (off at first). Otherwise
  nothing is taken, and `reason` says which one is off:
  `web_reader_tracking_disabled` or `web_reading_rows_disabled`.
- `book_id` is accepted for a book the person can read.
- Pages carry the CFIs where they start and end, with
  `"address_type": "cfi"`, and `chars` counted by the browser between
  the two. The server cannot convert a CFI into characters yet: the row
  keeps it as it came, with the conversion state `unsupported_address`.
- The web reader's reading sessions and coverage map are gone (contract
  3): its reading rows are the record of what was read.
