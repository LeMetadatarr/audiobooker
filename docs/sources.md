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

A page that fails raises `audiobooker.exceptions.ScrappingError`: a timeout, a
connection error, an HTTP error, or an answer that is not the expected page,
such as a bot challenge with status 200. The books that arrived before the error
are already yielded. So a listing never leaves out a book without an error. A
page that does not exist (HTTP 404 or 410) and a page without audio are no book.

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
records of that source as they were. `audiobooker.search` logs a warning and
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

`search`, `search_by_title` and `search_by_author` read the sitemap, match its
page addresses and titles by words, and read the feeds of the hits only, four at
a time. When no book has all the words, they read the feeds of the books whose
address is a short form of the query, and keep those whose feed title or author
has each word of the query.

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

`search` and `search_by_title` read a book page only when the post title and the
authors of the source have each word of the query. A word of four or more
letters also matches the start of a longer word. Case, accents and apostrophes
do not count, `&` is `and`, and initials are equal with or without dots and
spaces. So a misspelled query finds
nothing, and `search` does not match tags. `search_by_tag` and
`search_by_narrator` read the whole catalogue.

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
