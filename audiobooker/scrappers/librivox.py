import re
from typing import Iterable

from audiobooker.base import (
    AudioBook,
    AudioBookChapter,
    AudiobookNarrator,
    BookAuthor,
)
from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource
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
    offset is past the end of the catalogue. That is an empty answer. Every
    other failure raises :class:`ScrappingError`.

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
    if resp.status_code >= 400 or "books" not in data:
        raise ScrappingError(f"LibriVox answered HTTP {resp.status_code} to {params}: {data}")
    return data


def _words(text: str) -> set:
    return set(re.findall(r"\w+", text.casefold()))


def _written_by(record: dict, words: set) -> bool:
    """True when the name of one author of ``record`` holds all of ``words``."""
    return any(words <= _words(f"{a.get('first_name', '')} {a.get('last_name', '')}")
               for a in record.get("authors") or [])


def _build_book(k: dict) -> AudioBook:
    """Convert one LibriVox API record into a single typed ``AudioBook``."""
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
                first_name=a.get("first_name", ""),
                last_name=a.get("last_name", ""),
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
        words of the query are kept.
        """
        query = query.strip()
        words = _words(query)
        if not words:
            return
        books = _api_get({"author": query}, session=self.session).get("books", [])
        last = query.split()[-1]
        if not books and last != query:
            books = [k for k in _api_get({"author": last}, session=self.session).get("books", [])
                     if _written_by(k, words)]
        for k in books:
            yield self._tag(_build_book(k))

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
        seen = set()
        for title in dict.fromkeys([_ARTICLE.sub("", query), query]):
            for pattern in (title, "^" + title):
                for k in _api_get({"title": pattern}, session=self.session).get("books", []):
                    if k["id"] not in seen:
                        seen.add(k["id"])
                        yield self._tag(_build_book(k))
            if seen:
                return
