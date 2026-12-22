"""Search for the sources that run on WordPress.

The site answers ``?s=`` with the posts that match, so a search reads those
book pages only, not the whole catalogue.
"""
from typing import Iterable, Optional

from bs4 import BeautifulSoup

from audiobooker.base import AudioBook
from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource
from audiobooker.utils import fuzzy_match


class WordPressSource(AudioBookSource):
    base_url = ""
    #: authors the site gives to its books; their names are not in the post titles
    site_authors = ()

    def read_book(self, url: str) -> Optional[AudioBook]:
        raise NotImplementedError

    def _posts(self, query: str):
        """``(url, title)`` of every post the site lists for ``query``."""
        url, params = self.base_url + "/", {"s": query}
        while url:
            try:
                resp = self.session.get(url, params=params, timeout=30)
                resp.raise_for_status()
            except Exception as exc:
                raise ScrappingError(f"search failed at {url}: {exc}") from exc
            soup = BeautifulSoup(resp.text, "html.parser")
            for article in soup.find_all("article"):
                link = article.select_one("h2 a[href], h4 a[href]")
                if link:
                    yield link["href"], link.get_text(strip=True).replace("\xa0", " ")
            following = soup.select_one("a.next")
            url, params = following["href"] if following else None, None

    def _hits(self, query: str, listed=None) -> Iterable[AudioBook]:
        """The books of the posts for ``query`` whose title passes ``listed``."""
        if not query.strip():
            return
        for url, title in self._posts(query):
            if listed and not listed(title):
                continue
            try:
                book = self.read_book(url)
            except Exception:
                continue
            if book:
                yield self._tag(book)

    def _listed(self, query: str):
        if any(fuzzy_match(query, a) for a in self.site_authors):
            return None
        return lambda title: fuzzy_match(query, title)

    def search(self, query) -> Iterable[AudioBook]:
        for b in self._hits(query, self._listed(query)):
            if fuzzy_match(query, b.title) or self._by_author(query, b):
                yield b

    def search_by_title(self, query) -> Iterable[AudioBook]:
        for b in self._hits(query, lambda title: fuzzy_match(query, title)):
            if fuzzy_match(query, b.title):
                yield b

    def search_by_author(self, query) -> Iterable[AudioBook]:
        for b in self._hits(query):
            if self._by_author(query, b):
                yield b
