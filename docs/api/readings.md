# Reading your rows

The reading rows are what your e-readers and the web reader write while you
read: one row for each page seen and each note opened, and one each time a
book is opened, closed, put aside or taken up again. The KOReader import
adds the history an e-reader had before the plugin wrote rows. How rows are
written and sent is in [Writing a reader plugin](device-sync.md#reading-rows);
this page is about reading them back.

They are the raw material of the reading statistics: sessions, time and
characters read are computed from them.

## Who sees what

Everyone sees only their own rows and their own sources, an administrator
too: reading rows are private. Any credential of yours works (a browser
token, an app token, a session token); an e-reader's device token does not
(`401`).

## The sources

`GET /api/v1/readings/sources` lists where your rows come from:

```json
{
  "items": [
    {"id": 3, "type": "device", "name": "Kobo in the kitchen", "deleted_at": null,
     "last_sent_at": "2026-12-20T22:41:07Z"},
    {"id": 7, "type": "device", "name": "Old Kindle", "deleted_at": "2026-11-03T09:00:00Z",
     "last_sent_at": "2026-11-02T22:15:00Z"},
    {"id": 12, "type": "web", "name": "Safari on the laptop", "deleted_at": null,
     "last_sent_at": "2026-12-21T08:02:51Z"}
  ]
}
```

- `type` is `device` (an e-reader) or `web` (one browser with the web
  reader: each browser is a source of its own). The history imported from
  an e-reader's KOReader statistics is in that e-reader's own source: its
  rows say so with `origin` `koreader_import`.
- `name` is the name the e-reader or browser had, and stays after it is
  gone. A deleted e-reader keeps its source and its rows, with `deleted_at`.
- `last_sent_at` is the last time the source sent rows; `null` if never.
- The list is short and comes whole, without pages.

## What the statistics count

Each person chooses what their statistics pages count, in
`statistics` of `GET` and `PATCH /api/v1/users/me/preferences`
(Settings › Statistics in the web interface):

```json
{"statistics": {"min_speed": 6000, "max_speed": 110000, "excluded_sources": [7],
                "web_reader_counts": true, "book_page": "finished"}}
```

| field | meaning |
|---|---|
| `min_speed`, `max_speed` | characters per hour: a row slower than `min_speed` (the e-reader left on) or faster than `max_speed` (pages skimmed) is not reading; from 0 to 1,000,000, and `min_speed` below `max_speed` |
| `excluded_sources` | the `id`s of `device` sources from the list above whose rows do not count; yours only, deleted ones too |
| `web_reader_counts` | whether the web reader's rows count, for every browser at once |
| `book_page` | `finished`: a book's statistics page only for books marked read; `all`: for every book |

A `PATCH` changes only the fields it sends. A speed out of range or not a
whole number, `min_speed` not below `max_speed` (counting the one not
sent), an excluded source that is not one of your e-readers, or `null` is
`422 validation_error`, and nothing changes.

These settings never change the rows: a row outside the limits, or from a
source that does not count, stays here, with every other. A client that
computes statistics reads the settings and leaves those rows out of its
sums. The limits are provisional for now; suggested ones, from your own
usual speed, will come later.

## A map of the book

`GET /api/v1/books/{book_id}/toc/characters` gives the EPUB's table of
contents in the same characters as `char_start` and `char_end` of the
rows, so that time and reading can be put on a map of the book:

```json
{"status": "ok", "book_chars": 512004,
 "entries": [
   {"order": 0, "title": "Part one", "level": 1, "char_start": 1830, "char_end": 240117, "exact": true},
   {"order": 1, "title": "Chapter 1", "level": 2, "char_start": 1830, "char_end": 61402, "exact": true}
 ]}
```

- An entry ends where the next entry that is not one of its children
  starts, or at the end of the book: a part contains its chapters.
- `exact` is false when the entry's anchor was not found in its file; it
  is then placed at the start of that file.
- `status` is `ok`, or `no_toc` (the file has no readable table of
  contents: no entries, but `book_chars` is there), `not_epub`,
  `book_missing` (the file is not on the server) or `failed`.
- Anyone who can read the book can ask; it is worked out from the
  server's copy of the file, not from anyone's readings.

Highlights carry the same measure: `char_start`, `char_end` and
`book_chars` in `GET /api/v1/highlights`. They are there once the server
has placed the highlight on the text of its copy (highlights from an
e-reader); they are null for a highlight whose place was set by hand or by
the web reader, for now.

## When you finished a book

`GET /api/v1/readings/finished` lists every time you finished a book
(`book_id` for one book), oldest first:

```json
{"items": [
  {"book_id": 42, "day": "2026-12-10", "at": "2026-12-10T21:41:00Z", "precision": "seen",
   "source": "device", "device_id": 3, "reconstructed": false}
]}
```

An entry is written when an e-reader declares the book `complete` with a
day it had not declared before (so a book read again counts again; the
same status sent again, or by a second e-reader on the same day, does
not), and when you tick «Read» on the site. Unticking «Read» removes
nothing. The entries of a book in the trash, or of a book of a library in
the trash, are left out while it is there: they come back when it is
restored.

KOReader saves only the day a book was marked finished, so the time comes
from what is known, and `precision` says how, from the most precise:

| precision | `at` is |
|---|---|
| `manual` | when you ticked «Read» on the site |
| `seen` | when the e-reader's plugin saw the book become finished (`reading_status_seen_at`, sent even after being offline) |
| `received` | when the server received the status, if that was on the declared day |
| `from_reading` | the end of your last reading of that book around that day that reached past 95% of it |
| `day` | null: only the day is known |

«On the declared day» allows three hours either side of it, since the
server does not know the e-reader's time zone. `reconstructed` is true for
the entries rebuilt, once, from the last «Read» there was before this
history existed.

## The rows

`GET /api/v1/readings` answers with your rows in the order they were read,
by `at` and then by `id`, a page at a time with a cursor
([Conventions](conventions.md#lists-that-keep-growing-the-cursor)).

| parameter | meaning |
|---|---|
| `book_id` | only the rows of this book |
| `source` | only the rows of this source, an `id` from the list above |
| `from` | rows read at or after this instant (ISO 8601) |
| `to` | rows read before this instant (ISO 8601) |
| `limit` | rows per page: 500 if not given, at most 2,000 |
| `cursor` | the `next_cursor` of the page before |

- `from` and `to` are on `at`, the time on the reader's own clock.
- A source that is not yours, or does not exist, is
  `404 reading_source_not_found`.
- A `limit` over 2,000, an instant that is not ISO 8601, or a cursor that
  was changed is `422 validation_error`.

All your rows are there, from every source, also those whose book is gone
from Kolibre (`book_id` is `null`) and those not yet converted into
characters. Rows the server refused when they were sent are not: they are
not readings. The rows of a book in the trash, or of a book of a library in
the trash, are left out while it is there: they come back when it is
restored.

## All of them, light

`GET /api/v1/readings/compact` takes the same filters and the same cursor
as `GET /api/v1/readings`, and gives the same rows with only the fields a
client needs to compute statistics: `id`, `source_id`, `session`, `type`,
`at`, `duration`, `book_id`, `chars`, `page`, `pages`, `origin`, `format`,
`char_start`, `char_end`, `book_chars`, `conversion_status`, with the same
meaning as below. Pages are of 10,000 rows if not given, at most 20,000
(over that, `422 validation_error`). A cursor from one works with the
other. It is the way to read back everything you have read at once, as
Kolibre's statistics pages do.

## A row

The fields that come from the reader have the names of format 2
([the table](device-sync.md#format-2)); the server adds the others.

| field | meaning |
|---|---|
| `id` | the row in Kolibre |
| `source_id` | the source that wrote it |
| `n`, `session` | the row and session number on that source; `null` for the KOReader import and format 1 |
| `type` | `open`, `close`, `suspend`, `resume`, `page`, `note` |
| `at` | when, on the reader's clock |
| `duration` | seconds; 0 for `open`, `close`, `suspend`, `resume` |
| `book_id` | the book in Kolibre, or `null` |
| `fingerprint` | the file's fingerprint, when the reader sent it |
| `start`, `end`, `address_type` | the position in the text, as the reader gave it (`xpointer`, `cfi`) |
| `target` | for a `note`: where the note itself is |
| `chars` | characters, as the reader counted them |
| `page`, `pages` | the reader's page and page count, for rows without a position |
| `origin` | `plugin`, `web`, `koreader_import` |
| `format` | the format the row came in: 1 or 2 |
| `char_start`, `char_end`, `book_chars` | the position in characters from the start of the book, and the book's length, counted by the server |
| `conversion_status` | how the conversion into characters went, below |
| `clock_offset` | seconds, the reader's clock minus the server's, when the row arrived |
| `received_at` | when the server received it |

`at` is never corrected: if a reader's clock was wrong, `clock_offset` says
by how much.

`conversion_status`:

| value | meaning |
|---|---|
| `null` | not converted: either waiting (the server converts in the background), or nothing to convert, as for an `open`, a `close` or a PDF page, which stay `null` |
| `exact` | converted; `char_start` and `book_chars` are set, `char_end` too when the end is known |
| `no_text` | the page has no text to count (a cover, an empty divider): the time is kept, the characters are none |
| `book_missing` | the book's file was not there; the server tries again for a while |
| `not_epub` | the book is not an EPUB |
| `unsupported_address` | the server cannot convert this kind of address yet (the web reader's CFI); the row keeps it as it came |
| `failed` | the conversion went wrong |

Unless a row is `exact`, `char_start`, `char_end` and `book_chars` are `null`;
`chars`, the reader's own count, is there when the reader sent it.

## Example

```sh
curl -H "Authorization: Bearer $TOKEN" \
  "$KOLIBRE/api/v1/readings?book_id=42&from=2026-12-01T00:00:00Z&limit=2"
```

```json
{
  "items": [
    {"id": 9120, "source_id": 3, "n": 1483, "session": 57, "type": "page",
     "at": "2026-12-01T21:14:02Z", "duration": 42, "book_id": 42,
     "fingerprint": "4c1f0e…", "start": "/body/DocFragment[9]/body/p[10]/text().0",
     "end": "/body/DocFragment[9]/body/p[14]/text().88", "address_type": "xpointer",
     "target": null, "chars": 1530, "page": null, "pages": null, "origin": "plugin",
     "format": 2, "char_start": 182340, "char_end": 183925, "book_chars": 512004,
     "conversion_status": "exact", "clock_offset": -3, "received_at": "2026-12-01T22:03:11Z"},
    {"id": 9121, "source_id": 12, "n": 88, "session": 14, "type": "page",
     "at": "2026-12-01T21:20:40Z", "duration": 35, "book_id": 42, "fingerprint": null,
     "start": "epubcfi(/6/20!/4/2/18)", "end": "epubcfi(/6/20!/4/2/30)", "address_type": "cfi",
     "target": null, "chars": 1410, "page": null, "pages": null, "origin": "web",
     "format": 2, "char_start": null, "char_end": null, "book_chars": null,
     "conversion_status": "unsupported_address", "clock_offset": 0,
     "received_at": "2026-12-01T21:21:10Z"}
  ],
  "next_cursor": "eyJhdCI6MTc5NjE2MDA0MDAwMDAwMCwiaWQiOjkxMjF9"
}
```

Ask again with `cursor=eyJhdCI6…` and the same filters, until `next_cursor`
is `null`.
