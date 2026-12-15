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
