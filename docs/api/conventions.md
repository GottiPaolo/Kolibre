# Conventions

What every route of `/api/v1` has in common. The reference for each route
is `/docs` on your server; this page is what `/docs` cannot say in one place.

## Requests

- Bodies are JSON (`Content-Type: application/json`), in UTF-8, except file
  uploads, which are `multipart/form-data`.
- Credentials go in the header: `Authorization: Bearer <token>`. Only the
  three downloads a browser opens as a link also accept a short-lived link
  token in `?token=` (see `POST /api/v1/auth/media-token`).
- A library is named by its `slug` (the `library_slug` parameter); a book by
  its `book_id`, which is unique in the whole installation, whatever library
  the book is in.

## Errors

Every error answer (4xx and 5xx) has the same shape:

```json
{
  "error": {
    "code": "book_not_found",
    "message": "Book not found",
    "details": {"book_id": 4242}
  }
}
```

- `code` is a fixed word: compare it in your program. It never changes for
  an error once published.
- `message` is a sentence in English for a person. It can change: do not
  parse it.
- `details` holds data that helps (an id, a limit); it is `{}` when there is
  nothing to add. A `422 validation_error` lists the problems one by one in
  `details.errors`, each with `loc` (where), `msg` and `type`.
- A `429 rate_limited` carries a `Retry-After` header, in seconds, and the
  same number in `details.retry_after_seconds`.
- An address of Kolibre 1.x (`/api/kolibre/...` and the others before 2.0)
  answers `410 route_gone`.

### All the codes

| Code | HTTP | Meaning |
|---|---|---|
| `admin_required` | 403 | Only an administrator can do this. |
| `already_on_device` | 409 | The book is already on that e-reader. |
| `already_queued` | 409 | The book is already waiting to be sent to that e-reader. |
| `anchor_unresolved` | 422 | No table-of-contents destination could be found at the chosen point. |
| `author_in_several_libraries` | 409 | The author has books in several libraries: rename them library by library. |
| `author_name_taken` | 409 | Another author already has this name: merge the two instead. |
| `author_not_found` | 404 | No such author, or not one you can see. |
| `author_permission_denied` | 403 | You cannot change this author. |
| `backup_file_not_found` | 404 | That file is not in the e-reader's backup. |
| `backup_not_found` | 404 | The e-reader has no backup. |
| `bad_request` | 400 | The request cannot be understood (an error without a code of its own). |
| `book_already_in_library` | 409 | The target library already has this book (the same file). |
| `book_has_no_format` | 409 | The book has no file to send. |
| `book_has_no_formats` | 404 | The book has no file. |
| `book_has_no_highlights` | 404 | You have no highlights in this book. |
| `book_identity_required` | 422 | Name the book: by `book_id` and `format`, or by fingerprint (`hash`). |
| `book_not_found` | 404 | No such book, or not one you can see. |
| `book_not_in_library` | 422 | Some of the books given are not in this library. |
| `book_not_in_trash` | 404 | The book is not in the books trash. |
| `book_not_on_device` | 404 | The book is not on that e-reader: there is nothing to remove. |
| `book_not_recognised` | 404 | Kolibre does not recognise this file. |
| `cannot_delete_self` | 403 | You cannot delete your own account. |
| `catalog_section_not_found` | 404 | The catalog section must be `authors`, `series` or `tags`. |
| `catalog_unreadable` | 500 | The catalog of the library being imported could not be read. |
| `choice_required` | 422 | Send a choice, or cancel. |
| `client_error` | 4xx | A client error (4xx) without a word of its own. |
| `conflict` | 409 | A conflict without a code of its own. |
| `conflict_not_found` | 404 | No such open conflict on your e-readers. |
| `conversion_failed` | 500 | The conversion did not succeed. |
| `copy_not_found` | 404 | No such copy on that e-reader. |
| `copy_not_removed_by_device` | 409 | The copy was not removed by the e-reader, so there is nothing to acknowledge. |
| `cover_not_found` | 404 | The book has no cover. |
| `cover_too_large` | 413 | The cover image is larger than 5 MB. |
| `decision_refused` | 409 | The decision cannot be taken; `message` says why. |
| `definition_not_found` | 404 | No definition was found for the word. |
| `device_has_no_owner` | 403 | The e-reader has no owner. |
| `device_not_found` | 404 | No such e-reader, or not one of yours. |
| `device_sync_required` | 409 | The e-reader asked by a key that now means another book: it must sync first. |
| `diagnostic_not_found` | 404 | No such diagnostic log. |
| `dictionary_file_not_found` | 404 | No such dictionary file. |
| `dictionary_not_found` | 404 | No such dictionary. |
| `dictionary_not_installed` | 409 | The dictionary is not installed on the server. |
| `dictionary_not_queued` | 404 | The dictionary is not waiting for that e-reader. |
| `dictionary_unreachable` | 503 | The dictionary's source cannot be reached. |
| `empty_body` | 422 | The request has no body. |
| `entity_type_not_found` | 404 | The entity type must be `authors`, `series`, `tags` or `publishers`. |
| `epub_required` | 422 | This works on EPUB files only. |
| `feature_unavailable` | 501 | The server lacks what this needs (for example the converter). |
| `fingerprint_already_in_library` | 409 | A book with this fingerprint is already in the library. |
| `foreign_reading_not_found` | 404 | No such reading of an unknown book. |
| `format_file_missing` | 404 | The format's file is not on disk. |
| `format_not_found` | 404 | The book does not have this format. |
| `format_not_removable` | 422 | This format cannot be removed. |
| `founder_protected` | 403 | The founder's account cannot be deleted or have its permissions changed. |
| `fulltext_disabled` | 409 | Full-text search is off for this library. |
| `fulltext_index_not_found` | 404 | The library has no full-text index yet. |
| `highlight_not_found` | 404 | No such highlight, or not one of yours. |
| `highlight_not_in_trash` | 404 | The highlight is not in the highlights trash. |
| `highlight_without_durable_id` | 422 | The highlight has no durable id yet. |
| `image_download_failed` | 502 | The image could not be downloaded from the given address. |
| `image_too_many_pixels` | 422 | The image declares more than 40 million pixels. |
| `ingest_file_not_found` | 404 | The file is not in the import area. |
| `ingest_item_not_found` | 404 | No such file in the import area. |
| `ingest_item_not_pending` | 409 | The file in the import area is no longer waiting to be imported. |
| `ingest_item_searching` | 409 | The metadata of the item are still being looked up: import it when the search is done. |
| `ingest_item_to_confirm` | 409 | The item has metadata candidates to confirm: choose one, or none of them, before importing it. |
| `internal_error` | 500 | An unexpected server error. |
| `invalid_book_ids` | 422 | `book_ids` must be a list of integers. |
| `invalid_credentials` | 401 | Wrong username or password. |
| `invalid_current_password` | 403 | The current password is wrong. |
| `invalid_file_name` | 422 | The file name is not acceptable. |
| `invalid_image_url` | 422 | The image address is not acceptable. |
| `invalid_isbn` | 422 | The ISBN's check digit is wrong. |
| `invalid_library_choice` | 422 | A choice about a deleted person's libraries that cannot be made (not theirs, or a person who does not exist). |
| `invalid_library_scope` | 422 | This statistic is about one library: name it. |
| `invalid_link_path` | 400 | This is not a Kolibre shareable path. |
| `invalid_pairing_code` | 422 | Not a pairing code: it has ten letters and digits. |
| `invalid_toc_mode` | 422 | The table-of-contents mode is not one of those accepted. |
| `invalid_wikipedia_language` | 422 | Not a Wikipedia language code. |
| `invite_not_found` | 404 | No such invite, or the pairing code is unknown or expired. |
| `invite_not_pending` | 409 | The invite was already used or withdrawn. |
| `job_already_running` | 409 | A job of this kind is already queued or running. |
| `job_not_found` | 404 | No such job, or not one you can see. |
| `job_not_retryable` | 409 | Only a failed or cancelled job can be retried. |
| `key_conversion_required` | 409 | The e-reader still uses the 1.x book keys: it must convert them first. |
| `library_folder_exists` | 409 | A folder with that name already exists among the libraries. |
| `library_in_trash` | 409 | A library with that folder is in the trash. |
| `library_name_in_trash` | 409 | A library with that name is in the trash: restore it, or delete it for good. |
| `library_name_taken` | 409 | A library with that name already exists. |
| `library_not_found` | 404 | No such library, or not one you can see. |
| `library_not_in_trash` | 404 | The library is not in the libraries trash. |
| `library_permission_denied` | 403 | You do not have the permission this needs on the library. |
| `library_required` | 422 | Choose the library. |
| `library_slug_exists` | 409 | A library with that folder already exists. |
| `library_unreadable` | 500 | The library's catalog could not be read. |
| `metadata_candidate_not_found` | 404 | No such metadata candidate. |
| `metadata_source_not_found` | 404 | No such metadata source. |
| `method_not_allowed` | 405 | The address does not accept this method. |
| `no_books` | 422 | No books given. |
| `no_ingest_items` | 422 | No files from the import area given. |
| `no_metadata_to_confirm` | 409 | The item has no metadata candidates to confirm. |
| `not_a_session_token` | 409 | Only a session token can be exchanged. |
| `not_found` | 404 | Not found (an error without a code of its own). |
| `owner_has_every_permission` | 422 | The owner already has every permission. |
| `page_count_unavailable` | 422 | Pages cannot be counted for this format. |
| `pair_not_found` | 404 | No such pair. |
| `patch_not_found` | 404 | No such KOReader patch. |
| `payload_too_large` | 413 | The request or file is too large. |
| `permission_denied` | 403 | Not allowed (an error without a code of its own). |
| `photo_not_found` | 404 | There is no photo. |
| `photo_too_large` | 413 | The image is larger than the limit. |
| `plugin_file_not_found` | 404 | No such file in the plugin. |
| `plugin_not_found` | 404 | The plugin package is not on the server. |
| `plugin_too_old` | 426 | The e-reader's plugin is older than this server accepts: update it. |
| `quality_disabled` | 409 | Quality scoring is off for this library. |
| `quality_not_found` | 404 | The book has not been scored yet. |
| `rate_limited` | 429 | Too many attempts: wait the seconds in `Retry-After`. |
| `reading_source_not_found` | 404 | No such reading source among yours. |
| `record_only_item` | 409 | The entry has no file: it is a record only. |
| `removal_pending` | 409 | The book is still on that e-reader, waiting to be removed. |
| `reserved_library_name` | 422 | The name is reserved by the web interface or the API. |
| `restore_request_not_found` | 404 | No such restore request. |
| `route_gone` | 410 | A Kolibre 1.x address: use `/api/v1` instead. |
| `same_format` | 422 | The source and target formats are the same. |
| `same_library` | 422 | The target library must differ from the source. |
| `server_error` | 5xx | A server error (5xx) without a word of its own. |
| `server_url_required` | 422 | `server_url` is required for a pre-configured download. |
| `service_unavailable` | 503 | A service the server depends on is unavailable. |
| `session_auth_required` | 403 | This needs a person's session, not an app token. |
| `source_device_not_found` | 404 | No such source e-reader. |
| `source_is_this_device` | 422 | The source e-reader cannot be the e-reader itself. |
| `staging_failed` | 500 | The file could not be put in the import area. |
| `symlink_failed` | 500 | The link to the library folder could not be created. |
| `sync_session_not_found` | 404 | No such sync session for this e-reader. |
| `sync_session_open` | 409 | Another sync of this e-reader is still open. |
| `target_book_has_no_file` | 409 | The book in the target library has no file. |
| `text_requires_manual_reposition` | 422 | A highlight's text changes only together with a manual repositioning. |
| `thumbnail_failed` | 500 | The thumbnail could not be made. |
| `toc_destination_not_found` | 404 | No such file for the table-of-contents destination. |
| `toc_format_unsupported` | 422 | The table of contents of this format cannot be edited. |
| `toc_write_failed` | 500 | The table of contents could not be written. |
| `token_not_found` | 404 | No such token. |
| `too_many_invites` | 429 | Too many pairing codes are already waiting to be used. |
| `unauthenticated` | 401 | No credentials, or not valid ones. |
| `unknown_metadata_source` | 422 | No such metadata source in the settings. |
| `unsupported_format` | 422 | The format is not one Kolibre accepts. |
| `unsupported_image_format` | 422 | Use jpg, png, webp or gif. |
| `unsupported_language` | 422 | The language is not supported. |
| `unsupported_media_type` | 415 | The request's content type is not accepted. |
| `unsupported_scope` | 422 | Only the `full` scope exists for now. |
| `unsupported_sort_field` | 422 | The list cannot be sorted by that field. |
| `unsupported_target_format` | 422 | The converter cannot make that format. |
| `upgrade_required` | 426 | The client must be updated. |
| `user_not_found` | 404 | No such person. |
| `user_permission_denied` | 403 | Your account does not have the permission this needs. |
| `username_taken` | 409 | The username is taken. |
| `validation_error` | 422 | The request is not valid; `details.errors` lists why. |
| `vault_client_not_found` | 404 | No such vault client. |
| `vocabulary_entry_not_found` | 404 | No such vocabulary entry. |
| `web_session_required` | 409 | Reading rows from the web reader need a browser session; sign in again in the browser. |
| `wikipedia_page_not_found` | 422 | Not a Wikipedia address, or the page does not exist. |

## Lists and pagination

A list comes in pages:

```json
{
  "items": [],
  "pagination": {"total": 2, "limit": 20, "offset": 0, "has_more": false}
}
```

- `limit` is the page size (each list says its default and maximum in
  `/docs`; the books list, for example, gives 100 and accepts up to 500),
  `offset` how many items to skip.
- `has_more` says whether to ask again with `offset + limit`.
- `total` counts the whole collection. On the books list you can ask
  `include_total=false` after the first page: the server skips the count and
  `total` is `null`.
- A few lists are small by nature and come whole, with `items` only.

### Lists that keep growing: the cursor

A list that grows while you read it, in any order, comes with a cursor
instead of an offset. Today that is the reading rows
(`GET /api/v1/readings`): an e-reader that syncs while you page through
them adds rows in the past, and with an offset every row after them would
shift, coming twice or not at all.

```json
{
  "items": [],
  "next_cursor": "eyJhdCI6MTc5NjE1OTY0MjAwMDAwMCwiaWQiOjQyfQ"
}
```

- Ask the first page without `cursor`; ask the next one with
  `cursor=<next_cursor>`, and the same filters as before.
- `next_cursor` is `null` on the last page.
- The cursor is opaque: send it back as it came. One that was changed or
  made up is `422 validation_error`.
- Each row comes once. A row that arrives during the walk with a time
  before the cursor is not in this walk: start again from the first page to
  see it.

## Dates and times

Instants are ISO 8601, in UTC, to the second, with the `Z`:
`2026-12-01T21:14:02Z`. Fields that are a day only (a publication date, the
day a reading status was set) are `YYYY-MM-DD`.

## Files

- Covers: `GET /api/v1/books/{book_id}/cover/thumbnail` (at most 400×600,
  JPEG) and `GET /api/v1/books/{book_id}/cover`. A thumbnail carries an
  `ETag`: send it back in `If-None-Match` and an unchanged cover is `304`,
  without a body.
- Book files: `GET /api/v1/books/{book_id}/download?format=EPUB`, as
  `application/octet-stream`.

## Asking again cheaply

`GET /api/v1/books` answers with an `ETag` and `Cache-Control: no-cache`.
Send the `ETag` back in `If-None-Match`: if nothing in that page changed, the
answer is `304` and the server did not build the page again.
