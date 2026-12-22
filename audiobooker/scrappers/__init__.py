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
        for b in self.search_by_title(query):
            if id(b) not in seen:
                seen.add(id(b))
                yield b
        for b in self.search_by_author(query):
            if id(b) not in seen:
                seen.add(id(b))
                yield b
        for b in self.search_by_tag(query):
            if id(b) not in seen:
                seen.add(id(b))
                yield b

    def search_by_narrator(self, query) -> Iterable[AudioBook]:
        for b in self.iterate_all():
            if b.narrator:
                full = f"{b.narrator.first_name} {b.narrator.last_name}".strip()
                if fuzzy_match(query, full) or fuzzy_match(query, b.narrator.last_name):
                    yield self._tag(b)

    def search_by_author(self, query) -> Iterable[AudioBook]:
        q_words = query.split()
        q_last = q_words[-1]  # last token of the query is typically the surname
        for b in self.iterate_all():
            for a in b.authors:
                full = f"{a.first_name} {a.last_name}".strip()
                # Always require the last token of the query to match the candidate last name
                if not fuzzy_match(q_last, a.last_name):
                    continue
                if fuzzy_match(query, full) or fuzzy_match(query, a.last_name):
                    yield self._tag(b)
                    break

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
