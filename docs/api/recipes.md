# Recipes

Short examples with `curl`. They assume two variables:

```sh
KOLIBRE=https://kolibre.example.org
TOKEN=kolibre_app_EXAMPLE_not_a_real_token   # your app token
```

## List the books of a library, page by page

First the libraries you can see, to find the `slug`:

```sh
curl -H "Authorization: Bearer $TOKEN" "$KOLIBRE/api/v1/libraries"
```

Then the books, 20 at a time:

```sh
curl -H "Authorization: Bearer $TOKEN" \
  "$KOLIBRE/api/v1/books?library_slug=reading-room&limit=20&offset=0"
```

```json
{
  "items": [
    {"id": 43, "title": "Notes from a Quiet Harbour", "authors": ["Mira Calloway"], "...": "..."},
    {"id": 42, "title": "The Lighthouse Almanac", "authors": ["Mira Calloway"], "...": "..."}
  ],
  "pagination": {"total": 2, "limit": 20, "offset": 0, "has_more": false}
}
```

While `has_more` is true, ask again with `offset` increased by `limit`.
`q` filters with Kolibre's search language (`q=tags:"=sea"`), and `sort`
orders by fields (`sort=title:asc`).

## Download a book and its cover

```sh
curl -H "Authorization: Bearer $TOKEN" -o almanac.epub \
  "$KOLIBRE/api/v1/books/42/download?format=EPUB"
curl -H "Authorization: Bearer $TOKEN" -o almanac.jpg \
  "$KOLIBRE/api/v1/books/42/cover/thumbnail"
```

The formats a book has are in its `formats`
(`GET /api/v1/books/{book_id}`). A program sends its token in the header,
as above. A link for a browser, which cannot send a header, takes a link
token instead: `POST /api/v1/auth/media-token` gives one valid five
minutes, to put in `?token=` on the download.

## Read the highlights of a book

```sh
curl -H "Authorization: Bearer $TOKEN" \
  "$KOLIBRE/api/v1/highlights?book_id=42&limit=100"
```

```json
{
  "items": [
    {
      "id": 501,
      "book_id": 42,
      "book_title": "The Lighthouse Almanac",
      "text": "The light turns, and the sea answers.",
      "note": "The opening of chapter two.",
      "chapter": "Two: The Keeper",
      "color": "yellow",
      "...": "..."
    }
  ],
  "pagination": {"total": 1, "limit": 100, "offset": 0, "has_more": false}
}
```

And to add one:

```sh
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  "$KOLIBRE/api/v1/highlights" \
  -d '{"book_id": 42, "text": "The light turns, and the sea answers.", "note": "The opening of chapter two."}'
```

Where you are in the book: `GET /api/v1/books/{book_id}/reading-position`.

## Fill in a book's edition

Who translated it, and the publisher's collection; the roles are in
[A book's metadata](metadata.md#contributors).

```sh
curl -X PATCH -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  "$KOLIBRE/api/v1/books/42" \
  -d '{"contributors": [{"name": "Anna Bianchi", "role": "trl"}], "collection": "Biblioteca", "collection_number": "512"}'
```

The answer is the book, with `field_sources` saying these fields were
typed by hand.

## Read your reading rows of a book

Where your rows come from (e-readers, browsers, the KOReader import):

```sh
curl -H "Authorization: Bearer $TOKEN" "$KOLIBRE/api/v1/readings/sources"
```

Then the rows of one book, read in December, page by page:

```sh
curl -H "Authorization: Bearer $TOKEN" \
  "$KOLIBRE/api/v1/readings?book_id=42&from=2026-12-01T00:00:00Z&to=2027-01-01T00:00:00Z"
```

```json
{
  "items": [
    {"id": 9120, "source_id": 3, "type": "page", "at": "2026-12-01T21:14:02Z", "duration": 42,
     "book_id": 42, "chars": 1530, "char_start": 182340, "char_end": 183925,
     "conversion_status": "exact", "...": "..."}
  ],
  "next_cursor": null
}
```

While `next_cursor` is not `null`, ask again with `cursor=<next_cursor>` and
the same filters. `source=3` keeps the rows of one source. Every field is
in [Reading your rows](readings.md#a-row).
