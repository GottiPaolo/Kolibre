# Access

Every call except a few public ones (the server's version, the plugins'
versions and files, and the three ways in: the two sign-ins and pairing)
sends a credential in the header:

```
Authorization: Bearer <token>
```

Without one, or with one that is wrong, expired or revoked, the answer is
`401 unauthenticated`. In `/docs`, the **Authorize** button takes a token
the same way: paste it, and every «Try it out» sends it.

## The credentials

| Credential | Looks like | Lasts | For |
|---|---|---|---|
| App token | `kolibre_app_...` | until revoked | programs and plugins |
| Browser token | `kolibre_web_...` | 30 days without use | the web interface |
| Session token | a JWT (`eyJ...`) | 7 days | the first sign-in of older Calibre and Obsidian plugins |
| Device token | `kolibre_tok_...` | until the e-reader is deleted | an e-reader's plugin |
| Link token | a JWT | 5 minutes | three downloads opened as a link |

The server keeps only a fingerprint of app, browser and device tokens: each
is shown once, when it is made, and never again.

### App tokens: for your program

An app token acts for one person on every route their account can use. It
does not expire; it stops working when it is revoked. Two ways to get one:

- **Pairing**, without knowing the person's password. The person creates a
  code in the web interface (`POST /api/v1/pairing/invites`: ten
  characters, valid fifteen minutes, at most ten waiting per person); the
  program exchanges it, once, with `POST /api/v1/pairing/redeem`, which
  needs no credential and returns the token. A code that does not open
  (unknown, expired, revoked, already used) is `404 invite_not_found`; a
  malformed one `422 invalid_pairing_code`; too many wrong codes from one
  address `429 rate_limited`.
- **By hand**: `POST /api/v1/users/me/tokens`, from a signed-in session.

The Calibre and Obsidian plugin packages
(`GET /api/v1/plugins/calibre/package`,
`GET /api/v1/plugins/obsidian/package`), downloaded with a `server_url`,
carry a new app token made for that download: every such download makes a
new token.

`GET /api/v1/users/me/tokens` lists a person's live tokens (app and
browser), with when each was last used (recorded at most every ten
minutes); `DELETE /api/v1/users/me/tokens/{token_id}` revokes one.

An app token is not a session: it cannot make other tokens or invites, ask
for a link token, download a preconfigured plugin package, or change the
password. Those answer `403 session_auth_required`.

### Browser tokens: the web interface

`POST /api/v1/auth/web-session` takes a username and password (as a form or
as JSON) and returns a browser token. It is a full session. It expires after
30 days without use, and every use extends it. It appears in the token list
with `type: web`. `DELETE /api/v1/auth/web-session` signs out: it revokes
the browser token that sent the request.

`POST /api/v1/auth/web-session/from-session` exchanges a session token for
a browser token; only a session token can be exchanged
(`409 not_a_session_token`).

Changing the password does not revoke any token: browser, app and session tokens keep working
until they are revoked or expire.

### Session tokens: the first sign-in of older plugins

`POST /api/v1/auth/token` takes a username and password (as an OAuth2 form
or as JSON) and returns a session token valid seven days. The Calibre plugin
before 2.8.0 and the Obsidian plugin before 1.9.0 use it for their first
sign-in and exchange it at once for an app token; newer versions never ask
for a password, and connect with a pairing code or a token. It cannot be
revoked: it expires. A new client should pair instead.

### Signing in: wrong passwords

Both sign-ins answer `401 invalid_credentials` when the username and
password do not match. After too many wrong passwords the account is locked
for a while: every attempt, even with the right password, is
`429 rate_limited`, with `Retry-After` in seconds (also in
`details.retry_after_seconds`).

### Device tokens: e-readers

`POST /api/v1/devices` registers an e-reader and returns its token, once.
The plugin sends it on the `/api/v1/device-sync/...` routes and on the book
files, covers and author photos they point to; nowhere else. Deleting the
e-reader (`DELETE /api/v1/devices/{device_id}`) turns it off. Downloading
the KOReader plugin package for that e-reader
(`GET /api/v1/plugins/koreader/package` with `device_id`) makes a new token
and turns the old one off. See [Writing a reader plugin](device-sync.md).

### Link tokens: downloads a browser opens as a link

A browser cannot send a header when it follows a link. For the three
downloads it opens that way — a book file
(`GET /api/v1/books/{book_id}/download`), a file in the import area
(`GET /api/v1/ingest/{ingest_id}/file`) and an e-reader's backups
(`GET /api/v1/devices/{device_id}/backups/download`) — it can put a link
token in `?token=`:

1. `POST /api/v1/auth/media-token`, from a session (not an app token),
   returns a token valid five minutes;
2. the link carries it: `...?format=EPUB&token=...`.

It is checked when the download starts, so a long download is not cut off.
It works on those three routes only, only in the query, and never as a
session; an expired one is `401 unauthenticated`. Everything else — covers
and photos included — is fetched with the header.
