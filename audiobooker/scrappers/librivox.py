import re
import unicodedata
from itertools import groupby
from typing import Iterable, List

from audiobooker.base import (
    AudioBook,
    AudioBookChapter,
    AudiobookNarrator,
    BookAuthor,
)
from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource, _Failures
from audiobooker.utils import normalize_name

_API = "https://librivox.org/api/feed/audiobooks"
_NOTHING_FOUND = {"error": "Audiobooks could not be found"}
_ARTICLE = re.compile(r"^(?:the|a|an)\s+(?=\S)", re.IGNORECASE)


def _parse_playtime(playtime: str) -> int:
    if not playtime:
        return 0
    parts = [int(p) for p in playtime.split(":")]
    if len(parts) == 1:
        return parts[0]
    elif len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def _api_get(params: dict, session=None) -> dict:
    """Query the LibriVox API.

    LibriVox answers 404 with an error body when nothing matches and when the
    offset is past the end of the catalogue. That is an empty answer. Any other
    answer without a list of books raises :class:`ScrappingError`, because an
    empty one reads as the end of the catalogue.

    ``session`` may be any ``requests.Session``-compatible object; when
    ``None``, the class-level default on :class:`AudioBookSource` is used.
    """
    sess = session if session is not None else AudioBookSource.session
    try:
        resp = sess.get(
            _API,
            params={"extended": 1, "format": "json", "limit": 50, **params},
            timeout=30,
        )
        data = resp.json()
    except Exception as exc:
        raise ScrappingError(f"LibriVox did not answer {params}: {exc}") from exc
    if resp.status_code == 404 and data == _NOTHING_FOUND:
        return {}
    books = data.get("books") if isinstance(data, dict) else None
    if resp.status_code >= 400 or not isinstance(books, list) or not books:
        raise ScrappingError(
            f"LibriVox answered HTTP {resp.status_code} to {params}: {str(data)[:200]}")
    return data


def _words(text: str) -> List[str]:
    """The words of ``text`` in lower case, without accents."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.findall(r"\w+", text.casefold())


def _join_initials(words: List[str]) -> List[str]:
    """``["h", "g", "wells"]`` gives ``["hg", "wells"]``."""
    joined: List[str] = []
    for initials, run in groupby(words, key=lambda w: len(w) == 1):
        joined += ["".join(run)] if initials else run
    return joined


def _written_by(book: AudioBook, words: List[str]) -> bool:
    """True when the name of one author of ``book`` holds all of ``words``."""
    for author in book.authors:
        name = _words(f"{author.first_name} {author.last_name}")
        known = {*name, *_join_initials(name)}
        if known.issuperset(words) or known.issuperset(_join_initials(words)):
            return True
    return False


def _build_book(k: dict) -> AudioBook:
    """Convert one LibriVox API record, or raise :class:`ScrappingError`."""
    try:
        return _parse_book(k)
    except Exception as exc:
        ident = k.get("id") if isinstance(k, dict) else None
        raise ScrappingError(f"LibriVox book {ident} is malformed: {exc!r}") from exc


def _parse_book(k: dict) -> AudioBook:
    chapters: list = []
    narrators: list = []
    seen_readers: set = set()
    offset = 0.0

    for s in k.get("sections", []):
        playtime = _parse_playtime(s.get("playtime", "0"))
        chapters.append(
            AudioBookChapter(
                title=s.get("title", ""),
                offset=offset,
                runtime=float(playtime),
                stream=s.get("listen_url", ""),
            )
        )
        offset += playtime
        for r in s.get("readers", []) or []:
            display = r.get("display_name", "")
            if not display or display in seen_readers:
                continue
            seen_readers.add(display)
            f, l = normalize_name(display)
            narrators.append(AudiobookNarrator(first_name=f, last_name=l))

    # Total runtime: prefer the API-supplied figure, fall back to summed sections.
    total_secs = int(k.get("totaltimesecs") or 0) or int(offset)

    # Streams: book-level list is every section URL in order.
    streams = [c.stream for c in chapters if c.stream]

    external_ids: dict = {}
    if k.get("id"):
        external_ids["librivox_id"] = str(k["id"])

    genres = [g["name"] for g in k.get("genres") or []]

    book = AudioBook(
        streams=streams,
        narrators=narrators,
        tags=genres,
        genres=list(genres),
        authors=[
            BookAuthor(
                first_name=a.get("first_name") or "",
                last_name=a.get("last_name") or "",
            )
            for a in k.get("authors") or []
        ],
        title=k.get("title", ""),
        description=k.get("description", ""),
        year=int(k.get("copyright_year") or 0),
        runtime=total_secs,
        language=k.get("language", ""),
        chapters=chapters,
        codec="mp3",  # LibriVox publishes 64/128 kbps MP3 by policy
        bitrate="",
        external_ids=external_ids,
    )
    return book


class Librivox(AudioBookSource):

    def _ask(self, params: dict) -> List[AudioBook]:
        records = _api_get(params, session=self.session).get("books", [])
        return [self._tag(_build_book(k)) for k in records]

    def _ask_later(self, params: dict) -> Iterable[AudioBook]:
        """:meth:`_ask` as an iterator, which sends nothing before it is read."""
        yield from self._ask(params)

    def iterate_all(self, offset=0, max_offset=100000) -> Iterable[AudioBook]:
        # Iterative, not recursive: max_offset=100000 at a page size of 50
        # is 2000 pages, which would blow Python's default recursion limit
        # (1000) if each page were fetched via a recursive ``yield from``.
        while True:
            data = _api_get({"offset": offset}, session=self.session)
            books = data.get("books", [])
            for k in books:
                yield self._tag(_build_book(k))
            offset += 50
            if offset > max_offset or not books:
                break

    def search_by_author(self, query) -> Iterable[AudioBook]:
        """Books of an author.

        ``author=`` matches a last name. When the full query finds no author,
        its last word is asked for, and the books whose author has all the
        words of the query are kept. Accents and the dots and spaces between
        initials make no difference.
        """
        query = query.strip()
        words = _words(query)
        if not words:
            return
        failed = _Failures()
        books = list(failed.part(f"author {query!r}", self._ask_later({"author": query})))
        last = query.split()[-1]
        if not books and last != query:
            books = [b for b in failed.part(f"author {last!r}", self._ask_later({"author": last}))
                     if _written_by(b, words)]
        yield from books
        failed.raise_if_any()

    def search_by_narrator(self, query) -> Iterable[AudioBook]:
        """No books: the API ignores ``reader=``."""
        return iter(())

    def search_by_tag(self, query) -> Iterable[AudioBook]:
        """No books: the API ignores ``tag=``."""
        return iter(())

    def search_by_title(self, query) -> Iterable[AudioBook]:
        """Books with this title, then books whose title starts with it.

        The API ignores ``search=``. ``title=X`` matches a whole title and
        ``title=^X`` the start of one. LibriVox titles carry no leading
        English article, so it is dropped; the query as written is tried when
        that finds nothing.
        """
        query = query.strip().replace("\u2019", "'")
        if not query:
            return
        seen, failed = set(), _Failures()
        for title in dict.fromkeys([_ARTICLE.sub("", query), query]):
            for pattern in (title, "^" + title):
                for book in failed.part(f"title {pattern!r}", self._ask_later({"title": pattern})):
                    ident = book.external_ids.get("librivox_id")
                    if ident is None or ident not in seen:
                        seen.add(ident)
                        yield book
            if seen:
                break
        failed.raise_if_any()
