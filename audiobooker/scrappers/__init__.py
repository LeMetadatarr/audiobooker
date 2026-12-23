import abc
import contextlib
import contextvars
import html
import logging
import re
import unicodedata
from typing import Iterable, Optional

import requests

from audiobooker.base import AudioBook
from audiobooker.exceptions import ScrappingError
from audiobooker.utils import fuzzy_match, random_user_agent


LOG = logging.getLogger(__name__)

# Module-level default session preserves the historical class-level
# attribute behaviour: callers that touch ``AudioBookSource.session``
# directly (or omit the constructor argument) keep working unchanged.
_default_session = requests.Session()
_default_session.headers.update({"User-Agent": random_user_agent()})


def _book_key(book: AudioBook) -> str:
    """Identity of a search result: the source's id, else the streams, else
    every field. Never the title alone, because editions share it."""
    return repr(book.external_ids or book.streams or book)


_ARTICLES = {"a", "an", "the"}


def _tokens(text: str) -> list:
    """``(word, is_initials)`` for the words of *text* in one form: without
    case, accents or apostrophes, and ``&`` as ``and``. Single letters make one
    word when each has a dot or a surname follows them, so that ``J. R. R.``,
    ``J.R.R.`` and ``JRR`` are equal and ``Malcolm X: A Life`` keeps its
    ``x`` and ``a``."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    text = re.sub(r"['’‘`]", "", text.casefold().replace("&", " and "))
    found = list(re.finditer(r"[^\W_]+", text))
    letter = [len(m.group()) == 1 and m.group().isalpha() for m in found]
    # nothing but spaces and dots between a word and the next one
    near = [bool(re.fullmatch(r"[\s.]*", text[a.end():b.start()])) for a, b in zip(found, found[1:])] + [False]
    tokens, i = [], 0
    while i < len(found):
        if not letter[i]:
            tokens.append((found[i].group(), False))
            i += 1
            continue
        end = i + 1
        while end < len(found) and letter[end] and near[end - 1]:
            end += 1
        run = found[i:end]
        dotted = all(text[m.end():m.end() + 1] == "." for m in run)
        if dotted or (near[end - 1] and end < len(found)):
            tokens.append(("".join(m.group() for m in run), True))
        else:
            tokens += [(m.group(), True) for m in run]
        i = end
    return tokens


def _words(text: str) -> list:
    return [word for word, _ in _tokens(text)]


def _wanted(query: str) -> list:
    """The tokens of *query* that a text must have: all but a leading article
    and ``and``, which a title can leave out."""
    tokens = _tokens(query)
    if len(tokens) > 1 and tokens[0][0] in _ARTICLES:
        tokens = tokens[1:]
    return [t for t in tokens if t[0] != "and"] or tokens


def _matches(query: str, text: str) -> bool:
    """True when each word of *query* is a word of *text*. A word of four or more
    letters also matches the start of a longer word: ``king``, ``Kingdom``.
    Initials also match first names when the next word follows them there."""
    words = _words(text)
    wanted = _wanted(query)

    def has(n: int) -> bool:
        q, initials = wanted[n]
        if any(w == q or (len(q) > 3 and w.startswith(q)) for w in words):
            return True
        if not initials or n + 1 == len(wanted):
            return False
        surname = wanted[n + 1][0]
        return any(words[i + len(q)].startswith(surname) and all(map(str.startswith, words[i:], q))
                   for i in range(len(words) - len(q)))

    return bool(wanted) and all(has(n) for n in range(len(wanted)))


def _check_end(url: str, text: str):
    """Raise when the page or the sitemap *text* is cut before its end."""
    if not re.search(r"</(?:html|urlset|sitemapindex)>|<(?:urlset|sitemapindex)[^>]*/>", text, re.IGNORECASE):
        raise ScrappingError(f"the answer from {url} is cut")


class _GaveUp(ScrappingError):
    """Too many parts failed in a row to go on."""


_SKIPPED: contextvars.ContextVar = contextvars.ContextVar("audiobooker_skipped", default=None)


@contextlib.contextmanager
def skipped_pages():
    """The addresses of the book pages that a listing skips inside the block.

    Read the whole listing of one source inside the block. When it ends without
    an error and the list is empty, no request of it failed. A thread sees the
    block only with a copy of the context, as ``asyncio.to_thread`` makes it.
    """
    outer = _SKIPPED.get()
    pages: list = []
    token = _SKIPPED.set(pages)
    try:
        yield pages
    finally:
        _SKIPPED.reset(token)
        if outer is not None:
            outer.extend(pages)


class _NoHit(ScrappingError):
    """Book pages were skipped, and nothing that was asked for came out."""


class _Failures:
    """What failed in a listing. The rest still gives its books. A part that
    failed makes :meth:`raise_if_any` raise. One book page is skipped with a
    warning, and raises only when the listing or the search gave no book."""

    #: parts that fail one after the other before the listing stops
    LIMIT = 10

    def __init__(self):
        self.errors, self.skipped, self.row, self.found = [], [], 0, False
        self.read = 0  # book pages that answered

    def ok(self, found: bool = False):
        """A book page answered; *found* when it held a book."""
        self.row, self.read = 0, self.read + 1
        self.found = self.found or found

    def skip(self, url: str, exc: ScrappingError):
        """Skip the book page at *url*."""
        LOG.warning("book page skipped: %s: %s", url, exc)
        self.skipped.append((url, exc))
        if _SKIPPED.get() is not None:
            _SKIPPED.get().append(url)
        self._count()

    def add(self, name: str, exc: ScrappingError):
        if all(exc is not old for _, old in self.errors):
            self.errors.append((name, exc))
        self._count()

    def _count(self):
        self.row += 1
        if self.row >= self.LIMIT:
            self.raise_if_any(_GaveUp)

    def part(self, name: str, books: Iterable) -> Iterable:
        """Yield *books*; record their failure instead of raising it."""
        before = len(self.errors) + len(self.skipped)
        try:
            yield from books
            if len(self.errors) + len(self.skipped) == before:
                self.row = 0
        except (_GaveUp, _NoHit):
            raise
        except ScrappingError as exc:
            self.add(name, exc)

    def raise_if_any(self, error=ScrappingError, found=None):
        """*found* says whether a search gave a hit; a listing gives each book
        that it reads."""
        found = self.found if found is None else found
        if error is ScrappingError and found and not self.errors:
            if self.skipped:
                LOG.warning("%d of %d book pages failed and were skipped: %s",
                            len(self.skipped), self.read + len(self.skipped),
                            ", ".join(url for url, _ in self.skipped))
            return
        failed = self.errors + self.skipped
        if failed:
            named = "; ".join(f"{name}: {exc}" for name, exc in failed[:3])
            if error is ScrappingError and not self.errors:
                error = _NoHit
            raise error(f"incomplete, {len(failed)} part(s) failed: {named}") from failed[0][1]


class AudioBookSource:
    # Class-level default for backward compatibility — code that reads
    # ``AudioBookSource.session`` directly continues to work.
    session: requests.Session = _default_session

    def __init__(self, session: Optional[requests.Session] = None):
        """Optionally inject a custom HTTP session per instance.

        Pass any ``requests.Session``-compatible object (e.g. a
        ``curl_cffi.requests.Session`` from the ``[stealth]`` extra).
        When ``None``, the class-level default session is used.
        """
        if session is not None:
            self.session = session

    def _get(self, url: str, params: Optional[dict] = None):
        """The answer to ``GET url``, or ``None`` when there is no such page.
        Any other failure raises :class:`ScrappingError`."""
        try:
            resp = self.session.get(url, params=params, timeout=30)
            if resp.status_code in (404, 410):
                return None
            resp.raise_for_status()
        except Exception as exc:
            raise ScrappingError(f"no answer from {url}: {exc}") from exc
        return resp

    def _sitemap_urls(self, url: str, in_index: bool = False) -> Iterable[str]:
        """The page URLs of a sitemap or of a sitemap index. A sitemap of the
        index that fails raises after the URLs of the others, and a cut sitemap
        after its own. Only a sitemap in an index can be empty."""
        resp = self._get(url)
        text = resp.text if resp is not None else ""
        if "<urlset" not in text and "<sitemapindex" not in text:
            raise ScrappingError(f"{url} did not give a sitemap")
        locs = re.findall(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", text)
        if not locs and not in_index:
            raise ScrappingError(f"the sitemap {url} is empty")
        failed = _Failures()
        for loc in locs:
            loc = html.unescape(loc)
            if "<sitemapindex" in text:
                yield from failed.part(loc, self._sitemap_urls(loc, in_index=True))
            else:
                yield loc
        failed.raise_if_any()
        _check_end(url, text)

    @property
    def source_name(self) -> str:
        return self.__class__.__name__

    @property
    def instance_name(self) -> str:
        """The name in a warning or error about this one source."""
        return self.source_name

    def _tag(self, book: AudioBook) -> AudioBook:
        """Stamp the source field and return the book."""
        if not book.source:
            book.source = self.source_name
        return book

    def search(self, query) -> Iterable[AudioBook]:
        """The title, author and tag hits. When one of the three fails, the
        others are still given, and then :class:`ScrappingError` is raised."""
        if not query.strip():
            return
        seen, failed, no_hit = set(), _Failures(), None
        for found in (self.search_by_title, self.search_by_author, self.search_by_tag):
            try:
                for b in failed.part(found.__name__, found(query)):
                    # not id(b): Python gives the id of a dropped book to the next one
                    key = _book_key(b)
                    if key not in seen:
                        seen.add(key)
                        yield b
            except _NoHit as exc:  # another of the three can have a hit
                no_hit = exc
        failed.raise_if_any()
        if no_hit and not seen:
            raise no_hit

    def _catalogue(self, failed: _Failures) -> Iterable[AudioBook]:
        """Every book, with the skipped pages recorded in *failed*."""
        yield from self.iterate_all()  # which records nothing here

    def _filtered(self, match) -> Iterable[AudioBook]:
        """The books of the catalogue that pass *match*."""
        failed, hit = _Failures(), False
        for b in self._catalogue(failed):
            if match(b):
                hit = True
                yield self._tag(b)
        failed.raise_if_any(found=hit)

    def search_by_narrator(self, query) -> Iterable[AudioBook]:
        def match(b):
            if not b.narrator:
                return False
            full = f"{b.narrator.first_name} {b.narrator.last_name}".strip()
            return fuzzy_match(query, full) or fuzzy_match(query, b.narrator.last_name)

        yield from self._filtered(match)

    def _by_author(self, query, book: AudioBook) -> bool:
        # the last word of the query, typically the surname, must match
        last = query.split()[-1]
        for a in book.authors:
            full = f"{a.first_name} {a.last_name}".strip()
            if fuzzy_match(last, a.last_name) and (fuzzy_match(query, full) or fuzzy_match(query, a.last_name)):
                return True
        return False

    def search_by_author(self, query) -> Iterable[AudioBook]:
        yield from self._filtered(lambda b: self._by_author(query, b))

    def search_by_title(self, query) -> Iterable[AudioBook]:
        yield from self._filtered(lambda b: fuzzy_match(query, b.title))

    def search_by_tag(self, query) -> Iterable[AudioBook]:
        yield from self._filtered(lambda b: any(fuzzy_match(query, t) for t in b.tags))

    @abc.abstractmethod
    def iterate_all(self) -> Iterable[AudioBook]:
        pass

    def iterate_popular(self) -> Iterable[AudioBook]:
        return self.iterate_all()

    def iterate_by_author(self, author) -> Iterable[AudioBook]:
        yield from self._filtered(lambda b: any(fuzzy_match(author, a.last_name) for a in b.authors))

    def iterate_by_tag(self, tag) -> Iterable[AudioBook]:
        yield from self._filtered(lambda b: tag in b.tags)
