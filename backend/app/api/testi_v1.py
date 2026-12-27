"""
I testi pubblici di `/api/v1`, in inglese: titolo, descrizione e `operationId`
di ogni operazione, e la descrizione di ogni tag (tappa 7b, Q80).

**Da zero.** `/docs`, `/redoc` e `/openapi.json` mostrano per ogni rotta un
titolo e una descrizione. FastAPI li prende dalla funzione: il titolo dal nome
(«List Jobs»), la descrizione dalla docstring, che in Kolibre e' in italiano e
racconta il codice, non come si usa la rotta. Chi scrive un client o un plugin
legge l'inglese (Q80): i testi per lui stanno qui, in un posto solo, e
`applica(app)` li mette sulle rotte dopo che main.py le ha montate (decisione
di pm del 15/12/2026, al posto di `summary=` e `description=` in 287
decoratori sparsi in 25 file). Le docstring restano dove sono, per chi legge
il codice.

**Una rotta nuova vuole la sua voce qui.** La prova
`la_documentazione_parla_inglese` cade se una rotta v1 non ha la voce (e
allora la sua docstring italiana comparirebbe in `/docs`), se una voce non ha
piu' la sua rotta, o se un `operationId` si ripete.

**Come si scrive una voce.** Il titolo e' una frase breve all'imperativo
(«List the jobs you can see»). La descrizione dice che cosa fa, chi la puo'
chiamare, e gli errori tipici col loro codice (`404 book_not_found`), in due
o tre frasi. L'`operationId` e' il nome del metodo per chi genera un client
dallo schema: camelCase, unico.
"""

from typing import Iterable

#: (metodo, percorso) -> (operationId, titolo, descrizione)
TESTI: dict = {
    # ── system ───────────────────────────────────────────────────────────
    ("GET", "/api/v1/system/version"): (
        "getSystemVersion", "Get the server version",
        "Public, no token needed. `version` is the deployed build, `api` the contract version (an integer "
        "that changes only with a breaking change, see the guide), `min_client_version` the oldest client "
        "version this server still accepts. A client calls this first, to check that it is talking to Kolibre."),
    ("GET", "/api/v1/system/public-endpoints"): (
        "getPublicEndpoints", "Get the public addresses of this installation",
        "Public, no token needed. The address clients should use for the API (`api_base_url`) and for the "
        "web interface (`web_base_url`), with their ports, and `instance_id`, a random identifier of this "
        "installation. A plugin that is told a new address compares `instance_id` before sending its token, so "
        "that the token only ever goes to the same server."),
    ("GET", "/api/v1/system/logs"): (
        "listServerLogLines", "Read the server log",
        "The lines of the server log, oldest first: by default the last hundred; `offset` counts back from the "
        "end. Administrators only: `403 admin_required` for anybody else."),
    ("GET", "/api/v1/system/metadata-sources"): (
        "listMetadataSources", "List the metadata sources",
        "The external sources of book metadata, in the order of the settings: what each one is, the languages "
        "it is strong in, the fields it gives, whether it needs a key and has one, whether it is on, and how it "
        "is doing. Anybody signed in can read them."),
    ("POST", "/api/v1/system/metadata-sources/{key}/check"): (
        "checkMetadataSource", "Check a metadata source now",
        "Looks up the source's test book now, and updates how the source is doing. Administrators only: "
        "`403 admin_required`; `404 metadata_source_not_found` for an unknown source."),

    # ── auth ─────────────────────────────────────────────────────────────
    ("POST", "/api/v1/auth/token"): (
        "createSessionToken", "Sign in with a password (first sign-in of a plugin)",
        "Username and password, as an OAuth2 form or as JSON, for a session token valid seven days. The "
        "Calibre plugin before 2.8.0 and the Obsidian plugin before 1.9.0 use it for their first sign-in, and "
        "exchange it at once for an app token; newer versions connect with a pairing code or a token instead. "
        "A new client should not use it: pair with an invite (`POST /api/v1/pairing/redeem`). "
        "`401 invalid_credentials` if they do not match; `429 rate_limited`, with `Retry-After` in seconds, "
        "during a lock after too many wrong passwords (even with the right one)."),
    ("POST", "/api/v1/auth/web-session"): (
        "openWebSession", "Sign in a browser",
        "Username and password, as an OAuth2 form or as JSON, for a browser token (`kolibre_web_…`). It expires "
        "after 30 days without use, each use extends it, and it appears on the tokens page under Browsers, named "
        "after the browser. It is a full session. Same errors as the other sign-in: `401 invalid_credentials`, "
        "`429 rate_limited` with `Retry-After`."),
    ("POST", "/api/v1/auth/web-session/from-session"): (
        "exchangeSessionForWebSession", "Turn an old session into a browser token",
        "Send the seven-day session token of `POST /api/v1/auth/token` in the header and receive a browser token "
        "in its place: how the web interface moved to browser tokens without asking anybody to sign in again. "
        "Only a session token can be exchanged: `409 not_a_session_token` for a browser or app token. The old "
        "session is not revoked (it cannot be): it expires on its own."),
    ("DELETE", "/api/v1/auth/web-session"): (
        "closeWebSession", "Sign out a browser",
        "Turns off the browser token that sent this request, on the server: after this it no longer opens "
        "anything. With any other kind of credential nothing is turned off, and `revoked` is false."),
    ("POST", "/api/v1/auth/media-token"): (
        "createLinkToken", "Get a token for a download link",
        "A token valid five minutes, to put in `?token=` on the three downloads a browser opens as a plain link "
        "(a book file, a file waiting in the import area, a device backup), where no header can be sent. It is "
        "checked when the download starts, so a long download is not cut off. It never works as a session and "
        "never in a header. Requires a real session, in the header: `403 session_auth_required` with an app "
        "token. (The name comes from when it was also used for images.)"),

    # ── pairing ──────────────────────────────────────────────────────────
    ("POST", "/api/v1/pairing/invites"): (
        "createInvite", "Create a pairing invite",
        "A one-time code, valid fifteen minutes, that a program exchanges for its own app token "
        "(`POST /api/v1/pairing/redeem`) without ever knowing your password. The code is shown only in this "
        "response. Requires a real session: `403 session_auth_required` with an app token. At most ten pending "
        "invites per person: `429 too_many_invites`."),
    ("GET", "/api/v1/pairing/invites"): (
        "listInvites", "List your invites",
        "Your latest invites (at most twenty), newest first, with their state. The code is never shown again."),
    ("DELETE", "/api/v1/pairing/invites/{invite_id}"): (
        "revokeInvite", "Revoke an invite",
        "Turns off one of your invites that has not been used yet. Another person's invite is "
        "`404 invite_not_found`, like one that does not exist; one already used, revoked or expired is "
        "`409 invite_not_pending`, with its state in `details.status`."),
    ("POST", "/api/v1/pairing/redeem"): (
        "redeemInvite", "Exchange an invite code for an app token",
        "Public: the program calling it has no credentials yet. Returns an app token (`kolibre_app_…`), shown "
        "only once, which the program sends as `Authorization: Bearer` from then on; the code is spent. A code "
        "that does not open (never existed, expired, revoked, already used) is always `404 invite_not_found`; a "
        "malformed one is `422 invalid_pairing_code`; too many wrong codes from the same address, "
        "`429 rate_limited`."),

    # ── jobs ─────────────────────────────────────────────────────────────
    ("GET", "/api/v1/jobs"): (
        "listJobs", "List the jobs you can see",
        "Long-running work (conversions, imports, maintenance, indexing), newest first. `status` and `kind` "
        "accept several values separated by commas; `library_slug` keeps the jobs of one library."),
    ("GET", "/api/v1/jobs/{job_id}"): (
        "getJob", "Get a job",
        "The state of one job: `queued`, `scheduled`, `running`, `cancelling`, then `succeeded`, `failed` or "
        "`cancelled`; its progress and, when finished, its result. A job you cannot see is `404 job_not_found`."),
    ("POST", "/api/v1/jobs/{job_id}/cancel"): (
        "cancelJob", "Cancel a job",
        "A waiting job is cancelled at once; a running one stops at its next check (`cancelling`, then "
        "`cancelled`). A finished job stays as it is."),
    ("POST", "/api/v1/jobs/{job_id}/retry"): (
        "retryJob", "Retry a failed job",
        "A failed or cancelled job goes back in the queue, from the start. A job that did not end badly is "
        "`409`."),

    # ── highlights ───────────────────────────────────────────────────────
    ("GET", "/api/v1/highlights"): (
        "listHighlights", "List your highlights",
        "Your highlights and notes, newest first, in pages: all of them, including those on books of a library "
        "you can no longer read. Optional filters, combinable: `book_id`, `library_slug`, `color`, `q` (text), "
        "`source` (`web`, `device`, `calibre`), `device_id`, `has_note`, and `trashed` for the highlights trash. "
        "A book or library you cannot see, where you have no highlights, is `404 book_not_found` "
        "or `404 library_not_found`."),
    ("POST", "/api/v1/highlights"): (
        "createHighlight", "Create a highlight",
        "A new highlight of yours, with an optional `note`, on a book you can read (`404 book_not_found` "
        "otherwise). Its `source` is `web`."),
    ("GET", "/api/v1/highlights/export"): (
        "exportHighlights", "Export your highlights",
        "All your active highlights, to take them out of Kolibre. `json` (the default): the table of contents "
        "of each book, once per book, and the highlights, each with the entry it falls in and the link that "
        "reopens it. `markdown` and `csv`: a file to download, with the chapter written out."),
    ("POST", "/api/v1/highlights/recompute-positions"): (
        "recomputeHighlightPositions", "Retry the positions of your highlights",
        "Retries locating in the book those of your highlights whose position could not be computed (in one "
        "library with `library_slug`). Answers `202` with the job; its result says how many were reset and "
        "tried. `409 job_already_running` if one is already running."),
    ("GET", "/api/v1/highlights/{highlight_id}"): (
        "getHighlight", "Get a highlight",
        "One of your highlights, even if it is in the highlights trash. Anybody else's is "
        "`404 highlight_not_found`."),
    ("PATCH", "/api/v1/highlights/{highlight_id}"): (
        "updateHighlight", "Change a highlight",
        "Changes the note, the color or the place in the book. Fields you do not send are left alone; "
        "`note: null` removes the note. `text` only together with `manual_reposition` "
        "(`422 text_requires_manual_reposition`): the passage changes only when a reader moves its bounds by hand."),
    ("DELETE", "/api/v1/highlights/{highlight_id}"): (
        "deleteHighlight", "Delete a highlight",
        "Moves the highlight to the highlights trash, from which `restore` brings it back; with `permanent=true` "
        "it is deleted for good."),
    ("POST", "/api/v1/highlights/{highlight_id}/restore"): (
        "restoreHighlight", "Restore a highlight from the trash",
        "Takes the highlight out of the highlights trash. `404 highlight_not_in_trash` if it was not there."),

    # ── vault-notes ──────────────────────────────────────────────────────
    ("POST", "/api/v1/vault-notes/inventory"): (
        "reportVaultInventory", "Report what is in a notes vault",
        "Used by the Obsidian plugin. It reports what its vault contains, replacing the previous report, and "
        "which instructions it carried out (books rebuilt, conflicts resolved). The answer counts what was taken "
        "and what was discarded, and lists what the plugin should do next."),
    ("GET", "/api/v1/vault-notes/status"): (
        "getVaultStatus", "Get the state of your notes in a vault",
        "The vault you ask for with `client_id` (or the one that reported most recently), all your vaults, the "
        "totals, and one row per book with its state. Without any vault it still answers, with `client` null "
        "and every book `not_created`. `404 vault_client_not_found` for a `client_id` that is not yours."),
    ("GET", "/api/v1/vault-notes/clients"): (
        "listVaultClients", "List your notes vaults",
        "Whether you have any vault, and which: a light call, enough to decide whether to show the notes page."),
    ("GET", "/api/v1/vault-notes/books/{book_id}"): (
        "getVaultBook", "Get a book's notes as the vault has them",
        "A book and its highlights one by one, each with its state in the vault and, for conflicts, both texts. "
        "`404 book_not_found` if you cannot see the book, `404 book_has_no_highlights` if you have none on it."),
    ("PUT", "/api/v1/vault-notes/books/{book_id}/lock"): (
        "setVaultBookLock", "Stop or resume sending a book to the vault",
        "`locked: true` tells the plugin to stop updating this book's file; `false` resumes it. Nothing is "
        "deleted from the vault."),
    ("PUT", "/api/v1/vault-notes/books/{book_id}/rebuild"): (
        "rebuildVaultBook", "Rewrite a book's file in the vault",
        "On its next run the plugin rewrites the file from the server's highlights, and what was written inside "
        "the highlight blocks is lost. `cancel: true` withdraws the instruction until the plugin has run."),
    ("PUT", "/api/v1/vault-notes/conflicts/{highlight_id}"): (
        "resolveVaultConflict", "Decide a vault conflict",
        "Which text wins for one highlight: `server` (the plugin rewrites the passage with Kolibre's text) or "
        "`vault` (the text stays, only the base moves). What a person wrote below the marker is never touched. "
        "`cancel: true` withdraws the decision; `422 choice_required` without `choice` and without `cancel`."),

    # ── links ────────────────────────────────────────────────────────────
    ("GET", "/api/v1/links/resolve"): (
        "resolveLink", "Resolve a shareable link",
        "What a shareable address points to, and what to open. `found` says whether the thing exists and you "
        "can see it; if so, `target_path` is the web address to open and `path` the canonical one. If not, "
        "`reason` says why."),
    ("GET", "/api/v1/links/books/{book_id}"): (
        "getBookLink", "Get the shareable link of a book",
        "`404 book_not_found` if it does not exist or you cannot see it."),
    ("GET", "/api/v1/links/authors/{author_id}"): (
        "getAuthorLink", "Get the shareable link of an author",
        "`404 author_not_found` if it does not exist or has no books in a library you can read."),
    ("GET", "/api/v1/links/libraries/{library_slug}"): (
        "getLibraryLink", "Get the shareable link of a library",
        "`404 library_not_found` if it does not exist or you cannot see it."),
    ("GET", "/api/v1/links/highlights/{highlight_id}"): (
        "getHighlightLink", "Get the shareable link of a highlight",
        "The link of its book plus `/n/<highlight id>`. `404 highlight_not_found` if it does not exist, is not "
        "yours, or its book is not visible to you."),

    # ── dictionaries ─────────────────────────────────────────────────────
    ("GET", "/api/v1/dictionaries/lookup"): (
        "lookUpWord", "Look up a word",
        "The definition of a word, without saving anything: from the dictionary installed on the server if "
        "there is one, otherwise from Wiktionary. Your account language decides the order of the languages "
        "tried. `422` for an empty word."),
    ("GET", "/api/v1/dictionaries"): (
        "listDictionaries", "List the dictionaries",
        "The dictionaries the server can install, each with its state on this server."),
    ("POST", "/api/v1/dictionaries/{language}/install"): (
        "installDictionary", "Install a dictionary",
        "Downloads and installs the dictionary of this language, replacing the one there is. Answers `202` with "
        "the job; its result gives the book name and word count. `409 job_already_running` if this language is "
        "already being installed."),
    ("DELETE", "/api/v1/dictionaries/{language}"): (
        "removeDictionary", "Remove a dictionary",
        "Removes this language's dictionary from the server (`removed` false if it was not installed). "
        "`409 job_already_running` while its installation is queued or running."),

    # ── vocabulary ───────────────────────────────────────────────────────
    ("GET", "/api/v1/vocabulary"): (
        "listVocabulary", "List your vocabulary",
        "The words you looked up, from your e-readers and the web reader, newest first."),
    ("GET", "/api/v1/vocabulary/overlaps"): (
        "listVocabularyOverlaps", "Find e-readers with the same words",
        "Which of your e-readers have exactly the same words, and how many: many shared words usually mean the "
        "same vocabulary file copied from one device to another. It only counts; removing is up to you."),
    ("POST", "/api/v1/vocabulary"): (
        "addVocabularyWord", "Add a word to your vocabulary",
        "From the web reader: `201` with the new word. The same word again does not make a new row: it updates "
        "its book and context, and answers `200`. `404 book_not_found` if you cannot read the book."),
    ("POST", "/api/v1/vocabulary/{entry_id}/fetch-definition"): (
        "fetchVocabularyDefinition", "Look up and save the definition of a word",
        "Looks up the definition now (server dictionary or Wiktionary) and saves it on the word. `entry_id` is "
        "`device:<n>` or `web:<n>`."),

    # ── settings ─────────────────────────────────────────────────────────
    ("GET", "/api/v1/settings"): (
        "getSettings", "Read the server settings",
        "The global settings of the server, in sections: page estimates, the three paginations, Wikipedia, the "
        "full-text index limit, the web reader, the short-session threshold, the metadata sources (their order, "
        "and which are on). Anybody signed in can read them."),
    ("PATCH", "/api/v1/settings"): (
        "updateSettings", "Change the server settings",
        "Changes only the fields you send and returns all the settings; a partial change of a multi-field "
        "setting keeps the current values of the rest. Values are brought within their limits. Administrators "
        "only: `403 admin_required`. Invalid values are `422`, and nothing is written; an unknown metadata "
        "source is `422 unknown_metadata_source`."),

    # ── ingest ───────────────────────────────────────────────────────────
    ("GET", "/api/v1/ingest"): (
        "listIngestItems", "List the items waiting for import",
        "The files and records waiting in the import area that you can see, in order of arrival, in pages. "
        "Files dropped into the watched folder and not yet noticed are picked up before answering."),
    ("GET", "/api/v1/ingest/pagination-hint"): (
        "getIngestPaginationHint", "Ask whether to page the import area",
        "Whether the import list should be requested in pages, and how many items per page."),
    ("GET", "/api/v1/ingest/duplicates"): (
        "listIngestDuplicates", "Find waiting items that look like books you have",
        "The waiting items that resemble a book already in a library (same file, same ISBN, or similar title "
        "and author), in order of arrival. It warns; it does not block the import."),
    ("POST", "/api/v1/ingest/upload"): (
        "uploadIngestFiles", "Upload files to the import area",
        "One or more files (multipart, field `files`), put straight into the import area. A file with an "
        "extension Kolibre does not handle, or too large, is refused with its reason; the others go through. "
        "Pages and quality are measured afterwards, in a job."),
    ("POST", "/api/v1/ingest/from-isbn"): (
        "createIngestItemsFromIsbn", "Add records from ISBNs",
        "One record without a file per valid ISBN, titled with the ISBN at first; metadata and cover are "
        "looked up afterwards, in one job per record. An ISBN with a wrong check digit creates nothing "
        "(`invalid`); a repeated one is created once."),
    ("POST", "/api/v1/ingest/bulk-delete"): (
        "deleteIngestItems", "Discard several waiting items",
        "Each one as `DELETE /api/v1/ingest/{ingest_id}`, independently: an item that does not exist, that you "
        "cannot see or that is being imported ends in `failed` with its code; the others are discarded anyway."),
    ("POST", "/api/v1/ingest/bulk-import"): (
        "importIngestItems", "Import several waiting items",
        "Answers `202` with a job, followed and stopped from `/api/v1/jobs/{job_id}`. One item at a time; one "
        "that fails is recorded in the job result and the run goes on. Items with metadata candidates to "
        "confirm are skipped and listed in `skipped_to_confirm`; if nothing is left, `422 no_ingest_items`."),
    ("GET", "/api/v1/ingest/{ingest_id}/file"): (
        "downloadIngestFile", "Download a waiting file",
        "The file itself, with the real type of its format. One of the three routes that accept a link token "
        "in `?token=` (see Access), besides the header. `409 record_only_item` for a record without a file, "
        "`404 ingest_file_not_found` if the file is no longer in the folder."),
    ("GET", "/api/v1/ingest/{ingest_id}/cover"): (
        "getIngestCover", "Get the cover of a waiting item",
        "The cover found on arrival, or by the metadata sources for a record from an ISBN. "
        "`404 cover_not_found` if there is none."),
    ("PATCH", "/api/v1/ingest/{ingest_id}"): (
        "updateIngestItem", "Correct a waiting item",
        "Corrects the metadata before import; the import uses them as they are. An omitted field is left "
        "alone; `null` (or `[]`) clears it; clearing `series` clears `series_index` too. The title cannot be "
        "cleared, and an ISBN with a wrong check digit is refused (`422 validation_error`)."),
    ("DELETE", "/api/v1/ingest/{ingest_id}"): (
        "deleteIngestItem", "Discard a waiting item",
        "The item, its file and its cover are deleted for good: there is no trash for the import area. "
        "`404 ingest_item_not_found`; `409 ingest_item_not_pending` while it is being imported."),
    ("POST", "/api/v1/ingest/{ingest_id}/metadata-candidates/fetch"): (
        "fetchIngestMetadataCandidates", "Search metadata for a staged item",
        "Looks up the item in the external sources, as for a book (its title, author, ISBN and language). The "
        "search is kept while the item waits; the same title, author and ISBN give it back (`cached`), unless "
        "`refresh`. `404 ingest_item_not_found`; `409 ingest_item_not_pending`."),
    ("GET", "/api/v1/ingest/{ingest_id}/metadata-candidates"): (
        "getIngestMetadataCandidates", "Get the last metadata search of a staged item",
        "The latest search (`found` false if none). It does not query the sources."),
    ("POST", "/api/v1/ingest/{ingest_id}/metadata-candidates/dismiss"): (
        "dismissIngestMetadataCandidates", "None of the candidates found",
        "None of the metadata candidates found fits: the item has nothing left to confirm, and imports with "
        "the data it has, those of its file. `404 ingest_item_not_found`; `409 ingest_item_not_pending`; "
        "`409 no_metadata_to_confirm` if it had no candidates to confirm."),
    ("POST", "/api/v1/ingest/{ingest_id}/apply-metadata"): (
        "applyIngestMetadata", "Apply found metadata to a staged item",
        "As `apply-metadata` of a book. The fields the item has (title, authors, description, tags, language, "
        "date, ISBN, cover) change now; the others (publisher, the sources' identifiers, the edition's fields) "
        "wait for the import and then go to the book, with where they came from (`pending_fields`). A wrong "
        "value is `422` and nothing is written."),
    ("POST", "/api/v1/ingest/{ingest_id}/import"): (
        "importIngestItem", "Import a waiting item into a library",
        "Into the library `library_slug`, with the metadata it has (correct them first with PATCH). The file "
        "is copied into the library, and pages, fingerprints and quality follow the book. If something fails "
        "halfway, everything is undone and the item stays waiting. The metadata chosen for the item that it "
        "could not hold go to the book. `409 ingest_item_searching` while its metadata are still being looked "
        "up; `409 ingest_item_to_confirm` while it has metadata candidates to confirm: choose one with "
        "`apply-metadata`, or none with `metadata-candidates/dismiss`."),

    # ── plugins ──────────────────────────────────────────────────────────
    ("GET", "/api/v1/plugins/calibre/package"): (
        "downloadCalibrePlugin", "Download the Calibre plugin",
        "The plugin as a zip, in your account language. With `server_url`, `frontend_url` or `username` it "
        "carries a configuration the plugin reads on first start; with `server_url` also a new app token made "
        "for this download («Calibre (downloaded on …)»), never your session. A preconfigured download "
        "requires a real session: `403 session_auth_required` with an app token."),
    ("GET", "/api/v1/plugins/obsidian/package"): (
        "downloadObsidianPlugin", "Download the Obsidian plugin",
        "The plugin as a zip, in your account language. With `server_url` or `username` it carries the "
        "plugin's `data.json`; with `server_url` also a new app token made for this download, never your "
        "session. A preconfigured download requires a real session: `403 session_auth_required` with an app "
        "token."),
    ("GET", "/api/v1/plugins/koreader/package"): (
        "downloadKoreaderPlugin", "Download the KOReader plugin",
        "The plugin as a zip. With `device_id` (one of your devices, otherwise `404 device_not_found`) and "
        "`server_url` (required then: `422 server_url_required`) it is preconfigured for that e-reader, and the "
        "device token is regenerated: the old one stops working now, and everything works again once this zip "
        "is installed on the device."),
    ("GET", "/api/v1/plugins/versions"): (
        "listDesktopPluginVersions", "Check which desktop plugins need an update",
        "For the Obsidian and Calibre plugins: the version this server distributes, and your live app tokens "
        "that declared that plugin, with their version and whether it is behind. Apart, the tokens that never "
        "declared a plugin."),
    ("GET", "/api/v1/plugins/calibre/version"): (
        "getCalibrePluginVersion", "Get the Calibre plugin version",
        "Public. The version of the Calibre plugin this server distributes."),
    ("GET", "/api/v1/plugins/obsidian/version"): (
        "getObsidianPluginVersion", "Get the Obsidian plugin version",
        "Public. The version of the Obsidian plugin this server distributes."),
    ("GET", "/api/v1/plugins/obsidian/manifest"): (
        "getObsidianPluginManifest", "Get the Obsidian plugin file list",
        "Public. The plugin files with fingerprint and size, in `language` (`it` or `en`; anything else is "
        "English), for the plugin's self-update. The vault's `data.json` is never in it."),
    ("GET", "/api/v1/plugins/obsidian/files/{file_path}"): (
        "getObsidianPluginFile", "Get an Obsidian plugin file",
        "Public. One file of the manifest, in `language`. Nothing outside the plugin folder: "
        "`404 plugin_file_not_found`."),
    ("GET", "/api/v1/plugins/koreader/version"): (
        "getKoreaderPluginVersion", "Get the KOReader plugin version",
        "Public. The version of the KOReader plugin this server distributes, and what changes in it "
        "(`release_notes`, in English)."),
    ("GET", "/api/v1/plugins/koreader/manifest"): (
        "getKoreaderPluginManifest", "Get the KOReader plugin file list",
        "Public. The plugin files with fingerprint and size, for the plugin's self-update. The `gconfig.lua` "
        "with the device token is never in it."),
    ("GET", "/api/v1/plugins/koreader/files/{file_path}"): (
        "getKoreaderPluginFile", "Get a KOReader plugin file",
        "Public. One file of the manifest, byte for byte. Nothing outside the plugin folder: "
        "`404 plugin_file_not_found`."),
    ("GET", "/api/v1/plugins/koreader/patches"): (
        "listKoreaderPatches", "List the KOReader userpatches",
        "Public. The KOReader userpatches this server can deliver, in one page, in file-name order."),
    ("GET", "/api/v1/plugins/koreader/patches/files/{filename}"): (
        "getKoreaderPatch", "Get a KOReader userpatch",
        "Public. The content of one userpatch of the list, and nothing else: `404 patch_not_found`."),

    # ── users ────────────────────────────────────────────────────────────
    ("GET", "/api/v1/users/me"): (
        "getMe", "Get your profile",
        "Who you are on this installation: id, username, full name, photo and account permissions."),
    ("PATCH", "/api/v1/users/me"): (
        "updateMe", "Change your profile",
        "Username, full name, password. An omitted field is left alone; `full_name` null or empty removes it. "
        "`409 username_taken` if the name belongs to somebody else. The password changes only from a session "
        "(`403 session_auth_required` with an app token) and needs the current one."),
    ("GET", "/api/v1/users/me/preferences"): (
        "getMyPreferences", "Get your preferences",
        "Your preferences. `ui_language` null means you have not chosen."),
    ("PATCH", "/api/v1/users/me/preferences"): (
        "updateMyPreferences", "Change your preferences",
        "Changes the preferences you send and leaves the others; returns all of them. `ui_language`: `it`, "
        "`en` or null; anything else is `422 unsupported_language`. In `statistics` too only the fields you "
        "send change; a speed out of range, `min_speed` not below `max_speed`, or an excluded source that is "
        "not one of your e-readers is `422 validation_error`."),
    ("PUT", "/api/v1/users/me/photo"): (
        "setMyPhoto", "Set your photo",
        "Your photo (jpg, png, webp or gif, at most 2 MB and 40 million pixels), replacing the previous one. "
        "The type is read from the content, never from the file name. `422 unsupported_image_format`, "
        "`422 image_too_many_pixels`, `413 photo_too_large`."),
    ("DELETE", "/api/v1/users/me/photo"): (
        "deleteMyPhoto", "Remove your photo",
        "Removes your photo. Having none is not an error."),
    ("GET", "/api/v1/users"): (
        "listUsers", "List the people on this installation",
        "Everybody, by id. Open to anybody signed in: sharing a library means choosing with whom."),
    ("POST", "/api/v1/users"): (
        "createUser", "Create a person",
        "A new account, with the permissions you send and no others. Requires `can_create_users`. "
        "`409 username_taken` if the name exists."),
    ("PUT", "/api/v1/users/{user_id}/permissions"): (
        "setUserPermissions", "Change a person's account permissions",
        "An omitted field stays as it is. Requires `can_manage_permissions`. The founder's permissions cannot "
        "be changed: `403 founder_protected`."),
    ("GET", "/api/v1/users/{user_id}/deletion-impact"): (
        "getUserDeletionImpact", "See what deleting a person takes away",
        "For the confirmation before `DELETE`: the person's libraries (with their books and how many people "
        "they are shared with, not counting the founder and the person), their files in the import area, "
        "e-readers and highlights. Same refusals as `DELETE`: `404 user_not_found`, "
        "`403 cannot_delete_self`, `403 founder_protected`."),
    ("DELETE", "/api/v1/users/{user_id}"): (
        "deleteUser", "Delete a person",
        "With the person go their e-readers, highlights, reading data and files in the import area. No "
        "library is left without an owner: each of theirs goes to the libraries trash and becomes yours, or, "
        "if the optional body says so (`{\"libraries\": {\"<slug>\": {\"action\": \"transfer\", \"to_user_id\": "
        "n}}}`), to another person, who loses their own share of it. Their libraries already in the trash "
        "become yours. `422 invalid_library_choice` for a choice that cannot be made. Requires "
        "`can_create_users`. Nobody deletes themselves (`403 cannot_delete_self`) and the founder cannot be "
        "deleted (`403 founder_protected`)."),
    ("POST", "/api/v1/users/me/tokens"): (
        "createAppToken", "Create an app token",
        "A token for a program, shown only in this response: the server keeps only its fingerprint. Requires a "
        "real session (`403 session_auth_required` with an app token). `scopes` is optional and today only "
        "`[\"full\"]` exists (`422 unsupported_scope` for anything else)."),
    ("GET", "/api/v1/users/me/tokens"): (
        "listMyTokens", "List your tokens",
        "Your live tokens: browsers (`type: web`) and apps and programs (`type: app`), with when they were last "
        "used (updated at most every ten minutes). `current` marks the token of this request. Revoked tokens "
        "do not appear, and the token itself never does."),
    ("DELETE", "/api/v1/users/me/tokens/{token_id}"): (
        "revokeMyToken", "Revoke one of your tokens",
        "Turns off a browser or app token of yours. Somebody else's is `404 token_not_found`, like one that "
        "does not exist."),
    ("GET", "/api/v1/users/{user_id}/photo"): (
        "getUserPhoto", "Get a person's photo",
        "The photo, as an image. With a person's or an e-reader's token, in the header. "
        "`404 photo_not_found` if there is none."),

    # ── entities ─────────────────────────────────────────────────────────
    ("GET", "/api/v1/entities"): (
        "listEntityTypes", "List the kinds of entities",
        "The kinds of values that can be listed and cleaned up across books: `authors`, `series`, `tags` and "
        "`publishers`."),
    ("GET", "/api/v1/entities/{entity_type}"): (
        "listEntities", "List the values of one kind",
        "The values of this kind, with how many books and in which libraries, in name order. For authors also "
        "the state of their card and a summary by state."),
    ("GET", "/api/v1/entities/{entity_type}/similar"): (
        "listSimilarEntities", "Find values that look like the same thing",
        "Groups of values that seem to be the same thing written differently (at most two hundred, largest "
        "first). Pairs declared different are left out."),
    ("GET", "/api/v1/entities/{entity_type}/distinct"): (
        "listDistinctEntityPairs", "List the pairs declared different",
        "The pairs of values declared different, newest first."),
    ("POST", "/api/v1/entities/{entity_type}/distinct"): (
        "markEntitiesDistinct", "Declare values different",
        "All pairs among `values` (at least two) stop being proposed as similar. Books are not touched. "
        "Requires at least one library you can edit."),
    ("DELETE", "/api/v1/entities/{entity_type}/distinct"): (
        "unmarkEntitiesDistinct", "Withdraw a declaration of difference",
        "The pairs among `values` will be proposed as similar again. Requires at least one library you can "
        "edit."),
    ("POST", "/api/v1/entities/{entity_type}/merge"): (
        "mergeEntities", "Merge or rename values",
        "Writes `target` on every book that carries one of `sources` (one source is a rename), in the "
        "libraries you can edit or in `library_slug`. For authors, files and folders follow, and the Wikipedia "
        "card passes to the author that stays."),
    ("POST", "/api/v1/entities/{entity_type}/prune"): (
        "pruneEntities", "Remove values without books",
        "Removes the values left without any book, typically after merges."),
    ("POST", "/api/v1/entities/series/dissolve"): (
        "dissolveSeries", "Dissolve series",
        "Removes the series `series_names` from their books without touching the books; with `to_tag` the "
        "series name becomes a tag. The number in the series stays written. Requires being able to edit the "
        "libraries."),

    # ── authors ──────────────────────────────────────────────────────────
    ("GET", "/api/v1/authors"): (
        "listAuthors", "List authors",
        "The authors of the libraries you can read (or of `library_slug` only), in name order, with how many "
        "books and pages they have there and their photo. `name` keeps the author with that name, ignoring "
        "case and accents."),
    ("POST", "/api/v1/authors/scrape-missing"): (
        "fetchMissingAuthorCards", "Fetch missing author cards from Wikipedia",
        "Looks up on Wikipedia the authors that need a card, chosen by the server; `force` ignores the waiting "
        "times. Answers `202` with the job, or `200` with `nothing_to_do` when no author needs it."),
    ("GET", "/api/v1/authors/image-search"): (
        "searchAuthorImages", "Search photos for an author",
        "Candidate photos from Wikimedia Commons (at most twelve). A search Commons could not do comes back "
        "empty, not as an error."),
    ("GET", "/api/v1/authors/{author_id}"): (
        "getAuthor", "Get an author's card",
        "Biographies, Wikipedia addresses, photo and Wikidata facts. For an author without a card the fields "
        "are empty. An author with no book in a library you can read is `404 author_not_found`."),
    ("PATCH", "/api/v1/authors/{author_id}"): (
        "updateAuthor", "Correct an author's card",
        "Requires `can_edit_authors`. An absent field is left alone; present and empty clears it (and Wikidata "
        "may fill it again). `name` renames the author and keeps its id: `409` if the name belongs to another "
        "author."),
    ("GET", "/api/v1/authors/{author_id}/books"): (
        "listAuthorBooks", "List an author's books",
        "The author's books in every library you can read, grouped by library (in the order of the Settings) "
        "and by title."),
    ("GET", "/api/v1/authors/{author_id}/reading-stats"): (
        "getAuthorReadingStats", "Get how much you read of an author",
        "Your books, «read» marks and highlights of this author, across the libraries you read or in "
        "`library_slug`, with the books' ids for your reading rows."),
    ("POST", "/api/v1/authors/{author_id}/refresh-wikipedia"): (
        "refreshAuthorFromWikipedia", "Rebuild an author's card from Wikipedia",
        "Rebuilds the card from Wikipedia (in the configured languages) and Wikidata, searching by name, within "
        "the request: it is one author."),
    ("POST", "/api/v1/authors/{author_id}/refresh-from-url"): (
        "refreshAuthorFromUrl", "Build an author's card from a Wikipedia page",
        "From a Wikipedia address given by hand (the address gives the language). "
        "`422 wikipedia_page_not_found` if the page does not exist."),
    ("PUT", "/api/v1/authors/{author_id}/photo"): (
        "setAuthorPhoto", "Upload an author's photo",
        "Replaces the photo with a file (jpg, png, webp or gif, at most 5 MB and 40 million pixels). The type is "
        "read from the content, never from the file name. `422 unsupported_image_format`, "
        "`422 image_too_many_pixels`, `413 photo_too_large`."),
    ("POST", "/api/v1/authors/{author_id}/photo-from-url"): (
        "setAuthorPhotoFromUrl", "Set an author's photo from an address",
        "Downloads the photo from an https address (for example one from the image search). "
        "`422 invalid_image_url`, `502 image_download_failed`."),
    ("DELETE", "/api/v1/authors/{author_id}/photo"): (
        "deleteAuthorPhoto", "Remove an author's photo",
        "`404 photo_not_found` if there is none."),
    ("DELETE", "/api/v1/authors/{author_id}/metadata"): (
        "resetAuthorCard", "Clear an author's card",
        "Clears biographies, addresses, Wikidata facts and photo: for when Wikipedia took the wrong person. The "
        "author and their books stay."),
    ("GET", "/api/v1/authors/{author_id}/photo"): (
        "getAuthorPhoto", "Get an author's photo",
        "The photo, as an image. With a person's or an e-reader's token, in the header. "
        "`404 photo_not_found` if there is none."),
    ("GET", "/api/v1/authors/{author_id}/photo/thumbnail"): (
        "getAuthorPhotoThumbnail", "Get an author's photo thumbnail",
        "A 200 px JPEG, with an ETag (`304` when unchanged), used by the KOReader plugin for the author's "
        "folder icon. Same credentials as the photo."),

    # ── stats ────────────────────────────────────────────────────────────
    ("GET", "/api/v1/stats/library-overview"): (
        "getLibraryOverview", "Get a library's catalog statistics",
        "Books, authors, series, formats and space, lengths, ratings, languages, tags of one library: they "
        "belong to the library and anybody who reads it sees them, except the ratings, which are yours. One "
        "library only (`*` is `422 invalid_library_scope`)."),
    ("GET", "/api/v1/stats/completed-books"): (
        "listCompletedBooks", "List the books you marked as read",
        "Across every library you read (how many books you read is not a property of a library), with the "
        "first author's details."),
    ("GET", "/api/v1/stats/foreign-readings"): (
        "listForeignReadings", "List readings Kolibre does not recognise",
        "Books read on your e-readers that match no book in Kolibre, one entry per file fingerprint "
        "(`file_hash`), with the devices that read them. Hidden ones are there with `hidden` true; "
        "`visible_count` counts the others."),
    ("POST", "/api/v1/stats/foreign-readings/assign"): (
        "assignForeignReading", "Say which book an unrecognised reading is",
        "The fingerprint becomes a historical fingerprint of `book_id`, for everybody: the reading rows "
        "of that file, already received or in the KOReader history, get the book. Requires being able to edit the book's library; a book you cannot see "
        "is `404 book_not_found`."),
    ("POST", "/api/v1/stats/foreign-readings/hide"): (
        "hideForeignReading", "Hide an unrecognised reading",
        "It stops counting among your readings (it stays in the list with `hidden` true). Only for you."),
    ("POST", "/api/v1/stats/foreign-readings/unhide"): (
        "unhideForeignReading", "Show an unrecognised reading again",
        "The opposite of hide."),

    # ── devices ──────────────────────────────────────────────────────────
    ("POST", "/api/v1/devices"): (
        "registerDevice", "Register an e-reader",
        "Registers an e-reader for you. The response carries the device token (`kolibre_tok_…`) to put in the "
        "plugin, shown only once: the server keeps its fingerprint and cannot say it again. The e-reader then "
        "talks to `/api/v1/device-sync` with that token."),
    ("GET", "/api/v1/devices"): (
        "listDevices", "List your e-readers",
        "Your e-readers, with their copies, in one page: a person has few."),
    ("PATCH", "/api/v1/devices/{device_id}"): (
        "updateDevice", "Change an e-reader",
        "Name, model, the folder cover, or the removal policy. Only the fields you send."),
    ("DELETE", "/api/v1/devices/{device_id}"): (
        "deleteDevice", "Delete an e-reader",
        "Deletes the e-reader with its copies, history and backups. Its token stops working."),
    ("POST", "/api/v1/devices/{device_id}/set-default"): (
        "setDefaultDevice", "Make an e-reader your default",
        "This e-reader becomes your default, and the others stop being it."),
    ("POST", "/api/v1/devices/{device_id}/queue"): (
        "queueDeviceAction", "Send a book to an e-reader, or remove it",
        "`send` or `remove`, at the next sync. `send` refuses a book already on board "
        "(`409 already_on_device`), waiting to be removed (`409 removal_pending`) or already queued "
        "(`409 already_queued`)."),
    ("POST", "/api/v1/devices/{device_id}/queue/bulk"): (
        "queueDeviceSends", "Send several books to an e-reader",
        "Only the books missing on the e-reader are queued; the others come back in `skipped` with their "
        "reason. A mixed selection is the normal case, not an error."),
    ("POST", "/api/v1/devices/{device_id}/copies/{copy_id}/acknowledge-removal"): (
        "acknowledgeCopyRemoval", "Acknowledge that the e-reader removed a book",
        "The copy the e-reader removed on its own (`removed_by_device`) is archived."),
    ("POST", "/api/v1/devices/{device_id}/copies/{copy_id}/cancel-pending"): (
        "cancelPendingCopyAction", "Cancel what the e-reader has not done yet",
        "A pending send disappears; a pending removal (even one the e-reader refused) goes back to `synced`."),
    ("POST", "/api/v1/devices/{device_id}/copies/{copy_id}/pair"): (
        "pairCopyWithBook", "Pair a copy with a book by hand",
        "The copy now points to another book you choose, in a library you read. This e-reader's highlights on "
        "the previous book move to the new one."),
    ("GET", "/api/v1/devices/{device_id}/sync-history"): (
        "getDeviceSyncHistory", "Get an e-reader's sync history",
        "The latest sync sessions, newest first. The server keeps a hundred per e-reader."),
    ("DELETE", "/api/v1/devices/{device_id}/vocabulary"): (
        "forgetDeviceVocabulary", "Forget an e-reader's vocabulary",
        "Forgets the words of this e-reader (and the copy of their file among the backups, or they would come "
        "back). The e-reader itself is untouched."),
    ("GET", "/api/v1/devices/{device_id}/backups"): (
        "listDeviceBackups", "List an e-reader's backups",
        "The files the e-reader saved on the server (KOReader's statistics, settings and vocabulary)."),
    ("GET", "/api/v1/devices/{device_id}/backups/download"): (
        "downloadDeviceBackups", "Download an e-reader's backups",
        "All the backups in one zip. One of the three routes that accept a link token in `?token=` (see "
        "Access), besides the header."),
    ("POST", "/api/v1/devices/{device_id}/restore-request/confirm"): (
        "confirmRestoreRequest", "Confirm a restore",
        "The second of three confirmations of a restore: the e-reader opened the request, you confirm it here, "
        "the e-reader applies it at its next sync."),
    ("DELETE", "/api/v1/devices/{device_id}/restore-request"): (
        "cancelRestoreRequest", "Cancel a restore",
        "Cancels the restore request open for this e-reader."),
    ("GET", "/api/v1/devices/{device_id}/diagnostics"): (
        "listDeviceDiagnostics", "List an e-reader's diagnostic logs",
        "The diagnostic logs (KOReader's `crash.log`, cleaned) the e-reader sent, newest first."),
    ("GET", "/api/v1/devices/{device_id}/diagnostics/{filename}"): (
        "getDeviceDiagnosticLog", "Read a diagnostic log",
        "One log, as plain text. Only names made of letters, digits, `_`, `.` and `-` reach the disk."),
    ("GET", "/api/v1/devices/{device_id}/inventory"): (
        "getDeviceInventory", "Get an e-reader's book folder inventory",
        "The last inventory the e-reader sent of its book folder, compared now with what the server knows: "
        "books in several copies with the one to keep, groups to look at, unrecognised files and those among "
        "them with highlights to save. It proposes and deletes nothing."),
    ("POST", "/api/v1/devices/{device_id}/dictionaries"): (
        "queueDeviceDictionary", "Send a dictionary to an e-reader",
        "Queues a dictionary for the next sync. `404 dictionary_not_found` for a language the server does not "
        "know, `409 dictionary_not_installed` for one it has not installed. Queuing it twice changes nothing."),
    ("DELETE", "/api/v1/devices/{device_id}/dictionaries/{language}"): (
        "unqueueDeviceDictionary", "Stop sending a dictionary to an e-reader",
        "Removes from the queue a dictionary that has not arrived yet. Nothing is uninstalled from the "
        "e-reader."),

    # ── device-sync (an e-reader with its device token) ─────────────────
    ("POST", "/api/v1/device-sync/handshake"): (
        "deviceSyncHandshake", "Start a sync",
        "The e-reader sends its manifest (`managed_books`: what it has; `missing_books`: what it lost), its "
        "plugin version and capabilities; the server answers with a `session_id` and what to do: books to "
        "download (`sends`), to remove (`removes`), to rename (`moves`), page counts and settings. A plugin too "
        "old for this server is `426 plugin_too_old`; a session already open is `409`. See the guide, «Writing "
        "a reader plugin»."),
    ("POST", "/api/v1/device-sync/ack"): (
        "deviceSyncAck", "Report the results of a sync batch",
        "Within a session: what was downloaded (`downloads`), removed (`deletions`) and renamed "
        "(`file_results`), each with its outcome. A session that does not exist is `404`."),
    ("POST", "/api/v1/device-sync/finish"): (
        "deviceSyncFinish", "Close a sync",
        "Closes the session (`session_id`, `outcome`, optional `phases`)."),
    ("POST", "/api/v1/device-sync/key-conversion"): (
        "convertDeviceKeys", "Convert an old manifest to v1 keys",
        "For e-readers coming from Kolibre 1.x: maps the old manifest entries to v1 keys "
        "(`\"<book_id>:<FORMAT>\"`). It writes nothing and can be called any number of times. Each entry ends in "
        "`converted` or `unresolved`, once."),
    ("POST", "/api/v1/device-sync/key-conversion/ack"): (
        "confirmDeviceKeyConversion", "Confirm a key conversion",
        "The e-reader rewrote its manifest with these pairs: for each, the server checks again that the old key "
        "still leads to the book of the new one, and renames this e-reader's copies."),
    ("GET", "/api/v1/device-sync/me"): (
        "getSyncingDevice", "Get the e-reader that is calling",
        "Who this device token belongs to: the plugin's «are you there?» before any action. An invalid or "
        "revoked device token is `401`."),
    ("GET", "/api/v1/device-sync/libraries"): (
        "listDeviceLibraries", "List the libraries the e-reader can see",
        "The libraries the e-reader's owner can read; `can_edit` if books can be added to them "
        "(`books/upload`)."),
    ("GET", "/api/v1/device-sync/siblings"): (
        "listSiblingDevices", "List the owner's other e-readers",
        "The same person's other e-readers: the candidates to restore from."),
    ("GET", "/api/v1/device-sync/capabilities"): (
        "getServerCapabilities", "Get what this server can do",
        "The features this server supports, for the plugin to adapt."),
    ("POST", "/api/v1/device-sync/pages"): (
        "reportDevicePages", "Report page counts",
        "The page counts measured on the e-reader, kept for display only."),
    ("POST", "/api/v1/device-sync/books/removed"): (
        "reportBookRemoved", "Say the e-reader no longer wants a book",
        "Its copies on this e-reader go away, so the next sync does not deliver the book again."),
    ("POST", "/api/v1/device-sync/books/delivered"): (
        "reportBookDelivered", "Report a book downloaded from the catalog",
        "The e-reader downloaded a book on its own (from the catalog): from now on the server manages it. "
        "Returns the copy, new or found again. `404 book_not_found` for a `book_id` that is not a book."),
    ("PUT", "/api/v1/device-sync/progress"): (
        "putReadingProgress", "Save the reading position",
        "The reading position of a book (the last one written wins), and the reading status set on the "
        "e-reader, if any. The book is given by key (`book_id` and `format`) or by fingerprint."),
    ("GET", "/api/v1/device-sync/progress"): (
        "getReadingProgress", "Get the reading position",
        "Where the reading of a book has got to, from any e-reader of the same person, by key (`book_id` and "
        "`format`) or by fingerprint."),
    ("GET", "/api/v1/device-sync/reading-chars/state"): (
        "getReadingCharsState", "Ask from when to send character readings",
        "The point from which to send the readings measured in characters."),
    ("POST", "/api/v1/device-sync/reading-chars/incremental"): (
        "uploadReadingChars", "Send new character readings",
        "The character readings the server does not have yet; the server processes them in the background."),
    ("GET", "/api/v1/stats/reading-rows"): (
        "getReadingRowsStatus", "Count reading rows by conversion state",
        "The reading rows of everyone by conversion state, and those whose book is missing by retry: daily for "
        "30 days, weekly until 180, then stopped. Administrators only."),
    ("GET", "/api/v1/readings/state"): (
        "getWebReadingsState", "Ask from which row number this browser sends readings",
        "The last reading row number the server has confirmed for this browser (format 2). Needs a browser "
        "session: `409 web_session_required` otherwise."),
    ("GET", "/api/v1/readings"): (
        "listReadings", "List your reading rows",
        "Your reading rows from every source (e-readers, the web reader, the KOReader import), in the order "
        "they were read (`at`, then `id`), a page at a time with a cursor: send back `next_cursor` for the "
        "next page. `source` takes an id from `GET /api/v1/readings/sources`; another person's is "
        "`404 reading_source_not_found`. Rows not yet converted into characters are there too, with their "
        "`conversion_status`. Only your own rows, for administrators too. The rows of a book in the trash, or "
        "of a library in the trash, are left out until it is restored; rows without a book (readings Kolibre "
        "does not recognise) are there."),
    ("GET", "/api/v1/readings/compact"): (
        "listReadingsCompact", "List your reading rows, light",
        "The same rows as `GET /api/v1/readings`, with the same filters and cursor, but only the fields a "
        "client needs to compute statistics, and pages of up to 20,000 rows (10,000 if not given). For reading "
        "back everything you have read, at once. Only your own rows."),
    ("GET", "/api/v1/readings/finished"): (
        "listFinishedBooks", "List when you finished your books",
        "Every time you finished a book: when your e-reader declared it finished (a new day each time, so a "
        "book read again counts again) or when you ticked «Read» on the site. Unticking «Read» does not "
        "remove anything. With `book_id`, one book. Only yours, administrators included. A book in the trash, "
        "or of a library in the trash, is left out until it is restored."),
    ("GET", "/api/v1/readings/sources"): (
        "listReadingSources", "List the sources of your reading rows",
        "Your e-readers, browsers and KOReader imports that wrote reading rows, deleted e-readers too "
        "(with `deleted_at`): the ids to give `source` in `GET /api/v1/readings`. Only your own."),
    ("POST", "/api/v1/readings"): (
        "uploadWebReadings", "Send reading rows from the web reader",
        "Reading rows in format 2 from the web reader, confirmed by number, for a book the person can read. "
        "Taken only when both the server switch for the web reader and the person's `web_reading_rows` "
        "preference are on; otherwise nothing is taken and `reason` says why."),
    ("GET", "/api/v1/device-sync/readings/state"): (
        "getReadingsState", "Ask from which row number to send readings",
        "The last reading row number the server has confirmed for this e-reader (formats 2 and 3)."),
    ("POST", "/api/v1/device-sync/readings"): (
        "uploadReadings", "Send reading rows",
        "Reading rows in format 2 or 3. The server confirms them by number: the e-reader deletes only what "
        "is confirmed. Rows it refuses are kept with their reason, and count as confirmed."),
    ("POST", "/api/v1/device-sync/highlights"): (
        "uploadDeviceHighlights", "Send highlights from the e-reader",
        "The highlights read from the e-reader's files. One already received (same place in the book) is "
        "updated, not doubled."),
    ("POST", "/api/v1/device-sync/highlights/auto-pair"): (
        "pairFileByContent", "Pair a file with a book by its content",
        "A file recognised by content: from now on its fingerprint leads to that book, and its highlights "
        "arrive at the next sync. `404 book_not_found` for a `book_id` that is not a book."),
    ("GET", "/api/v1/device-sync/catalog/sections/{section}"): (
        "listCatalogSection", "Browse the catalog by authors, series or tags",
        "The `authors`, `series` or `tags` of a library, each with how many books it has; `q` filters the "
        "names."),
    ("GET", "/api/v1/device-sync/catalog/discover"): (
        "discoverCatalogBooks", "Suggest books for the e-reader",
        "Books not on this e-reader, close to what was read on it."),
    ("GET", "/api/v1/device-sync/catalog"): (
        "browseCatalog", "Browse a library's catalog from the e-reader",
        "The books of a library, filtered and sorted (by author or newest first), in pages. "
        "`exclude_on_device` leaves out the books already on this e-reader."),
    ("GET", "/api/v1/device-sync/backups/state"): (
        "getDeviceBackupState", "Ask which backups the server has",
        "The backup files the server already has for this e-reader, with size and MD5: the plugin uploads only "
        "those that changed. KOReader-specific and optional for other readers."),
    ("POST", "/api/v1/device-sync/backups"): (
        "uploadDeviceBackup", "Upload a backup file",
        "One file per call, raw body; the server keeps the latest copy. KOReader's `statistics.sqlite3` and "
        "`vocabulary_builder.sqlite3` are also processed. Optional for other readers."),
    ("GET", "/api/v1/device-sync/stats/state"): (
        "getDeviceStatsState", "Ask from where to send KOReader statistics",
        "Where to resume sending KOReader's reading statistics. KOReader-specific."),
    ("POST", "/api/v1/device-sync/stats/incremental"): (
        "uploadDeviceStats", "Send new KOReader statistics",
        "The new rows of KOReader's statistics, merged into the server's copy. If the counts do not match the "
        "answer is `status: \"resync\"`, and the whole file is needed "
        "(`POST /api/v1/device-sync/backups?filename=statistics.sqlite3`). KOReader-specific."),
    ("POST", "/api/v1/device-sync/restore-requests"): (
        "requestRestore", "Ask to restore from another e-reader",
        "Asks to start again from another of the same person's e-readers' backups. Nothing is applied: the "
        "person confirms from the web interface, then the e-reader downloads the files and closes the request. "
        "A new request replaces the open one."),
    ("GET", "/api/v1/device-sync/restore-requests/{source_device_id}/file"): (
        "downloadRestoreFile", "Download a file to restore",
        "One backup file of the source e-reader, only with a request the person confirmed for that source."),
    ("POST", "/api/v1/device-sync/restore-requests/{request_id}/complete"): (
        "completeRestore", "Close a restore",
        "The e-reader wrote the files: the request is closed."),
    ("POST", "/api/v1/device-sync/diagnostics"): (
        "uploadDeviceDiagnostics", "Send a diagnostic log",
        "KOReader's log, already cleaned by the plugin, as raw text. The server names it and keeps the last "
        "ten. Optional for other readers."),
    ("POST", "/api/v1/device-sync/inventory"): (
        "uploadDeviceInventory", "Send the book folder inventory",
        "A snapshot of the e-reader's book folder, replacing the previous one. Nothing is deleted or proposed "
        "on the e-reader."),
    ("POST", "/api/v1/device-sync/dictionaries/ack"): (
        "confirmDictionaryArrived", "Confirm a dictionary arrived",
        "The dictionary arrived whole: it leaves this e-reader's queue. Confirming twice is not an error."),
    ("GET", "/api/v1/device-sync/dictionaries/{language}/manifest"): (
        "getDictionaryManifest", "Get a dictionary's file list",
        "The files of a StarDict dictionary, to download one by one."),
    ("GET", "/api/v1/device-sync/dictionaries/{language}/files/{filename}"): (
        "getDictionaryFile", "Download a dictionary file",
        "One file of the dictionary; only the names in its manifest."),
    ("POST", "/api/v1/device-sync/scan-unmatched"): (
        "scanUnmatchedFiles", "Find which e-reader files the server recognises",
        "Which files of the e-reader the server recognises by fingerprint (with candidates), which it does "
        "not (sent back untouched), and which belong to a deleted or trashed book (not to propose)."),
    ("POST", "/api/v1/device-sync/identify-file"): (
        "identifyFileByContent", "Identify a file by its content",
        "The book of an e-reader file, recognised by its text: the file arrives raw and the server extracts "
        "it."),
    ("POST", "/api/v1/device-sync/books/upload"): (
        "uploadBookFromDevice", "Add a file from the e-reader to a library",
        "A file no fingerprint recognises enters `library` (which the owner must be able to edit) as a new "
        "book, the same way as an import: cover, pages, quality, full-text index."),
    ("POST", "/api/v1/device-sync/authors/resolve"): (
        "resolveAuthorIds", "Find author ids from names",
        "For author folders already on the e-reader, named after the author: their ids, to ask for the folder "
        "picture (`GET /api/v1/authors/{author_id}/photo/thumbnail`)."),

    # ── libraries ────────────────────────────────────────────────────────
    ("GET", "/api/v1/libraries"): (
        "listLibraries", "List the libraries you can see",
        "In the installation's order: the first is the default. Each with its `slug`, the name used in "
        "addresses and in `library_slug` parameters."),
    ("POST", "/api/v1/libraries"): (
        "createLibrary", "Create a library",
        "A new, empty library owned by you. `409 library_name_taken` if the name exists, "
        "`409 library_name_in_trash` if it belongs to a library in the trash; `422` if its folder would be the "
        "name of a page of the web interface."),
    ("GET", "/api/v1/libraries/{library_slug}"): (
        "getLibrary", "Get a library",
        "One library you can see, with its settings and your permissions on it. `404 library_not_found` "
        "otherwise."),
    ("PATCH", "/api/v1/libraries/{library_slug}"): (
        "updateLibrary", "Change a library's settings",
        "`quality_enabled` (turning it on queues a quality run) and `fulltext_enabled`. An omitted field is "
        "left alone. Requires being able to edit the library."),
    ("DELETE", "/api/v1/libraries/{library_slug}"): (
        "deleteLibrary", "Move a library to the trash",
        "The library goes to the libraries trash, with everything in it. Only its owner or the founder."),
    ("PUT", "/api/v1/libraries/order"): (
        "setLibraryOrder", "Set the order of the libraries",
        "The libraries by id, in order: the first becomes everybody's default. Administrators only: it is a "
        "choice of the installation."),
    ("GET", "/api/v1/libraries/trash"): (
        "listTrashedLibraries", "List the libraries in the trash",
        "The trashed libraries you can act on, newest first: those you own (to restore them), and all of them"
        " for administrators (to delete them for good) and for the founder."),
    ("GET", "/api/v1/libraries/trash/count"): (
        "countTrashedLibraries", "Count the libraries in the trash",
        "How many trashed libraries you can act on: a light call for a badge."),
    ("GET", "/api/v1/libraries/trash/{library_id}/deletion-impact"): (
        "getLibraryDeletionImpact", "See what deleting a trashed library removes",
        "The summary before deleting for good. Administrators or the founder."),
    ("POST", "/api/v1/libraries/trash/{library_id}/restore"): (
        "restoreLibrary", "Restore a library from the trash",
        "The library comes back with everything: name, owner, shares, order, highlights and readings. Only "
        "its owner or the founder (`403 library_permission_denied`). `devices_that_had_it` lists the books "
        "e-readers had already removed, to offer sending them again."),
    ("DELETE", "/api/v1/libraries/trash/{library_id}"): (
        "purgeLibrary", "Delete a trashed library for good",
        "Database and disk. Administrators or the founder."),
    ("GET", "/api/v1/libraries/{library_slug}/permissions"): (
        "listLibraryPermissions", "See who a library is shared with",
        "The owner and the people the library is shared with, with their level."),
    ("PUT", "/api/v1/libraries/{library_slug}/permissions/{user_id}"): (
        "setLibraryPermission", "Share a library with a person",
        "Gives or changes a person's access (`can_edit`, `can_share`, `can_manage`). Whoever can manage "
        "permissions (the owner, the founder, or a person with `can_manage`) can set any level. Whoever can "
        "only share can give access and add `can_edit`, only on a library they can edit themselves; they can "
        "never give `can_share` or `can_manage`, never lower or remove what a person has, and never change "
        "their own access: each is `403 library_permission_denied`. Sending again what a person already has "
        "is not a change. The owner already has every permission: `422 owner_has_every_permission`; `404 "
        "user_not_found` for an unknown person. To remove an access, use `DELETE` on the same address."),
    ("DELETE", "/api/v1/libraries/{library_slug}/permissions/{user_id}"): (
        "removeLibraryPermission", "Stop sharing a library with a person",
        "Requires managing permissions: the owner, the founder, or a person with `can_manage` (`403 "
        "library_permission_denied` otherwise, also for whoever can only share). `revoked` is false if the "
        "person had no access. The owner's access cannot be removed: `422 owner_has_every_permission`."),
    ("PUT", "/api/v1/libraries/{library_slug}/owner"): (
        "changeLibraryOwner", "Give a library to another person",
        "Only the owner or the founder (`403 library_permission_denied`). The previous owner keeps a full "
        "share (edit, share and manage); a share the new owner had is removed. `404 user_not_found` for an "
        "unknown person."),
    ("GET", "/api/v1/libraries/{library_slug}/custom-columns"): (
        "listCustomColumns", "List a library's custom columns",
        "The custom columns of the library (as in Calibre), with label, name and type."),
    ("POST", "/api/v1/libraries/{library_slug}/custom-columns"): (
        "createCustomColumn", "Create a custom column",
        "`422` if the label or the type is not acceptable."),
    ("DELETE", "/api/v1/libraries/{library_slug}/custom-columns/{label}"): (
        "deleteCustomColumn", "Delete a custom column",
        "Removes the column and its values. The estimated pages column cannot be removed (`422`)."),
    ("GET", "/api/v1/libraries/{library_slug}/sync-manifest"): (
        "getLibrarySyncManifest", "Plan the download of a library",
        "Columns, full-text index and number of books, for a client that keeps a local copy; the books are "
        "then requested in pages with `GET /api/v1/books?library_slug=…`."),
    ("GET", "/api/v1/libraries/{library_slug}/fulltext/download"): (
        "downloadFulltextIndex", "Download a library's full-text index",
        "It contains the text of the books, so it requires being able to read the library. "
        "`404 fulltext_index_not_found` if there is none."),
    ("POST", "/api/v1/libraries/{library_slug}/books/upload"): (
        "uploadBookToLibrary", "Upload a book into a library",
        "`metadata` (JSON, at least `title`), the format files (or none, for a record only) and the cover, as "
        "multipart. Then, as for every book that enters: quality, pages, fingerprints. Used by the Calibre "
        "plugin. Requires being able to edit the library."),
    ("GET", "/api/v1/libraries/{library_slug}/quality/status"): (
        "getLibraryQualityStatus", "Get a library's EPUB quality status",
        "The counts of the EPUB quality scores, and the library's quality job if one is queued or running."),
    ("POST", "/api/v1/libraries/{library_slug}/quality/analyze"): (
        "analyzeLibraryQuality", "Measure the EPUB quality of a library",
        "Answers `202` with the job; `force` also redoes books already scored. `409 quality_disabled` if quality "
        "is off for the library, `409 job_already_running` if a run is going on."),
    ("GET", "/api/v1/libraries/{library_slug}/quality/books"): (
        "listLibraryQualityBooks", "List a library's books by EPUB quality",
        "In pages. `sort` is `field:direction` with one field: `score`, `title`, `author`, `defects` or "
        "`dimensions.<name>`; books missing that value go last either way."),
    ("GET", "/api/v1/books/{book_id}/quality"): (
        "getBookQuality", "Get a book's EPUB quality",
        "`404 book_not_found` if you cannot see the book; `404 quality_not_found` if it was not measured yet. "
        "A failed analysis is not an error of the route: `status` is `analysis_error`."),
    ("GET", "/api/v1/libraries/{library_slug}/fulltext/status"): (
        "getFulltextStatus", "Get a library's full-text search status",
        "Whether it is on, how many books the index has, the last indexing, the index size and its limit."),
    ("POST", "/api/v1/libraries/{library_slug}/fulltext/index"): (
        "indexLibraryFulltext", "Index a library for full-text search",
        "Answers `202` with the job. `mode`: `incremental` (default) skips books indexed and unchanged, "
        "`rebuild` redoes all. `409 fulltext_disabled` if search is off for the library."),
    ("GET", "/api/v1/fulltext/search"): (
        "searchFulltext", "Search the text of the books",
        "In one library (`library_slug`) or, without it, in all those you can see that have search on. `q` "
        "uses SQLite FTS5 syntax: words (all of them), `\"exact phrase\"`. Most relevant first."),
    ("POST", "/api/v1/libraries/{library_slug}/rescan"): (
        "rescanLibrary", "Add the books found in the library folder",
        "Puts into the catalog the books that are in the library's folder but not in the catalog, with "
        "fingerprints and pages. Answers `202` with the job; its result says how many were imported."),
    ("POST", "/api/v1/libraries/{library_slug}/recompute-pages"): (
        "recomputeLibraryPages", "Recompute estimated pages",
        "Answers `202` with the job. `only_missing` for books without pages, `book_ids` for those books only "
        "(`422 book_not_in_library` if one is not in the library)."),
    ("POST", "/api/v1/libraries/{library_slug}/recompute-fingerprints"): (
        "recomputeLibraryFingerprints", "Recompute file fingerprints",
        "The fingerprints e-readers recognise books by, for every file of the library. Answers `202` with the "
        "job."),
    ("POST", "/api/v1/libraries/{library_slug}/align-opf"): (
        "alignLibraryOpf", "Align EPUB metadata with the catalog",
        "Compares the metadata inside the EPUBs with the catalog and, without `dry_run`, queues the rewrite of "
        "those that differ. Answers `202` with the job; its result says how many were checked and changed."),
    ("GET", "/api/v1/libraries/{library_slug}/path-issues"): (
        "listLibraryPathIssues", "Find books in the wrong folder",
        "Which books are not in the folder where Calibre would put them. Read-only, immediate. `limit` cuts "
        "the examples, not the counts."),
    ("POST", "/api/v1/libraries/{library_slug}/repair-paths"): (
        "repairLibraryPaths", "Move books to the right folder",
        "Moves books into the folder of the right author. Answers `202` with the job; `book_ids` for those "
        "books only, `limit` for at most that many. Result: `moved`, `failed`, `remaining`."),
    ("POST", "/api/v1/libraries/import"): (
        "importCalibreLibrary", "Import a Calibre library already on the server",
        "Without copying it: the library points to its folder. The library exists at once; then pages and "
        "fingerprints are recomputed in jobs (answers `202`)."),

    # ── interventions ────────────────────────────────────────────────────
    ("GET", "/api/v1/interventions/duplicates"): (
        "getDuplicates", "Get the latest duplicate search",
        "The latest duplicate search of the library, without redoing it, and the search in progress if any."),
    ("POST", "/api/v1/interventions/duplicates/scan"): (
        "scanDuplicates", "Search duplicates again",
        "Redoes and keeps the duplicate search of the library. Answers `202` with the job. Requires being able "
        "to edit the library."),
    ("GET", "/api/v1/interventions/duplicates/distinct"): (
        "listDistinctBookPairs", "List the pairs declared not duplicates",
        "Pairs declared «not the same book», with both books in libraries you read, newest first."),
    ("POST", "/api/v1/interventions/duplicates/distinct"): (
        "markBooksDistinct", "Declare books not duplicates",
        "The pairs stop coming back among the duplicates. Requires being able to edit the libraries and the "
        "books."),
    ("DELETE", "/api/v1/interventions/duplicates/distinct/{pair_id}"): (
        "unmarkBooksDistinct", "Withdraw «not duplicates»",
        "The pair may come back at the next search. `404 pair_not_found` if it does not exist or you cannot "
        "see it, `403` if one of the two libraries cannot be edited."),
    ("POST", "/api/v1/interventions/duplicates/merge"): (
        "mergeDuplicateBooks", "Merge duplicate books",
        "Merges `merge_book_ids` into `keep_book_id`. `library_slug` is required: the library of the "
        "duplicate search, which you must be able to edit. Highlights move to the kept book with their text "
        "but without their position: Kolibre looks for each passage in the kept book and anchors it again; a "
        "passage it cannot find leaves the highlight as text without a position. Reading rows, reading "
        "positions (where a person had one on both books, the most recent stays) and e-reader copies move "
        "too. The character counts of the merged books are dropped. The merged books"
        " go to the books trash (30 days). Every book must be visible (`404 book_not_found`) and in a library"
        " you can edit (`403 library_permission_denied`)."),
    ("POST", "/api/v1/interventions/duplicates/merge-identical"): (
        "mergeIdenticalDuplicates", "Merge all identical files at once",
        "Merges every group of identical files of the kept search, exactly as `duplicates/merge` does "
        "(highlights lose their position and are anchored again; the character counts of the "
        "merged books are dropped), and moves the merged books to the books trash (30 days). Requires being "
        "able to edit the library."),
    ("GET", "/api/v1/interventions/orphaned-device-copies"): (
        "listOrphanedDeviceCopies", "List e-reader copies of books that are gone",
        "Copies on your e-readers whose book is no longer in any library."),
    ("POST", "/api/v1/interventions/orphaned-device-copies/forget"): (
        "forgetOrphanedDeviceCopies", "Forget e-reader copies of books that are gone",
        "Removes the given rows from the server's count (only your e-readers', and only while still without a "
        "book). The file on the e-reader is not touched."),
    ("POST", "/api/v1/interventions/orphaned-device-copies/schedule-removal"): (
        "removeOrphanedDeviceCopies", "Remove from the e-reader copies of books that are gone",
        "Only rows of your e-readers that are still without a book. Each row waits for removal, and the "
        "e-reader carries it out at its next sync, asking first if its settings say so. Refused, and listed: "
        "rows whose file is a copy of a book still in a library (`refused_live_book`; those can only be "
        "forgotten, see `forgettable_ids`) and rows on e-readers that do not accept removals "
        "(`refused_device_policy`)."),
    ("GET", "/api/v1/interventions/reserved-library-slugs"): (
        "listReservedLibrarySlugs", "Find libraries whose folder name is reserved",
        "Among the libraries you can see, those whose folder name is reserved by the web interface: they need "
        "renaming."),
    ("GET", "/api/v1/interventions/device-health"): (
        "getDeviceHealth", "Get the e-reader health check",
        "The result of the last check of the link between e-readers and libraries, or the progress of the "
        "running one. Non-administrators see only the entries of their libraries and their e-readers."),
    ("POST", "/api/v1/interventions/device-health/check"): (
        "checkDeviceHealth", "Run the e-reader health check",
        "On all libraries. Answers `202` with the job; `409 job_already_running` if one is running."),
    ("POST", "/api/v1/interventions/device-health/recompute-fingerprints"): (
        "recomputeHealthFingerprints", "Recompute the fingerprints the health check found stale",
        "From the check's `fingerprints_to_recompute`, keeping the old one as historical. Answers `202` with "
        "the job. Nothing is touched on the e-readers."),
    ("POST", "/api/v1/interventions/device-health/forget-missing"): (
        "forgetMissingFingerprints", "Forget fingerprints of missing files",
        "From the check's `missing_files`. Requires being able to edit the library of every book given (`403`"
        " otherwise). A fingerprint whose file came back stays, and is counted in `file_returned`."),
    ("GET", "/api/v1/interventions/device-conflicts"): (
        "listDeviceConflicts", "List your e-readers' conflicts",
        "The open conflicts of your e-readers, with what is needed to decide (that e-reader's readings and "
        "highlights on that book) and the decisions proposed, best first (`proposed_actions`)."),
    ("POST", "/api/v1/interventions/device-conflicts/resolve-by-book"): (
        "resolveDeviceConflictsByBook", "Decide a book's conflicts on all your e-readers",
        "The same decision on every e-reader of yours with a conflict on that book. Copies where it cannot "
        "apply come back in `refused`, with the reason. `404 conflict_not_found` if none of your e-readers has "
        "an open conflict on the book."),
    ("POST", "/api/v1/interventions/device-conflicts/scan"): (
        "scanDeviceConflicts", "Check all e-reader conflicts now",
        "It usually runs daily with maintenance. Answers `202` with the job. Administrators only "
        "(`403 admin_required`): it looks at everybody's e-readers."),
    ("POST", "/api/v1/interventions/device-conflicts/{conflict_id}/resolve"): (
        "resolveDeviceConflict", "Decide an e-reader conflict",
        "`retry_rename` (only for a name conflict), `remove` or `remove_and_resend`. `404 conflict_not_found` "
        "if it does not exist or belongs to someone else's e-reader; `409 decision_refused` if the decision "
        "cannot be taken, with the reason."),

    # ── books ────────────────────────────────────────────────────────────
    ("GET", "/api/v1/books"): (
        "listBooks", "List the books of a library",
        "One page of the books of `library_slug`, filtered by `q` (Kolibre's search language) and sorted by "
        "`sort` (a list of `field:direction`, custom columns as `custom:<label>`); newest first without "
        "`sort`. The answer carries an `ETag`: send it back in `If-None-Match` and an unchanged page is "
        "`304`, without being built again."),
    ("GET", "/api/v1/books/{book_id}"): (
        "getBook", "Get a book",
        "One book with its details, description included. `404 book_not_found` if it does not exist or you "
        "cannot see it."),
    ("PATCH", "/api/v1/books/{book_id}"): (
        "updateBook", "Change a book's metadata",
        "Changes only the fields you send: an omitted field is left alone, `null` (or `[]`) clears it. Fields: "
        "`title`, `authors`, `series`, `series_index`, `tags`, `publisher`, `languages`, `pub_date`, `rating` "
        "(stars), `description`, `identifiers`, `page_count`, `read` (yours) and `custom_fields` "
        "(`{label: value}`); and the edition's fields: `subtitle`, `contributors` (the whole list of "
        "`{name, role}`), `collection`, `collection_number`, `original_title`, `original_language` and "
        "`first_published` (a year). Every field changed is recorded as typed by hand (`field_sources`). "
        "Changing only `read` and `rating`, which are yours, needs only reading the book; anything else needs "
        "editing the library. Returns the updated book."),
    ("DELETE", "/api/v1/books/{book_id}"): (
        "deleteBook", "Move a book to the trash",
        "The book goes to the books trash for 30 days: it disappears from lists and from e-readers, and its "
        "readings and highlights stay, coming back with a restore."),
    ("POST", "/api/v1/books/bulk-update"): (
        "bulkUpdateBooks", "Change several books at once",
        "`{\"book_ids\": [...], \"fields\": {...}, \"tags_add\": [...], \"tags_remove\": [...]}`. The fields "
        "are those of PATCH (for `languages` only the first is written), except the edition's fields, which "
        "are changed one book at a time."),
    ("GET", "/api/v1/books/field-values"): (
        "listBookFieldValues", "Count the values of each field",
        "The distinct values of every field, with counts, over the books matching `q`. «Read» is counted for "
        "you."),
    ("GET", "/api/v1/books/pagination-hint"): (
        "getBookPaginationHint", "Ask whether to page a library",
        "Whether the books of this library should be requested in pages or all at once, given the server "
        "setting and the number of books."),
    ("GET", "/api/v1/books/{book_id}/cover"): (
        "getBookCover", "Get a book's cover",
        "The original cover; for a book without one, a cover drawn from title and author (header "
        "`X-Kolibre-Cover: costruita`). With a person's or an e-reader's token, in the header."),
    ("GET", "/api/v1/books/{book_id}/cover/thumbnail"): (
        "getBookCoverThumbnail", "Get a book's cover thumbnail",
        "At most 400x600, JPEG, with an `ETag`: with the same `If-None-Match` the answer is `304` without a "
        "body. Cached privately by the browser for a day."),
    ("GET", "/api/v1/books/{book_id}/download"): (
        "downloadBook", "Download a book file",
        "The file of one format (`format=EPUB`); without `format`, the book's first format. With a person's or "
        "an e-reader's token in the header; it is also one of the three routes that accept a link token in "
        "`?token=` (see Access). `404 book_has_no_formats` if the book has no file."),
    ("GET", "/api/v1/books/{book_id}/description/raw"): (
        "getBookRawDescription", "Get a book's raw description",
        "The description as stored, not cleaned: for an editor that changes it and sends it back with PATCH."),
    ("DELETE", "/api/v1/books/{book_id}/formats/{format}"): (
        "deleteBookFormat", "Remove a format from a book",
        "Its copies on e-readers are removed at the next sync. `422 format_not_removable` if the catalog "
        "refuses."),
    ("GET", "/api/v1/books/convert-info"): (
        "getConvertInfo", "Ask whether the server can convert",
        "Whether conversion is available, and to which formats."),
    ("POST", "/api/v1/books/{book_id}/convert"): (
        "convertBook", "Convert a book and add the format",
        "Converts with `ebook-convert` and adds the result as a new format, within the request; download it "
        "afterwards with `/download?format=…`. `501 feature_unavailable` if the converter is missing."),
    ("POST", "/api/v1/books/{book_id}/convert/file"): (
        "convertBookToFile", "Convert a book and download the result",
        "Converts and sends the converted file, without adding it to the book. Same errors as `/convert`; "
        "requires being able to edit the book."),
    ("GET", "/api/v1/books/bulk-convert"): (
        "getBulkConvertStatus", "Get the last bulk conversion",
        "The latest bulk conversion, book by book."),
    ("POST", "/api/v1/books/bulk-convert"): (
        "bulkConvertBooks", "Convert several books",
        "Converts the books to `target_format` (`mobi`, `pdf` or `txt`; case does not matter), one book at a "
        "time, in a job: answers `202` with the job at once. Every book must be editable by you. `422 "
        "unsupported_target_format` for another format; `501 feature_unavailable` if the server has no "
        "converter (Calibre's `ebook-convert`); `409 job_already_running` if a run is going on."),
    ("GET", "/api/v1/books/reading-progress"): (
        "listReadingProgress", "List your reading positions in a library",
        "Your positions on the books of a library, by book id, in pages."),
    ("GET", "/api/v1/books/{book_id}/reading-position"): (
        "getReadingPosition", "Get your position in a book",
        "Where you got to in the book (`progress` from 0 to 1)."),
    ("PUT", "/api/v1/books/{book_id}/reading-position"): (
        "putReadingPosition", "Save your position in a book",
        "The web reader's position. Being able to read the book is enough: the position is yours, not the "
        "library's."),
    ("POST", "/api/v1/books/{book_id}/recompute-pages"): (
        "recomputeBookPages", "Recompute a book's estimated pages",
        "Immediately. `422 page_count_unavailable` for a format that cannot be counted."),
    ("GET", "/api/v1/books/{book_id}/toc"): (
        "getBookToc", "Get a book's table of contents",
        "As it is in the file (EPUB or PDF)."),
    ("PUT", "/api/v1/books/{book_id}/toc"): (
        "putBookToc", "Write a book's table of contents",
        "Writes the whole table of contents into the file, replacing the current one."),
    ("GET", "/api/v1/books/{book_id}/toc/characters"): (
        "getBookTocCharacters", "Get the table of contents in characters",
        "The EPUB's table of contents with where each entry starts and ends, in characters from the start of "
        "the book: the same measure as `char_start` and `char_end` of your reading rows, for a map of the "
        "book. Worked out from the server's copy of the file. A book without an EPUB, or whose file is "
        "missing, answers with that `status` and no entries."),
    ("GET", "/api/v1/books/{book_id}/toc/destinations"): (
        "listTocDestinations", "List where a table of contents can point",
        "The files and anchors of an EPUB, or the pages of a PDF."),
    ("GET", "/api/v1/books/{book_id}/toc/destination-preview"): (
        "previewTocDestination", "Preview a file of an EPUB",
        "The raw HTML of one file of the EPUB, in JSON (`html`). EPUB only: `422 epub_required`."),
    ("POST", "/api/v1/books/{book_id}/toc/anchors"): (
        "createTocAnchor", "Get or create an anchor at a point",
        "The anchor at the clicked point: the element's own, or a new one written into the file. "
        "`422 anchor_unresolved` if the point cannot be found."),
    ("POST", "/api/v1/books/{book_id}/toc/generate-preview"): (
        "generateTocPreview", "Generate a table of contents to review",
        "Built from the book's structure; not saved (PUT saves it). Headings without an `id` get one in the "
        "file."),
    ("POST", "/api/v1/books/{book_id}/metadata-candidates/fetch"): (
        "fetchMetadataCandidates", "Search metadata for a book",
        "Looks up the book in external sources (Open Library, Google Books, Wikidata) from its current title "
        "and author, and by its ISBN when it has one: the candidate with the same ISBN comes first. The result "
        "is kept for 30 days; a valid earlier search with the same title, author and ISBN is reused."),
    ("GET", "/api/v1/books/{book_id}/metadata-candidates"): (
        "getMetadataCandidates", "Get the last metadata search",
        "The latest search, if not expired (`found` false otherwise). It does not query the sources."),
    ("GET", "/api/v1/books/{book_id}/cover-candidates"): (
        "listCoverCandidates", "Find covers for an ISBN",
        "The covers the sources have for an ISBN (also one not saved yet). `422 invalid_isbn` for a wrong "
        "check digit. Nothing is saved."),
    ("POST", "/api/v1/books/{book_id}/apply-metadata"): (
        "applyMetadata", "Apply found metadata to a book",
        "The values of a cached candidate (`candidate_id`, all or only `fields`) or those written in the body. "
        "Identifiers and tags are added to the book's own. With `cover_in_file: true`, the cover applied in this "
        "request also goes into the book's EPUB, this time only: Kolibre does not remember it, and later "
        "rewrites of the file for other fields leave that cover as it is. It needs a cover in the same request "
        "and an EPUB format (`422 validation_error` otherwise); a cover that cannot be downloaded is not "
        "applied, and nothing goes into the file. The answer says whether the cover was applied "
        "(`cover_applied`) and, if not, why (`cover_error`): `cover_too_large`, `image_too_many_pixels`, "
        "`unsupported_image_format`, `invalid_image_url` (not https, the local network, an unknown name) or "
        "`image_download_failed`. Both are null without a cover in the request."),
    ("PUT", "/api/v1/books/{book_id}/cover"): (
        "uploadBookCover", "Upload a book's cover",
        "Replaces the cover with a file (multipart `file`): jpg, png, webp or gif, at most 5 MB and 40 million "
        "pixels. The type is read from the content, never from the file name. It is stored as Calibre stores "
        "covers: a JPEG within 1650x2200 pixels (a JPEG that already is one stays as it is). The answer is the book's detail, with the new cover address. "
        "With `cover_in_file: true` (a form field) the cover also goes into the book's EPUB, this time only; "
        "for a book without an EPUB it is `422 validation_error`, before anything is written. "
        "`413 cover_too_large`, `422 image_too_many_pixels`, `422 unsupported_image_format`: nothing is written. "
        "A body over the limit is refused while it arrives, without reading the rest."),
    ("POST", "/api/v1/books/titles"): (
        "getBookTitles", "Get the titles of several books",
        "The title, library, authors and page count of several books at once (`book_ids`, at most 500: over that "
        "`422 validation_error`). Only the books you can read; the others, missing, in the bin or in a library "
        "you cannot read, are listed in `missing` without saying which."),
    ("POST", "/api/v1/books/device-presence"): (
        "getBooksDevicePresence", "Find which e-readers have these books",
        "On which e-readers each book is (all e-readers: deleting a book touches them all). Every book must be "
        "readable by you."),
    ("POST", "/api/v1/books/deletion-impact"): (
        "getBooksDeletionImpact", "See what deleting books would affect",
        "What is hidden (`trash`) or removed (`forever`) by deleting these books, before doing it."),
    ("POST", "/api/v1/books/move-impact"): (
        "getBooksMoveImpact", "See what moving books would do to e-readers",
        "What happens on e-readers if these books are moved or merged. Changes nothing; at most 500 "
        "operations."),
    ("POST", "/api/v1/books/{book_id}/recompute-fingerprints"): (
        "recomputeBookFingerprints", "Recompute a book's fingerprints",
        "From the files as they are on disk. `404 book_has_no_formats` if the book has no file."),
    ("POST", "/api/v1/books/{book_id}/recompute-quality"): (
        "recomputeBookQuality", "Measure a book's EPUB quality again",
        "Answers `202` with the job. `422 epub_required` without an EPUB, `409 quality_disabled` if quality is "
        "off for its library."),
    ("POST", "/api/v1/books/{book_id}/index-fulltext"): (
        "indexBookFulltext", "Re-index a book for full-text search",
        "Answers `202` with the job. `409 fulltext_disabled` if search is off for its library."),
    ("POST", "/api/v1/books/{book_id}/copy"): (
        "copyBook", "Copy a book to another library",
        "Files, metadata, cover and everything derived from the file. Requires reading the book and editing "
        "the target library. `409 book_already_in_library` if the target already has the same book."),
    ("POST", "/api/v1/books/{book_id}/move"): (
        "moveBook", "Move a book to another library",
        "Copies it, then highlights, readings, positions and e-reader copies move to the new book, and the "
        "original goes to the trash. If the target already has the same book, they are merged (`merged: true`)."),
    ("GET", "/api/v1/books/trash"): (
        "listTrashedBooks", "List the books in the trash",
        "The trashed books of the libraries you can see, newest first (`library_slug`: of one only)."),
    ("GET", "/api/v1/books/trash/count"): (
        "countTrashedBooks", "Count the books in the trash",
        "How many trashed books you can see: a light call for a badge."),
    ("POST", "/api/v1/books/trash/{book_id}/restore"): (
        "restoreBook", "Restore a book from the trash",
        "With its readings, highlights and positions."),
    ("DELETE", "/api/v1/books/trash/{book_id}"): (
        "purgeBook", "Delete a trashed book for good",
        "Database and files."),
    ("DELETE", "/api/v1/books/trash"): (
        "emptyBookTrash", "Empty the books trash",
        "Deletes for good every trashed book of the libraries you can edit."),
    ("GET", "/api/v1/books/{book_id}/placements"): (
        "getHighlightPlacements", "Get where a book's highlights could not be placed",
        "The book's highlights that have no place in the text today, the report of the last finished check "
        "(or null), and `active_job_id` for a check in progress."),
    ("POST", "/api/v1/books/{book_id}/verify-placements"): (
        "verifyHighlightPlacements", "Place a book's highlights again",
        "Tries again to place the book's highlights that have no place yet, and writes a new report. Answers "
        "`202` with the job."),
}

#: Le descrizioni dei tag, nell'ordine in cui `/docs` li mostra: prima come
#: si entra, poi il catalogo, le note e la lettura, i lavori e l'arrivo dei
#: libri, i lettori, e infine l'amministrazione e i plugin.
TAGS: list = [
    {"name": "system", "description": "Server version and public addresses. Start here: no token needed."},
    {"name": "auth", "description": "Signing in and the tokens a client uses. See the guide, «Access»."},
    {"name": "pairing", "description": "One-time invites a program exchanges for its own app token, without "
                                       "knowing your password."},
    {"name": "users", "description": "Your profile, preferences and tokens; the people on this installation."},
    {"name": "libraries", "description": "Libraries, their sharing, settings, and the work done on a whole "
                                         "library (quality, full-text index, maintenance)."},
    {"name": "books", "description": "The catalog: books, their files and covers, metadata, positions, the "
                                     "books trash."},
    {"name": "authors", "description": "Authors and their cards (biography, photo, Wikipedia and Wikidata)."},
    {"name": "entities", "description": "Cleaning up authors, series, tags and publishers across books."},
    {"name": "highlights", "description": "Highlights and notes, from the web reader, e-readers and Calibre."},
    {"name": "vault-notes", "description": "Highlights in a notes vault: what the Obsidian plugin uses."},
    {"name": "links", "description": "Shareable addresses of books, authors, libraries and highlights."},
    {"name": "stats", "description": "Your reading statistics."},
    {"name": "readings", "description": "Your reading rows, to read back; and the rows of the web reader, one source per browser."},
    {"name": "jobs", "description": "Long-running work: follow it, cancel it, retry it. See the guide, "
                                    "«Long-running work»."},
    {"name": "ingest", "description": "The import area: files and records waiting to enter a library."},
    {"name": "devices", "description": "Your e-readers, as seen by a person: register them, send books, "
                                       "read their backups and logs."},
    {"name": "device-sync", "description": "What an e-reader calls, with its own device token. Stable for "
                                           "KOReader, experimental for other readers. See the guide, «Writing a "
                                           "reader plugin»."},
    {"name": "dictionaries", "description": "Dictionaries installed on the server, and word lookup."},
    {"name": "vocabulary", "description": "The words you looked up while reading."},
    {"name": "interventions", "description": "Things that wait for a decision: duplicates, read suggestions, "
                                             "e-reader conflicts and health."},
    {"name": "plugins", "description": "Download the plugins; the files they use to update themselves."},
    {"name": "settings", "description": "Server settings."},
]

#: La descrizione generale dello schema, in cima a `/docs`: breve, col rimando
#: alla guida (il piano della 7b, 3.1: un pezzetto della forma D).
DESCRIZIONE = (
    "The API of a Kolibre server: everything the web interface, the plugins and the e-readers do goes "
    "through it, and any other client can do the same.\n\n"
    "Every request carries `Authorization: Bearer <token>`, except the few public routes (server version, "
    "sign-in, pairing, plugin self-update). Errors come in one envelope, "
    "`{\"error\": {\"code\", \"message\", \"details\"}}`; lists come as `{\"items\", \"pagination\"}`; "
    "times are UTC with a `Z`.\n\n"
    "The guide, with access, conventions, every error code and how to write a reader plugin, is in the "
    "repository, in `docs/api/`."
)



#: Le operazioni che la guida usa (`docs/api/`): hanno un esempio, e i loro
#: schemi hanno ogni campo descritto (Q87, la guardia 2).
GUIDA: list = [
    ("GET", "/api/v1/system/version"),
    ("POST", "/api/v1/pairing/invites"),
    ("POST", "/api/v1/pairing/redeem"),
    ("POST", "/api/v1/users/me/tokens"),
    ("POST", "/api/v1/auth/media-token"),
    ("POST", "/api/v1/devices"),
    ("GET", "/api/v1/libraries"),
    ("GET", "/api/v1/books"),
    ("GET", "/api/v1/books/{book_id}"),
    ("PATCH", "/api/v1/books/{book_id}"),
    ("GET", "/api/v1/books/{book_id}/cover/thumbnail"),
    ("GET", "/api/v1/books/{book_id}/download"),
    ("GET", "/api/v1/highlights"),
    ("POST", "/api/v1/highlights"),
    ("GET", "/api/v1/books/{book_id}/reading-position"),
    ("POST", "/api/v1/books/bulk-convert"),
    ("GET", "/api/v1/jobs/{job_id}"),
    ("POST", "/api/v1/jobs/{job_id}/cancel"),
    ("POST", "/api/v1/device-sync/handshake"),
    ("POST", "/api/v1/device-sync/books/delivered"),
    ("POST", "/api/v1/device-sync/ack"),
    ("POST", "/api/v1/device-sync/finish"),
    ("PUT", "/api/v1/device-sync/progress"),
    ("GET", "/api/v1/device-sync/progress"),
    ("POST", "/api/v1/device-sync/highlights"),
    ("GET", "/api/v1/device-sync/catalog"),
    ("GET", "/api/v1/device-sync/me"),
]

#: «Nessuna descrizione»: lo schema non ha niente da dire oltre ai suoi
#: campi. Scritto apposta, perche' la prova distingua una scelta da una
#: dimenticanza (che lascerebbe passare la docstring italiana).
NESSUNA = None

#: I testi degli schemi in `/docs`, come per le operazioni: nome dello
#: schema -> (descrizione o NESSUNA, {campo: descrizione}). La docstring
#: italiana della classe resta nel codice e non arriva allo schema. Ogni
#: testo dice che cos'e' il dato per chi legge la risposta.
SCHEMI: dict = {
    # ── Pagine e risposte brevi ─────────────────────────────────────────
    "Pagination": (
        "Where this page sits in the whole collection.",
        {
            "total": "How many items the collection has in all; null when the request said `include_total=false`.",
            "limit": "The page size used for this answer.",
            "offset": "How many items come before this page.",
            "has_more": "Whether another page follows: ask again with `offset + limit`.",
        },
    ),
    "Ok": ("Done; nothing else to say.", {"status": "Always `ok`."}),
    "ErrorEnvelope": (
        "Every error answer (4xx and 5xx) under `/api/v1`. See the guide, «Conventions».",
        {"error": "What went wrong."},
    ),
    "ErrorBody": (
        NESSUNA,
        {
            "code": "A fixed word for a program to compare (`book_not_found`, `validation_error`, ...).",
            "message": "A sentence in English for a person.",
            "details": "Data that helps to understand the error; empty when there is none. For a `422`, "
                       "`details.errors` lists the errors one by one (`loc`, `msg`, `type`).",
        },
    ),

    # ── Il sistema ──────────────────────────────────────────────────────
    "SystemVersion": (
        "Which server this is. A client checks `api`, not `version`.",
        {
            "version": "The release running on the server (for example `v2.0.0`); it changes at every release.",
            "commit": "The source commit of that release; null when unknown.",
            "api": "The version of the API contract. It changes only when a route breaks for clients written "
                   "before; within one value routes are only added.",
            "min_client_version": "The oldest client version the server says it serves.",
        },
    ),

    # ── Accesso ─────────────────────────────────────────────────────────
    "InviteCreate": (NESSUNA, {"name": "The name the program's token will have in your token list. Optional."}),
    "InviteCreated": (
        "A pairing code, shown this once only: the server keeps just a fingerprint of it.",
        {
            "id": "The invite's id.",
            "code": "The code to type into the program, in two groups of five characters (`ABCDE-FGHJK`).",
            "name": "The name the program's token will have.",
            "expires_at": "When the code stops working (UTC).",
            "expires_in_seconds": "The same, as seconds from now.",
        },
    ),
    "PairingRedeem": (
        NESSUNA,
        {
            "code": "The ten-character code; dashes and spaces do not count.",
            "name": "How the program presents itself (for example `Obsidian on laptop`). Optional.",
            "platform": "The platform the program runs on. Optional.",
        },
    ),
    "PairingRedeemed": (
        "The program's token, shown this once only.",
        {
            "token": "The app token (`kolibre_app_...`): send it as `Authorization: Bearer <token>`.",
            "username": "The person the token acts for.",
            "token_name": "The name under which the token appears in that person's token list.",
        },
    ),
    "AppTokenCreate": (
        NESSUNA,
        {
            "name": "A name to recognise the token by in your list.",
            "scopes": "Optional. Today the only value is `full`: the token can do everything you can.",
        },
    ),
    "AppTokenCreated": (
        "The new app token, shown this once only: the server keeps just a fingerprint of it.",
        {
            "id": "The token's id, to revoke it later.",
            "name": "The name you gave it.",
            "token": "The token itself (`kolibre_app_...`): send it as `Authorization: Bearer <token>`.",
            "scopes": "What the token can do; today always `[\"full\"]`.",
            "created_at": "When it was created (UTC).",
        },
    ),
    "MediaToken": (
        "A short-lived token for a download link.",
        {
            "media_token": "Put it in `?token=` on one of the three downloads a browser opens as a link; "
                           "it never works in a header.",
            "expires_at": "When it stops being accepted (UTC, five minutes from now). A download already "
                          "started is not cut off.",
        },
    ),

    # ── Biblioteche ─────────────────────────────────────────────────────
    "LibraryUser": (NESSUNA, {"id": "The person's id.", "username": "The person's username."}),
    "Library": (
        "A library as you see it, with what you can do in it.",
        {
            "id": "The library's id.",
            "slug": "The name used in addresses and in `library_slug` parameters (the library's folder name).",
            "name": "The display name.",
            "owner": "Who owns it; null if the owner's account no longer exists.",
            "shared_with": "The usernames it is shared with.",
            "position": "Its place in the installation's order, from 0.",
            "is_default": "Whether it is the first library, the one opened when none is chosen.",
            "can_edit": "Whether you can change its books and settings.",
            "can_share": "Whether you can share it with other people.",
            "can_delete": "Whether you can move it to the trash (the owner or the founder).",
            "quality_enabled": "Whether EPUB quality scoring is on for this library.",
            "fulltext_enabled": "Whether full-text search is on for this library.",
            "books_count": "How many books it has.",
            "authors_count": "How many distinct authors.",
            "size_bytes": "The size of its folder on disk.",
        },
    ),
    "LibraryPage": (NESSUNA, {"items": "The libraries, in the installation's order.",
                              "pagination": "The page."}),

    # ── Libri ───────────────────────────────────────────────────────────
    "BookFile": (NESSUNA, {"format": "The format, in capitals (`EPUB`, `PDF`, ...).",
                           "size_bytes": "The file's size; null when unknown."}),
    "Book": (
        "A book as it appears in a list. The description is only in the detail (`GET /api/v1/books/{book_id}`).",
        {
            "id": "The book's id, unique in the whole installation.",
            "uuid": "The book's stable identifier (Calibre's and the OPF's); it does not change when the book "
                    "moves to another library.",
            "library_slug": "The library the book is in.",
            "library_name": "That library's display name.",
            "title": "The title.",
            "title_sort": "The title as it sorts (`Trial, The`).",
            "authors": "The authors, in order.",
            "author_sort": "The authors as they sort (`Kafka, Franz`).",
            "series": "The series, if any.",
            "series_index": "The book's number in the series.",
            "tags": "The tags.",
            "publisher": "The publisher.",
            "languages": "Language codes (`eng`, `ita`, ...).",
            "identifiers": "Identifiers by type (`{\"isbn\": \"...\"}`).",
            "rating": "Stars, from 0 to 5, halves allowed.",
            "pub_date": "The publication date.",
            "page_count": "The book's pages as estimated by the server.",
            "quality_score": "The EPUB quality score, from 0 to 100; null if the book has not been scored.",
            "formats": "The files the book has, one per format.",
            "has_cover": "Whether the book has a cover.",
            "cover_thumbnail_url": "Where to fetch the cover thumbnail (with your token in the header); null "
                                   "without a cover.",
            "read": "Whether you marked the book as read.",
            "reading_progress": "How far you are in the book, from 0 to 1; null if you never opened it.",
            "last_read_at": "When you last read it (UTC).",
            "custom_fields": "The library's custom columns, by label, except those that have a field of "
                             "their own (pages, read).",
            "created_at": "When the book entered the library (UTC).",
            "updated_at": "When its record last changed (UTC).",
        },
    ),
    "BookDetail": (
        "A book with everything: the fields of the list, the description, the edition's own fields and where "
        "each field's value came from.",
        {
            # I campi di Book, ripetuti: lo schema li scrive di nuovo.
            "description": "The description, as cleaned-up HTML that can be shown as it is.",
            "subtitle": "The subtitle; null if none.",
            "contributors": "Translators, editors, writers of a preface... in order: names on the book with their "
                            "role, not authors. `[]` if none.",
            "collection": "The publisher's collection the edition belongs to (not a series); null if none.",
            "collection_number": "The edition's number in the collection, as the publisher prints it; null if "
                                 "none.",
            "original_title": "The title of the work in its original language; null if unknown.",
            "original_language": "The language the work was written in, as a code like `rus`; null if unknown.",
            "first_published": "The year the work was first published (the edition's own date is `pub_date`); "
                               "null if unknown.",
            "field_sources": "Where the value of each field came from, by field name (`title`, `contributors`, "
                             "...). Only fields set since this was recorded are listed.",
        },
    ),
    "Contributor": (
        "Someone who worked on the book but is not an author.",
        {"name": "The name, as written on the book.",
         "role": "The role, as a MARC relator code: `trl` translator, `edt` editor, `wpr` writer of preface, "
                 "`aui` author of introduction, `aft` author of afterword, `ann` annotator, `ill` illustrator."},
    ),
    "FieldSource": (
        "Where a field's value came from.",
        {"source": "`hand` (typed by a person), `file` (read from the book's file) or the name of an external "
                   "source (`Open Library`, ...).",
         "by_hand": "Whether a person chose it: typed it, or picked it among the candidates of a search. False "
                    "for what Kolibre filled in by itself.",
         "set_at": "When the value was set."},
    ),
    "BookPage": (NESSUNA, {"items": "The books of this page.", "pagination": "The page."}),

    # ── Note ────────────────────────────────────────────────────────────
    "Highlight": (
        "A highlight: a passage of a book, with an optional note. It always belongs to you.",
        {
            "id": "The highlight's id.",
            "durable_id": "A name that never changes, used by the Obsidian plugin to find the highlight in "
                          "a note; null only on very old rows.",
            "book_id": "The book.",
            "library_slug": "The book's library.",
            "book_title": "The book's title.",
            "book_author": "The book's authors.",
            "book_formats": "The book's formats, to open the right reader.",
            "text": "The highlighted passage.",
            "note": "Your note on it; an empty string if there is none.",
            "chapter": "The chapter: the table-of-contents entry the passage falls in, or the e-reader's "
                       "label.",
            "page": "The page as the e-reader counted it; 0 when it did not say.",
            "cfi_start": "Where the passage starts, as an EPUB CFI; null until it is known.",
            "cfi_end": "Where it ends.",
            "position_status": "How the position was found: `exact` or `repaired` (from the e-reader's own "
                               "address), `found_from_text` (by searching the text), `manual` (set by hand), "
                               "`imported` (given by the program that imported it), `failed` or "
                               "`book_missing` (not found); null if no conversion was needed or tried.",
            "source": "Where it was made: `web` (Kolibre's reader), `device` (an e-reader), `calibre` "
                      "(Calibre's viewer).",
            "device_id": "The e-reader it came from.",
            "device_name": "That e-reader's name, if it is still registered.",
            "color": "The highlight colour.",
            "trashed": "Whether it is in the highlights trash, from which it can be restored.",
            "trashed_at": "When it was trashed (UTC).",
            "created_at": "When it was made (UTC).",
            "updated_at": "When it last changed (UTC).",
            "char_start": "Where the passage starts in characters from the start of the book: the same measure "
                          "as `char_start` of your reading rows. Null until the server has placed it on the "
                          "text of its copy, or when its position was set by hand or by the web reader.",
            "char_end": "Where it ends, in the same characters.",
            "book_chars": "The book's length, in the same characters.",
        },
    ),
    "HighlightCreate": (
        "A new highlight, written by hand or by a reader. Its library is the book's.",
        {
            "book_id": "The book.",
            "text": "The passage.",
            "note": "Your note on it. Optional.",
            "chapter": "The chapter: the title of the table-of-contents entry. Optional.",
            "page": "The page. Optional.",
            "cfi_start": "Where the passage starts, as an EPUB CFI. Optional.",
            "color": "The colour; `yellow` if omitted.",
        },
    ),
    "HighlightPage": (NESSUNA, {"items": "The highlights, newest first.", "pagination": "The page."}),

    # ── Lettura ─────────────────────────────────────────────────────────
    "ReadingPosition": (
        "Where you are in a book. Every field is null if you have no position yet (not a 404).",
        {
            "progress": "How far, from 0 to 1.",
            "cfi": "The exact place for a web reader, as an EPUB CFI; only when the last position was "
                   "written by Kolibre's reader.",
            "device_name": "The e-reader that wrote the last position, if it was one.",
            "updated_at": "When it was written (UTC).",
        },
    ),

    # ── Lavori ──────────────────────────────────────────────────────────
    "BulkConvertRequest": (
        NESSUNA,
        {
            "book_ids": "The books to convert (at least one).",
            "target_format": "The format to create: `mobi`, `pdf` or `txt` (case does not matter).",
        },
    ),
    "JobAccepted": ("The answer of an operation that queued a job.",
                    {"job": "The job, as `GET /api/v1/jobs/{job_id}` returns it: follow it there."}),
    "Job": (
        "A piece of work running in the background. See the guide, «Long-running work».",
        {
            "id": "The job's id.",
            "kind": "What the job does (for example `book.bulk_convert`).",
            "lane": "The queue it runs in: `fast`, `bulk` or `network`.",
            "priority": "Within a lane, higher runs first.",
            "trigger_source": "What started it: `api` (a request), or `hook`, `watcher`, `schedule` (the "
                              "server on its own).",
            "created_by_user_id": "Who started it; null for the server.",
            "library_id": "The library it works on, if one.",
            "book_id": "The book it works on, if one.",
            "ingest_id": "The file in the import area it works on, if one.",
            "status": "`scheduled` (waits for `run_after_at`), `queued`, `running`, `cancelling`, and the "
                      "final ones: `succeeded`, `failed`, `cancelled`.",
            "cancel_requested": "Whether someone asked to cancel it.",
            "attempts": "How many times it has started.",
            "max_attempts": "How many times it may start before it fails for good.",
            "progress_current": "How many units are done, when the job counts.",
            "progress_total": "How many units there are in all.",
            "progress_message": "A short line on what it is doing.",
            "payload": "What it was asked to do; its shape depends on `kind`.",
            "result": "What it did, once finished; its shape depends on `kind`.",
            "error_code": "Why it failed, as a code.",
            "error_message": "Why it failed, in words.",
            "run_after_at": "The job does not start before this instant (a delay, or the wait between two "
                            "attempts).",
            "created_at": "When it was queued (UTC).",
            "started_at": "When it last started.",
            "finished_at": "When it reached a final status.",
            "expires_at": "When it leaves the job history (7 days after an automatic job succeeded, 30 "
                          "otherwise).",
        },
    ),

    # ── Lettori: registrazione ─────────────────────────────────────────
    "DeviceCreate": (
        NESSUNA,
        {
            "name": "A name for the e-reader (`Kitchen Kobo`).",
            "model": "The model (`kobo`, `kindle`, ...).",
            "hardware_id": "An identifier of the device, if the program knows one. Optional.",
        },
    ),
    "DeviceRegistered": (
        "The e-reader just registered, with its token, shown this once only: the server keeps just a "
        "fingerprint of it.",
        {
            "id": "The e-reader's id.",
            "name": "Its name.",
            "model": "Its model.",
            "hardware_id": "Its hardware identifier, if given.",
            "is_default": "Whether it is your default e-reader.",
            "last_sync_at": "When it last synced (UTC).",
            "last_backup_at": "When it last sent a backup.",
            "last_seen_at": "When it last called the server.",
            "plugin_version": "The version of its plugin, as it said at the last sync.",
            "delete_policy": "What it does when a book must leave it: `ask` the reader, `auto` remove it, "
                             "`never` remove it.",
            "write_folder_cover": "Whether it writes the author's photo into each author folder.",
            "patches": "The KOReader patches the server offers, with their state on this e-reader.",
            "patches_reported": "Whether the e-reader has said which patches it has: with `false`, an empty "
                                "`patches` means «unknown», not «none».",
            "queued_dictionaries": "Dictionaries waiting to be sent to it.",
            "storage_used_bytes": "Used storage, as it reported; null if its plugin does not measure it "
                                  "(null is not zero).",
            "storage_total_bytes": "Total storage.",
            "storage_available_bytes": "Free storage.",
            "backup_file_count": "How many backup files the server keeps for it.",
            "pending_restore_request": "A restore from another e-reader's backup waiting to be done, if any.",
            "supported_formats": "The formats an e-reader can receive (the same for all).",
            "copies": "The books on it.",
            "device_token": "The e-reader's token (`kolibre_tok_...`), to put in the plugin.",
        },
    ),
    "DevicePatch": (
        "A KOReader user patch the server offers.",
        {
            "file": "Its file name.",
            "name": "Its name.",
            "description": "What it does.",
            "version": "Its version on the server.",
            "status": "On this e-reader: `up_to_date`, `outdated` (another version) or `missing`.",
        },
    ),
    "RestoreRequest": (
        "A request to restore, on this e-reader, the backup of another one: it starts on the e-reader, "
        "you confirm it in the web interface, and the e-reader carries it out.",
        {
            "id": "The request's id.",
            "source_device_id": "The e-reader whose backup is restored.",
            "source_device_name": "Its name; null if it has been deleted meanwhile.",
            "status": "`pending_admin` (waiting for your confirmation) or `confirmed_admin`.",
            "requested_at": "When it was requested (UTC).",
            "confirmed_at": "When it was confirmed.",
        },
    ),
    "DeviceCopy": (
        "A copy: one book, in one format, on an e-reader.",
        {
            "id": "The copy's id.",
            "book_id": "The book; null when the book was deleted and the copy waits to leave the e-reader.",
            "library_slug": "The book's library.",
            "format": "The format.",
            "device_key": "The name the copy has on the e-reader, when it is not the right one yet.",
            "title": "The book's title.",
            "author": "The book's authors.",
            "cover_url": "The cover thumbnail, if any.",
            "hash_verified": "False when the copy was recognised by a forced fingerprint worth checking.",
            "status": "What the server wants for this copy: `synced`, `pending_send`, `send_failed`, "
                      "`pending_delete`, `delete_declined`, `removed_by_device` or `pending_move`.",
            "created_at": "When the copy was first known (UTC).",
            "device_pages": "Pages as the e-reader counted them; null if its plugin does not say.",
            "device_path": "Where the file is on the e-reader.",
            "requested_by": "`server` if the web interface sent it, `device` if the e-reader took it from "
                            "the catalog.",
            "last_error": "The last error sending or removing it.",
            "progress_percent": "How far the e-reader's owner has read, in whole percent.",
            "highlights_count": "How many highlights the owner has in the book.",
        },
    ),

    # ── Lettori: la sincronizzazione ───────────────────────────────────
    "SyncHandshake": (
        "What the server wants the e-reader to do in this sync. See the guide, «Writing a reader plugin».",
        {
            "session_id": "The sync session: send it back to `ack` and `finish`.",
            "library_token": "A token that changes when anything relevant for this e-reader changes. Send "
                             "it back at the next handshake without `managed_books`: if it still matches, "
                             "the server skips the comparison of the whole list.",
            "ids_epoch": "Changes when book ids changed on the server: a plugin drops its cached covers.",
            "sends": "Books to download.",
            "removes": "Copies to remove.",
            "server_pages": "Pages estimated by the server for the books already on the e-reader, by key "
                            "`\"<book_id>:<FORMAT>\"`.",
            "delivered_at": "When the server delivered each book to this e-reader (Unix seconds), by key.",
            "moves": "Copies to rename, in an order that works one at a time.",
            "stats_purges": "Reading statistics of deleted books to remove from the e-reader's statistics "
                            "database; empty unless the plugin declared `stats_purge`.",
            "restore_request": "A confirmed restore of another e-reader's backup, to carry out now; null "
                               "otherwise.",
            "dictionaries": "Languages of the dictionaries waiting for this e-reader (`[\"it\", \"en\"]`); "
                            "they stay until the e-reader confirms them.",
            "settings": "This e-reader's settings: `delete_policy`, `write_folder_cover`, `report_pages`.",
        },
    ),
    "BookToSend": (
        "A book the e-reader must download.",
        {
            "copy_id": "The copy: send it back in the outcome.",
            "book_id": "The book; the copy's key is `\"<book_id>:<format>\"`.",
            "format": "The format.",
            "title": "The title, for the file name.",
            "author": "The authors, for the folder.",
            "download_url": "Where to download the file, with the e-reader's token.",
            "folder_cover_url": "The author's photo for the folder, if any.",
            "delivery_hash": "The fingerprint the delivered file has; null if the server has not computed "
                             "it.",
            "server_pages": "Pages estimated by the server.",
        },
    ),
    "BookToRemove": (
        "A copy the e-reader must remove.",
        {
            "copy_id": "The copy.",
            "book_id": "The book id in the copy's key, even if the book no longer exists.",
            "format": "The format in the copy's key.",
            "title": "The title, to show.",
            "expected_path": "Where the server thinks the file is; use it only for an entry of your own "
                             "manifest.",
            "forced": "The book (or format) was deleted from the library: remove it whatever the "
                      "e-reader's `delete_policy`.",
        },
    ),
    "BookToMove": (
        "A copy that stays on the e-reader under a new key (its book moved or was merged into an identical "
        "file).",
        {
            "copy_id": "The copy.",
            "from": "The old key, `\"<book_id>:<FORMAT>\"`.",
            "to": "The new key.",
            "title": "The title of the book it now belongs to.",
            "author": "Its authors.",
            "local_path": "Where the file is on the e-reader.",
        },
    ),
    "BookDeliveredRequest": (
        "A book the e-reader downloaded on its own from the catalog.",
        {
            "book_id": "The book.",
            "format": "The format.",
            "path": "Where it saved the file. Optional.",
            "hash": "The file's fingerprint. Optional.",
        },
    ),
    "BookDelivered": (NESSUNA, {"status": "Always `ok`.",
                                "copy_id": "The copy the server now tracks (new, or found again)."}),
    "BatchAcknowledged": (
        NESSUNA,
        {"applied": "How many outcomes the server applied.",
         "skipped": "How many it skipped: outcomes for unknown copies, or of a kind it does not handle."},
    ),
    "SessionClosed": (NESSUNA, {"outcome": "How the sync went: `ok`, `partial` or `error`."}),
    "ProgressPush": (
        "The reading position, as KOReader's sync sends it. Name the book by key (`book_id` and `format`) "
        "or by fingerprint (`hash`).",
        {
            "hash": "The book's fingerprint.",
            "book_id": "The book.",
            "format": "The format.",
            "percentage": "How far, from 0 to 1.",
            "progress": "KOReader's own position (an XPointer).",
            "reading_status": "The status set in KOReader: `reading`, `complete` or `abandoned`; other "
                              "values are ignored.",
            "reading_status_date": "The day it was set, `YYYY-MM-DD`.",
            "reading_status_seen_at": "When the plugin saw that status, as a UTC instant (`...Z`), even "
                                      "offline: KOReader saves only the day. Send it only if the day is "
                                      "today on the e-reader; it gives the time of a finished book.",
        },
    ),
    "ReadingProgress": (
        "Where the e-reader's owner is in this book. Every field is null if there is no position yet.",
        {
            "percentage": "How far, from 0 to 1.",
            "progress": "KOReader's position (an XPointer), if the last position came from KOReader.",
            "device_name": "The e-reader that wrote it.",
            "updated_at": "When (UTC).",
            "is_own_device": "False when it came from another e-reader: offer it, do not apply it.",
            "reading_status": "The status set in KOReader.",
            "reading_status_date": "The day it was set, `YYYY-MM-DD`.",
        },
    ),
    "HighlightsPush": (
        "Highlights read from KOReader's `.sdr` files.",
        {"highlights": "One object per highlight, with KOReader's keys (`text`, `comment`, `chapter`, `page`, "
                       "`pos0`, `pos1`, `color`, `datetime`, `datetime_utc`) plus the copy's key (`book_id`, "
                       "`format`), or its `hash` and `path`."},
    ),
    "HighlightsReceived": (
        "What happened to the highlights sent.",
        {
            "status": "Always `ok`.",
            "created": "New highlights.",
            "updated": "Highlights already known that changed.",
            "unresolved": "Highlights without a path, or of a deleted book.",
            "not_collected": "Highlights of files Kolibre does not recognise: they stay on the e-reader.",
            "kept_deleted": "Highlights deleted in Kolibre, which stay deleted.",
            "orphan_paths": "The files those unrecognised highlights come from.",
        },
    ),
    "CatalogBook": (
        "A book as the e-reader shows it in the catalog.",
        {
            "book_id": "The book.",
            "title": "The title.",
            "author": "The authors, joined.",
            "author_id": "The author whose name is exactly `author`, for the folder photo "
                         "(`GET /api/v1/authors/{author_id}/photo/thumbnail`); null with several authors "
                         "or none.",
            "formats": "The formats it has.",
            "series": "The series.",
            "series_index": "The number in the series.",
            "tags": "The tags.",
            "rating": "Whole stars, from 0 to 5, rounded (the other routes give halves too).",
            "pub_date": "The publication day, `YYYY-MM-DD`.",
            "has_cover": "Whether it has a cover.",
            "size_bytes": "The size of its file.",
            "server_pages": "Pages estimated by the server.",
        },
    ),
    "CatalogPage": (
        NESSUNA,
        {"items": "The books of this page.", "pagination": "The page.",
         "ids_epoch": "As in the handshake: when it changes, drop cached covers."},
    ),
    "DeviceSelf": (
        "The e-reader that is asking, as the server sees it (without its token).",
        {
            "id": "Its id.",
            "name": "Its name.",
            "model": "Its model.",
            "hardware_id": "Its hardware identifier.",
            "is_default": "Whether it is its owner's default e-reader.",
            "last_sync_at": "When it last synced (UTC).",
            "last_backup_at": "When it last sent a backup.",
            "last_seen_at": "When it last called the server.",
            "plugin_version": "Its plugin version, as last reported.",
            "delete_policy": "`ask`, `auto` or `never`.",
            "write_folder_cover": "Whether it writes the author's photo into each author folder.",
            "storage_used_bytes": "Used storage as last reported; null if not measured.",
            "storage_total_bytes": "Total storage.",
            "storage_available_bytes": "Free storage.",
        },
    ),

    # ── Gli altri schemi (descrizione sola, senza i campi) ───────────────
    "AccessToken": (
        "A session token: send it as `Authorization: Bearer <token>`. The keys are OAuth2's.",
        {},
    ),
    "AlignOpfRequest": (
        "With `dry_run` (true by default) the job only compares: its result says how many and which books "
        "would be rewritten.",
        {},
    ),
    "AnalyzeQualityRequest": (
        "`force` also scores again the books that already have a score.",
        {},
    ),
    "AppToken": (
        "A live token, without the token itself: the server no longer has it. `last_used_at` is null if "
        "never used (updated at most every 10 minutes). `type`: `app` (a plugin or program; no expiry) or "
        "`web` (a browser; expires after 30 days without use). `current`: it is the token of this request "
        "(«this browser»).",
        {},
    ),
    "TocCharacters": (
        "A book's table of contents in characters. `status` is `ok`; `no_toc` when the file has no "
        "readable table of contents (`book_chars` is still there); `not_epub`, `book_missing` (the file is "
        "not on the server) or `failed` (its text cannot be read), with no entries.",
        {"book_chars": "The book's length, in the same characters."},
    ),
    "TocCharacterEntry": (
        "An entry of the table of contents. It ends where the next entry that is not one of its children "
        "starts, or at the end of the book: a part contains its chapters.",
        {
            "order": "The entry's number in the table of contents, from 0.",
            "level": "Its depth, from 1 for a top-level entry.",
            "char_start": "Where it starts, in characters from the start of the book.",
            "char_end": "Where it ends (exclusive).",
            "exact": "False when the entry's anchor was not found in its file: it is then placed at the start "
                     "of that file.",
        },
    ),
    "BookTitles": (
        "The books you asked for that you can read, by id, with their title, library and authors; the others in "
        "`missing`.",
        {},
    ),
    "BookTitle": ("A book's title, library, authors and page count.", {
        "authors": "The book's authors, in the book's order (the first is the main author).",
        "page_count": "The book's page count in the catalog, if known."}),
    "BookTitleAuthor": ("One author of a book: `author_id` leads to the author's page.", {}),
    "ApplyMetadataRequest": (
        "With `candidate_id`, the values of that candidate from the last search, all of them or only those "
        "in `fields`; a value written here wins over the candidate's. Without `candidate_id`, the values "
        "written here. Only non-empty values apply; identifiers and tags are added to the book's, not "
        "replaced. The edition's fields (`subtitle`, `contributors`, `collection`, `collection_number`, "
        "`original_title`, `original_language`, `first_published`) apply too; a wrong one is `422` and "
        "nothing is written. With `only_empty`, only the fields the book has empty are filled. "
        "`cover_in_file` (books only, not ingest entries): the cover applied now goes into the EPUB too, "
        "for this request only.",
        {},
    ),
    "AuthorBio": (
        "A biography in one Wikipedia language (`lang` is the language code of the Wikipedia domain).",
        {},
    ),
    "AuthorBook": (
        "A book of the author, from a library you can read; grouped by library, then by title.",
        {},
    ),
    "AuthorDataStatus": (
        "What the author's record has, and whether it was ever searched. The `has_*` fields and "
        "`scrape_status` are null for an author never searched.",
        {},
    ),
    "AuthorDetail": (
        "An author's record. `bio_it` and `bio_en` (with their addresses) are the two biographies corrected"
        " by hand with `PATCH`; `bios` has every language with a text.",
        {},
    ),
    "AuthorMetadataReset": (
        "The record is cleared; `had_metadata` says whether there was one.",
        {},
    ),
    "AuthorPatch": (
        "A correction by hand. An absent field is left alone; a field present and empty (or null) is "
        "cleared, which lets Wikidata fill it again. `nationality` and `occupations` are lists. `name` "
        "renames the author, keeping the id.",
        {},
    ),
    "AuthorReadingStats": (
        "What you have of this author: the books, your «read» marks, your highlights, and the books' ids "
        "(`book_ids`). Reading time and characters are not here: count them from your reading rows of "
        "those books (`GET /api/v1/readings`).",
        {},
    ),
    "AuthorResolved": (
        "A name and its author; `author_id` is null if the name is not of an author the e-reader's owner "
        "can see.",
        {},
    ),
    "AuthorSummary": (
        "An author in the list, with the books and pages in the libraries you can read (or in the one "
        "filtered).",
        {},
    ),
    "AuthorsResolveRequest": (
        "The author names (the e-reader's author folders) to find the ids of.",
        {},
    ),
    "AuthorsResolved": (
        "One item per distinct name of the request, in its order (at most 2000 names; no pagination).",
        {},
    ),
    "AutoPairRequest": (
        "A file of the e-reader recognised by its content: from now on its fingerprint leads to that book.",
        {},
    ),
    "BackupReceived": (
        "The file arrived. The summaries are there only for `statistics.sqlite3` and "
        "`vocabulary_builder.sqlite3`.",
        {},
    ),
    "BackupState": (
        "The backup files the server already has for this e-reader.",
        {},
    ),
    "BookPurged": (
        "The book is deleted for good: record and files.",
        {},
    ),
    "BookQuality": (
        "The quality of a book's EPUB. `result` is the full measurement, with its own keys; null if the "
        "analysis failed.",
        {},
    ),
    "BookRemovedRequest": (
        "A book this e-reader no longer wants (in every format it has, without `format`).",
        {},
    ),
    "BookRestored": (
        "The book is back from the trash. `devices_that_had_it` lists the e-readers that had already "
        "removed their copy: it does not come back by itself.",
        {},
    ),
    "BookTrashed": (
        "The book is in the books trash; `device_copies` copies on e-readers are being removed.",
        {},
    ),
    "BulkConvertItem": (
        "One book of the bulk conversion: in progress, skipped or failed, with the reason.",
        {},
    ),
    "BulkConvertStatus": (
        "The last bulk conversion, book by book, with the skipped books and the errors. `job_id` is null "
        "and the counts are zero if none ever ran. Whoever did not start it, and is not an administrator, "
        "gets it without titles or reasons. Stop it with `POST /api/v1/jobs/{job_id}/cancel`.",
        {},
    ),
    "BulkDeleteFailure": (
        "An entry not discarded: `code` is what deleting it alone would have answered "
        "(`ingest_item_not_found`, `ingest_item_not_pending`).",
        {},
    ),
    "BulkDeleteResult": (
        "The entries discarded and those not: each entry goes on its own.",
        {},
    ),
    "BulkImportRequest": (
        "`library_slug` is the target library; `item_library_slugs` are exceptions entry by entry "
        "(`{\"<ingest_id>\": \"<library_slug>\"}`). Without `ingest_ids`, every waiting entry you can see and "
        "import.",
        {},
    ),
    "BulkQueueRequest": (
        "Several books to send. Only those missing from the e-reader go; the others come back in `skipped` "
        "with the reason.",
        {},
    ),
    "BulkQueueResult": (
        "Together, the two lists cover every book asked.",
        {},
    ),
    "BulkUpdateResult": (
        "How many books a bulk change changed, out of how many asked.",
        {},
    ),
    "CatalogSectionEntry": (
        "An author, a series or a tag, and how many books carry it.",
        {},
    ),
    "CompletedBook": (
        "A book you marked as read, with what is known of its first author (null when unknown).",
        {},
    ),
    "CompletedBooks": (
        "The books you marked as read, in every library you read. `authors_without_profile`: first authors "
        "with no known details, which the statistics on authors do not count.",
        {},
    ),
    "ConflictsResolved": (
        "`applied`: the decisions taken; `refused`: those that could not be, with the reason.",
        {},
    ),
    "ConvertInfo": (
        "Whether the server can convert, and to which formats.",
        {},
    ),
    "ConvertRequest": (
        "The format to create, and the one to start from if not the preferred one.",
        {},
    ),
    "ConvertedFormat": (
        "The new format, added to the book.",
        {},
    ),
    "ConvertedKey": (
        "A converted entry: the old key (`from`), the new one (`to`, `\"<book_id>:<FORMAT>\"`) and its two "
        "fields.",
        {},
    ),
    "CopyPairRequest": (
        "The right book for this copy (`format` defaults to the copy's).",
        {},
    ),
    "CopyPaired": (
        "The copy now points to the chosen book. If the e-reader already had a copy of it in that format, "
        "the two become one, and `device_copy` is it.",
        {},
    ),
    "CopyPendingCancelled": (
        "The waiting action is cancelled: a send not started yet disappears (`device_copy` null); a removal"
        " goes back to `synced`.",
        {},
    ),
    "CopyRemovalAcknowledged": (
        "The copy the e-reader removed is filed away: its row is gone.",
        {},
    ),
    "CoverCandidates": (
        "Covers found for an ISBN (normalised in `isbn`). Nothing is saved: apply one with "
        "`apply-metadata`.",
        {},
    ),
    "CustomColumn": (
        "A custom column of the library. `label` is the technical name (without `#`), `name` the one shown.",
        {},
    ),
    "DeletionImpact": (
        "What deleting these books hides (`trash`) or removes for good (`forever`). `totals` counts "
        "distinct e-readers.",
        {},
    ),
    "DeletionImpactRequest": (
        "`trash`: live books going to the trash. `forever`: books in the trash being deleted for good.",
        {},
    ),
    "DesktopPlugin": (
        "A desktop plugin: the version the server distributes, the tokens that declared that plugin, and "
        "whether at least one needs updating.",
        {},
    ),
    "Device": (
        "An e-reader as its owner sees it. Its token is not here: it is shown once only, at registration. "
        "An empty `patches` with `patches_reported` false means «not reported», not «none»; the "
        "`storage_*_bytes` fields are null when the plugin does not measure them (null is not zero).",
        {},
    ),
    "DeviceBookUploaded": (
        "The e-reader's file is this book, now paired with the e-reader. `already_present` is true when the"
        " same file was already in a library you can see, and nothing was imported.",
        {},
    ),
    "DeviceConflict": (
        "An open conflict on one of your e-readers: the copy is no longer the server's file (`kind` "
        "`file`), or still has its old name (`kind` `name`). `text` is `same` when only the metadata "
        "differ, `different` when the text changed, `unknown` when the server cannot tell. `decision` is "
        "null until someone decides.",
        {},
    ),
    "DeviceCopyFate": (
        "What happens to a copy on an e-reader: it stays without downloading again (`same_file`, "
        "`same_chapters`), or it is removed (`removed`, with the reason).",
        {},
    ),
    "DeviceDeleted": (
        "The e-reader is deleted, with its copies, its sync history and its backups.",
        {},
    ),
    "DeviceFile": (
        "A file the server keeps for an e-reader (a backup, a diagnostic log).",
        {},
    ),
    "DeviceHealth": (
        "The last check of the link between e-readers and libraries, or the one running (`running`). "
        "`job_id` is its job (null if it never ran); `current_library_slug` the library it is looking at; "
        "`unreadable_library_slugs` the libraries that could not be opened, on whose books the check says "
        "nothing.",
        {},
    ),
    "DeviceInventory": (
        "The e-reader's books folder as it last reported it, compared now with what the server knows. All "
        "zeros and `updated_at` null if it never reported one.",
        {},
    ),
    "DeviceLibrary": (
        "A library the e-reader's owner can see. `library` is the folder to use in requests; `can_edit` "
        "says whether books can be added.",
        {},
    ),
    "DevicePresence": (
        "On which e-readers each book is (everybody's e-readers), in the order of the ids; `devices` is "
        "empty if none.",
        {},
    ),
    "DeviceUpdate": (
        "Only the fields sent change; a field sent as `null` counts as not sent.",
        {},
    ),
    "DiagnosticReceived": (
        "The server chooses the file name.",
        {},
    ),
    "Dictionary": (
        "A dictionary the server can install, and its state on this server. `book_name` and `word_count` "
        "come from the installed dictionary and are null if it is not installed. `attribution`: licence and"
        " source.",
        {},
    ),
    "DictionaryAck": (
        "The dictionary arrived whole on the e-reader.",
        {},
    ),
    "DictionaryDefinition": (
        "A definition found, without saving anything. `source` says where it comes from: the dictionary "
        "installed on the server, or Wiktionary.",
        {},
    ),
    "DictionaryQueue": (
        "The e-reader's dictionary queue after the change.",
        {},
    ),
    "DictionaryQueueRequest": (
        "The language code of the dictionary to send (`it`, `en`, ...).",
        {},
    ),
    "DiscoverBooks": (
        "Books that are not on this e-reader yet.",
        {},
    ),
    "DistinctEntityPair": (
        "«These two are not the same», said once and remembered.",
        {},
    ),
    "DistinctPairPage": (
        "Pairs declared «not the same book», both books in libraries you read, newest first.",
        {},
    ),
    "DistinctPairRemoved": (
        "The pair is withdrawn: it may come back at the next duplicate search.",
        {},
    ),
    "DistinctPairSide": (
        "One of the two books of a pair. `title` and `author` are null if the book could not be read.",
        {},
    ),
    "DistinctPairsRequest": (
        "«These are not the same book.» `group_key` (optional) also removes the group from the kept search "
        "at once.",
        {},
    ),
    "DuplicateActions": (
        "What can be done with the group. `automatic` is true only for files identical byte by byte "
        "(`suggestion` `identical_files`); `better_quality` is a suggestion to confirm. "
        "`held_back_book_ids` are books that would have been discarded but are not offered, because they "
        "have highlights or readings.",
        {},
    ),
    "DuplicateGroup": (
        "Books of the same library that may be the same. `match`: `exact_file` (the same file in two books,"
        " a certain duplicate) or `similar_metadata` (similar title and author, a hint); null in an old "
        "kept search. Send `group_key` back with «not the same» to remove the group at once.",
        {},
    ),
    "DuplicateMember": (
        "A book of a group of possible duplicates. Only EPUBs can be scored: for other formats "
        "`quality_score`, `quality_dimensions`, `readable` and `is_ready` are null («unknown», not zero).",
        {},
    ),
    "DuplicateScan": (
        "The last duplicate search of a library, kept. `scanned_at` null and `never_scanned` true if it "
        "never ran. At most 200 groups: `not_shown` counts the rest. `active_job_id` is a search queued or "
        "running.",
        {},
    ),
    "EntityValue": (
        "A value, how many books carry it, and in which libraries.",
        {},
    ),
    "ExportedBook": (
        "What the export says of a book, once.",
        {},
    ),
    "ExportedHighlight": (
        "A highlight in the export. Title and author always have a fallback; `link` reopens it in the "
        "reader.",
        {},
    ),
    "ExportedTocEntry": (
        "An entry of the EPUB's table of contents.",
        {},
    ),
    "FieldValue": (
        "A value of a field, and how many books have it.",
        {},
    ),
    "FieldValues": (
        "The distinct values of each field (`tags`, `author`, `series`, `formats`, `publisher`, `language`,"
        " `rating`, and `#label` for custom columns), over the books that match the search.",
        {},
    ),
    "FileChecksum": (
        "A plugin file's fingerprint and size, to notice a truncated download.",
        {},
    ),
    "FileIdentification": (
        "Whether the file was recognised by its content (`matched`, with the book's fields), or why not "
        "(`reason`: `unsupported_format`, `extraction_failed`, `no_match`).",
        {},
    ),
    "FingerprintItemsRequest": (
        "The entries of the check to act on (from its `fingerprints_to_recompute` or `missing_files`).",
        {},
    ),
    "FingerprintToRecompute": (
        "A recorded fingerprint that does not describe the file there. `verified`: it was marked as "
        "verified (worse: it is wrong).",
        {},
    ),
    "ForeignReading": (
        "A book read on your e-readers that Kolibre does not recognise. Its key is the file's fingerprint "
        "(`file_hash`), never the title; title and authors are those of the e-reader that opened it last. "
        "`hidden`: you hid it.",
        {},
    ),
    "ForeignReadingAssign": (
        "«This is book X»: the fingerprint becomes a past fingerprint of the book `book_id`.",
        {},
    ),
    "ForeignReadingAssigned": (
        "What the fingerprint gave back to the book: the reading rows. `device_ids` are your e-readers "
        "that read that file.",
        {"rows_added": "Reading rows that now have the book, for everybody: those already received without a "
                       "book, plus the KOReader history of that file from before the plugin.",
         "pages_added": "How many of `rows_added` are pages."},
    ),
    "ForeignReadingDevice": (
        "One of your e-readers that read the book, with its measures.",
        {},
    ),
    "ForeignReadingRef": (NESSUNA, {}),
    "ForeignReadingVisibility": (
        "How the reading stands for you now. `changed` false: it already was.",
        {},
    ),
    "ForeignReadings": (
        "`visible_count` counts the readings not hidden.",
        {},
    ),
    "FormatRemoved": (
        "The format removed, and how many copies on e-readers must now be removed.",
        {},
    ),
    "FormatShare": (
        "A format; `percent` is of the total.",
        {},
    ),
    "FormatStorage": (
        "The space a format takes; `size_bytes` and `percent` of the total.",
        {},
    ),
    "FromIsbnRequest": (
        "`library_slug` only serves the «you already have it» warning: the real library is chosen at "
        "import. Without it, the first library you can see.",
        {},
    ),
    "FromIsbnRow": (
        "The outcome of one ISBN, in the order of the request. `status`: `staged` (the entry exists, "
        "`ingest_id`, and the sources complete it in a job, `job_id`), `invalid` (wrong check digit, no "
        "entry), `repeated` (the same ISBN, even in its other form, was already in the request). "
        "`existing_book_id` and `existing_title` name a book that already has this ISBN (the entry is made "
        "anyway).",
        {},
    ),
    "FulltextHit": (
        "A book found. `snippet_html` is the passage, as safe HTML, with `<b>` around the words searched.",
        {},
    ),
    "FulltextProgress": (
        "The library's last indexing: `running` while queued or running; `stopped_by_limit`, once finished,"
        " if it stopped because the index reached its limit.",
        {},
    ),
    "FulltextSearchPage": (
        "The books found, most relevant first. `pagination.total` is null: the index does not count all the"
        " results.",
        {},
    ),
    "FulltextStatus": (
        "Full-text search for a library. `size_bytes` is the index size, `limit_gb` its limit (0: none), "
        "`limit_reached` whether it was reached: then nothing more is indexed, and what is there stays "
        "searchable.",
        {},
    ),
    "GeneratedLink": (
        "A shareable address: `path` is the same on every installation, `base_url` is this installation's "
        "address, `url` the two joined (null if the base is unknown).",
        {},
    ),
    "HighlightDeleted": (
        "The highlight is removed: to the highlights trash, or for good with `permanent=true`.",
        {},
    ),
    "HighlightExport": (
        "With `format=json`: the table of contents of each book, once per book (keyed by book id), and the "
        "highlights.",
        {},
    ),
    "HighlightPatch": (
        "A partial change: fields not sent are left alone. `cfi_start` (with `cfi_end`) is a point found by"
        " a reader; without `manual_reposition` it applies only if the highlight has no point from the "
        "conversion (`exact`, `repaired`, `imported`). With `manual_reposition` the point is chosen by the "
        "person and wins over everything, and `text` can change too (to extend or shorten the passage).",
        {},
    ),
    "ImageCandidate": (
        "A candidate photo from Wikimedia Commons: `thumb_url` for a grid, `url` for `photo-from-url`.",
        {},
    ),
    "IndexFulltextRequest": (
        "`incremental` skips books indexed and unchanged; `rebuild` redoes them all.",
        {},
    ),
    "IngestDuplicateItem": (
        "A waiting entry, and the books of the library that resemble it.",
        {},
    ),
    "IngestDuplicateMatch": (
        "A book of the library that resembles a waiting entry. `reason`: `exact_file` (the same file the "
        "book has or had), `same_isbn` (ISBN-10 and ISBN-13 of the same book count as equal), "
        "`similar_metadata` (similar title, same author surname). A warning, not a block.",
        {},
    ),
    "IngestDuplicates": (
        "The waiting entries that resemble something the library already has (at most five matches each).",
        {},
    ),
    "IngestImportRequest": (
        "The library to import into. The metadata are those of the entry: correct them first with `PATCH`.",
        {},
    ),
    "IngestMetadataCandidates": (
        "The last metadata search of a staged item, kept while the item waits: like a book's.",
        {},
    ),
    "IngestBulkImportAccepted": (
        "The queued bulk import, and the items it skipped because they have metadata candidates to confirm.",
        {"job": "The job, as `GET /api/v1/jobs/{job_id}` returns it: follow it there.",
         "skipped_to_confirm": "The items skipped: choose their metadata, or none, then import them."},
    ),
    "IngestMetadataDismissed": (
        "The item has no metadata candidates left to confirm (`metadata_proposal` is null).",
        {},
    ),
    "IngestMetadataApplied": (
        "What changed on the item (`applied_fields`), and what waits for the import to go to the book "
        "(`pending_fields`).",
        {},
    ),
    "IngestImported": (
        "The entry became the book `book_id` of the library.",
        {},
    ),
    "IngestItem": (
        "An entry in the import area: a file that arrived, or a record without a file made from an ISBN "
        "(`record_only`). `owner_user_id` is null for entries that belong to nobody, seen by administrators"
        " only. `format` is null for a record without a file; `supported` says whether the format can be "
        "imported (otherwise the entry can only be discarded). `page_count` and `quality_score` arrive "
        "shortly after the file. `metadata_proposal` says how the automatic search went: `applied` (the empty "
        "fields were filled from the single matching edition) or `to_confirm` (candidates to choose by hand: "
        "until then the entry is not imported). "
        "`lookup_in_progress` is true while the sources still complete an entry "
        "made from an ISBN.",
        {},
    ),
    "IngestItemUpdate": (
        "Corrections before importing. An omitted field is left alone; `null` (or `[]` for lists) clears "
        "it. The title cannot be cleared. Clearing `series` also clears `series_index`.",
        {},
    ),
    "IngestPage": (
        "A page of the waiting entries, in order of arrival.",
        {},
    ),
    "IngestPaginationHint": (
        "Whether a client should ask for the import area page by page or all at once (the "
        "`ingest_pagination` setting), over the entries you can see.",
        {},
    ),
    "IngestUploaded": (
        "The entries made from the uploaded files, and the files refused.",
        {},
    ),
    "InstructionBook": (
        "A book in an instruction; the plugin recognises it by `book_id`.",
        {},
    ),
    "InventoryDuplicate": (
        "The same book in several files, with the copy to keep already chosen.",
        {},
    ),
    "InventoryFile": (
        "A file of the e-reader's books folder, with what KOReader's sidecar says of its reading (null for "
        "a file never opened).",
        {},
    ),
    "InventoryPush": (
        "A snapshot of the books folder; each item has `path`, `hash`, `format`, `size`, "
        "`percent_finished`, `status`, `status_modified`, `annotations`, `pages`, `last_xpointer`.",
        {},
    ),
    "InventoryToReview": (
        "Several files tied to the same book, but at least one does not look like that book: a question, "
        "not a proposal.",
        {},
    ),
    "Invite": (
        "An invite in its creator's list, without the code. `status`: `pending`, `redeemed`, `revoked`, "
        "`expired`. `origin`: `site` or `terminal`. For a redeemed invite, `client_name`, `platform` and "
        "`redeemed_from_ip` say who and from where.",
        {},
    ),
    "JobPage": (
        "A page of the job queue, newest first.",
        {},
    ),
    "KOReaderPatch": (
        "A KOReader user patch the server offers. `priority` is the number at the start of the file name "
        "(KOReader applies them in that order); `release_notes` says what changes, or is null.",
        {},
    ),
    "KOReaderPluginVersion": (
        "The KOReader plugin's version, and what changes in it (`release_notes`; null if none were "
        "written).",
        {},
    ),
    "KeyConversion": (
        "The conversion table: every entry sent is in one of the two lists, once (entries with the same "
        "`key` count once).",
        {},
    ),
    "KeyConversionAckRequest": (
        "The pairs the e-reader applied (`converted`) and, optionally, the entries it left as they were "
        "(`unresolved`). When present, `unresolved` is the e-reader's whole list of unconverted entries "
        "(even empty) and replaces the one the server keeps.",
        {},
    ),
    "KeyConversionAcknowledged": (
        "`applied`: pairs the server found still valid and recorded; `skipped`: those that no longer match,"
        " skipped without changing anything.",
        {},
    ),
    "KeyConversionRequest": (
        "Every entry of the old manifest, in one call.",
        {},
    ),
    "KeyPair": (
        "A pair of the table the e-reader applied.",
        {},
    ),
    "LibraryDeletionImpact": (
        "What deleting a trashed library for good removes.",
        {},
    ),
    "LibraryImportAccepted": (
        "The library exists; `job` recomputes the pages and fingerprints of its books. `follow_up_jobs` are"
        " the other jobs queued: quality and full-text indexing, if on for the library.",
        {},
    ),
    "LibraryImportRequest": (
        "The library's name, and the folder on the server where the Calibre library is.",
        {},
    ),
    "LibraryOrder": (
        "The libraries in order, by id: the first is the default.",
        {},
    ),
    "LibraryOverview": (
        "The catalog statistics of a library. `metadata_percent`: how complete the metadata are "
        "(description, tags, series, ISBN), 0 to 100. `page_buckets` has `short` (under 150 pages), "
        "`medium` (150-400) and `long`; `ratings` goes from `5` to `1` plus `unrated`; `languages` uses "
        "`unknown` for books without a language.",
        {},
    ),
    "LibraryPurged": (
        "The library is deleted for good: the counts of what went. The highlights of its books were first "
        "saved in a file on the server (`notes_file_name`).",
        {},
    ),
    "LibraryRequest": (NESSUNA, {}),
    "LibraryShare": (
        "A person's access to the library. The levels add up: whoever manages also shares, and whoever "
        "shares usually also edits.",
        {},
    ),
    "LibraryTrashed": (
        "The library is in the trash: how many books, and how many copies on e-readers are removed at their"
        " next sync.",
        {},
    ),
    "LibraryUpdate": (
        "An omitted field is left alone.",
        {},
    ),
    "MetadataSourceHealthInfo": (
        "How a metadata source is doing.",
        {"state": "`ok`; `failing` (some failures in a row); `paused` (it paused itself after repeated failures, "
                  "until `paused_until`, and searches skip it); `broken` (its last check failed); `unknown` "
                  "(never used).",
         "consecutive_failures": "Errors, blocks and timeouts in a row; a good answer resets it.",
         "paused_until": "Until when the source is paused; null if it is not.",
         "last_ok_at": "The last good answer.", "last_failure_at": "The last failure.",
         "last_failure": "What the last failure was: `error`, `blocked`, `slow` or `quota`.",
         "last_check_at": "The last check with the source's test book.",
         "last_check_ok": "Whether that check found the test book; null if never checked.",
         "last_check_fields": "How many fields that check found."},
    ),
    "MetadataSourceInfo": (
        "A metadata source: what it is, whether it is on, and how it is doing.",
        {"key": "The source's stable name, used in the settings.", "name": "The name shown.",
         "kind": "`catalog` (a library's catalogue) or `api` (a service).",
         "level": "`edition` if it describes editions, `work` if it describes works.",
         "languages": "The languages it is strong in, as codes: books in these languages ask it first. Empty: "
                      "no language in particular.",
         "fields": "The fields it can give.", "needs_key": "Whether it needs an API key.",
         "configured": "Whether it has what it needs (its key); a source without is skipped, not broken.",
         "enabled": "Whether it is on.", "position": "Its place in the order of the settings, from 0."},
    ),
    "MetadataSourceList": ("The metadata sources, in the order of the settings.", {}),
    "MetadataSourceCheck": (
        "The result of checking a source with its test book.",
        {"ok": "Whether it found the test book with enough fields.", "fields": "How many fields it found."},
    ),
    "LogPage": (
        "A page of the server log, lines in time order. `offset` counts from the end (0: the most recent).",
        {},
    ),
    "MergeIdenticalResult": (
        "The groups of identical files merged at once. `left`: groups not touched (different files, or "
        "books to discard that have highlights or readings).",
        {},
    ),
    "MetadataCandidate": (
        "A candidate found by the sources. Pass its `candidate_id` to `apply-metadata`. `level` is `work` "
        "when the values are the work's (Wikidata: then only the work's fields, `original_title`, "
        "`original_language`, `first_published`, and genres), `edition` otherwise. The edition's fields "
        "(`subtitle`, `contributors`, `collection`...) come from the library catalogues; other sources leave "
        "them empty. A candidate joins what several sources say about the same edition; `field_sources` says "
        "which source each field came from; `page_url` is the book's page on one of its sources, when it has one.",
        {},
    ),
    "MetadataCandidates": (
        "The last metadata search for a book, kept 30 days. `found` is false without a valid search (never "
        "made, or expired): lists are then empty and instants null. `confidence` is `sure` when there is a "
        "single edition among the candidates and its ISBN is the book's, `doubtful` otherwise.",
        {},
    ),
    "MetadataFetchRequest": (
        "`refresh` searches again even if a valid search is kept.",
        {},
    ),
    "MetadataSource": (
        "How a source went: `ok`, `error`, `quota` (daily limit reached), `slow` (no answer in time), `paused` "
        "or `not_configured`.",
        {"fields_found": "How many fields its best candidate has.",
         "candidates_found": "How many candidates it gave."},
    ),
    "MissingFile": (
        "A fingerprint of a file that is gone. `book_in_library` false: the book is gone too.",
        {},
    ),
    "MissingFilesForgotten": (
        "`removed`: fingerprints removed. `file_returned`: those kept because the file came back meanwhile "
        "(a disk reconnected).",
        {},
    ),
    "MoveImpact": (
        "One outcome per operation, in the same order.",
        {},
    ),
    "MoveImpactOperation": (
        "A book to move: the target library, and the target book if it merges into one already there (null "
        "for «copy and delete»).",
        {},
    ),
    "MoveTarget": (
        "Where the book goes: `existing` (a book already there) or `new_copy` (a copy to be made; `book_id`"
        " null).",
        {},
    ),
    "NothingToScrape": (
        "No author needed a search: no job was queued.",
        {},
    ),
    "OldManifestEntry": (
        "An entry of an e-reader manifest from Kolibre 1.x. `key` is the entry's key (usually "
        "`\"<library>:<number>:<FORMAT>\"`, or `\"hash:<fingerprint>\"`). `library`, `calibre_book_id` and "
        "`format` are read from the key when missing. `hash` is the file's fingerprint; `path` is only "
        "logged.",
        {},
    ),
    "OrphanedCopiesForgotten": (
        "The rows removed from the server's count. The file on the e-reader is not touched.",
        {},
    ),
    "OrphanedDeviceCopy": (
        "A book one of your e-readers holds and the library no longer has. There is no `book_id`: what "
        "remains is the copy's name on the e-reader (`device_key_library`, `device_key_number`). "
        "`path_belongs_to_live_book` true means the file is the copy of a book still in a library: the row "
        "can only be forgotten, not the file removed.",
        {},
    ),
    "PagesPush": (
        "Pages counted on the e-reader: each item of `books` is `{hash or book_id and format, pages}`.",
        {},
    ),
    "PagesReceived": (
        "`unresolved` also counts books the server does not manage on this e-reader.",
        {},
    ),
    "PaginationHint": (
        "Whether a client should ask for this library's books page by page or all at once (the "
        "`library_pagination` setting).",
        {},
    ),
    "PathIssue": (
        "A book that is not where Calibre would put it. `missing`: its folder does not exist, and it cannot"
        " be fixed.",
        {},
    ),
    "PathIssues": (
        "How many books are out of place (the real counts) and some examples (`sample` those that can be "
        "moved, `missing_sample` those without a folder, at most `limit` each).",
        {},
    ),
    "PermissionGrant": (
        "The permissions wanted, all three (an omitted field counts as false).",
        {},
    ),
    "PlacementCheck": (
        "The report of the last finished check.",
        {},
    ),
    "PluginManifest": (
        "What to download to update a plugin file by file: the files, and for each its fingerprint and "
        "size.",
        {},
    ),
    "PluginToken": (
        "One of your live app tokens, with the plugin version that uses it. `status`: `up_to_date`, "
        "`outdated` (older than the version distributed) or `unknown` (it never declared a plugin; "
        "`version` and `declared_at` are null).",
        {},
    ),
    "PluginVersion": (
        "A plugin's version on the server; null if the plugin's file cannot be read.",
        {},
    ),
    "PluginVersions": (
        "The two desktop plugins and, apart, the tokens that never declared a plugin.",
        {},
    ),
    "Preferences": (
        "The person's preferences. `ui_language` is the interface language (`it` or `en`); `null` means no "
        "choice, and the client follows the system's language. `web_reading_rows`: the web reader writes "
        "reading rows. `statistics`: what the statistics pages count.",
        {},
    ),
    "PreferencesUpdate": (
        "An omitted field is left alone; `null` goes back to «no choice». An unknown key is a `422`.",
        {},
    ),
    "StatisticsPreferences": (
        "What the statistics pages count. They never change the data collected: a reading row outside the "
        "speed limits, or from an e-reader that does not count, stays, and the statistics leave it out.",
        {
            "min_speed": "Characters per hour: a slower row is not reading (the e-reader left on). 6,000 at first.",
            "max_speed": "Characters per hour: a faster row is pages skimmed. 110,000 at first.",
            "excluded_sources": "The e-readers whose rows do not count: `id`s of `device` sources from "
                                "`GET /api/v1/readings/sources`. Empty at first.",
            "web_reader_counts": "Whether the web reader's rows count, for every browser at once. True at first.",
            "book_page": "Who gets a book's statistics page: `finished` (only books marked read, at first) or `all`.",
        },
    ),
    "StatisticsPreferencesUpdate": (
        "Only the fields you send change. `min_speed` must stay below `max_speed`, counting the one you do "
        "not send; null is not a value here.",
        {},
    ),
    "ProfileUpdate": (
        "An omitted field is left alone. `full_name` null (or empty) removes it; `username` and `password`,"
        " when sent, cannot be empty. Changing `password` needs `current_password` and a session (not an "
        "app token).",
        {},
    ),
    "PublicEndpoints": (
        "How this installation is reached from outside: the two public ports (the API's, which the plugins "
        "use, and the web interface's), as text, and the two full addresses when they can be worked out "
        "(null otherwise). `instance_id` identifies this installation (it is not a secret): a client whose "
        "server address changed compares it before sending its token.",
        {},
    ),
    "QualityBook": (
        "A row of the quality table. `status` is `ok` or `analysis_error` (then `score` is null and `error`"
        " says why). `dimensions` are the scores, 0 to 100, of the measurement's dimensions, by name (more "
        "may appear).",
        {},
    ),
    "QualityProgress": (
        "The progress of this library's quality job.",
        {},
    ),
    "QualityStatus": (
        "The counts of the EPUB quality of a library. `measure_version` is the version of the measurement "
        "in use; `outdated_count` how many books were measured with an older one (they are measured again "
        "by themselves, at the end of the queue). `active_job_id` and `progress` are there while a quality "
        "job of this library is queued or running.",
        {},
    ),
    "QueueRequest": (
        "A book to send (`send`) or remove (`remove`). `format` is optional: sending takes the book's first"
        " format, removing applies to every copy of the book on the e-reader.",
        {},
    ),
    "QueueResult": (
        "The copies of that book on the e-reader after the change; empty when removing a book whose send "
        "had not started (the removal cancels the send).",
        {},
    ),
    "RankedValue": (
        "A row of a ranking; `percent` is of the top value (the longest bar is 100).",
        {},
    ),
    "RawDescription": (
        "The description as stored, not cleaned up: the one a metadata editor changes and sends back. To "
        "show it, use the cleaned-up `description` of the book.",
        {},
    ),
    "ReadingCharsPush": (
        "Readings measured in characters. `rows` are vectors in the order of `fields`, in the row format "
        "`format_version`. `fields` and `unreadable_rows` are informative only.",
        {},
    ),
    "ReadingCharsReceived": (
        "`watermark` is the last instant (Unix seconds) the server has: the e-reader prunes only what is "
        "below. `reason` is there only when the whole batch was refused; `rows_total` is then null.",
        {},
    ),
    "ReadingCharsState": (
        "From which instant (Unix seconds) to send readings in characters: the last known minus one day of "
        "overlap, 0 when there is nothing yet.",
        {},
    ),
    "ReadingPositionUpdate": (NESSUNA, {}),
    "ReadingRowsStatus": (
        "Reading rows of everyone by conversion state (`pending` for those waiting), and the `book_missing` "
        "ones by retry: daily for the first 30 days, weekly until 180, then stopped. `books_stopped` is how "
        "many books have stopped rows: a book gone for good shows up here.",
        {},
    ),
    "ReadingsPush": (
        "Reading rows: `format` is 2 or 3, `device_time` the e-reader's clock (Unix seconds; the server "
        "notes the difference, nothing is corrected), `rows` one object per row. The two formats have the "
        "same fields; in format 3 a `page` row stops counting while a footnote is open over it, so its "
        "`duration` no longer includes the `note` rows. A malformed row does not fail the request: it is "
        "refused and kept with its reason.",
        {},
    ),
    "ReadingsReceived": (
        "`confirmed_up_to` is the highest number such that every row up to it was taken, or refused and "
        "kept: the e-reader deletes up to there. A missing row stops the confirmation. A number already "
        "confirmed is a duplicate, not a refusal. `reason` is there only when the whole request was "
        "refused, and then nothing is taken.",
        {},
    ),
    "ReadingsState": (
        "The last reading row number the server has confirmed for this e-reader (0 when none), and in "
        "`format` the newest row format the server takes. An e-reader without its own counter starts from "
        "`last_n + 1`.",
        {},
    ),
    "RejectedReadingRow": (
        "A refused row the server kept: its number (null when it had no valid one) and the reason, an "
        "English code such as `unknown_type`, `negative_duration` or `unknown_book`.",
        {},
    ),
    "ReadingRow": (
        "One of your reading rows. The fields from the reader have the names of formats 2 and 3 (`format` "
        "says which: in 3 a page's `duration` excludes the footnotes opened over it); `at` is the "
        "reader's clock, never corrected (`clock_offset` says by how much it was off). `char_start`, "
        "`char_end` and `book_chars` are counted by the server and are null until `conversion_status` is "
        "`exact`.",
        {},
    ),
    "ReadingRowList": (
        "A page of reading rows, by `at` then `id`. Send `next_cursor` back as `cursor` for the next page; "
        "it is null on the last one.",
        {},
    ),
    "ReadingSource": (
        "Where reading rows come from: an e-reader (`device`) or one browser with the web reader (`web`). "
        "The history imported from an e-reader's KOReader statistics is in that e-reader's source, with "
        "`origin` `koreader_import` on its rows. A deleted e-reader keeps its source, with `deleted_at` and "
        "the name it had.",
        {},
    ),
    "ReadingRowCompact": (
        "A reading row with only the fields statistics need. Names and values are those of `ReadingRow`; the "
        "reader's own address, the fingerprint, a note's target, the clock offset and `received_at` are left out.",
        {},
    ),
    "ReadingRowCompactList": (
        "A page of light reading rows, by `at` then `id`. Send `next_cursor` back as `cursor` for the next page; "
        "it is null on the last one.",
        {},
    ),
    "FinishedList": (
        "Every time you finished a book, oldest first.",
        {},
    ),
    "FinishedEntry": (
        "One time you finished a book. KOReader saves only the day a book was marked finished, so the time "
        "is worked out from what is known, and `precision` says how.",
        {
            "day": "The day: the one your e-reader declared (its own day), or the day you ticked «Read».",
            "at": "When, in UTC; null when only the day is known.",
            "precision": "`manual` (you ticked «Read» on the site), `seen` (the e-reader's plugin noted when it "
                         "saw the book become finished), `received` (when the server received it, on that day), "
                         "`from_reading` (the end of your last reading of that day that reached the end of the "
                         "book), `day` (only the day).",
            "source": "`device` (your e-reader declared it finished) or `manual` (the site).",
            "device_id": "The e-reader that declared it, if it is still registered.",
            "reconstructed": "True for the entries rebuilt from the last «Read» there was before this history "
                             "existed.",
        },
    ),
    "ReadingSourceList": (
        "All your reading sources, by `id`.",
        {},
    ),
    "ReadingPositionWritten": (
        "`recorded` is false when the settings exclude Kolibre's reader from positions and statistics: the "
        "request is valid but leaves no trace, and `reason` says so.",
        {},
    ),
    "ReadingProgressItem": (
        "Your position in one book of the library.",
        {},
    ),
    "ReadingValue": (
        "What a copy is worth when choosing which one to keep, in the order the criteria count.",
        {},
    ),
    "RebuiltBook": (
        "A book whose file the plugin made again from scratch.",
        {},
    ),
    "RecomputePagesRequest": (
        "`only_missing`: only books without pages; `book_ids`: only those books (of the library). Without "
        "either, all.",
        {},
    ),
    "RecomputePositionsRequest": (
        "The highlights of which library; all libraries without it.",
        {},
    ),
    "RecomputedFingerprints": (
        "The fingerprints of the book's files, computed again from the files as they are.",
        {},
    ),
    "RecreateRequest": (
        "«Make again from scratch»: `book_id` null means every book. The vault carries out the requests "
        "whose `number` is higher than the last one it carried out.",
        {},
    ),
    "RejectedUpload": (
        "A file not put in the import area, and why.",
        {},
    ),
    "RemovalScheduled": (
        "The removals queued for the e-reader (done at its next sync). Refused: copies that are the file of"
        " a live book (`refused_live_book`; their ids in `forgettable_ids`, which can only be forgotten) "
        "and copies on e-readers that do not accept removals (`refused_device_policy`).",
        {},
    ),
    "RepairPathsRequest": (
        "`book_ids`: only those books; `limit`: at most that many (0: all).",
        {},
    ),
    "ReservedLibrarySlug": (
        "A library whose folder name is reserved by the web interface: it needs renaming.",
        {},
    ),
    "ResolveByBookRequest": (
        "The same decision on one book, on all your e-readers.",
        {},
    ),
    "ResolvedLink": (
        "What a shareable address points to, and what to open. It answers even when the thing is gone: "
        "`found` false, `reason` says why, `fallback` what opens instead.",
        {},
    ),
    "RestoreConfirmRequest": (
        "The request to confirm, by id: a request replaced by a newer one is not confirmed by mistake.",
        {},
    ),
    "RestoreRequestComplete": (
        "The files the e-reader actually wrote.",
        {},
    ),
    "ScanIgnored": (
        "The file of a deleted or trashed book: not offered.",
        {},
    ),
    "ScanResult": (
        "`unmatched` are the items sent by the e-reader, returned untouched.",
        {},
    ),
    "ScanUnmatchedRequest": (
        "Every file of the books folder the e-reader cannot tie to a book: `{hash, format, path}`, plus "
        "anything the plugin wants back untouched in `unmatched`.",
        {},
    ),
    "ScrapeMissingRequest": (
        "`force` searches every author again, ignoring the waits between attempts.",
        {},
    ),
    "SiblingDevice": (
        "Another e-reader of the same person (to choose which to restore from).",
        {},
    ),
    "SimilarGroup": (
        "Values that look alike. `suggested_target` is a suggestion (one with a record, then the one with "
        "more books), not a decision.",
        {},
    ),
    "SkippedBook": (
        "A book the bulk send did not queue, and why: `already_on_device`, `removal_pending` (still on the "
        "e-reader, waiting to be removed), `already_queued`, `no_format` (the book has no file), "
        "`not_found` (no such book, or in a library the person cannot read).",
        {},
    ),
    "StatsPush": (
        "New rows of KOReader's reading statistics (`[id_book, page, start_time, duration, total_pages]`), "
        "the books they refer to, and the totals of the whole table, to detect gaps.",
        {},
    ),
    "StatsReceived": (
        "`ok`: the rows are in. `resync`: the totals do not match and the whole file is needed (`reason` "
        "says why); `rows_added` is then 0.",
        {},
    ),
    "StatsState": (
        "Where to resume the statistics from (`since`, Unix seconds), and the server's two totals the "
        "e-reader checks for gaps.",
        {},
    ),
    "StatsTotals": (
        "How many rows and how much duration (seconds) the e-reader's whole statistics table has, after the"
        " new rows.",
        {},
    ),
    "SyncManifest": (
        "What a client needs to download a library: its custom columns, the full-text index, and how many "
        "books. The books then come in pages from `GET /api/v1/books`, the files from their downloads, the "
        "covers from their covers.",
        {},
    ),
    "SyncSession": (
        "A sync session. `outcome` goes from `open` to a final value; `abandoned` is set by the server for "
        "a session nobody closed.",
        {},
    ),
    "TocAnchorRequest": (
        "The point chosen: the file (`href`) and the path of the element from `<body>`, index by index.",
        {},
    ),
    "TocDestinationPreview": (
        "The raw HTML of one file of the EPUB, to choose the exact point of a destination (in `html`).",
        {},
    ),
    "TocDestinations": (
        "Where the table of contents can point: `files` for an EPUB, `page_count` for a PDF; the other is "
        "null.",
        {},
    ),
    "TocEntry": (
        "An entry of the table of contents. `dest` is an address inside the EPUB (`c1.xhtml#ch1`) or a PDF "
        "page number, as text. `level` starts at 0. `valid` says whether the destination exists (null if "
        "unknown).",
        {},
    ),
    "TocGenerateRequest": (
        "`major_headings` (h1 only), `all_headings` (h1-h6) or `files` (one entry per file).",
        {},
    ),
    "TocReplaceRequest": (
        "The whole table of contents, replacing the current one. `format` chooses the file if the book has "
        "both EPUB and PDF.",
        {},
    ),
    "TransferRequest": (
        "The target library of a copy or a move.",
        {},
    ),
    "TransferredBook": (
        "The book in the target library. `formats` are the formats copied, or added to the book already "
        "there. `merged` is true when a move found the same book in the target library and merged the "
        "original into it (`notes_migrated` highlights moved); the original of a move goes to the trash.",
        {},
    ),
    "TrashedBook": (
        "A book in the trash: `expires_at` is when it is deleted for good, 30 days after `deleted_at`.",
        {},
    ),
    "UnconvertedCopy": (
        "A copy the e-reader could not convert to the v1 keys: it is still there, under its old name, and "
        "the plugin leaves it alone. For display only.",
        {},
    ),
    "UnconvertedReport": (
        "An entry the e-reader did not convert: the old key (`from`), the reason the table gave, and the "
        "file's path and fingerprint, for display only.",
        {},
    ),
    "UnrecognizedDeviceCopy": (
        "A copy an e-reader says it has, whose delivery fingerprint no longer leads anywhere. "
        "`has_identity` true: the book is still recognised by name.",
        {},
    ),
    "UnresolvedKey": (
        "An entry that cannot be converted, and why: `unknown_book` (no book by name or fingerprint, or "
        "deleted), `not_visible` (in a library the owner cannot read), `duplicate_target` (another entry "
        "already takes that book and format). The copy on the e-reader is left alone.",
        {},
    ),
    "User": (
        "A person of the installation, with the permissions of their account. `photo_url` is null without a"
        " photo. The founder is outside every limit, whatever the `can_*` fields say.",
        {},
    ),
    "UserCreate": (
        "A new person. Without permissions, they can only register their own e-readers "
        "(`can_register_devices`, true if omitted).",
        {},
    ),
    "UserPermissionsUpdate": (
        "The account's permissions; an omitted field stays as it is. Nobody becomes founder this way.",
        {},
    ),
    "VaultBlock": (
        "A block of a vault file: one highlight, known by its durable id. `current_text` only when the two "
        "fingerprints differ.",
        {},
    ),
    "VaultBook": (
        "A book, and the state of its file in the vault.",
        {},
    ),
    "VaultBookDecision": (
        "The decision on a book, after the change.",
        {},
    ),
    "VaultBookDetail": (
        "A book, and all its highlights one by one.",
        {},
    ),
    "VaultClient": (
        "A vault that reported what it has, and when.",
        {},
    ),
    "VaultClients": (
        "Whether there is a vault, and which. `client` null: none ever reported.",
        {},
    ),
    "VaultConflict": (
        "A passage changed on both sides, with the two texts.",
        {},
    ),
    "VaultConflictDecision": (
        "The decision on a conflict, after the change: `choice` null if withdrawn.",
        {},
    ),
    "VaultConflictRequest": (
        "Which side wins for one highlight, or `cancel: true` to withdraw the decision.",
        {},
    ),
    "VaultFile": (
        "A vault file, with its blocks.",
        {},
    ),
    "VaultInstructions": (
        "What the plugin must do at its next pass.",
        {},
    ),
    "VaultInventoryRequest": (
        "The plugin's report: what the vault holds now (it replaces the previous report), and which "
        "instructions it carried out (`rebuilt`, `resolved_conflicts`).",
        {},
    ),
    "VaultInventoryResult": (
        "The answer to the report: what was received, how the vault stands, and the instructions.",
        {},
    ),
    "VaultLockRequest": (
        "«Do not send this book» (`locked: true`), or the opposite.",
        {},
    ),
    "VaultNote": (
        "A highlight of a book, and how it stands in the vault.",
        {},
    ),
    "VaultRebuildRequest": (
        "«Send this book again from scratch», or `cancel: true` to withdraw it.",
        {},
    ),
    "VaultStatus": (
        "The notes page: the vault looked at, all the vaults, the counts, the books.",
        {},
    ),
    "VaultSummary": (
        "The counts at the top of the notes page.",
        {},
    ),
    "VocabularyEntry": (
        "A word you looked up, on a KOReader e-reader or in Kolibre's reader. `id` is not a number: it is "
        "`device:<n>` or `web:<n>`. For a word from an e-reader, `library_slug` and `book_id` are null "
        "(KOReader knows the title, not which book it is).",
        {},
    ),
    "VocabularyEntryCreate": (
        "«Add to vocabulary» from Kolibre's reader. Looking up the same word again updates its context "
        "instead of adding a row. `definition` and `definition_source` if the reader already looked it up.",
        {},
    ),
    "VocabularyForgotten": (
        "The e-reader's vocabulary words removed, and whether the copy of KOReader's file kept among the "
        "backups went too: with `snapshot_removed` false, the words come back at the next pass over the "
        "backups.",
        {},
    ),
    "VocabularyOverlapDevice": (
        "How many words one of your e-readers has, and which of your other e-readers share some (only those"
        " that do).",
        {},
    ),
    "VocabularyPage": (
        "Your words, newest first.",
        {},
    ),
    "WebSession": (
        "A browser token: send it as `Authorization: Bearer <access_token>`. It expires after `idle_days` "
        "days without use; `name` is how it appears in the token list. `access_token` and `token_type` are "
        "the keys of a sign-in.",
        {},
    ),
    "WebSessionClosed": (
        "Signed out: `revoked` is true if this request's browser token was revoked (false if the request "
        "did not come with one).",
        {},
    ),
    "EntityMergeRequest": (
        "The spellings to absorb (`sources`) and the one to keep (`target`). With a single source it is a "
        "rename.",
        {},
    ),
    "BookMergeRequest": (
        "Merge the books of `merge_book_ids` into `keep_book_id`.",
        {},
    ),
    "BookMergeResult": (
        "`trashed_book_ids` are the merged books, now in the books trash (30 days); `migrated_notes` the "
        "highlights moved to the kept book.",
        {},
    ),
}

# Togliere una persona (Q91, 15/12/2026).
SCHEMI.update({
    "LibraryChoice": ("What to do with one library of the person being deleted.", {
        "action": "`trash` (the libraries trash; it becomes yours) or `transfer` (to `to_user_id`).",
        "to_user_id": "The person who receives the library, with `transfer`.",
    }),
    "UserDeletionRequest": (NESSUNA, {
        "libraries": "Choices by library slug; a library not named goes to the trash.",
    }),
    "DeletionLibrary": ("One library of the person to delete.", {
        "library_id": "The library's id.",
        "library_slug": "Its slug, to name it in the choices.",
        "name": "Its name.",
        "in_trash": "Already in the libraries trash (it becomes yours; no choice to make).",
        "books": "How many books it has.",
        "shared_with": "How many people it is shared with, not counting the founder and the person.",
    }),
    "UserDeletionImpact": ("What deleting the person takes away, and what it asks you to decide.", {
        "user_id": "The person.",
        "username": "Their username.",
        "libraries": "The libraries they own, live and in the trash.",
        "ingest_entries": "Their entries waiting in the import area: they are deleted with them.",
        "ingest_files": "The files deleted from disk with them: everything in their import folder, and the "
                        "files of their waiting entries kept elsewhere.",
        "devices": "Their e-readers, deleted with them.",
        "highlights": "Their highlights, deleted with them.",
    }),
    "TransferredLibrary": (NESSUNA, {"library_slug": "The library.", "to_user_id": "Who received it."}),
})

# Il dettaglio del libro ha tutti i campi dell'elenco: stessi testi.
SCHEMI["BookDetail"] = (SCHEMI["BookDetail"][0], {**SCHEMI["Book"][1], **SCHEMI["BookDetail"][1]})


def _rotte(router) -> Iterable:
    """Le rotte vere, anche dentro i router inclusi (FastAPI 0.165 li tiene
    come nodi con `original_router`): come prove/_rotte_dell_app.py."""
    for rotta in router.routes:
        interno = getattr(rotta, "original_router", None)
        if interno is not None:
            yield from _rotte(interno)
        else:
            yield rotta


def applica(app) -> None:
    """Mette i testi della tabella sulle rotte v1 di `app`. Una rotta senza
    voce resta com'e' (e la sua docstring compare in `/docs`: la prova la
    trova)."""
    for rotta in _rotte(app.router):
        percorso = getattr(rotta, "path", "")
        if not percorso.startswith("/api/v1"):
            continue
        for metodo in getattr(rotta, "methods", None) or ():
            voce = TESTI.get((metodo, _senza_convertitori(percorso)))
            if voce is None:
                continue
            rotta.operation_id, rotta.summary, rotta.description = voce
    app.openapi_tags = TAGS
    app.title = "Kolibre API"
    app.description = DESCRIZIONE
    # Gli schemi si toccano sullo schema generato: FastAPI li scrive dalle
    # classi Pydantic, e la descrizione verrebbe dalla docstring italiana.
    generato = app.openapi

    def openapi():
        if app.openapi_schema is None:
            from .esempi_v1 import applica_esempi
            schema = generato()
            applica_schemi(schema)
            applica_esempi(schema)
            applica_sicurezza(app, schema)
        return app.openapi_schema

    app.openapi = openapi
    app.openapi_schema = None


#: Gli schemi di sicurezza di `/docs`, al posto dell'«OAuth2PasswordBearer»
#: che FastAPI ricava dalle dipendenze (un flusso a password verso un
#: indirizzo che non c'e', e lo stesso per i lettori). Il pulsante Authorize
#: accetta cosi' un token incollato.
SICUREZZA: dict = {
    "personToken": {
        "type": "http", "scheme": "bearer",
        "description": "A person's token, in the header: an app token (`kolibre_app_...`), a browser token "
                       "(`kolibre_web_...`) or a session token from `POST /api/v1/auth/token`. See the guide, "
                       "«Access».",
    },
    "deviceToken": {
        "type": "http", "scheme": "bearer",
        "description": "An e-reader's token (`kolibre_tok_...`), in the header: the device-sync routes, and the "
                       "book files, covers and author photos they point to.",
    },
    "linkToken": {
        "type": "apiKey", "in": "query", "name": "token",
        "description": "A link token from `POST /api/v1/auth/media-token`, valid five minutes, in `?token=`: "
                       "only on the three downloads a browser opens as a link.",
    },
}

#: Il parametro `token` in query, dichiarato a mano sulle tre rotte che lo
#: accettano (le dipendenze lo tengono fuori dallo schema).
_PARAMETRO_TOKEN = {
    "name": "token", "in": "query", "required": False, "schema": {"type": "string"},
    "description": "A link token (`POST /api/v1/auth/media-token`), for a browser that opens this download as "
                   "a link and cannot send a header.",
}


def _chiamate(dipendente, acc: set) -> set:
    """Le funzioni (e gli schemi di sicurezza) da cui una rotta dipende."""
    for d in getattr(dipendente, "dependencies", []) or []:
        acc.add(d.call)
        _chiamate(d, acc)
    return acc


def credenziali_della_rotta(rotta) -> list:
    """Quali credenziali la rotta accetta, lette dalle sue dipendenze:
    un elenco di alternative per `security` (vuoto: pubblica)."""
    from .. import auth  # noqa: PLC0415
    chiamate = _chiamate(rotta.dependant, set())
    persona = any(c in chiamate for c in (auth.oauth2_scheme, auth.oauth2_scheme_optional))
    lettore = auth.get_current_device in chiamate
    entrambi = any(c in chiamate for c in (auth.utente_o_dispositivo, auth.get_user_or_device))
    opzionale = auth.utente_effettivo_opzionale in chiamate and not (
        auth.get_current_user in chiamate or auth.get_current_user_flexible in chiamate)
    alternative = []
    if persona or entrambi:
        alternative.append({"personToken": []})
    if lettore or entrambi:
        alternative.append({"deviceToken": []})
    if rotta.path in auth.MEDIA_ROUTES:
        alternative.append({"linkToken": []})
    if opzionale and alternative:
        alternative.append({})
    return alternative


def applica_sicurezza(app, schema: dict) -> None:
    """Gli schemi di SICUREZZA, e su ogni operazione v1 le credenziali che
    accetta davvero."""
    from .. import auth  # noqa: PLC0415
    schema.setdefault("components", {})["securitySchemes"] = SICUREZZA
    for rotta in _rotte(app.router):
        percorso = getattr(rotta, "path", "")
        if not percorso.startswith("/api/v1") or not hasattr(rotta, "dependant"):
            continue
        scritto = _senza_convertitori(percorso)
        for metodo in getattr(rotta, "methods", None) or ():
            op = schema.get("paths", {}).get(scritto, {}).get(metodo.lower())
            if op is None:
                continue
            alternative = credenziali_della_rotta(rotta)
            # L'autenticazione puo' venire dal livello in cui il router e'
            # incluso (`_AUTH` di main.py, solo persone), che le dipendenze
            # della rotta non mostrano: FastAPI l'ha vista, e l'ha scritta.
            if not alternative and op.get("security"):
                alternative = [{"personToken": []}]
            if alternative:
                op["security"] = alternative
            else:
                op.pop("security", None)
            if percorso in auth.MEDIA_ROUTES and metodo == "GET":
                op["parameters"] = [p for p in op.get("parameters", []) if p.get("name") != "token"] \
                    + [dict(_PARAMETRO_TOKEN)]


def applica_schemi(schema: dict) -> None:
    """Le descrizioni di SCHEMI sugli schemi di `schema`, al posto delle
    docstring. Uno schema senza voce resta com'e' (la prova lo trova)."""
    for nome, forma in schema.get("components", {}).get("schemas", {}).items():
        voce = SCHEMI.get(nome)
        if voce is None:
            continue
        descrizione, campi = voce
        if descrizione is NESSUNA:
            forma.pop("description", None)
        else:
            forma["description"] = descrizione
        for campo, testo in campi.items():
            if campo in forma.get("properties", {}):
                forma["properties"][campo]["description"] = testo


def _senza_convertitori(percorso: str) -> str:
    """`/devices/{device_id:int}` come lo scrive lo schema: `/devices/{device_id}`."""
    import re
    return re.sub(r"\{([^}:]+):[^}]+\}", r"{\1}", percorso)
