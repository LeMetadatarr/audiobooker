import html
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

import feedparser
from bs4 import BeautifulSoup

from audiobooker.base import AudioBook, AudioBookChapter, BookAuthor
from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource, _matches, _words
from audiobooker.utils import normalize_name, fuzzy_match

_BASE = "https://www.loyalbooks.com"
_SITEMAP = _BASE + "/sitemap.xml"
_SMALL_WORDS = {"a", "an", "and", "by", "of", "the"}
_PARALLEL = 4  # feeds read at a time: quick, and light for the site

# the genre pages the front page links to
_GENRE_PATHS = [
    "Adventure", "Children", "Comedy", "Fairy_tales", "Fantasy", "Fiction", "Historical_Fiction",
    "History", "Humor", "Literature", "Mystery", "Non-fiction", "Philosophy", "Poetry", "Religion",
    "Romance", "Science_fiction", "Short_stories", "Teen_Young_adult",
]


def calc_runtime(rss_data):
    runtime = rss_data.get("itunes_duration", "0").split(":")
    if len(runtime) == 1:
        return int(runtime[0]) if runtime[0].isdigit() else 0
    elif len(runtime) == 2:
        return int(runtime[1]) + (int(runtime[0]) * 60)
    elif len(runtime) == 3:
        return int(runtime[2]) + (int(runtime[1]) * 60) + (int(runtime[0]) * 3600)
    return 0


def _wanted(query: str) -> set:
    """The words of *query* that an address must have: an address drops articles and ``by``."""
    return set(_words(query)) - _SMALL_WORDS or set(_words(query))


def _is_hit(query: str, address: str, title: str) -> bool:
    """True when the address and the title of a book have each word of *query*."""
    wanted = _wanted(query)
    text = f"{address} {title}"
    if wanted and all(_matches(w, text) for w in wanted):
        return True
    # a long title is cut short in its address
    parts = _words(address)
    if parts and parts[-1].isdigit():
        parts.pop()
    squashed = "".join(parts)
    return len(squashed) >= 20 and "".join(_words(query)).startswith(squashed)


def _is_short_for(address: str, query: str) -> bool:
    """True when *address* names no other word than *query* has, and most of them."""
    wanted, words = _wanted(query), set(_words(address)) - _SMALL_WORDS
    return words <= wanted and len(words) >= 0.6 * len(wanted)


def from_rss(rss_url, source=None):
    """Yield a single ``AudioBook`` per LoyalBooks RSS feed.

    Each feed corresponds to one book; the entries inside it are chapters.
    A feed that does not exist yields nothing; a failed one raises.
    """
    resp = (source or AudioBookSource())._get(rss_url)
    if resp is None:
        return
    data = feedparser.parse(resp.content)
    if not data.get("feed", {}).get("title"):
        raise ScrappingError(f"{rss_url} did not give a feed")
    feed = data.get("feed", {})
    lang = feed.get("language", "en")
    desc = feed.get("summary", "")
    tags = [t['term'] for t in feed.get("tags", [])]
    img = (feed.get("image") or {}).get("href", "")
    feed_title = feed.get("title", "")

    authors: list = []
    seen_authors: set = set()
    chapters: list = []
    streams: list = []
    offset = 0.0
    total_runtime = 0

    for rss in data.get("entries", []):
        for rss_data in rss.get("authors", []) or []:
            if not rss_data:
                continue
            name = rss_data.get("name", "")
            if not name or name in seen_authors:
                continue
            seen_authors.add(name)
            f, l = normalize_name(name)
            authors.append(BookAuthor(first_name=f, last_name=l))
        try:
            chap_runtime = calc_runtime(rss)
        except Exception:
            chap_runtime = 0
        ch_streams = [
            s['href'] for s in rss.get("links", [])
            if "audio" in s.get("type", "")
        ]
        ch_stream = ch_streams[0] if ch_streams else ""
        chapters.append(
            AudioBookChapter(
                title=rss.get("title", ""),
                offset=offset,
                runtime=float(chap_runtime),
                stream=ch_stream,
            )
        )
        offset += chap_runtime
        total_runtime += chap_runtime
        streams.extend(ch_streams)

    if not chapters:
        return

    yield AudioBook(
        language=lang,
        description=desc,
        tags=tags,
        genres=list(tags),
        image=img,
        streams=streams,
        title=feed_title,
        runtime=total_runtime,
        authors=authors,
        chapters=chapters,
        codec="mp3",
    )


class LoyalBooks(AudioBookSource):

    def _entries(self):
        """``(url, title)`` of every book in the sitemap; many have no title there."""
        resp = self._get(_SITEMAP)
        text = resp.text if resp is not None else ""
        if "<urlset" not in text:
            raise ScrappingError(f"{_SITEMAP} did not give a sitemap")
        for entry in text.split("<url>")[1:]:
            url = re.search(r"<loc>(.*?)</loc>", entry)
            if url and "/book/" in url.group(1):
                title = re.search(r"<image:title>(.*?)</image:title>", entry)
                yield html.unescape(url.group(1)), html.unescape(title.group(1)) if title else ""

    def _books(self, urls):
        """The books of the feeds at *urls*, in their order. Up to
        :data:`_PARALLEL` feeds are read at a time, ahead of the caller."""
        pool = ThreadPoolExecutor(_PARALLEL)
        pending, seen = deque(), set()
        try:
            for url in urls:
                if url in seen:
                    continue
                seen.add(url)
                pending.append(pool.submit(lambda feed: list(from_rss(feed, self)), url + "/feed"))
                if len(pending) == _PARALLEL:
                    for b in pending.popleft().result():
                        yield self._tag(b)
            while pending:
                for b in pending.popleft().result():
                    yield self._tag(b)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def search(self, query):
        """The site has no search of its own, so the sitemap is matched by words
        and only the feeds of the hits are read. When no book is a hit, the feeds
        of the books whose address is a short form of the query are read, and
        their own title decides."""
        found, short = False, []
        entries = self._entries()

        def hits():
            nonlocal found
            for url, title in entries:
                address = unquote(url.split("/")[-1]).replace("-", " ")
                if _is_hit(query, address, title):
                    found = True
                    yield url
                elif _is_short_for(address, query):
                    short.append(url)

        yield from self._books(hits())
        if not found:
            for b in self._books(short):
                if _matches(query, " ".join([b.title] + [f"{a.first_name} {a.last_name}" for a in b.authors])):
                    yield b

    def search_by_narrator(self, query):
        return iter([])  # narrator info unavailable in RSS

    def search_by_title(self, query):
        return self.search(query)

    def search_by_author(self, query):
        return self.search(query)

    def search_by_tag(self, query):
        def urls():
            for genre in _GENRE_PATHS:
                if fuzzy_match(query, genre.replace("_", " ")):
                    yield from self._linked(f"{_BASE}/genre/{genre}")

        yield from self._books(urls())

    def _linked(self, page):
        """The book addresses that *page* links to."""
        resp = self._get(page)
        soup = BeautifulSoup(resp.text, "html.parser") if resp is not None else None
        links = [str(a["href"]) for a in soup.find_all("a", href=True) if "/book/" in str(a["href"])] if soup else []
        if not links:
            raise ScrappingError(f"no books found at {page}")
        for href in links:
            yield href if href.startswith("http") else _BASE + href

    def iterate_popular(self):
        yield from self._books(self._linked(_BASE))

    def iterate_all(self):
        yield from self._books(url for url, _ in self._entries())


if __name__ == "__main__":

    for book in LoyalBooks().search_by_author("lovecraft"):
        print(book)

