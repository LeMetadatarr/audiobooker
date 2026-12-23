import html
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import chain
from urllib.parse import unquote

import feedparser
from bs4 import BeautifulSoup

from audiobooker.base import AudioBook, AudioBookChapter, BookAuthor
from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource, _check_end, _Failures, _matches, _wanted, _words
from audiobooker.utils import normalize_name, fuzzy_match, _wratio

_BASE = "https://www.loyalbooks.com"
_SITEMAP = _BASE + "/sitemap.xml"
_NEAR = 0.8  # the threshold of fuzzy_match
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


def _is_hit(query: str, address: str, title: str) -> bool:
    """True when the address and the title of a book have each word of *query*."""
    # an address drops articles and ``by``
    words = [w for w, _ in _wanted(query) if w not in _SMALL_WORDS]
    if words and _matches(query if len(words) == len(_wanted(query)) else " ".join(words),
                          f"{address} {title}"):
        return True
    # a long title is cut short in its address
    parts = _words(address)
    if parts and parts[-1].isdigit():
        parts.pop()
    squashed = "".join(parts)
    return len(squashed) >= 20 and "".join(_words(query)).startswith(squashed)


def _score(query: str, address: str, title: str) -> float:
    """How near *query* is to the address, the title or the author of a book."""
    name, _, author = title.partition(" By: ")
    return max(_wratio(query, text) for text in (address, name, author) if text)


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
        if b"</rss>" not in resp.content:
            raise ScrappingError(f"the feed {rss_url} is cut")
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
        """``(url, title)`` of every book in the sitemap; many have no title there.
        A cut sitemap raises after its books."""
        resp = self._get(_SITEMAP)
        text = resp.text if resp is not None else ""
        if "<urlset" not in text:
            raise ScrappingError(f"{_SITEMAP} did not give a sitemap")
        if "/book/" not in text:
            raise ScrappingError(f"the sitemap {_SITEMAP} is empty")
        for entry in text.split("<url>")[1:]:
            url = re.search(r"<loc>(.*?)</loc>", entry)
            if url and "/book/" in url.group(1):
                title = re.search(r"<image:title>(.*?)</image:title>", entry)
                yield html.unescape(url.group(1)), html.unescape(title.group(1)) if title else ""
        _check_end(_SITEMAP, text)

    def _books(self, urls, failed=None):
        """The books of the feeds at *urls*, in their order. Up to
        :data:`_PARALLEL` feeds are read at a time, ahead of the caller. A feed
        that fails is skipped and recorded in *failed*, see
        :class:`_Failures`."""
        own, failed = failed is None, failed or _Failures()
        pool = ThreadPoolExecutor(_PARALLEL)
        pending, seen = deque(), set()

        def take():
            url, feed = pending.popleft()
            try:
                books = feed.result()
                failed.ok(bool(books))
            except ScrappingError as exc:
                failed.skip(url, exc)
                return
            for b in books:
                yield self._tag(b)

        try:
            for url in urls:
                if url in seen:
                    continue
                seen.add(url)
                pending.append((url, pool.submit(lambda feed: list(from_rss(feed, self)), url + "/feed")))
                if len(pending) == _PARALLEL:
                    yield from take()
            while pending:
                yield from take()
        finally:
            # no request goes on after the search ends
            pool.shutdown(cancel_futures=True)
        if own:
            failed.raise_if_any()

    def search(self, query):
        """The site has no search of its own, so the sitemap is searched and only
        the feeds of the hits are read: first the books that have each word of
        the query, then the books whose address, title or author is near it, the
        nearest first."""
        if not _words(query):
            return
        exact, near, failed = [], [], _Failures()
        for url, title in failed.part(_SITEMAP, self._entries()):
            address = unquote(url.split("/")[-1]).replace("-", " ")
            if _is_hit(query, address, title):
                exact.append(url)
                continue
            score = _score(query, address, title)
            if score >= _NEAR:
                near.append((score, url))
        near.sort(key=lambda hit: -hit[0])
        yield from self._books(chain(exact, (url for _, url in near)), failed)
        failed.raise_if_any()

    def search_by_narrator(self, query):
        return iter([])  # narrator info unavailable in RSS

    def search_by_title(self, query):
        return self.search(query)

    def search_by_author(self, query):
        return self.search(query)

    def search_by_tag(self, query):
        failed = _Failures()

        def urls():
            for genre in _GENRE_PATHS:
                if fuzzy_match(query, genre.replace("_", " ")):
                    page = f"{_BASE}/genre/{genre}"
                    yield from failed.part(page, self._linked(page))

        yield from self._books(urls(), failed)
        failed.raise_if_any()

    def _linked(self, page):
        """The book addresses that *page* links to. A cut page raises after them."""
        resp = self._get(page)
        soup = BeautifulSoup(resp.text, "html.parser") if resp is not None else None
        links = [str(a["href"]) for a in soup.find_all("a", href=True) if "/book/" in str(a["href"])] if soup else []
        if not links:
            raise ScrappingError(f"no books found at {page}")
        for href in links:
            yield href if href.startswith("http") else _BASE + href
        _check_end(page, resp.text)

    def iterate_popular(self):
        failed = _Failures()
        yield from self._books(failed.part(_BASE, self._linked(_BASE)), failed)
        failed.raise_if_any()

    def iterate_all(self):
        failed = _Failures()
        yield from self._books((url for url, _ in failed.part(_SITEMAP, self._entries())), failed)
        failed.raise_if_any()


if __name__ == "__main__":

    for book in LoyalBooks().search_by_author("lovecraft"):
        print(book)

