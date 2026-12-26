# The Kolibre API

This guide is for whoever writes a client for Kolibre: a script, a plugin,
an app, a reader. It explains what the reference cannot: the words, the
order of the calls, and the rules every route shares.

## Kolibre, seen from a client

The Kolibre server does everything: it keeps the libraries, reads the
books, follows the e-readers. Every client — the web interface, the Calibre,
Obsidian and KOReader plugins, your script — talks to it only through this
API, under `/api/v1`. There is no other door.

## The words

- **Library**: a collection of books, Calibre-compatible. Named in
  addresses by its `slug` (`reading-room`).
- **Book**: one work in a library, with its metadata. Its `book_id` is
  unique in the whole installation.
- **Format**: one file of a book (`EPUB`, `PDF`, ...). A book can have
  several.
- **Fingerprint**: how an e-reader recognises a file, computed from its
  content.
- **E-reader** (device): a reader registered to a person, with its own token.
- **Copy**: one book, in one format, on one e-reader.
- **Highlight**: a passage of a book, with an optional note. Highlights
  belong to the person who made them.
- **Job**: work that takes longer than a request; see
  [Long-running work](jobs.md).

## The first call

`GET /api/v1/system/version` needs no token:

```sh
curl https://kolibre.example.org/api/v1/system/version
```

```json
{"version": "v2.0.0", "commit": "3f9c2ab", "api": 3, "min_client_version": "1.0.0"}
```

`version` is the release running on the server; `api` is the version of
the contract. A client checks `api`. `commit` is the full commit hash the
server was built from, or `null` when it is not known.

## The reference

Every server publishes its own reference, open without a token:

- `/docs`: every operation, with its parameters, answers and errors, and
  examples for the operations this guide uses;
- `/redoc`: the same, in another layout;
- `/openapi.json`: the schema itself, to generate a client. A copy is
  kept next to this guide, in [openapi.json](openapi.json), so it can be
  read without a server.

`/docs` and `/redoc` load their page from the internet: on a server
without access to the internet they stay blank. `/openapi.json` always
works.

## Access

Every call except the one above sends a token in the header,
`Authorization: Bearer <token>`. A program gets one without knowing the
person's password: the person creates a pairing code in the web interface
(`POST /api/v1/pairing/invites`), and the program exchanges it for its own
token (`POST /api/v1/pairing/redeem`). Every kind of credential, and how
long it lasts, is in [Access](authentication.md).

## Stability

Within `/api/v1`, routes and fields are only added, never removed or
changed in meaning. A change that breaks a client is a new version of the
contract (`api` changes), announced in the release notes under «API
changes». A route taken away answers `410 route_gone`, with a message
saying where its data is now.

Contract 3 (December 2026), from contract 2:

- `GET /api/v1/authors/{author_id}/reading-stats` no longer has
  `books_read`, `total_time_seconds`, `chars_read`, `sessions_count`,
  `first_read_at` and `last_read_at`; it has `book_ids`. Reading time and
  characters are counted from your reading rows of those books
  ([Readings](readings.md)).
- The chart builder's routes (the saved charts under `stats/charts`) are
  gone and answer 410.
- The read suggestions of Interventions (the books that look read, under
  `interventions/read-suggestions`) are gone and answer 410: a book you
  finish on your e-reader is marked read by itself, and any other you mark
  by hand (`read` in `PATCH /api/v1/books/{book_id}`).
- The routes that read the old reading sessions are gone and answer 410:
  `stats/summary`, `stats/sessions`, `stats/timeline`,
  `stats/highlight-intensity` and the reading statistics of a book
  (`reading-stats` under `books/{book_id}`).
  Reading statistics are computed from your reading rows
  ([Readings](readings.md)).
- The statistics recompute (`stats/recompute`), which rebuilt the reading
  sessions and their cache, is gone and answers 410. With the sessions gone, the
  deletion summaries (of a book, of a library in the trash, of a person)
  no longer count `sessions`, those of a book and of a library no longer
  count `coverage` (the coverage maps went with them), and the device's
  backup upload
  (`POST /api/v1/device-sync/backups`) no longer answers `stats`.
- `POST /api/v1/books/titles` gives each book's `authors` (in the book's
  order) and `page_count`; `POST /api/v1/stats/foreign-readings/assign`
  gives `rows_added` and `pages_added`, and no longer `sessions_added`.

The routes of the e-readers (`/api/v1/device-sync/...`) are stable for
KOReader, which they were made for, and experimental for other readers.

## Chapters

- [Access](authentication.md): the credentials, how a program gets one,
  how long each lasts.
- [Conventions](conventions.md): errors and all their codes, pages,
  dates, files.
- [Long-running work](jobs.md): the operations that answer `202` with a
  job, and how to follow one.
- [Recipes](recipes.md): short examples with `curl`.
- [A book's metadata](metadata.md): the fields of a book and of its
  edition, where each value came from, and looking a book up in the
  external sources.
- [Reading your rows](readings.md): your reading rows and their sources,
  read back page by page.
- [Writing a reader plugin](device-sync.md): pairing an e-reader, the
  fingerprint, and one sync from start to end.
