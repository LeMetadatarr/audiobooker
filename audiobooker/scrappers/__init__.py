import abc
from typing import Iterable, Optional

import requests

from audiobooker.base import AudioBook
from audiobooker.utils import fuzzy_match, random_user_agent


# Module-level default session preserves the historical class-level
# attribute behaviour: callers that touch ``AudioBookSource.session``
# directly (or omit the constructor argument) keep working unchanged.
_default_session = requests.Session()
_default_session.headers.update({"User-Agent": random_user_agent()})


def _book_key(book: AudioBook) -> str:
    """Identity of a search result: the source's id, else the streams, else
    every field. Never the title alone, because editions share it."""
    return repr(book.external_ids or book.streams or book)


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

    @property
    def source_name(self) -> str:
        return self.__class__.__name__

    def _tag(self, book: AudioBook) -> AudioBook:
        """Stamp the source field and return the book."""
        if not book.source:
            book.source = self.source_name
        return book

    def search(self, query) -> Iterable[AudioBook]:
        if not query.strip():
            return
        seen = set()
        for found in (self.search_by_title, self.search_by_author, self.search_by_tag):
            for b in found(query):
                # not id(b): Python gives the id of a dropped book to the next one
                key = _book_key(b)
                if key not in seen:
                    seen.add(key)
                    yield b

    def search_by_narrator(self, query) -> Iterable[AudioBook]:
        for b in self.iterate_all():
            if b.narrator:
                full = f"{b.narrator.first_name} {b.narrator.last_name}".strip()
                if fuzzy_match(query, full) or fuzzy_match(query, b.narrator.last_name):
                    yield self._tag(b)

    def _by_author(self, query, book: AudioBook) -> bool:
        # the last word of the query, typically the surname, must match
        last = query.split()[-1]
        for a in book.authors:
            full = f"{a.first_name} {a.last_name}".strip()
            if fuzzy_match(last, a.last_name) and (fuzzy_match(query, full) or fuzzy_match(query, a.last_name)):
                return True
        return False

    def search_by_author(self, query) -> Iterable[AudioBook]:
        for b in self.iterate_all():
            if self._by_author(query, b):
                yield self._tag(b)

    def search_by_title(self, query) -> Iterable[AudioBook]:
        for b in self.iterate_all():
            if fuzzy_match(query, b.title):
                yield self._tag(b)

    def search_by_tag(self, query) -> Iterable[AudioBook]:
        for b in self.iterate_all():
            if any(fuzzy_match(query, t) for t in b.tags):
                yield self._tag(b)

    @abc.abstractmethod
    def iterate_all(self) -> Iterable[AudioBook]:
        pass

    def iterate_popular(self) -> Iterable[AudioBook]:
        return self.iterate_all()

    def iterate_by_author(self, author) -> Iterable[AudioBook]:
        for b in self.iterate_all():
            for a in b.authors:
                if fuzzy_match(author, a.last_name):
                    yield self._tag(b)
                    break

    def iterate_by_tag(self, tag) -> Iterable[AudioBook]:
        for b in self.iterate_all():
            if tag in b.tags:
                yield self._tag(b)
