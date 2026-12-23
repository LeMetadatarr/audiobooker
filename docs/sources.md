# Sources

All scrapers share the `AudioBookSource` interface. This page documents each
source's catalogue, native capabilities, and quirks.

## Interface

```python
source.search(query)               # title + author + tag (union, deduplicated)
source.search_by_title(query)
source.search_by_author(query)
source.search_by_tag(query)
source.search_by_narrator(query)
source.iterate_all()               # every book in the catalogue
source.iterate_popular()           # front-page / curated selection
source.iterate_by_author(author)
source.iterate_by_tag(tag)
```

All methods return lazy iterables of `AudioBook`.

## Errors

A request can fail by a timeout, a connection error, a cut answer, an HTTP
error, or an answer that is not the expected page, such as a bot challenge with
status 200. It raises `audiobooker.exceptions.ScrappingError`. A page that does
not exist (HTTP 404 or 410) and a page without audio are no book, not a failure. A
page, a feed or a sitemap that is cut before its end is a failure, and so are an
empty sitemap and a front page that lists no book.

A listing goes on when a book page or a feed fails. It skips the page and logs a
warning for it, and at the end a warning that counts and names the skipped pages.
It raises `ScrappingError` for them only when it gives no book: a search with no
hit and a filtered listing without one raise, because a skipped page can be the
hit.

`skipped_pages()` gives the addresses of the pages that a listing skipped. Use it
before you treat a missing book as removed:

```python
from audiobooker import skipped_pages
from audiobooker.scrappers.darkerprojects import DarkerProjects

with skipped_pages() as skipped:
    books = list(DarkerProjects().iterate_popular())
complete = not skipped
```

Read the whole listing of one source inside the block. When it ends without an
error and the list is empty, no request of it failed. Two things stay outside
this rule. `audiobooker.search` gives a limited number of books for each source
and only logs a source that fails, so it never gives a complete list. The YouTube
sources leave out a video without a title or duration. `asyncio.to_thread` keeps the
block. A thread that you start yourself, also in a `ThreadPoolExecutor`, sees
it only through `contextvars.copy_context().run`; without it the list stays empty.

A listing that reads several parts goes on when one of them fails: the title,
author and tag searches, each LibriVox query, each results page query, genre
page, section and sitemap. It yields every book of the parts that work, and then
raises one `ScrappingError` that names the failed parts. A caller
that takes only the first books sees no error. `list()` on the search raises, so
read the iterator in a loop to keep the books that came first. After ten parts
or pages that fail one after the other, the listing stops with the same error. A part
that works starts the count again.

`audiobooker.search` does not raise while one source works. It returns the books
and logs a warning that names each source that failed or did not finish in time.
When all sources fail, it raises one `ScrappingError` that lists each source
with its cause, after any books that arrived.

## Librivox

```python
from audiobooker.scrappers.librivox import Librivox
```

- **Site:** librivox.org
- **Catalogue:** ~18 000 books
- **API:** REST JSON, the fastest source. No HTML scraping needed
- **Native search:** title and author. The API ignores narrator and tag, so
  `search_by_narrator` and `search_by_tag` give no books
- **Genres:** 30+
- **Language:** many; normalised to ISO 639-1
- **Streams:** direct MP3 archive URLs

### Title search

`search_by_title` returns the books with exactly this title first, then the
books whose title starts with it. It does not find words in the middle of a
title: `Prejudice` does not find `Pride and Prejudice`. To find such a book, use
`search_by_author`, or build a `BookIndex` and search it. LibriVox titles carry
no leading English article, so `The Count of Monte Cristo` is searched as
`Count of Monte Cristo`. A search gives at most 50 books for each request.

### Author search

The API matches the last name of an author. When the full query finds no author,
`search_by_author` asks for its last word and keeps the books whose author has
all the words of the query. `hg wells` finds H. G. Wells, and `charlotte bronte`
finds Charlotte Brontë. It reads the first 50 books of that last name.

`search` gives the title matches and then the author matches. An empty query
gives nothing.

The streams and chapters of a book come from the `sections` of the API answer.

### API errors

LibriVox answers HTTP 404 with `Audiobooks could not be found` when nothing
matches and at the end of the catalogue. That answer is not an error.

`BookIndex.build()` and `update()` pass an error of any source on and keep the
records of that source as they were. After a skipped book page, `build()`
removes no record of that source. `audiobooker.search` logs a warning and
returns the results of the other sources.

## LoyalBooks

```python
from audiobooker.scrappers.loyalbooks import LoyalBooks
```

- **Site:** loyalbooks.com
- **Catalogue:** ~3 500 books
- **Native search:** none. The sitemap is matched by words
- **Genres:** the genre pages that the front page links to
- **Streams:** MP3 URLs from RSS feed per book

`search`, `search_by_title` and `search_by_author` read the sitemap and then the
feeds of the hits only, four at a time. First come the books whose address and
title have each word of the query. Then come the books whose address, title or
author is near the query, the nearest first, so a misspelled name is found. When
the caller stops, the search waits for the feed reads in progress.

`search_by_tag` reads the genre pages that match the tag. `iterate_popular()`
scrapes the front page and gives each book once.

## StephenKingAudioBooks

```python
from audiobooker.scrappers.stephenkingaudiobooks import StephenKingAudioBooks
```

- **Site:** stephenkingaudiobooks.com
- **Catalogue:** ~113 books (Stephen King titles only)
- **Native search:** the WordPress search of the site
- **Streams:** direct audio links or external embeds

## GoldenAudioBooks

```python
from audiobooker.scrappers.goldenaudiobooks import GoldenAudioBooks
```

- **Site:** goldenaudiobooks.com
- **Catalogue:** ~6 500 books (discovered via sitemap)
- **Native search:** the WordPress search of the site
- **Streams:** audio links scraped per book page

`iterate_all()` reads the sitemap index. `iterate_popular()` scrapes the front
page.

## AudioAnarchy

```python
from audiobooker.scrappers.audioanarchy import AudioAnarchy
```

- **Site:** audioanarchy.org
- **Catalogue:** ~11 books
- **Genres/Tags:** Anarchy, Radio Drama
- **Native search:** linear scan

Small catalogue. `iterate_all()` walks the /audio/ and /radio/ sections.
`iterate_popular()` delegates to `iterate_all()`.

## DarkerProjects

```python
from audiobooker.scrappers.darkerprojects import DarkerProjects
```

- **Site:** darkerprojects.com
- **Catalogue:** ~244 episodes
- **Genre:** Audio Drama (original productions)
- **Native search:** the WordPress search of the site

`iterate_popular()` scrapes the front page featured shows.

## HPTalesAudioBooks

```python
from audiobooker.scrappers.hpaudiotales import HPTalesAudioBooks
```

- **Site:** hpaudiotales.com
- **Catalogue:** ~20 books
- **Genre:** Harry Potter fan recordings
- **Native search:** the WordPress search of the site

## WordPress search

`GoldenAudioBooks`, `HPTalesAudioBooks`, `DarkerProjects` and
`StephenKingAudioBooks` run on WordPress. `search`, `search_by_title` and
`search_by_author` ask the site with `?s=` and read the book pages of its
results only. Later results pages are read when the caller asks for more books.

The site gets the words of the query without signs, because signs make its
search find nothing. When no post title matches, it gets the two longest words,
and then each of them alone. The names of the authors of the source are not among
those words.

`search` and `search_by_title` first read a book page only when the post title
and the authors of the source have each word of the query. A word of four or
more letters also matches the start of a longer word. Case, accents, apostrophes
and a leading article do not count, `&` is `and`, initials are equal with or
without dots and spaces, and an initial before a surname matches a first name.

The site finds no misspelled name. So after these books, the search reads the
other books and yields those whose title, author or tag is near the query. A
caller that takes the first hits only does not pay for this. A caller that takes
every hit, or a query that the site does not know, reads the whole catalogue.
`StephenKingAudioBooks` lists no book beyond the results of the site for the
query as written. `search_by_narrator` and `search_by_tag` read the whole
catalogue.

`AudioAnarchy.search` reads each page once.

## Shared HTTP session

All sources share a single `requests.Session`. Override it on the class if you
need caching, retries, or a custom adapter:

```python
import requests
from audiobooker.scrappers import AudioBookSource

AudioBookSource.session = requests.Session()
```

See [youtube.md](youtube.md) for YouTube channel and playlist sources.

---
[← Scoring](scoring.md) · [Home](README.md) · [YouTube Sources →](youtube.md)
