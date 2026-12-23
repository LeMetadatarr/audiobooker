"""YouTube channel/playlist scraper (optional dependency: tutubo).

Usage requires `uv pip install --prerelease=allow 'audiobooker[youtube]'` or `uv pip install --prerelease=allow tutubo`.
"""
import logging
import re
import time
from dataclasses import dataclass, field
from typing import List, Optional

from audiobooker.base import AudioBook, BookAuthor
from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource, _book_key
from audiobooker.utils import fuzzy_match

try:
    from tutubo import Channel as _YTChannel, Playlist as _YTPlaylist
    _TUTUBO_AVAILABLE = True
except ImportError:
    _TUTUBO_AVAILABLE = False


LOG = logging.getLogger(__name__)


def _require_tutubo():
    if not _TUTUBO_AVAILABLE:
        raise ImportError(
            "tutubo is required for YouTube sources. "
            "Install it with: uv pip install --prerelease=allow 'audiobooker[youtube]' "
            "(without uv: pip install --pre 'audiobooker[youtube]')"
        )


def _iter_videos(read, url: str, may_be_empty: bool = False):
    """Yield the videos of ``read(url)``, a tutubo listing, as plain dicts.

    A listing that fails before its first video is asked again once. A listing
    that fails raises :class:`ScrappingError`, and so does one that holds no
    video with a title, unless it ``may_be_empty``.
    """
    titled = False
    for retry in (True, False):
        try:
            for video in read(url):
                if not video.title:
                    continue
                titled = True
                yield {"id": video.video_id, "title": video.title,
                       "runtime": video.duration_seconds or 0,
                       "thumb": video.thumbnail_url, "desc": video.description}
            break
        except Exception as exc:
            if titled or not retry:
                raise ScrappingError(f"YouTube listing failed for {url}: {exc}") from exc
            time.sleep(2)
    if not titled and not may_be_empty:
        raise ScrappingError(f"No video with a title at {url}")


def _iter_channel_videos(channel_url: str):
    _require_tutubo()
    return _iter_videos(lambda url: _YTChannel(url).videos, channel_url)


def _iter_search_videos(channel_url: str, query: str):
    _require_tutubo()
    videos = _iter_videos(lambda url: _YTChannel(url).search(query), channel_url,
                          may_be_empty=True)
    # search results carry a description and the listing does not: drop it, so
    # that a book is the same whether it comes from a search or from the listing
    return ({**v, "desc": ""} for v in videos)


def _iter_playlist_videos(playlist_url: str):
    _require_tutubo()
    return _iter_videos(lambda url: _YTPlaylist(url).videos, playlist_url)


#: a channel search stops after this many results in a row that do not match;
#: one result page of YouTube holds 30
_MAX_MISSES = 30


# ---------------------------------------------------------------------------
# Metadata extraction from video title + description
# ---------------------------------------------------------------------------

# "by Author Name", "de Author Name" (Portuguese), "by Author1 and Author2"
_BY_RE = re.compile(
    r'\b(?:by|de)\s+([A-Z][a-z.]+(?:\s+[A-Z][a-z.]+){0,3})'
    r'(?:\s+and\s+([A-Z][a-z.]+(?:\s+[A-Z][a-z.]+){0,3}))?',
    re.UNICODE,
)
# "Narrated by Name", "Read by Name"
_NARRATOR_RE = re.compile(
    r'\b(?:narrated|read)\s+by\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})',
    re.IGNORECASE,
)
# Hashtags: #audiobook  OR  # audiobook (space after #)
_HASHTAG_RE = re.compile(r'#\s*(\w+)')
# Year: "published in 1934", "publication in January 1934", "March 1933"
_YEAR_RE = re.compile(r'\b(1[6-9]\d{2}|20[0-2]\d)\b')
# Pipe/dash noise suffixes: "| HorrorBabble", "| Clark Ashton Smith's Zothique Cycle",
# "| A Cthulhu Mythos Story by …", "/ Doctor Satan"
_NOISE_SUFFIX_RE = re.compile(
    r'\s*[|/–\-]\s*(?:HorrorBabble|The Cybrarian'
    r"|[A-Z][a-zA-Z ']+Cycle"
    r'|(?:A\s+)?(?:Cthulhu Mythos|Doctor Satan|Clean Read).*'
    r'|(?:FULL\s+)?AUDIOBOOK.*'
    r'|(?:AUDIO\s*DRAMA|AUDIODRAMA).*'
    r'|in\s+INFOVISION.*'
    r'|INFOVISION.*)',
    re.IGNORECASE,
)
# Trailing standalone noise not preceded by a separator
_TRAILING_NOISE_RE = re.compile(
    r'\s*[-–]?\s*(?:FULL\s+AUDIOBOOK|AUDIOBOOK|AUDIO\s*DRAMA|AUDIODRAMA'
    r'|(?:in|an)\s+INFOVISION(?:\s+Audio\s+Drama)?|INFOVISION'
    r'|REMASTERED)\s*[!]?\s*$',
    re.IGNORECASE,
)
# Bracketed noise: [PREVIEW], [REMASTERED], [English], [unabridged], etc.
_BRACKET_RE = re.compile(r'\s*\[(?:PREVIEW|REMASTERED|English|Português|unabridged)[^\]]*\]', re.IGNORECASE)


def _parse_name(name_str: str):
    """Split 'First Last' or 'First M. Last' into (first, last)."""
    parts = name_str.strip().split()
    if len(parts) == 1:
        return "", parts[0]
    return " ".join(parts[:-1]), parts[-1]


def extract_yt_metadata(title: str, desc: str) -> dict:
    """Extract author, narrator, year, tags, and clean title from a video.

    Returns a dict with keys: ``authors``, ``narrator``, ``year``,
    ``extra_tags``, ``clean_title``.  All values may be empty/None.
    The caller decides which fields to trust vs override with configured values.
    """
    combined = title + "\n" + desc

    # --- authors (search raw combined before noise stripping) ---
    authors = []
    m = _BY_RE.search(combined)
    if m:
        first, last = _parse_name(m.group(1))
        authors.append(BookAuthor(first_name=first, last_name=last))
        if m.group(2):
            first2, last2 = _parse_name(m.group(2))
            authors.append(BookAuthor(first_name=first2, last_name=last2))

    # --- narrator ---
    narrator = None
    from audiobooker.base import AudiobookNarrator
    nm = _NARRATOR_RE.search(combined)
    if nm:
        first, last = _parse_name(nm.group(1))
        narrator = AudiobookNarrator(first_name=first, last_name=last)

    # --- year: prefer description (more reliable than title) ---
    year = 0
    ym = _YEAR_RE.search(desc) or _YEAR_RE.search(title)
    if ym:
        year = int(ym.group(1))

    # --- extra tags from hashtags (deduplicated) ---
    extra_tags = []
    _SKIP_HASHTAGS = {"audiobook", "audiolivro", "asmr", "mtg"}
    seen_tags: set = set()
    for tag in _HASHTAG_RE.findall(combined.lower()):
        if tag not in _SKIP_HASHTAGS and len(tag) > 3 and tag not in seen_tags:
            seen_tags.add(tag)
            extra_tags.append(tag)

    # --- clean title: strip hashtags, noise suffixes, bracketed labels ---
    clean = _BRACKET_RE.sub("", title)
    clean = _NOISE_SUFFIX_RE.sub("", clean)
    clean = _TRAILING_NOISE_RE.sub("", clean)
    clean = _HASHTAG_RE.sub("", clean).strip(" ,–-|")
    # collapse multiple spaces
    clean = re.sub(r'\s{2,}', ' ', clean).strip()

    return {
        "authors": authors,
        "narrator": narrator,
        "year": year,
        "extra_tags": extra_tags,
        "clean_title": clean,
    }


def _video_to_book(v: dict, authors: List[BookAuthor], tags: List[str],
                   language: str, narrator=None,
                   extract_metadata: bool = True) -> AudioBook:
    """Build an AudioBook from a raw video dict.

    When ``extract_metadata=True`` (default), author, narrator, year, and
    extra tags are inferred from the title and description.  Configured
    ``authors`` and ``narrator`` take precedence: they are only replaced by
    extracted values when not explicitly set.
    """

    title = v["title"]
    desc = v.get("desc", "")

    if extract_metadata:
        meta = extract_yt_metadata(title, desc)
        # Use clean title if extraction found something (otherwise keep original)
        if meta["clean_title"]:
            title = meta["clean_title"]
        # Authors: use configured if provided, else fall back to extracted
        resolved_authors = authors if authors else meta["authors"]
        # Narrator: use configured if provided, else extracted
        resolved_narrator = narrator if narrator is not None else meta["narrator"]
        # Year
        year = meta["year"]
        # Tags: use per-video hashtags when available; fall back to channel base tags
        resolved_tags = meta["extra_tags"] if meta["extra_tags"] else tags
    else:
        resolved_authors = authors
        resolved_narrator = narrator
        year = 0
        resolved_tags = tags

    return AudioBook(
        title=title,
        description=desc,
        image=v.get("thumb", ""),
        streams=[f"https://www.youtube.com/watch?v={v['id']}"],
        authors=resolved_authors,
        narrator=resolved_narrator,
        tags=resolved_tags,
        language=language,
        year=year,
        runtime=v.get("runtime", 0),
    )


# ---------------------------------------------------------------------------
# Source base mixin — shared iterate/search for channel and playlist
# ---------------------------------------------------------------------------

class _YtSourceMixin(AudioBookSource):
    """Shared search methods for YouTube channel and playlist sources."""

    authors: List[BookAuthor]
    tags: List[str]
    language: str
    min_runtime: int
    narrator: Optional[object]  # AudiobookNarrator or None
    extract_metadata: bool
    title_blacklist: List[str]  # skip books whose title contains any of these strings

    def _title_blocked(self, title: str) -> bool:
        tl = title.lower()
        return any(s.lower() in tl for s in self.title_blacklist)

    def _make_book(self, v: dict) -> AudioBook:
        return _video_to_book(
            v,
            authors=self.authors,
            tags=self.tags,
            language=self.language,
            narrator=self.narrator,
            extract_metadata=self.extract_metadata,
        )

    def _book(self, v: dict) -> Optional[AudioBook]:
        """The book of a video, or ``None`` when the source leaves it out."""
        if v.get("runtime", 0) < self.min_runtime:
            return None
        book = self._make_book(v)
        return None if self._title_blocked(book.title) else self._tag(book)

    def iterate_all(self):
        for v in self._videos():
            book = self._book(v)
            if book:
                yield book

    def iterate_popular(self):
        return self.iterate_all()

    def _hits(self, query, match, configured=()):
        """The books that pass ``match``. ``configured`` holds the values of the
        source that every book can carry."""
        return (b for b in self.iterate_all() if match(b))

    def _search_first(self, query, configured) -> bool:
        """True when :meth:`_hits` gives its best books first, in its own order."""
        return False

    @staticmethod
    def _names(people) -> List[str]:
        return [name for p in people if p
                for name in (f"{p.first_name} {p.last_name}".strip(), p.last_name)]

    @staticmethod
    def _matches_author(query, book: AudioBook) -> bool:
        return any(fuzzy_match(query, f"{a.first_name} {a.last_name}".strip())
                   or fuzzy_match(query, a.last_name) for a in book.authors)

    @staticmethod
    def _matches_tag(query, book: AudioBook) -> bool:
        return any(fuzzy_match(query, t) for t in book.tags)

    def search(self, query):
        """The title hits, then the author hits, then the tag hits, from one
        reading of the listing."""
        if not query.strip():
            return
        seen, by_author, by_tag = set(), [], []

        def match(book):
            return (fuzzy_match(query, book.title) or self._matches_author(query, book)
                    or self._matches_tag(query, book))

        configured = self._names(self.authors) + self.tags
        hits = self._hits(query, match, configured)
        if self._search_first(query, configured):
            yield from hits  # a channel gives each book once
            return
        failed = None
        try:
            for b in hits:
                key = _book_key(b)
                if key in seen:  # a listing can repeat a video on a later page
                    continue
                seen.add(key)
                if fuzzy_match(query, b.title):
                    yield b
                elif self._matches_author(query, b):
                    by_author.append(b)
                else:
                    by_tag.append(b)
        except ScrappingError as exc:
            failed = exc
        yield from by_author
        yield from by_tag
        if failed:
            raise failed

    def search_by_title(self, query):
        return self._hits(query, lambda b: fuzzy_match(query, b.title))

    def search_by_author(self, query):
        return self._hits(query, lambda b: self._matches_author(query, b),
                          self._names(self.authors))

    def search_by_tag(self, query):
        return self._hits(query, lambda b: self._matches_tag(query, b), self.tags)

    def search_by_narrator(self, query):
        def match(book):
            return any(fuzzy_match(query, n) for n in self._names([book.narrator]))

        return self._hits(query, match, self._names([self.narrator]))


@dataclass
class YoutubeChannelSource(_YtSourceMixin):
    """Generic AudioBookSource backed by a YouTube channel.

    Parameters
    ----------
    channel_url:
        Full channel URL, e.g. ``https://www.youtube.com/@HorrorBabble/videos``
    authors:
        Default author list. When ``extract_metadata=True`` and the video title
        contains a ``by <Name>`` pattern, the extracted author replaces this
        default only if ``authors`` is empty.
    narrator:
        Default narrator. Overridden by ``Narrated by`` extraction only when
        ``narrator`` is ``None``.
    tags:
        Base tag list merged with hashtag-derived tags from each video.
    language:
        ISO 639-1 language code (default ``"en"``).
    min_runtime:
        Skip videos shorter than this many seconds (default 300 s / 5 min).
    extract_metadata:
        When True (default), infer author, narrator, year, and extra tags
        from video title and description.
    """
    channel_url: str = ""
    authors: List[BookAuthor] = field(default_factory=list)
    narrator: Optional[object] = None
    tags: List[str] = field(default_factory=list)
    language: str = "en"
    min_runtime: int = 300
    extract_metadata: bool = True
    title_blacklist: List[str] = field(default_factory=list)

    @property
    def instance_name(self) -> str:
        return f"{self.source_name} {self.channel_url}"

    def _videos(self):
        return _iter_channel_videos(self.channel_url)

    def _search_first(self, query, configured) -> bool:
        return any(fuzzy_match(query, value) for value in configured)

    def _hits(self, query, match, configured=()):
        """The hits of the search of the channel. A query that matches a
        configured value can match any book, so the rest of the listing
        follows. The listing also answers when the search fails."""
        found = set()
        for book in self._candidates(query, match, configured):
            key = _book_key(book)
            if key not in found:
                found.add(key)
                yield book

    def _candidates(self, query, match, configured):
        listing = self._search_first(query, configured)
        try:
            yield from self._search_hits(query, match)
        except ScrappingError as exc:
            LOG.warning("Channel search failed, reading the listing: %s", exc)
            listing = True
        if listing:
            yield from super()._hits(query, match)

    def _search_hits(self, query, match):
        misses = 0
        for v in _iter_search_videos(self.channel_url, query):
            book = self._book(v)
            if book and match(book):
                misses = 0
                yield book
            else:
                misses += 1
                if misses == _MAX_MISSES:
                    return


@dataclass
class YoutubePlaylistSource(_YtSourceMixin):
    """Generic AudioBookSource backed by a YouTube playlist.

    Parameters
    ----------
    playlist_url:
        Full playlist URL, e.g. ``https://www.youtube.com/playlist?list=PLxxxxxx``
    authors:
        Default author list (see ``YoutubeChannelSource.authors``).
    narrator:
        Default narrator (see ``YoutubeChannelSource.narrator``).
    tags:
        Base tag list merged with hashtag-derived tags.
    language:
        ISO 639-1 language code (default ``"en"``).
    min_runtime:
        Skip videos shorter than this many seconds (default 300 s / 5 min).
    extract_metadata:
        When True (default), infer metadata from title and description.
    """
    playlist_url: str = ""
    authors: List[BookAuthor] = field(default_factory=list)
    narrator: Optional[object] = None
    tags: List[str] = field(default_factory=list)
    language: str = "en"
    min_runtime: int = 300
    extract_metadata: bool = True
    title_blacklist: List[str] = field(default_factory=list)

    @property
    def instance_name(self) -> str:
        return f"{self.source_name} {self.playlist_url}"

    def _videos(self):
        return _iter_playlist_videos(self.playlist_url)


# ---------------------------------------------------------------------------
# Pre-configured channel sources
# ---------------------------------------------------------------------------

class TheCybrarian(YoutubeChannelSource):
    """Robert E. Howard audiobooks (Conan, Solomon Kane, Kull…) read by The Cybrarian."""

    def __init__(self):
        from audiobooker.base import AudiobookNarrator
        super().__init__(
            channel_url="https://www.youtube.com/@TheCybrarian/videos",
            # Configured author is the fallback; extraction will override per-video
            # when a "by <Name>" pattern is found (handles co-authored pieces).
            authors=[BookAuthor(first_name="Robert E.", last_name="Howard")],
            narrator=AudiobookNarrator(first_name="The", last_name="Cybrarian"),
            tags=["Fantasy", "Sword and Sorcery", "Robert E. Howard", "Conan"],
            language="en",
            min_runtime=120,
            title_blacklist=["update", "preview", "cracking packs", "magic the gathering",
                             "board game", "tabletop", "mtg"],
        )


class HorrorBabble(YoutubeChannelSource):
    """Horror short fiction narrated by Ian Gordon (HorrorBabble)."""

    def __init__(self):
        from audiobooker.base import AudiobookNarrator
        super().__init__(
            channel_url="https://www.youtube.com/@HorrorBabble/videos",
            # Authors left empty so extraction fills in per-video author from title
            authors=[],
            narrator=AudiobookNarrator(first_name="Ian", last_name="Gordon"),
            tags=["Horror", "Lovecraft", "Weird Fiction", "Short Stories"],
            language="en",
            min_runtime=300,
        )


class TheDustyTome(YoutubeChannelSource):
    """Classic literature, horror, and weird fiction audiobooks by The Dusty Tome."""

    def __init__(self):
        super().__init__(
            channel_url="https://www.youtube.com/@TheDustyTome/videos",
            authors=[],  # extracted per-video from title
            narrator=None,  # extracted per-video
            tags=["Classic Literature", "Horror", "Weird Fiction", "Audiobook"],
            language="en",
            min_runtime=600,
            extract_metadata=True,
        )
