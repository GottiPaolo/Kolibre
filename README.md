<div align="center">

<img src="frontend-react/public/logo/kolibre_red_nobg.png" alt="Kolibre" width="140">

# Kolibre

**A self-hosted home for everything around your reading.**

Your library, your devices, your highlights and your reading history —
in one place, on your own machine.

</div>

---

## Coming from Kolibre 1.x? Read this first

**Kolibre 2 is not compatible with Kolibre 1.x, and the upgrade only goes one way.** If you
run 1.x today, this is what changes when you update.

- **Back up your data folder before you start.** The database migrates forward, never
  back: once a 2.x server has started on your data, a 1.x server can no longer use it. The
  upgrade also makes its own copy first — a `prima-della-2.0-<date>` folder inside the data
  folder, with `app.db` and every library's `metadata.db` — but keep one of your own.
- **Upgrade from 1.7.0.** If you run a 1.x older than 1.7, install `v1.7.0` first, start
  it once and let it finish, then move to 2.x. Going straight from an older 1.x to 2.x
  stops at the first start.
- **The catalogue moves into Kolibre's own database.** In 1.x every library was a Calibre
  library on disk, read through its `metadata.db`. In 2.x the books live in `app.db`. At
  the first start each library's `metadata.db` is imported and checked book by book; if
  the check does not match, the import is undone and the server stops and says why. Once
  it matches, each `metadata.db` is renamed `metadata.db.kolibre-1.7` and left where it
  was. The library folders are no longer Calibre libraries, so do not open them with
  Calibre Desktop: Calibre now talks to Kolibre through its plugin.
- **Reinstall the plugins once, by hand.** The 1.x plugins for KOReader, Calibre and
  Obsidian look for their updates at addresses that no longer exist, so they cannot update
  themselves to 2.x. Download them again from **Settings → Devices** (KOReader) and
  **Settings → Integrations** (Calibre, Obsidian); from then on they update on their own.
- **Reading statistics are rebuilt from your e-readers.** They come from each reader's own
  KOReader statistics: once a reader has read with the new plugin and done a full sync,
  its whole history comes back. Reading time recorded only by the 1.x web reader is not
  carried over; it stays in the copy the upgrade makes
  (`prima-della-pulizia-delle-sessioni-<date>`).
- **Books marked as read in 1.x stay read.** Those KOReader marked as finished keep the day
  it recorded; those you marked by hand are dated the day of the upgrade, and that date
  cannot be changed. A reader that marks the book finished again adds a new, dated entry.
- **Book quality starts switched off for the libraries you already had.** Turn on
  **Measure EPUB quality** for each one under **Settings → Libraries**, from the gear icon
  next to the library.
- **The 1.x API is gone.** `/api/kolibre/…`, `/api/devices`, `/api/users`, `/api/tools/…`,
  `/api/pairing/…`, `/token` and the OPDS feed (`/opds`) answer `410 Gone`. Everything now
  goes through `/api/v1`, described at `/docs` on your server. A script written for 1.x
  has to be rewritten against it.
- **Staying on 1.x is fine.** The last 1.x release is `v1.7.0`, under this repository's
  Releases; it keeps working as it is, it just will not get anything new.

---

Kolibre started as a home-server library manager with one goal: **centralise everything
that surrounds reading, and get out of the way of the reading itself.**

It keeps your books, pushes them to your e-readers and takes them back, collects what you
highlighted and how long you read, and knows who wrote what. It is not a reading app. It
is the place everything else happens, so that the reading app can stay a reading app.

![The library, in the Carta and Sake themes at once](docs/immagini/library-hero.png)

---

## The reading flow

This is the loop the whole program is built around. Four steps, and you only touch two of
them.

**One page for the library.** Clean, complete, fast — every book, every author, every
format, nothing you have to go and look for somewhere else. From here you send a book to
your e-reader: you choose on the server, and that is the last decision you make.

**Then you read.** On the device, in KOReader, with nothing in the way. No app asking you
to rate it, no sidebar, no sync button to remember. Just the book.

**Everything comes back on its own.** Where you got to, how long you read, what you
highlighted, the words you looked up. By the time you put the device down the server
already knows, and the library page shows it.

**Then you open Obsidian**, and your highlights are there — in your vault, as Markdown,
under the book's own chapters, next to everything else you write.

That is the whole thing. The e-reader stays a reading app, your notes stay where your notes
live, and the part in the middle — the part that is usually manual, and usually abandoned
after a month — is the part Kolibre does.

---

## Contents

- [The reading flow](#the-reading-flow)
- [Why Kolibre exists](#why-kolibre-exists)
- [How it is organised](#how-it-is-organised)
- **The pages**
  - [Library](#library)
  - [Book detail](#book-detail)
  - [Authors](#authors)
  - [Series](#series)
  - [Highlights](#highlights)
  - [Vocabulary](#vocabulary)
  - [Notes](#notes)
  - [Devices](#devices)
  - [Statistics](#statistics)
  - [Entities](#entities)
  - [Interventions](#interventions)
  - [Import](#import)
  - [Settings](#settings)
- **Integrations**
  - [KOReader](#koreader--the-one-that-matters)
  - [Calibre](#calibre--because-it-is-still-the-best-editor)
  - [Obsidian](#obsidian--notes-where-you-actually-keep-them)
  - [A link you can paste](#a-link-you-can-paste)
- [Install](#install)
  - [Using a Calibre library you already have](#using-a-calibre-library-you-already-have)
  - [The metadata inside your EPUBs](#the-metadata-inside-your-epubs)
- [Large libraries](#large-libraries)
- [Roadmap](#roadmap)
- [A note of modesty](#a-note-of-modesty)
- [Project status](#project-status)
- [Security](#security)
- [Credits](#credits)
- [Contributing](#contributing)
- [Repository layout](#repository-layout)
- [License](#license)

---

## Why Kolibre exists

**An e-reader should be boring.** It is slow, its screen refreshes in a blink of grey, and
that is exactly its virtue: there is nothing to do on it except read. Browsing a catalogue
of two thousand books on an e-ink screen is a bad experience *and* a bad idea — it turns a
reading device into a thing you flick through.

So the browsing, the choosing, the sorting, the statistics and the second-guessing belong
somewhere else: on a real screen, with a real keyboard, where that kind of work is
pleasant. The e-reader gets told what to carry, and carries it.

| On your server | On your e-reader |
|---|---|
| The whole library, searchable | The handful of books you are actually reading |
| Covers, metadata, authors, series | No catalogue to get lost in |
| Highlights, notes, reading statistics | Reading. That is it. |
| You decide what goes on the device | The device applies that decision |

Two things follow from that division of labour, and they run through the whole program.

**Kolibre is a service, not a desktop application.** It is meant to live on a machine that
is always on — a home server, a NAS, an old laptop in a cupboard — and to do its work while
nobody is looking at it. The syncs run in the background: you choose a book at your desk in
the afternoon, and when you switch the e-reader on in the evening the book is simply there.
A program you open on a computer cannot do that, because the moment the device asks is
exactly the moment that program is closed.

**A Kolibre library is built the way a Calibre library is.** The catalogue lives in
Kolibre's own database, but its shape is Calibre's: the same fields, the same custom
columns, the same `Author/Title (id)/file` layout on disk, named with Calibre's own sorting
and folder-naming algorithms, ported line by line (see [NOTICE](NOTICE)). A Calibre library
you already have comes in without copying its files, and the Calibre plugin downloads any
Kolibre library as a Calibre library on your computer. The two are not meant to stay in
sync: each library is managed by one of them at a time, and the plugin copies books
between them.

Put the two together and you have the shortest description of what this is: **Calibre moved
onto your local network**, with the e-readers, the devices and the notes that a network
makes possible built around it.

---

## How it is organised

```
  ┌─────────┐        ┌───────────┐        ┌───────┐        ┌─────────┐
  │  Users  │───────▶│ Libraries │───────▶│ Books │───────▶│ Authors │
  └─────────┘ owns / └───────────┘        └───────┘        └─────────┘
       │       shares      ▲                   ▲                 ▲
       │                   │                   │                 │
       │              Calibre's layout    highlights,        Wikipedia
       │              on disk             notes, readings    + Wikidata
       │                                       │
       │              ┌─────────┐              │
       └─────────────▶│ Devices │──────────────┘
          registers   └─────────┘   holds a subset,
                                    reports back what you read
```

- **Libraries** follow [Calibre](https://calibre-ebook.com)'s model — the same fields and
  custom columns, the same `Author/Title (id)/file` layout on disk — with the catalogue kept
  in Kolibre's database. A Calibre library can be imported, and taken back into Calibre
  with the plugin.
- **Users** see the libraries they own or that were shared with them. Whoever owns a library
  has everything; anyone else gets what they are given — to read it, edit it, share it, or
  manage its permissions. A user with no libraries is told so, instead of being shown an empty one.
- **Devices** are paired e-readers. Kolibre tracks what each one holds and what it *should*
  hold, and the difference is the sync.
- **Authors** are shared across libraries: the same person is one author, whether their
  books sit in your personal library or in an archive.

**If you are one person with one library, you never see any of this.** The library picker,
the permission screens and the sharing dialogs appear when a second library or a second
person does. The simple case stays simple.

**The web interface is a client, not the program.** Kolibre runs as two halves — a backend
that holds the library and answers over HTTP, and a web app that asks. That costs more than
one program would, and it buys one thing: nothing can hide in the browser. The backend serves
no interface of its own — only JSON and files — and three clients that are not a browser
already speak to it: the KOReader plugin, the Calibre plugin and the Obsidian plugin. Logging in returns a bearer token, not a browser session,
and the whole contract is published as OpenAPI, which is where the web app's own types are
generated from.

So a native client for macOS, Windows, Linux or Android could talk to a Kolibre server
without the web app in front of it. That is not a promise — the web app is convenient,
reachable from any device, and will stay. It is the reason for the split: a rule that lives
in the browser is a rule the next client will contradict, so rules about your library belong
in the server, and the browser only draws.

To write such a client, start from the [API guide](docs/api/README.md): the words, the order
of the calls and the rules every route shares. Each server publishes the full reference at
`/docs`.

---

## The pages

### Library

The catalogue, and the page you will spend most time in.

**Three views, because they are three different jobs:**

| View | For |
|---|---|
| **Table** | Scanning and sorting hundreds of rows. Configurable columns, multi-level sort, row selection |
| **Grid** | Browsing covers, when you do not know what you are looking for |
| **List** | Narrow screens — compact rows with a small cover |

**Finding things**

- **Search** across title, author, series, tags, publisher
- **Full-text search** inside the actual content of your books, with the matching passage
  shown in context
- **Navigator** — a filter tree built from the real values in the library (authors, tags,
  series, languages, formats, ratings), with counts. Click a value to keep only it, again to
  leave it out, a third time to clear it; Cmd/Ctrl+click adds values
- Sorting is **multi-level**: sort by author, then by series, then by volume, and the
  previous order survives inside each group

**Doing things**

- **Bulk edit** — authors, series, publisher, language, your rating, tags to add or
  remove, and custom columns, on a selection
- **Bulk actions** on a selection, one book after another, with a summary at the end that
  names every failure and why: copy to another library (a book the destination already has
  is skipped, not duplicated), convert to another format (in the background on the server —
  you can close the browser, and a book that already has the format is never overwritten),
  remove a format (except from the books for which it is the only one), recalculate pages,
  and **download metadata and covers** — the same search as for one book, opened for each
  in turn, where you pick or skip every time
- **Send to device** — queue books for any paired e-reader
- **Quickview panel** — a resizable side panel with the selected book's details, without
  leaving the list
- **Context menu** on any row: edit, convert, send, open in reader, copy or move to another
  library, delete

![The table view, with reading progress per book](docs/immagini/library-table.png)

![The cover grid](docs/immagini/library-grid.png)

![The Library Navigator, open on the left](docs/immagini/library-navigator.png)

> **Web reader** — Kolibre can open EPUB and PDF in the browser, with text selection,
> highlights that join the rest, search, themes, a link to cite any passage, and position
> sync with your devices; if you turn it on, the time you spend in it counts in your
> statistics. It is **still rough**, and — at least for now — not the point: it is for
> checking a passage from your desk more than for reading a novel. A reader solid enough
> for a whole book is the first thing on the [roadmap](#roadmap).

### Book detail

One page per book, with everything the file and the library know about it.

- Every metadata field, editable from **Edit metadata**, including Calibre custom columns
- **The edition's own fields**, for now through the [API](docs/api/metadata.md): the subtitle,
  translators, editors and the other contributors with their role, the publisher's collection,
  the original title and language, the year of first publication; and for every field, where
  its value came from
- **Formats** — add, remove, convert between them (Calibre's `ebook-convert` under the
  hood, when available)
- **Cover** — replace it, download it by ISBN (Open Library, then Internet Archive, then
  Google Books, then the metadata sources), upload your own (a file, or the address of an
  image), or let Kolibre build a readable one for books that have none. It is kept the way
  Calibre keeps it, as a JPEG
- **Table of contents** — inspect it, regenerate it, or anchor entries by hand when a badly
  produced EPUB has none
- **Metadata search** online, by title and author and by the book's ISBN when it has one,
  from a book or from an item waiting in Import: a grid shows what each source found,
  the candidates come in a table (year, publisher, cover, description, a link to the
  source), and you take what you want field by field. Fields the book already has are not
  ticked for you, and the cover is always yours to pick. The sources are the national
  library catalogues (SBN for Italy, the BnF, the DNB, the Library of Congress), which know
  the edition you have, its translator and its collection; Open Library; Google Books (with
  an optional API key, see `.env.example`); and Wikidata for the work itself (original title
  and language, first publication). Commercial sites are not used: their terms forbid it. The sources are asked one after the other, those strong in the book's language
  first, and can be turned on, off and reordered in Settings ▸ Integrations, which also
  shows how each one is doing: a source that keeps failing pauses itself for an hour, and
  every day Kolibre checks the sources in use with a known book. Every search leaves one
  line in the server log with how each source answered:
  found, empty, error, quota, slow or blocked, with counts and timings, never a title or
  an author
- What you change here is written **inside the EPUB as well**, not only in the catalogue —
  see [The metadata inside your EPUBs](#the-metadata-inside-your-epubs); the cover goes into
  the file only if you tick the box for it
- **Deleting a book** says first what goes with it, and moves it to its library's **trash
  for 30 days**: the copies leave the readers at the next sync, while its highlights,
  positions and reading data stay on the server, hidden, and come back if you restore it.
  **Deleting it for good is forgetting it** — from the trash, or when the 30 days are up:
  its statistics and notes leave every reader that had it — the readers of anyone who can
  see that library, and any other reader that had the file, even a copy made by hand —
  while readers that never had it are told nothing
- **Quality** — every EPUB gets a score for how well it is built, with what lowers it
- **Reading progress and coverage** — how much of this book you have actually been through,
  measured in characters rather than "pages", which depend on the font size
- **Highlights** from every device, inline

![A book's page: formats, metadata, reading stats and highlights](docs/immagini/book-detail.png)

### Authors

Every author in your libraries, as a grid of portraits or a sortable table — and the view
you chose is remembered.

- **Biography, dates, nationality, occupations and photo**, fetched automatically from
  **Wikipedia and Wikidata** where they can be found
- Anything missing can be written by hand, and anything wrong corrected — including
  pointing the fetcher at a specific Wikipedia page when the automatic match picks the
  wrong person
- **Photo** from a Wikimedia Commons search, from a pasted image address, or uploaded
- **Per-author reading statistics**: how long you spent with them, how many of their books
  you finished
- An A–Z index down the side when the list is alphabetical

![The authors, as a wall of portraits](docs/immagini/authors-grid.png)

![An author's page: biography, dates and every book of theirs](docs/immagini/author-detail.png)

### Series

Every series in your libraries, with its volumes in order. From the
[Entities](#entities) page a series can also be dissolved — the books stay, they just stop
belonging to it — or turned into a tag.

![Series, with their volumes in order](docs/immagini/series.png)

### Highlights

Every highlight and note from every device, in one place, **searchable inside the text**,
with the matching words marked in the passage itself.

Three ways to look at the same set, because they answer different questions:

| View | Answers |
|---|---|
| **Reading** | "Show me something I forgot I marked" — one passage after another, nothing else on screen |
| **Shelf** | "Everything from the book I just finished" — a card per book, with a taste of what is inside |
| **Index** | "That one passage I remember" — a narrow list beside the full passage |

- Your own **notes** on any highlight, kept separate from the quoted text
- **Open in the reader** at the exact position — and when the anchor no longer holds
  (re-imported file, failed conversion), Kolibre finds the passage by its text instead
- **Export** to Markdown or HTML, one file or one per book
- A **trash**, because deleting is a decision too: deletion asks first, and is undoable

![Reading view: passages one after another](docs/immagini/annotations-reading.png)

![Shelf view: start from the book](docs/immagini/annotations-shelf.png)

![Index view: a narrow list, the full passage beside it](docs/immagini/annotations-index.png)

### Vocabulary

The words you looked up on the device while reading, collected instead of lost — with the
book and the passage they came from, and definitions from offline StarDict dictionaries
that Kolibre can install for you.

![The Vocabulary Builder: every word looked up, with the sentence it came from](docs/immagini/vocabulary.png)

### Notes

Your highlights do not have to live in Kolibre. This page is the server's half of that
bridge: a searchable table of your books, each one's state in the application that keeps the
notes, and how many highlights made it there. Open a book and you get its highlights one by
one, searchable and filterable too, each with its own state — never delivered, up to date,
changed in Kolibre, edited by you, removed by you, in conflict.

**Today that application is Obsidian**, through the
[plugin described below](#obsidian--notes-where-you-actually-keep-them), which is the only
thing that speaks this protocol so far. But the server does not know the word Obsidian: what
it records is *a client*, recognised by the token it talks with, that reports what it is
holding. Several can exist side by side, and the page lets you pick which one you are
looking at. Another note-taking application — a second vault, a plain folder of Markdown,
something nobody has written yet — could use this page with no change on the server. That is
how it is built, not a promise about what will exist.

Three decisions live here, and **none of them is an immediate action**: Kolibre cannot write
into your vault, so what you choose is an instruction the client carries out on its next
run, and the page says so.

- **Stop sending it** — the client stops updating that file. The file that is there stays
  where it is.
- **Rebuild it** — the file is rewritten from Kolibre's highlights. It is the one action
  that throws away something of yours, and it asks first, in as many words.
- **Who wins a conflict** — the two passages side by side, with the differences highlighted
  word by word, and two buttons. "Keep mine" does not merely do nothing: it moves the
  marker, so the same question is not asked again at every sync.

The page shows up once a client has reported something — an empty room does not need a door
— unless you put it in the sidebar yourself from *Settings → Appearance*, in which case it
stays. Something you chose by hand is not for the program to undo.

![The Notes page: every book, its state in the vault, and what is still to send](docs/immagini/notes.png)

### Devices

One card per paired e-reader.

- What it currently holds, and what is queued to be sent or removed
- **Free space** on the device, reported by the plugin at every sync
- **Plugin version**, with a line telling you which devices are behind
- **Sync history** that says *what actually happened* in words — "4 books received · 2
  removed · 118 reading log lines · notes and positions sent" — instead of six columns of
  numbers where a zero and a never-ran look the same
- **Backups** of the device's own KOReader configuration and statistics
- **Inventory** — what the device reports that needs a look: files Kolibre could not match
  to anything in your libraries, books present in more than one copy, files with notes still
  to save

![The devices](docs/immagini/devices.png)

![A device: what is on it, and how much room is left](docs/immagini/device-detail.png)

![Its sync history — what happened, not just when](docs/immagini/device-history.png)

### Statistics

Two halves that answer two different questions.

**Library — what you own**

Formats and the space they take, book lengths, languages, tags, ratings, top authors and
series. Plus what the author data makes possible: **which era your authors were born in,
where they came from, what they did for a living**, and their gender.

**Reading — what you did**

Scoped to all libraries at once, because "how much have I read in my life" is not a
property of a folder.

- A period to look at — always, this year, 12 months, 30 days, 7 days — and at the top the
  days in a row, the best day, the longest session and your speed in characters an hour
- Time read, characters read, standard pages, books finished
- **Personal records**: best year, longest book, longest streak, the book and the author
  you spent most time with
- **Reading per day** — a week, a month or twelve months at a time, in minutes or in
  characters, one colour for each of the books you read most. The two measures say
  different things: minutes how much *time* a book took, characters how much of it you
  *covered*
- **The last 365 days** as a heatmap, and **the books of the year**: one strip per book,
  from the first opening to the end
- **The ten authors you spent most time with**, and **what you have read**: the finished
  books by author, and by when their authors were born, what they did and where they came
  from

Where a number would be misleading, it is not counted: in Settings › Statistics you set
the speeds below or above which a row is not really reading, and those rows are left out.

**A page for each book you finish** opens from the book's own page, as a reward: the time
it took, the sessions, the days from the first opening to the end and how much of that time
went to the book, how far you were each day, your best day with it, and at what hour and on
which weekday you read it, and a fatigue curve: your speed by minutes since you sat
down. In Settings › Statistics you choose what counts: the speeds below
or above which a row is not reading, the e-readers that count, and whether the page opens
for every book. The day ends at four in the morning, so a night spent reading stays one
evening. Its **Book Map** lays the whole book along one line: the time you spent on each
stretch (or where your highlights are), the table of contents on three levels to click, and
for a part, a chapter or a section the time, the speed, the days and the highlights. Books
read before every page turn was recorded are placed from their page, and the map says so.

Underneath, every page turned is kept as a **reading row**, from every e-reader and from
the web reader, and the numbers are computed from them. The rows are yours to take
elsewhere: the API gives them back, page by page ([Reading your rows](docs/api/readings.md)).

![Reading statistics](docs/immagini/stats-reading.png)

![The books of the year: one strip per book, from the first opening to the end](docs/immagini/stats-year-books.png)

![A finished book: its sessions, its days and how far you were each day](docs/immagini/book-stats.png)

![The Book Map: the time spent on each stretch of the book, and on each chapter](docs/immagini/book-map.png)

![Library statistics: what the collection is made of](docs/immagini/stats-library.png)

### Entities

Authors, series, tags and publishers are the names that hold a library together, and in a
real library they are a mess: `Cortázar, Julio` and `Julio Cortazar`, `Aa. Vv.` and
`AA. VV.`, the same publisher spelled three ways.

- Finds the **duplicate spellings** and proposes a merge, **across every library at once** —
  disorder in names does not stop at a folder boundary
- The suggested spelling is the one an **online source recognises**, not the one with the
  most books: the number of books knows nothing about how a name is written
- Merging rewrites every affected book **and moves the files on disk** to match
- Tells you the state of each author's data — biography, photo, facts — as sortable
  columns, so you can see who still needs looking up
- You can also say **"these two are different people"**, and it remembers. Giuseppe Berta
  is a historian and Giuseppe Berto a novelist; no algorithm will ever know that

The same page is built for two fairly different jobs. One is a personal library of a few
hundred or a few thousand books, where tidying up is occasional and rather pleasant. The
other is a very large collection — an archive, someone else's library you inherited — where
the names arrive in whatever shape they were in and the only way through is in bulk: find
every spelling at once, merge in one operation, and have the folders on disk follow. That is
why every action here is offered both one at a time and across every library together.

![Entities: the same author under three spellings, proposed for merging](docs/immagini/entities.png)

### Interventions

Everything that needs a decision, in one queue, so that nothing is decided behind your
back. **The software proposes and a person decides**: a duplicate is not discarded on its
own, a note whose anchor broke is not thrown away, and a book is not marked read because a
percentage says so. The queue is grouped by what the decision is about, and a group with
nothing to say does not appear at all.

**The books**

- **Possible duplicates** inside a library, compared by metadata, then by file hash, then
  by a quality score. Merging makes the loser hand over its highlights, what was read in it and
  positions; you can also declare two books different for good. Where the files are
  byte-for-byte identical the choice is mechanical and every such group can be merged in one
  go — where they differ, you choose, because the evidence that they are the same book is a
  similarity of title and that can be wrong
- **Marked as different** — the pairs you declared different, each with the way back

**The annotations.** A deleted book keeps its notes with it in the trash, so what is left
here is one case:

- **Annotations that don't know where they are** — they have a book, but no position inside
  it

**The devices**

- **Conflicts with your readers** — a reader holds a copy of a book that is no longer the
  same file as on the server, usually because the metadata inside the EPUB was rewritten.
  For each copy: whether the chapters are the same, how much was read on it, its notes, and
  two actions, for that copy or on every reader at once — *Remove from reader*, or *Remove
  and resend*; either way its notes and position reach the server first. Doing nothing is
  allowed: the copy keeps working, and the row stays as a reminder
- **Books the library no longer has** — rows the server still counts on a reader, for books
  that left the library by a route that did not pass through Kolibre (deleted in Calibre
  Desktop, lost in a move). You can queue the removal on the device, or just drop the row
  from the count and let the device's *Initialize library* offer what to do with the file
- **The link with your readers** — a check you ask for rather than a problem you are shown.
  To recognise a book, a reader and the server compare a fingerprint of the file; a
  fingerprint that was not redone describes a file that no longer exists, and the result is a
  note nobody can place. There is no error to notice, which is exactly why there is a button.
  This entry is always present, because the place to ask for a check has to exist before you
  know you need one

And, when there are any, **reading outside the library** — pages read that the server could
not attribute to any book: you say which book they belong to, or hide them. **Book quality**
lists each library's EPUBs by their score, with the defects found, and can measure them all
again.

![Interventions: everything that needs a human decision, in one place](docs/immagini/interventions.png)

### Import

Drop files on the page, upload them, or copy them into the watched folder: Kolibre stages
them instead of importing blindly.

- Metadata read from the file itself, cover extracted, both editable before import
- **From an ISBN**: an entry is created at once and looked up in the background in every
  metadata source; when there is a single edition with that ISBN its empty fields are
  filled in by themselves, otherwise the candidates wait for you to confirm. An entry
  cannot be imported while its search is still running, nor while it has candidates to
  confirm: choose one, or say «None of these» and it comes in with its own data
- **"You may already have this"** — a possible duplicate is flagged before it gets in, not
  after
- Import one, a selection, or everything, into any library you can write to. An entry made
  from an ISBN has no file: it comes in as a record only

![Import: what is waiting, with its metadata already filled in](docs/immagini/import.png)

### Settings

Not a page but a panel over whatever you were looking at, so that changing a setting does
not cost you your place in the list. Nine sections, in four groups:

| group | sections |
|---|---|
| **General** | Profile · People · Appearance · Statistics |
| **Content** | Libraries · Bulk operations |
| **Connections** | Devices · Integrations |
| **Advanced** | System |

- **Profile** — your account, your password, and **application tokens**: a named key you
  create here and see exactly once, revocable from the same list, for anything that talks to
  the server without a browser; and the browsers you are signed in from, each revocable
- **People** — accounts and what each one may do (create libraries, create users, edit
  authors, register devices, manage permissions), who can see each library and how, and
  who owns it
- **Statistics** — what counts as reading: the speeds below or above which a row is left
  out, the e-readers that count, and whether a book's page opens for every book
- **Libraries** — create, import an existing Calibre folder, full-text indexing per library,
  custom columns, the page estimate, and the library trash
- **Appearance** — the interface language, English or Italian; the Calibre and Obsidian
  plugins you download from here are packaged in that language too (the KOReader plugin
  is in English). And **ten themes** chosen as a *pair*: one
  light, one dark, plus the rule that decides which is active — follow the operating
  system, or pick one and stay there. Then the date format, and a drag-and-drop builder for
  the sidebar
- **Bulk operations** — maintenance over a whole library: rescans and recalculations
- **System** — keyboard shortcuts, server log, the running version, and everything
  described under [Large libraries](#large-libraries)

![Appearance: ten themes, in light/dark pairs](docs/immagini/settings-appearance.png)

![Libraries: the connected Calibre libraries](docs/immagini/settings-libraries.png)

![Integrations: desktop plugins, dictionaries](docs/immagini/settings-integrations.png)

---

## Integrations

### KOReader — the one that matters

This is the piece that makes the whole idea work: the server sends books to your e-reader,
and the e-reader sends back what you did with them. On the reader everything lives in one
menu, **Kolibre**, in KOReader's main menu. Its menu is in English.

**Getting started**

1. On the server, **Devices → Add New Device** registers the reader: a name and a model.
2. **Settings → Devices → KOReader plugin → Download plugin** gives you the plugin already
   configured with the server address and that reader's token. Unzip it into KOReader's
   `plugins` folder over USB and restart KOReader. This is the only time you need the
   cable: from then on the plugin **updates itself over Wi-Fi** from your server
   (**Kolibre → Tools → Check for updates**, or automatically at startup). To type the
   address and the token by hand instead, use **Kolibre → Settings → Server connection...**.
3. **Kolibre → Settings → Test connection** tells you which device the server sees.
4. The first **Sync** asks before it touches anything: first it recognises the books that
   are already on the reader, without downloading any; then it lists the books the server
   has queued for it, and asks before downloading them.

<p align="center">
  <img src="docs/immagini/koreader-first-sync.png" width="32%" alt="The first Sync asks before analysing the books already on the reader">
  <img src="docs/immagini/koreader-download.png" width="32%" alt="The books the server has queued, listed before they are downloaded">
  <img src="docs/immagini/koreader-sync.png" width="32%" alt="The Sync summary: six books downloaded">
</p>

A reader you have been using for years has books Kolibre has never seen. **Kolibre →
Global → Initialize library** takes care of them, in three steps that each ask first.
Books identical to one in your library are paired with it. The others are sent to the
server exactly as they are, and become new books there: nothing on the device is
overwritten. Then the books are moved into `Author/Title` folders, keeping their reading
progress, highlights, history and collections.

**Every day**

- **Sync** (**Kolibre → Sync**) does everything, in this order. It tells the server what is
  on the reader, downloads the books queued for it, removes the ones you deleted from the
  web, downloads the dictionaries you sent, and sends the page counts. Last it sends new
  highlights, reading positions, and the backup with your reading statistics.
- **Check for new books** (**Kolibre → Tools**) is its fast half: only the books coming in
  and the ones to remove, for when the only question is whether there is anything new to
  read.
- **Automations** (**Kolibre → Tools → Automations**) decide what runs on its own: on
  startup and wake, when a book is opened or closed, and when the device goes to sleep.
- **Your reading is recorded as you read**, but only for the books Kolibre sent. Every
  opening, page, note, pause and closing becomes a numbered row, and the reader keeps it
  until the server confirms it has it. A row the server refuses is kept on the server with
  its reason, not lost.
- **Without Wi-Fi nothing is lost.** Rows, highlights and positions wait on the reader for
  the next sync; the plugin says when the server cannot be reached. **Delete from this
  device** works offline too: the file goes at once, the server is told at the next sync,
  and the book is never sent back.
- **Your place in a book** can be sent to the server or fetched from it, one book at a
  time, from the book's actions; **Kolibre → Global → Sync all positions** does all of them.
- **Back up KOReader itself**: its settings, its reading history, its statistics database.
  This was the thing missing everywhere else: the e-reader was the only device with no
  backup.
- **Browse server library** (**Kolibre → Tools**) shows the catalogue, with covers, on the
  e-reader. *(Honestly: against the philosophy above. It is there because sometimes you
  want it.)*
- **A book rewritten on the server** does not break the copy on the reader, which keeps
  working. Interventions shows it, and lets you remove it from the reader or remove it
  and send it again; either way its highlights and position reach the server first.
  When a book moves to another library on the server and the file is the same, the copy
  on the reader is only renamed, not downloaded again.

<p align="center">
  <img src="docs/immagini/koreader-menu.png" width="32%" alt="The Kolibre menu in KOReader">
  <img src="docs/immagini/koreader-sent.png" width="32%" alt="Latest from the server: the books sent to this reader">
  <img src="docs/immagini/koreader-offline.png" width="32%" alt="Without a server, the plugin says so and keeps everything for later">
</p>

**The Kolibre UI**

Turn it on in **Kolibre → Library UI → Use the Kolibre UI**. The Kolibre library takes
the place of KOReader's file manager: on startup, and every time you leave a book, in the
folder of that book's author. While it is on it is always there: Back does not close it,
and if you end up in the file manager it brings you back. Turn it off there and the file
manager is back to normal. If KOReader is set to "open the last book", that choice wins
on startup.

It shows author folders with portraits, and books with their covers, pages and a bar
filled as far as you have read. Holding one shows its actions: send or fetch your place,
delete it from the device. Under the same menu are the **Latest sends from the server**
(also from the library, by holding the home button), the **History of opened books**, and
**Rows per screen**, from 4 to 8: fewer rows give each book a cover you can read from a
distance. Searching from the page number at the bottom looks at the titles and authors
of the books Kolibre brought. Kolibre does not write page counts inside your books, so
[Project Title](https://github.com/joshuacant/ProjectTitle) does not get one from them;
the plugin says so once, if you use it.

<p align="center">
  <img src="docs/immagini/koreader-library.png" width="24%" alt="The Kolibre library: authors with their portraits">
  <img src="docs/immagini/koreader-author.png" width="24%" alt="An author's folder: covers, pages and how far you have read">
  <img src="docs/immagini/koreader-book-actions.png" width="24%" alt="A book's actions: send or fetch your place, delete it from the device">
  <img src="docs/immagini/koreader-search.png" width="24%" alt="Searching the books Kolibre brought">
</p>

Statistics are sent **incrementally**: a device that has been reading for two years has a
statistics database of several hundred kilobytes, and uploading all of it at every sync was
slow for no reason. Only the new rows travel.

### Calibre — because it is still the best editor

Calibre remains unbeatable for conversion, TOC surgery and metadata editing. Kolibre does
some of that, but not as well, and pretending otherwise would be silly.

The workflow this plugin exists for: you have an EPUB on your computer, you open it in
Calibre, you check it and fix it, and you send it straight into a Kolibre library.

- **Upload library to Kolibre** — the first-run command: it takes an entire Calibre
  library and creates it on the server, covers, formats, custom columns and annotations
  included. You pick which custom columns travel. This is how you start, if what you have
  today is a Calibre library on your desktop and nothing on the server yet.
- **Send to Kolibre library…** — one book or a selection, to any library you can write to
- **Send to Kolibre and delete from here…** — for when Calibre was the workbench, not the
  home. It asks first, naming the library, and it only deletes the books that actually
  reached the server: if a send fails, that book stays in Calibre. The deletion goes
  through Calibre's own delete, so it honours the recycle bin
- **Download selected libraries** — the other direction: a library on the server becomes
  a Calibre library on your computer, a copy to work on. Kolibre and Calibre Desktop never
  manage the same library together; books go back with *Send*
- **Open Kolibre in browser**, and **Update plugin** from your own server
- Reads the server's library list, so you never type a path
- Sends covers, formats, custom columns and annotations together

### Obsidian — notes where you actually keep them

Highlights become Markdown in your vault with one command, instead of being copied over
one at a time. One file per book, in a folder you choose, named by a template
(`{{title}}`, `{{author}}`).

The hard part was never the import. It is what happens *afterwards*: once a note is in the
vault you want to edit it — add links, rewrite it, connect it to something — while new
highlights keep arriving. Those two wishes look like they cancel each other out. Four ideas
hold them together.

**The marker is a border.** At the end of the part a block that Kolibre wrote sits a line
like

```
<!-- kolibre-hl id:n7k2p4m9qt base:6b2138ef69352299 -->
```

It means: above me Kolibre writes, **below me you write and Kolibre does not even read**.
The most common case of all — "I added a line of my own" — stops being a conflict.

**Every highlight has a name that does not move.** `id:` is a durable name, not a database
row number: a row number changes when an orphaned highlight is adopted, when two highlights
are merged, and — measured, not feared — when SQLite reuses a number freed by a deletion,
at which point the marker would quietly point at a different passage.

**A three-way compare.** `base:` is the fingerprint of the passage as Kolibre last wrote
it. From three values — that one, what is in the file now, what is on the server now — come
four cases, and three resolve themselves: a new highlight is added, a passage that changed
in Kolibre is carried over, a passage *you* corrected is left alone. The fourth — changed
on both sides — is yours to decide, and the plugin carries out your decision.

**The server keeps a photograph, not a mirror.** On every sync the plugin reports what it
has; the server writes that down with a timestamp and derives the state from it. It is not
a ledger of what *should* be there — it is an account of what *was* there at 14:32. That
distinction is not academic: a ledger that never looks at the disk is exactly what once put
21 books on a Kindle twice.

**What a note looks like.** The book's own chapter structure becomes nested Markdown
headings, so a highlight sits under the chapter it came from rather than in a flat list.
Each passage carries its page, your reading-device note if you wrote one, a small badge
saying where it came from — the device, Calibre, or Kolibre's own web reader — and a link
that reopens that highlight in Kolibre at the exact spot in the book.

**A file you delete stays deleted.** The plugin used to recreate every file you removed and
put back every highlight you deleted by hand — not out of stubbornness: a photograph cannot
tell you what used to be there, and "this book has no blocks in the vault" is identical,
character for character, to "this book never had a file". The server now also keeps a
delivery ledger: what that vault has received, at least once. A deleted file is not
recreated, because once the delivered-and-removed highlights are excluded there is nothing
left to write in it — and if a genuinely new highlight has arrived meanwhile, the file comes
back **with only that one in it**.

**What you decide, the plugin carries out.** Which books to keep sending, which files to
rebuild from scratch, and who wins a conflict are all decided on the [Notes](#notes) page in
Kolibre; the plugin reads those decisions on its next run. The plugin has one command of its
own in the same spirit, **Reimport everything**, which rewrites every file with the current
format — same warning, same reason.

It connects with a one-time pairing code (**Devices → Pair a client**, valid for fifteen
minutes) or an app token — never your username and password. It updates itself from your
own server — a button in its settings, or a command, not something that happens behind
your back.

---

### A link you can paste

Every book, author, library and highlight has an address you can copy and put anywhere —
an Obsidian note, a message, a text file you keep on the side:

```
http://your-server:8080/library                  a library
http://your-server:8080/library/1033             a book
http://your-server:8080/library/1033/n/58211     a highlight
http://your-server:8080/autori/412               an author
```

The first segment is the library's folder, written as it is; the numbers are Kolibre's own
ids, unique across the whole installation. The book id is what decides: the link survives a
rename, and if the book has moved to another library the page opens it anyway and puts the
right address in place of the old one.

**A link that no longer resolves does not answer with an error.** It says what happened —
that highlight was deleted, that book is no longer in any library you can see — and offers
the nearest thing that does exist: the book for a missing highlight, the library for a
missing book. Truncate a link by hand
and you get the parent, which is the behaviour anyone would expect of an address.

The server works out the base address itself, so the link you copy is one that works from
where you are: `PUBLIC_BASE_URL` if you set it, otherwise a reverse proxy's host and
scheme, otherwise the host you are browsing from. Nothing is published — every one of these addresses is behind your
login, like the rest of Kolibre.

---

## Install

You need Docker with Compose. Two containers: backend (FastAPI + SQLite) and frontend
(compiled React, served by nginx).

```bash
git clone https://github.com/GottiPaolo/Kolibre.git
cd Kolibre
cp .env.example .env
$EDITOR .env          # ports, data folder, first user
docker compose up -d
```

Then open `http://<your-machine>:8080` (or whatever you set as `FRONTEND_PORT`) and log in
with the credentials from your `.env`.

**What to actually change in `.env`:**

| variable | what it does |
|---|---|
| `FRONTEND_PORT` / `BACKEND_PORT` | exposed ports. Plugins talk to the **backend**, your browser to the frontend |
| `DATA_PATH` | where libraries, databases and device backups live. **Back this folder up** |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | the first user, created only on the very first start |
| `PUBLIC_BASE_URL` / `PUBLIC_API_URL` | only behind a reverse proxy that gives Kolibre names of its own; empty is the normal case. `.env.example` explains when to set them |
| `GOOGLE_BOOKS_API_KEY` | optional: without it the metadata search uses Google Books' older keyless feed, which gives fewer fields |
| `KOLIBRE_TIMEZONE` | your time zone (`Europe/Rome`, `America/New_York`…), default `Europe/Rome`. It decides which day a publication date falls on when Kolibre writes it inside an EPUB — set it to where your Calibre lived |

`SECRET_KEY` is optional: leave it alone and Kolibre generates one on first start, keeping
it in your data folder.

The first start after an upgrade can take a few minutes while the database migrates; the
backend reports itself healthy when it is done. The plugins are downloaded from the
interface: **Settings → Devices** for KOReader, **Settings → Integrations** for Calibre and
Obsidian.

### Using a Calibre library you already have

Kolibre keeps Calibre's folder structure, and it can take in an existing Calibre library
without copying the files — uncomment the mount in `docker-compose.yml` (the line with
`/external-library`) and point it at your library:

```yaml
- /real/path/to/your/library:/external-library
```

then import it from **Settings → Libraries**. The books and their files stay where they
are; the catalogue in its `metadata.db` is read once into Kolibre's own database. **From
then on Kolibre manages that folder**: it renames book folders when a title or author
changes, rewrites EPUBs and adds new books, and it does not write `metadata.db` any more
nor read back what Calibre changes there. So do not keep using that folder in Calibre
Desktop — send books with the Calibre plugin instead, or download a copy of the library
into Calibre with it.

### The metadata inside your EPUBs

An EPUB carries its own title, authors and the rest inside it, and that is what an e-reader
shows. Kolibre keeps the two in step: **whenever the catalogue changes, the EPUB is
rewritten to match** — the same thing Calibre does when it embeds metadata into a book.

- **What is written:** title, authors, series, tags, publisher, publication date,
  languages, ISBN and description; and the edition's own fields: translators and the
  other contributors with their role (never as authors), the subtitle (EPUB 3), the
  identifiers of the catalogues Kolibre's sources found (added, never removed). The
  publisher's collection, the original title and language stay in Kolibre: an EPUB has no
  place for them that readers get right. Not ratings, custom columns or page counts.
  The cover stays Calibre's `cover.jpg` beside the file, unless you tick «Write the cover
  into the EPUB file too» when you apply it: then that cover goes into the EPUB as well,
  that time only. Later rewrites for other fields leave the file's cover as it is.
- **What is not touched:** books protected by DRM or signed. A publication date that is
  only the day the book was added is not written, and neither is an ISBN whose check
  digit is wrong.
- **How:** in the background, a few seconds after you save, one book at a time. The
  server records the new file's fingerprint before replacing the old one, so your readers
  keep recognising it.
- **Your readers:** a copy already on a reader is now a different file. It keeps working
  as it is, and shows up in [Interventions](#interventions) as a conflict, where you
  decide: remove it, or remove it and send it again (its highlights and position reach the
  server first), or leave it.

A library you bring in from elsewhere, or one you used with an earlier Kolibre, has files
written before this existed. Aligning them is a command you run yourself, a library at a
time. Without `--conferma` it only reports how many EPUBs would change, how many are
protected or unreadable, and how many conflicts with your readers it would open:

```bash
docker compose exec backend python3 -m backend.app.align_libraries
docker compose exec backend python3 -m backend.app.align_libraries --library <folder> --conferma
```

With `--conferma` it first copies every file that will change into
`DATA_PATH/original-epubs-before-alignment-…`, checks each copy, and only then queues the
rewrites. The server reminds you in its log when a copy is older than 14 days;
`--elimina-copia <folder>` removes one, and only one the command made.

---

## Large libraries

Kolibre is built for a library you actually have, which for most people is a few thousand
books. Past that it starts asking the server to do more work and the browser less, and all
of it is **visible and switchable** in *Settings → System → Large libraries*. The numbers
below were measured against a test library of 100,000 books.

**Three independent paginations**, each with three modes — automatic past a threshold,
always, never:

| What | Past the threshold | If you turn it off |
|---|---|---|
| **Library** | The page asks the server for one page at a time, and search and sorting run in SQLite across the whole library | It downloads the entire catalogue. With tens of thousands of books that is slow |
| **Authors** | It draws N cards at a time | A card for every author: at twenty thousand authors that is 180,000 DOM nodes and a search that takes twelve seconds |
| **Import** | One page of pending files at a time | A card for every pending file |

The thresholds and page sizes are yours to set. The important part is that past the
threshold **search and sorting still cover the whole library**, not the page you are looking
at — a paginated view that silently searches only what it has loaded is worse than no
pagination at all.

**Full-text search has a cap, and you choose it.** The index holds the text of every book
and weighs roughly 1.5 MB per book: at 100,000 books that would be over 150 GB. Set a cap in
gigabytes and indexing stops when it is reached — nothing already indexed is deleted, and
everything in the index stays searchable. `0` means no cap. You can also leave full-text
search off entirely: everything else works without it.

**Statistics are computed in the browser** from the reading rows, which the server sends in
a compact form, and catalogue counts are done in SQL rather than by downloading the catalogue
to count it in the browser.

None of these is a hidden limit. Every one of them says, in the settings page itself, what
it costs to switch it off — because the honest version of "it gets slow with a lot of books"
is a number and a switch, not a disclaimer.

![Large libraries: the thresholds, the page sizes and the full-text cap](docs/immagini/settings-system.png)

---

## Roadmap

Where this is heading next. Two things, no dates:

- **A web reader worth reading in.** It already keeps your position in step with your
  devices, takes highlights and records reading time; what it still lacks is the comfort
  to hold a whole novel.
- **A client that is not a browser.** The backend already serves nothing but JSON and files,
  so a native application — macOS, Windows, Linux, Android — could talk to it with no
  web app in front of it. That is the reason for the split, and it is the point at which it
  pays for itself.

---

## A note of modesty

This was built by one person, for one person's reading habits. It solves problems I
actually had. It may not solve yours, and it certainly does not solve them the way a team of
ten would have.

The parts I am least sure about are the ones I use least — the web reader, the Obsidian
flow, anything involving more than two users. If something looks wrong, it probably is.

---

## Project status

**Not stable.** It changes often, and some parts are clearly more finished than others.
The database migrates forward but not backward.

If you want to use it: **back up your data folder**, and do not trust it blindly.

**And it was written with an AI**, which is worth saying plainly rather than leaving you to
work it out. Almost six months of long sessions in which I decided what should happen, argued about
how, and read what came back. It is the reason a program this size exists at all, built by
one person alongside everything else, and it is a fair thing to know before you hand it your
library. What it is not is code nobody looked at: the design decisions in here are ones I
defended, the tests are real tests that fail when the thing they test is broken, and where I
could not check something this page says so — the parts called rough above are rough.

### Security

Kolibre is built for a home network. Before exposing it to the internet, read
[SECURITY.md](SECURITY.md) — it says plainly what is protected, what is not (login is rate limited per username, not per address, among other
things), and how to report a problem.

### Credits

Kolibre stands on other people's work:

- **[Calibre](https://calibre-ebook.com)** — the library format Kolibre imports from, and
  the algorithms that produce identical sort keys, folder names and OPF metadata. Kolibre
  ports them, and says where.
- **[KOReader](https://github.com/koreader/koreader)** — the only e-reader software open
  enough to make any of this possible.
- **[Project Title](https://github.com/joshuacant/ProjectTitle)** — the cover browser the folder layout is shaped
  for.
- **[Wikipedia](https://www.wikipedia.org) and [Wikidata](https://www.wikidata.org)** —
  author biographies and facts.
- **[Open Library](https://openlibrary.org)**, **[Google Books](https://books.google.com)**
  and the national catalogues — **[SBN](https://opac.sbn.it)** (Italy),
  **[BnF](https://catalogue.bnf.fr)** (France), **[DNB](https://www.dnb.de)** (Germany),
  the **[Library of Congress](https://www.loc.gov)** — book metadata and covers.
- **[Standard Ebooks](https://standardebooks.org)** — the beautifully produced public
  domain editions used in the screenshots on this page. Go and look at what they do; it is
  a remarkable project.

### Contributing

The discussion I would most like to have is **not about the code**. It is about the
philosophy above: reading with digital tools has enormous advantages that almost nobody
exploits. If you have ideas, objections, or a completely different way of seeing it,
**issues are the right place** — more than pull requests, for now.

---

## Repository layout

```
backend/          FastAPI + SQLAlchemy + SQLite; the catalogue lives in app.db, and a
                  Calibre metadata.db is only read when a library is imported
frontend-react/   React + TypeScript + Tailwind; static build served by nginx
plugins/
  koreader/       KOReader plugin (.koplugin, Lua) — full sync
  calibre/        Calibre Desktop plugin (Python/Qt) — upload, send, download libraries
  obsidian/       Obsidian plugin — highlights as Markdown in your vault
docs/immagini/    the screenshots on this page
```

## License

[GNU AGPL-3.0-or-later](LICENSE). Kolibre contains code derived from Calibre (GPL-3.0) and a plugin
that lives inside KOReader (AGPL-3.0) — [NOTICE](NOTICE) lists exactly what comes from
where, and why the licence is what it is.
