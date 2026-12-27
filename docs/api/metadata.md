# A book's metadata

A book in Kolibre has the fields Calibre knows (title, authors, series,
publisher, date, languages, identifiers, description, tags) and a few more
that describe **the edition** you have: its subtitle, who translated or
edited it, the publisher's collection it belongs to, and the facts of the
work it comes from. Every field also says where its value came from.

This page names those fields, says how to change them, and how to look a
book up in the external sources.

## The fields

All of them are in `GET /api/v1/books/{book_id}`, and change with
`PATCH /api/v1/books/{book_id}`: send only the fields you want to change;
`null` (or `[]`) clears one.

| field | what it is |
|---|---|
| `title`, `subtitle` | the title, and the subtitle as a field of its own |
| `authors` | the authors, in order |
| `contributors` | everyone else who worked on the book, with a role (below) |
| `publisher` | the publisher |
| `collection`, `collection_number` | the publisher's collection and the number in it, as printed (`"512"`, `"XII"`): text, not a number |
| `series`, `series_index` | a series of books that belong together (a cycle, a trilogy): not a collection |
| `pub_date` | the date of this edition |
| `first_published` | the year the work was first published: a number |
| `languages` | the languages of this edition, as codes (`ita`, `eng`) |
| `original_title`, `original_language` | the work's title in its original language, and that language's code (`rus`) |
| `identifiers` | `{type: value}`: `isbn`, and the identifiers of the sources (`sbn`, `bnf`, `dnb`, `lccn`, `openlibrary`, `google`, `wikidata`) |
| `description` | the description, as HTML |
| `tags` | genres and subjects |

A **collection** is the publisher's (Biblioteca Adelphi, Oxford World's
Classics); a **series** is the books' own (the volumes of a trilogy). One
does not replace the other: a book can have both, and most have neither.

### Contributors

`contributors` is the whole list, in order. Each one has a `name` and a
`role`, a [MARC relator code](https://www.loc.gov/marc/relators/relaterm.html),
the same code catalogues and EPUB files use:

| `role` | who |
|---|---|
| `trl` | translator |
| `edt` | editor (of an edition, an anthology) |
| `wpr` | writer of a preface |
| `aui` | author of an introduction |
| `aft` | author of an afterword |
| `ann` | annotator |
| `ill` | illustrator |

Contributors are names on the book, not authors: they do not appear among
the authors, nor get an author page. Sending a role not in the table, or a
contributor without a name, is `422 validation_error`.

```sh
curl -X PATCH -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  "$KOLIBRE/api/v1/books/42" -d '{
    "subtitle": "A study of a revolution",
    "contributors": [{"name": "Anna Bianchi", "role": "trl"}, {"name": "Marco Neri", "role": "aui"}],
    "collection": "Biblioteca", "collection_number": "512",
    "original_title": "Il titolo originale", "original_language": "ita", "first_published": 1971
  }'
```

The edition's fields change one book at a time: `POST /api/v1/books/bulk-update`
refuses them (`422`).

## Where a value came from

`field_sources` says, for each field set since Kolibre records it, where
its value came from:

```json
"field_sources": {
  "title": {"source": "hand", "by_hand": true, "set_at": "2026-12-22T10:41:07Z"},
  "publisher": {"source": "Open Library", "by_hand": true, "set_at": "2026-12-22T10:43:30Z"}
}
```

- `source` is `hand` (typed by a person), `file` (read from the book's
  file) or the name of the external source the value was taken from.
- `by_hand` is true when a person chose it: typed it with `PATCH`, or
  picked it among the candidates of a search with `apply-metadata`. It is
  false for what Kolibre fills in by itself.

- Identifiers are recorded one type at a time, as `identifiers:<type>`
  (`identifiers:sbn`, `identifiers:lccn`...), besides `identifiers`: a
  book can have its SBN code from a catalogue and its Google id from
  Calibre. Only the ones from a source go into the EPUB (see
  [In the file](#in-the-file)). The ISBN is not among them.

A field that is not listed has a value from before this was recorded (an
import, an older version): its origin is not known.

## Looking a book up

`POST /api/v1/books/{book_id}/metadata-candidates/fetch` asks the external
sources about the book, by its title and author, and by its ISBN when it
has one. It answers with the
candidates, best first (the one with the book's own ISBN comes first), and
with how each source went:

```json
{
  "book_id": 42, "found": true, "cached": false,
  "candidates": [{"candidate_id": 0, "source": "Open Library", "title": "...", "level": "edition", "...": "..."}],
  "sources": [{"name": "ISBN", "status": "ok", "detail": ""},
              {"name": "Open Library", "status": "ok", "detail": ""},
              {"name": "Wikidata", "status": "slow", "detail": "did not answer within 15 seconds"}]
}
```

- Each source says `fields_found` (how many fields its best candidate
  has) and `candidates_found`; a candidate has `page_url`, the book's page
  on one of its sources, when that source has one.
- The search by ISBN is listed as a source of its own, `ISBN`; a library
  catalogue asked about a book with an ISBN looks it up by the ISBN first
  (in its 10- and 13-digit forms), then by title and author.
- `status` is `ok`, `error`, `quota` (the source's daily limit is used up),
  `slow` (it did not answer in time), `paused` (it paused itself after
  repeated failures, see below) or `not_configured` (it needs a key that
  is not there). `ok` also means "answered, found nothing".
- A source that was not asked because the search had already found every
  field, or one that is off, is not listed.
- `level` is `work` when the values describe the work and not an edition
  (Wikidata): such a candidate has only the work's fields
  (`original_title`, `original_language`, `first_published`) and genres.
- A candidate joins what several sources say about the same edition: the
  same ISBN (10 or 13 digits), or, when one of them has none, a similar
  title and author (accents, transliterations such as Chekhov and Čechov,
  subtitles are allowed for) with a compatible year and publisher. Each
  field comes from the source trusted most for it: publisher, year,
  collection and translators from the library catalogues, the description
  from Google Books, the cover from Open Library, the work's fields from
  Wikidata. `field_sources` says, field by field, where each value came
  from; applying it records that source (`field_sources` of the book).
- `confidence` (on the whole search) is `sure` when there is a single
  edition among the candidates and its ISBN is the book's, `doubtful`
  otherwise: then the person should choose.
- A candidate has the edition's fields too (`subtitle`, `contributors`,
  `collection`, `collection_number`, `original_title`, `original_language`,
  `first_published`) when its source knows them: the library catalogues do.
- The result is kept for 30 days: asking again with the same title, author
  and ISBN gives it back (`cached: true`) without asking the sources;
  `{"refresh": true}` asks them again. `GET .../metadata-candidates` reads
  it without searching.

Nothing changes on the book until you apply a candidate:

```sh
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  "$KOLIBRE/api/v1/books/42/apply-metadata" -d '{"candidate_id": 0, "fields": ["publisher", "pub_date"]}'
```

`fields` picks the fields of the candidate to take, the edition's
included; without it, all of them. A wrong value (a contributor with a
role not in the table) is `422 validation_error`, and nothing is written.
With `"only_empty": true` only the fields the book has empty are filled: a
field that already has a value is never overwritten, and identifiers are
added only for the types the book does not have. A field written in the body as well (`"publisher": "..."`) wins over
the candidate's, and is recorded as typed by hand.

`GET /api/v1/books/{book_id}/cover-candidates?isbn=...` looks for covers
by ISBN; it saves nothing.

## A staged item

An item waiting in the import list (`/api/v1/ingest`) is searched and
filled the same way, before it becomes a book:

- `POST /api/v1/ingest/{ingest_id}/metadata-candidates/fetch` (by the
  item's title, author, ISBN and language) and
  `GET /api/v1/ingest/{ingest_id}/metadata-candidates`;
- `POST /api/v1/ingest/{ingest_id}/apply-metadata`, with the same body as
  for a book. The fields the item has (title, authors, description, tags,
  language, date, ISBN, cover) change at once; the others (publisher, the
  sources' identifiers, the edition's fields) wait, listed in
  `pending_fields`, and go to the book when the item is imported, with
  where each came from.

The search and the waiting fields go away when the item is imported or
discarded.

An item created from an ISBN (`POST /api/v1/ingest/from-isbn`) is looked
up by itself, in the background. When the search is `sure` (a single
edition, with that ISBN) its empty fields are filled in, and what the item
cannot hold waits for the import; on the book, those fields are recorded
with `by_hand` false. When it is not sure, nothing is applied: the item's
`metadata_proposal` is `to_confirm`, and the candidates are in
`GET .../metadata-candidates`. While the search runs (`lookup_in_progress`)
the item cannot be imported: `409 ingest_item_searching`.

An item with candidates to confirm is not imported either until a person
chooses: `409 ingest_item_to_confirm`, and a bulk import skips it (the
skipped items are in `skipped_to_confirm`). Choosing one is
`apply-metadata`; choosing none is
`POST /api/v1/ingest/{ingest_id}/metadata-candidates/dismiss`, after which
the item imports with the data it has, those of its file.

## The sources

| key | source | what it knows best | strong in |
|---|---|---|---|
| `sbn` | SBN, the catalogue of the Italian libraries | the edition: publisher, year, collection, translator | Italian |
| `bnf` | Bibliothèque nationale de France | the edition, with the original title and language | French |
| `dnb` | Deutsche Nationalbibliothek | the edition, with the translator's role | German |
| `loc` | Library of Congress | the edition, with subjects | English |
| `open_library` | Open Library | editions and covers | English |
| `google_books` | Google Books | descriptions and covers | |
| `wikidata` | Wikidata | the work: original title and language, first publication | |

Google Books works without a key, through its older keyless feed; with a
free API key (`GOOGLE_BOOKS_API_KEY` in the server's `.env`, see
`.env.example`) it uses the official API. The key stays in the server's
environment: no route reads or writes it. Commercial sites (shops,
Goodreads) are not sources: their terms forbid collecting their data.

Covers by ISBN come from Open Library, Internet Archive and Google Books.

The sources are asked **one after the other**: first the search by the
book's ISBN, then the sources that are on, those strong in the book's
language first and the others in the order of the settings. The search
stops as soon as the best candidate has every field. Each source has its
own time limit, and the whole search one of 30 seconds.

`GET /api/v1/system/metadata-sources` lists them, in that order:

```json
{"items": [
  {"key": "open_library", "name": "Open Library", "kind": "catalog", "level": "edition",
   "languages": ["eng"], "fields": ["title", "author", "isbn", "..."], "needs_key": false,
   "configured": true, "enabled": true, "position": 0,
   "health": {"state": "ok", "consecutive_failures": 0, "paused_until": null,
              "last_ok_at": "2026-12-22T10:41:07Z", "last_failure_at": null, "last_failure": null,
              "last_check_at": "2026-12-22T04:00:12Z", "last_check_ok": true, "last_check_fields": 7}}
]}
```

- `health.state` is `ok`, `failing` (some failures in a row), `paused`,
  `broken` (its last check failed) or `unknown` (never used).
- A source that fails five times in a row (an error, a block, a timeout)
  **pauses itself for an hour**: searches skip it and say so. A good
  answer resets the count; a used-up daily quota does not count.
- Every day Kolibre checks the sources used in the last week with their
  test book; an administrator can check one now with
  `POST /api/v1/system/metadata-sources/{key}/check`.
- A source's answer to a question is kept for 7 days, and asked again only
  after; errors are not kept. Between two requests to the same source
  there is always a pause, so that it does not block Kolibre.

Which sources are on, and their order, are in the settings
(`GET`/`PATCH /api/v1/settings`, section `metadata`): send the sources in
the order you want, each with `enabled`; those you leave out keep their
place after them.

```sh
curl -X PATCH -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  "$KOLIBRE/api/v1/settings" \
  -d '{"metadata": {"sources": [{"key": "google_books"}, {"key": "wikidata", "enabled": false}]}}'
```

An unknown source is `422 unknown_metadata_source`. Only administrators
change the settings.

## In the file

What you change is written into the book's EPUB as well (see
[The metadata inside your EPUBs](../../README.md#the-metadata-inside-your-epubs)),
the edition's fields included, in the form Calibre and the readers know:

| field | in the EPUB |
|---|---|
| `contributors` | `dc:contributor`, with the role as a MARC code (EPUB 3: a `role` meta; EPUB 2: `opf:role`). Never `dc:creator`, which readers take for an author |
| `subtitle` | EPUB 3 only: a second `dc:title` with `title-type` subtitle. Calibre shows it as «Title: Subtitle» |
| `identifiers` of the sources | `dc:identifier` with the type (`sbn:...` in EPUB 3, `opf:scheme` in EPUB 2), for `sbn`, `bnf`, `dnb`, `lccn`, `oclc`, `openlibrary`, `google`, `wikidata`. Only those Kolibre's sources found (`field_sources` has `identifiers:<type>` from a source): identifiers that came with a Calibre library, or that you changed by hand, stay in Kolibre only. They are added to the ones the file has, never removed |

Only fields with a place in the EPUB's own metadata, read right by the
readers, go into the file: `original_title`, `original_language`,
`first_published` and the collection (`collection`, `collection_number`)
stay in Kolibre. KOReader would show a collection as a series. A
collection the file already has is left as it is.
An empty field leaves the file as it is.

### The cover

The cover is kept in Kolibre. It goes into the EPUB too only when you ask,
for the cover you are applying: the box «Write the cover into the EPUB file
too», `cover_in_file: true` in the body of
`POST /api/v1/books/{book_id}/apply-metadata`, together with the cover
(`cover_url`, or a candidate's cover among `fields`). It is a question of
the moment, like replacing the author found by a search: it holds for that
request only, it is off every time the window opens, and Kolibre does not
remember it. Without a cover in the same request, or for a book without an
EPUB, it is `422 validation_error`; a cover that cannot be downloaded is not
applied, and nothing goes into the file. When it is written:

- if the file declares a cover (EPUB 3 `cover-image`, EPUB 2
  `<meta name="cover">`), that image is replaced, with the same name. A
  cover in another format is converted to it. Kolibre's cover is a JPEG
  (see «A cover of your own» below; one stored before that rule can still
  be a PNG, and is converted the same way), so a PNG or WebP cover loses
  nothing, while a GIF one is reduced to 256 colours (the log says so);
- if the file has none, one is added: an entry next to the OPF, an item in
  the manifest and the `cover` meta. No cover page is added to the spine;
- an SVG cover, or one the file declares but does not have, is left alone.

The chapters are never touched, so the chapter fingerprint (positions,
highlights) stays the same; the file's fingerprint changes, and a copy
already on a reader becomes a conflict in Interventions, as for the
metadata. Any other rewrite of the file, for other fields, leaves the cover
the file has: one written this way stays, and a cover changed later in
Kolibre without the box stays in Kolibre. A PDF's cover, and that of a book
without a file, stays in Kolibre.

### A cover of your own

When no source has the right cover, you can give it yourself:

- **an address:** `cover_url` in the body of
  `POST /api/v1/books/{book_id}/apply-metadata`, as for a found cover. Only
  `https` addresses outside the local network are fetched, and every
  redirect is checked again. A cover that cannot be used does not stop the
  other fields; the answer says whether it was applied (`cover_applied`)
  and, if not, why (`cover_error`, one of the codes below, or
  `invalid_image_url` for the address and `image_download_failed` for the
  download);
- **a file:** `PUT /api/v1/books/{book_id}/cover`, multipart, with the
  image in `file` and, if you want it in the EPUB too, `cover_in_file=true`
  (the same box, for this time only). The answer is the book's detail.

The same check holds for both. The image must be a jpg, png, webp or gif,
and the type is read from the content, not from the name or the declared
type; SVG is never accepted. It must be at most 5 MB
(`413 cover_too_large`), and declare at most 40 million pixels
(`422 image_too_many_pixels`): a small file can declare huge dimensions,
and decoding it would take gigabytes of memory. Anything else is
`422 unsupported_image_format`. An image over 5 MB is refused while it
arrives, both an upload and a download from an address: a declared
`Content-Length` over the limit is refused before reading the body, and a
body without one stops being read at the limit.
When the image is refused, nothing is written.

The cover is stored the way Calibre stores it, whatever its source (an
upload, an address, a source, an import): `cover.jpg` is always a JPEG. A
JPEG in RGB or greyscale, upright and within 1650x2200 pixels, stays
byte for byte; anything else is turned upright by its EXIF orientation,
converted to RGB (a CMYK one too), put on a white background if it has
transparency (a GIF keeps its first frame), scaled down within 1650x2200
keeping its proportions (never up), and saved as a JPEG of quality 90,
without its EXIF. `GET /api/v1/books/{book_id}/cover` declares the file's
real type, read from its first bytes: a cover stored before this rule can
still be a PNG.
