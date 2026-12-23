# YouTube Sources

YouTube channel and playlist sources are optional and require `tutubo`:

```bash
uv pip install --prerelease=allow "audiobooker[youtube]"
# or
uv pip install --prerelease=allow "tutubo>=4.11.0a1"
```

When installed, `TheCybrarian` and `HorrorBabble` are automatically added to
`ALL_SOURCES` and participate in every `search*()` call. `TheDustyTome` is not
in `ALL_SOURCES`; pass it explicitly via `sources=` (see below).

## Pre-configured channels

### TheCybrarian

Robert E. Howard fiction (Conan, Solomon Kane, Kull, El Borak…).

```python
from audiobooker.scrappers.youtube import TheCybrarian

for book in TheCybrarian().iterate_all():
    print(book.title, book.runtime, "s")
    print(book.streams[0])   # YouTube watch URL
```

- Channel: [@TheCybrarian](https://www.youtube.com/@TheCybrarian)
- Authors: `BookAuthor(first_name="Robert E.", last_name="Howard")`
- Tags: Fantasy, Sword and Sorcery, Robert E. Howard, Conan
- `min_runtime`: 120 s (keeps short pieces, filters out channel trailers)

### HorrorBabble

Horror short fiction narrated by Ian Gordon.

```python
from audiobooker.scrappers.youtube import HorrorBabble

for book in HorrorBabble().search_by_title("Lovecraft"):
    print(book.title, book.tags)
```

- Channel: [@HorrorBabble](https://www.youtube.com/@HorrorBabble)
- Authors: `BookAuthor(last_name="Various")`
- Tags: Horror, Lovecraft, Weird Fiction, Short Stories
- `min_runtime`: 300 s (5 minutes, filters out shorts and trailers)

### TheDustyTome

Classic literature and fantasy audiobooks. Authors and narrators are extracted
per-video from the title/description using `extract_metadata=True`.

```python
from audiobooker.scrappers.youtube import TheDustyTome

for book in TheDustyTome().iterate_all():
    print(book.title, book.authors)
```

- Channel: [@TheDustyTome](https://www.youtube.com/@TheDustyTome)
- Authors: extracted per-video (falls back to empty)
- Tags: Classic Literature, Horror, Weird Fiction, Audiobook
- `min_runtime`: 600 s (10 minutes)

## YoutubeChannelSource

Generic source for any YouTube channel.

```python
from audiobooker.scrappers.youtube import YoutubeChannelSource
from audiobooker.base import BookAuthor

source = YoutubeChannelSource(
    channel_url="https://www.youtube.com/@SomeChannel/videos",
    authors=[BookAuthor(last_name="Unknown")],
    tags=["Audiobook"],
    language="en",
    min_runtime=300,   # skip anything under 5 minutes
)

for book in source.iterate_all():
    print(book.title, book.runtime)
```

### Parameters

| Parameter | Type | Default | Description |
|---|---|---|---|
| `channel_url` | str | `""` | Full channel `/videos` URL |
| `authors` | List[BookAuthor] | `[]` | Stamped on every book |
| `tags` | List[str] | `[]` | Stamped on every book |
| `language` | str | `"en"` | ISO 639-1 code |
| `min_runtime` | int | 300 | Skip videos shorter than this many seconds |

### Methods

All standard `AudioBookSource` methods are supported:

| Method | Behaviour |
|---|---|
| `iterate_all()` | Yields the videos of the channel |
| `iterate_popular()` | Same as `iterate_all()` |
| `search_by_title(query)` | Fuzzy match against video titles |
| `search_by_author(query)` | Fuzzy match against the configured authors list |
| `search_by_tag(query)` | Fuzzy match against the configured tags list |

### Listing and errors

`iterate_all()` reads the videos of the channel through `tutubo.Channel.videos`,
one page after the other, as far as the caller reads. It needs
`tutubo>=4.11.0a1`.

A listing that fails raises `audiobooker.exceptions.ScrappingError`, with the
original error as its cause. A listing with no video that has a title raises it
too.

## YoutubePlaylistSource

Source for a specific YouTube playlist URL.

```python
from audiobooker.scrappers.youtube import YoutubePlaylistSource
from audiobooker.base import BookAuthor

playlist = YoutubePlaylistSource(
    playlist_url="https://www.youtube.com/playlist?list=PLxxxxxx",
    authors=[BookAuthor(last_name="Various")],
    tags=["Horror"],
    language="en",
    min_runtime=60,
)

for book in playlist.iterate_all():
    print(book.title, book.runtime)
```

### Parameters

Same as `YoutubeChannelSource` but with `playlist_url` instead of `channel_url`:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `playlist_url` | str | `""` | Full `youtube.com/playlist?list=` URL |
| `authors` | List[BookAuthor] | `[]` | Stamped on every book |
| `tags` | List[str] | `[]` | Stamped on every book |
| `language` | str | `"en"` | ISO 639-1 code |
| `min_runtime` | int | 300 | Skip videos shorter than this many seconds |

### Methods

Same interface as `YoutubeChannelSource`.

`tutubo.Playlist` gives no titles for the videos of a playlist. Until it does,
this source raises `ScrappingError` and lists no book.

## Using YouTube sources in unified search

Pass any YouTube source instance in `sources=`:

```python
from audiobooker import search
from audiobooker.scrappers.youtube import TheCybrarian, YoutubePlaylistSource
from audiobooker.base import BookAuthor

my_playlist = YoutubePlaylistSource(
    playlist_url="https://www.youtube.com/playlist?list=PLxxxxxx",
    authors=[BookAuthor(last_name="Lovecraft")],
    tags=["Horror"],
)

for book in search("Dunwich", sources=[TheCybrarian(), my_playlist], timeout=20):
    print(f"[{book.score:.2f}] [{book.source}] {book.title}")
```

## Streams

YouTube sources produce `streams` containing YouTube watch URLs
(`https://www.youtube.com/watch?v=VIDEO_ID`). These are not direct audio
streams. A downstream player must resolve them, for example with `yt-dlp`.
`has_live_streams()` returns `True` for any reachable watch URL.

---
[← Sources](sources.md) · [Home](README.md) · [Local Index →](index.md)

## Requests

A channel source asks the search of the channel. A search without a match costs
one or two requests. It stops after 30 results in a row that do not match.
YouTube picks the candidates, so a misspelled query can find nothing. The books
of a search are the same as those of `iterate_all`.

A query that matches a configured author, tag or narrator of the source can
match any book. Such a search gives the hits of the channel search first, then
the other matches of the listing, each book once. A caller that stops at the
first hits of the channel search does not read the listing.

A search on a playlist source reads the whole listing. There, and on a channel
for a query that matches no configured value, `search` gives the title matches as it finds them, then the author matches, then
the tag matches.

A listing or search that fails before its first video is asked again once, after
two seconds. When the channel search fails, a warning is logged and the search
reads the listing, each book once. A listing that fails raises `ScrappingError`.
