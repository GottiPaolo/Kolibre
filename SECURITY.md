# Security

Kolibre is built to run **on a home network**, behind a router that does not forward a port
to it. That assumption is not a disclaimer at the bottom of the page: it is the premise that
makes the rest of this file readable. Everything below is written so that you can decide for
yourself whether your situation matches it.

## Reporting a problem

Open a [GitHub issue](https://github.com/GottiPaolo/Kolibre/issues).

If what you found could be used against someone before it is fixed, **do not put the details
in a public issue**. Open one that says only that you have found something and how to reach
you, and the details can move somewhere private.

There is no bounty and no SLA. This is one person's project; what I can promise is that I
will read it and answer.

## What is protected

- **Every API route requires authentication**, except the handful listed below.
- **What opens the data is a token, not the page it comes from.** Any web page may call the
  API (CORS is open to every origin), but without a token it gets `401`. CORS is open
  *without credentials*: the browser sends no cookies or HTTP credentials on a visitor's
  behalf, and Kolibre's own web UI sends its token in a header, never in a cookie. The web
  UI is a client like the plugins, and may live on a name of its own.
- **Passwords are stored as bcrypt hashes**, never in reversible form.
- **Every client has its own credential, and you can see and turn off each one.** On the
  tokens page (Settings) you find:
  - **browsers** (`kolibre_web_…`): signing in to the web interface gives that browser its
    own token. It expires after **30 days without use** (each use extends it), and logging
    out turns it off on the server, not just in the browser;
  - **apps and programs** (`kolibre_app_…`): the Calibre and Obsidian plugins, scripts. They
    do not expire. A plugin downloaded already configured carries a token made for that
    download («Calibre (downloaded on …)»), never your browser's session;
  - **e-readers** authenticate with their own token (`kolibre_tok_…`), managed from the
    device page.

  The server keeps only a SHA-256 fingerprint of these tokens: whoever reads the database or
  a backup of it finds no working token.
- **No credential travels in an address**, with one exception: a **download link** opened
  by the browser (a book file, a file waiting in the import area, a device backup) carries a
  link token that lasts **5 minutes** and opens only those downloads. It is checked when the
  download starts, so a long download is not cut off. Covers and photos are fetched with the
  token in a header, like every other request.
- **A token belongs to a person, not to a name.** If an account is deleted and another one is
  created with the same name, the old account's sessions, links and tokens do not work for
  the new one.
- **The signing key is generated on first run** — 32 random bytes written to
  `DATA_DIR/secret_key` with mode `0600` — and the server refuses to start with a known
  placeholder value, including one passed through the environment. It signs only the
  short-lived link tokens and the session that the plugins use for their first sign-in;
  browser, app and e-reader tokens do not depend on it. Rotating it does **not** log out
  browsers: to do that, turn them off on the tokens page.
- **Over https, the KOReader plugin verifies the server** before sending its token: the
  certificate must chain to an authority in Mozilla's list, which the plugin carries (KOReader
  itself verifies nothing by default), be for the very name it called, and be within its
  dates. Otherwise it closes the connection and says which check failed. Over plain `http`
  the device token travels in clear on your network, as before.
- **Library permissions are per library and per user**: read, edit, share, manage, delete.
  Both the read gate and the write gate run on the server, not in the interface. Routes that
  answer about one library refuse outright; routes that aggregate several — authors, the
  entity lists, statistics, the whole-library endpoints the desktop plugin uses — narrow the
  set to the libraries you can read, and answer about those.
- **Covers, author photos and uploaded files require credentials**, and the web interface
  sends them in a header: they are cached by the browser as private, never by a shared
  proxy.
- **URLs you paste are resolved before they are fetched**, and refused if they point inside
  your own network — private, loopback, link-local or otherwise reserved addresses. Redirects
  are followed by hand and re-checked at every hop.

## What is not protected, deliberately

These are known. They are listed because a gap you know about is a decision, and a gap you
do not know about is a surprise.

- **Login is rate limited per username, not per address.** Five wrong passwords for the same
  name lock that name for a minute, and each further mistake doubles the wait, up to fifteen
  minutes; two hundred wrong passwords across the whole server, for any names, lock every
  login for a minute. During a lock even the right password is refused (`429`, with
  `Retry-After`), and sessions and tokens already issued keep working. The limit does not
  count by address because behind the usual Docker setup the backend sees one address for
  everybody. Every failed attempt is written to `server.log` with the username, never the
  password. It is a brake for a home network, not a defence for the open internet.
- **The server takes the same time to refuse a username that does not exist** as one that
  does: both cost a bcrypt verification.
- **Eleven routes are open on purpose**, because a plugin has to reach them *before* it has
  any credentials, and because none of them says anything about your library:

  - the server version (`/api/v1/system/version`) and the public addresses of the server
    and of the web interface (`/api/v1/system/public-endpoints`), with a random identifier
    of the installation. The identifier is not a secret: a plugin that is told a new address
    compares it, without sending its token, so that its token only ever goes to the same
    server. Being public, it protects against a mistyped address or another Kolibre, not
    against someone in the middle who has seen the real one and repeats it: against that,
    only HTTPS with a verified certificate protects;
  - self-update for the KOReader and Obsidian plugins — version, manifest and single-file
    endpoints under `/api/v1/plugins/koreader/` and `/api/v1/plugins/obsidian/` — plus the
    Calibre plugin's version (`/api/v1/plugins/calibre/version`);
  - the KOReader userpatch list and the patch files themselves
    (`/api/v1/plugins/koreader/patches`, and `/patches/files/{name}`).

  The endpoints of Kolibre 1.x (`/api/kolibre/...`, `/api/tools/...`, `/token`) answer
  `410 Gone` since 2.0.

  Downloading a plugin as a **zip**, which is what the Integrations page offers, is not on
  this list: that one requires an account, because the zip is built with that account's
  language and server address in it.
- **There is no audit log.** `server.log` records activity, but it is a log, not a tamper
  evident record — and it is readable only by an administrator.
- **Changing your password does not log out your other browsers.** They keep their token
  until it expires (30 days without use) or until you turn it off on the tokens page.
- **The plugins' first sign-in still uses a seven-day session** (`/api/v1/auth/token`),
  which the Calibre and Obsidian plugins exchange at once for an app token. That session is
  not listed on the tokens page and cannot be turned off individually; changing
  `SECRET_KEY` invalidates all of them at once.

## If you want to expose it anyway

Put it behind a reverse proxy that terminates TLS and adds its own authentication — a
password in front of the whole thing, or a VPN, or a tunnel. Do not forward the port
directly.

## Reasonable expectations

Kolibre has no automated security testing and no external audit. The code was read end to
end before the first public release, and that pass found and fixed real problems — a path
that escaped the dictionaries folder, writes that only checked the read permission, a
server-side request that followed a URL anywhere. It is a reason to take this file as what
it is: an honest account, not a guarantee.
