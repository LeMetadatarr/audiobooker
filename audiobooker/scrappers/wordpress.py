"""Search for the sources that run on WordPress.

The site answers ``?s=`` with the posts that match, so a search reads those
book pages only, not the whole catalogue. Signs in a title make ``?s=`` find
nothing, so the site gets the bare words, and then the longest ones.

``?s=`` finds no misspelled name. So after these books a search reads the rest
of the catalogue and yields the books that match it approximately.

WordPress names the kind of a page in the classes of ``<body>``. A page without
that name is not the site's answer (a bot challenge, an error page served with
status 200), and it raises :class:`ScrappingError`.
"""
import re
from typing import Iterable, Optional

from bs4 import BeautifulSoup

from audiobooker.base import AudioBook
from audiobooker.exceptions import ParseErrorException, ScrappingError
from audiobooker.scrappers import AudioBookSource, _check_end, _Failures, _book_key, _matches, _words
from audiobooker.utils import fuzzy_match

# the link to the older results: by rel, by the page number links, or by the
# block that some themes use without either
_NEXT_PAGE = "a[rel~=next], link[rel~=next], a.next, div.nav-previous a"
# body classes of the pages a listing can lead to; only the first two can hold a book
_PAGE_KINDS = {"single", "page", "home", "blog", "archive", "search"}


def _authors(book: AudioBook) -> str:
    return " ".join(f"{a.first_name} {a.last_name}" for a in book.authors)


class WordPressSource(AudioBookSource):
    base_url = ""
    #: authors the site gives to its books; their names are not in all post titles
    site_authors = ()

    def read_book(self, url: str, soup: BeautifulSoup) -> Optional[AudioBook]:
        """The book of the post page *soup*. ``None`` if the page lacks the parts
        of a post, :class:`ParseErrorException` if the post holds no book."""
        raise NotImplementedError

    def _page(self, url: str, kinds: set, params: Optional[dict] = None) -> Optional[BeautifulSoup]:
        """A page of the site whose ``<body>`` has one of the classes *kinds*,
        or ``None`` when there is no such page."""
        resp = self._get(url, params)
        if resp is None:
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        if not (soup.body and kinds & set(soup.body.get("class", []))):
            raise ScrappingError(f"{url} did not give the expected page, maybe a bot challenge")
        soup.text_read = resp.text
        return soup

    def _book(self, url: str) -> Optional[AudioBook]:
        """The book at *url*, or ``None`` when the page holds no audio."""
        soup = self._page(url, _PAGE_KINDS)
        if soup is None:
            return None
        book = self._read(url, soup)
        if book is None:
            _check_end(url, soup.text_read)
        return book

    def _read(self, url: str, soup: BeautifulSoup) -> Optional[AudioBook]:
        """The book of the page *soup*, or ``None`` when it holds no audio."""
        kinds = soup.body["class"]
        if "single" not in kinds and "page" not in kinds:
            return None
        try:
            book = self.read_book(url, soup)
        except ParseErrorException:
            return None
        except Exception as exc:
            raise ScrappingError(f"could not read the book at {url}: {exc}") from exc
        if book is None:
            if "single" in kinds:
                raise ScrappingError(f"{url} lacks the parts of a post")
            return None
        return self._tag(book) if book.streams else None

    def _books(self, urls: Iterable[str], read: Optional[dict] = None,
               failed: Optional[_Failures] = None) -> Iterable[AudioBook]:
        """The books at *urls*. *read* holds each address already asked and what
        it gave, also when that was no book. A page that fails is skipped and
        recorded in *failed*, see :class:`_Failures`."""
        read = {} if read is None else read
        own, failed = failed is None, failed or _Failures()
        seen = set()
        for url in urls:
            if url not in seen:
                seen.add(url)
                if url not in read:
                    read[url] = None
                    try:
                        read[url] = self._book(url)
                        failed.ok(read[url] is not None)
                    except ScrappingError as exc:
                        failed.skip(url, exc)
                if read[url]:
                    yield read[url]
        if own:
            failed.raise_if_any()

    def _popular(self, urls: Iterable[str]) -> Iterable[AudioBook]:
        """The books at the front page links *urls*. No book at all is a failure."""
        failed = _Failures()
        yield from self._books(urls, failed=failed)
        failed.raise_if_any()
        if not failed.found:
            raise ScrappingError(f"the front page of {self.base_url} lists no book")

    def _urls(self) -> Iterable[str]:
        """The address of every post of the site."""
        raise NotImplementedError

    def _catalogue(self, failed: _Failures) -> Iterable[AudioBook]:
        yield from self._books(self._urls(), failed=failed)

    def iterate_all(self) -> Iterable[AudioBook]:
        yield from self._books(self._urls())

    def _links(self) -> Iterable[str]:
        """The links of the front page to other pages of the site."""
        soup = self._page(self.base_url, _PAGE_KINDS)
        if soup is None:
            raise ScrappingError(f"{self.base_url} has no front page")
        for a in soup.find_all("a", href=True):
            href = str(a["href"])
            if self.base_url in href and "/feed" not in href:
                yield href
        _check_end(self.base_url, soup.text_read)

    def _posts(self, query: str, pages: dict):
        """``(url, title)`` of every post the site lists for ``query``. *pages*
        holds the results pages already asked."""
        url, params, read = self.base_url + "/", {"s": query}, set()
        while url and url not in read:
            read.add(url)
            asked = (url, params["s"] if params else None)
            if asked not in pages:
                try:
                    pages[asked] = self._page(url, {"search"}, params)
                except ScrappingError as exc:
                    pages[asked] = exc
            soup = pages[asked]
            if isinstance(soup, ScrappingError):
                raise soup
            if soup is None:
                raise ScrappingError(f"no results page at {url}")
            links = [a.select_one("h2 a[href], h4 a[href]") for a in soup.find_all("article")]
            links = [link for link in links if link]
            if not links and "search-no-results" not in soup.body["class"]:
                raise ScrappingError(f"no posts found in the results page {url}")
            for link in links:
                yield link["href"], link.get_text(strip=True).replace("\xa0", " ")
            _check_end(url, soup.text_read)
            following = soup.select_one(_NEXT_PAGE)
            url, params = following["href"] if following else None, None

    def _queries(self, query: str) -> list:
        """What to send to the site, in turn, until a post is a hit."""
        query = re.sub(r"^\s*(?:the|an?)\s+(?=\S)", "", query, flags=re.IGNORECASE)
        # the sites write initials apart, and their search skips single letters
        spaced = re.sub(r"\b[A-Z]{2,3}\b(?=[ .]+[A-Z][a-z])", lambda m: " ".join(m.group()), query)
        words = [w for w in re.findall(r"\w+", spaced) if w.casefold() != "and"]
        authors = _words(" ".join(self.site_authors))
        longest = sorted((w for w in dict.fromkeys(words) if len(w) > 1 and not set(_words(w)) <= set(authors)),
                         key=len, reverse=True)
        sent = [" ".join(words), " ".join(longest[:2]), *longest[:2]]
        return [q for q in dict.fromkeys(sent) if q]

    def _hits(self, query: str, listed, read: dict, pages: dict,
              failed: _Failures) -> Iterable[AudioBook]:
        """The books of the posts for ``query`` whose title passes ``listed``."""
        for sent in self._queries(query):
            found = False

            def urls():
                nonlocal found
                for url, title in self._posts(sent, pages):
                    if not listed or listed(title):
                        found = True
                        yield url

            yield from failed.part(f"search for {sent!r}", self._books(urls(), read, failed))
            if found:
                return

    def _listed(self, query: str):
        """The filter on post titles for a search by title."""
        authors = " ".join(self.site_authors)
        return lambda title: _matches(query, f"{title} {authors}")

    def _near_urls(self, query: str, pages: dict) -> Iterable[str]:
        """The addresses to read for an approximate match: the site lists no
        titles without its search, so all of them."""
        return self._urls()

    def _near_author(self, query: str, book: AudioBook) -> bool:
        return self._by_author(query, book)

    def _search(self, query: str, listed, exact, near) -> Iterable[AudioBook]:
        """The books of the site's hits that pass *exact*, then every other book
        that passes *near*. A part that fails raises after the books of the
        others."""
        if not _words(query):
            return
        read, pages, yielded, failed = {}, {}, set(), _Failures()
        for book in self._hits(query, listed, read, pages, failed):
            if exact(book):
                yielded.add(_book_key(book))
                yield book
        rest = self._books(self._near_urls(query, pages), read, failed)
        for book in failed.part("catalogue", rest):
            if _book_key(book) not in yielded and near(book):
                yielded.add(_book_key(book))
                yield book
        failed.raise_if_any(found=bool(yielded))

    def search(self, query) -> Iterable[AudioBook]:
        yield from self._search(
            query, self._listed(query),
            lambda b: _matches(query, f"{b.title} {_authors(b)}"),
            lambda b: (fuzzy_match(query, b.title) or self._near_author(query, b)
                       or any(fuzzy_match(query, t) for t in b.tags)))

    def search_by_title(self, query) -> Iterable[AudioBook]:
        yield from self._search(query, self._listed(query),
                                lambda b: _matches(query, b.title),
                                lambda b: fuzzy_match(query, b.title))

    def search_by_author(self, query) -> Iterable[AudioBook]:
        # a post title can leave the author out, so every post is read
        yield from self._search(query, None,
                                lambda b: _matches(query, _authors(b)),
                                lambda b: self._near_author(query, b))
