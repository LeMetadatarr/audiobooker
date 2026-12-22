"""``AudioBookSource.search`` drops repeats of a book and nothing else."""
import pytest

from audiobooker.base import AudioBook
from audiobooker.scrappers import AudioBookSource


def _source(by_title, by_author):
    """Each search builds new objects, as the scrapers do."""
    class Source(AudioBookSource):
        def search_by_title(self, query):
            return (AudioBook(**fields) for fields in by_title)

        def search_by_author(self, query):
            return (AudioBook(**fields) for fields in by_author)

        def search_by_tag(self, query):
            return iter(())

    return Source()


def _books(key):
    return [{"title": "The Time Machine", **key(n)} for n in range(10)]


KEYS = {
    "source id": lambda n: {"external_ids": {"librivox_id": str(n)}},
    "streams": lambda n: {"streams": [f"http://x/{n}.mp3"]},
    "neither": lambda n: {"description": f"edition {n}"},
}


@pytest.mark.parametrize("key", KEYS.values(), ids=KEYS.keys())
def test_a_caller_that_drops_each_book_gets_all_of_them(key):
    source = _source(_books(key), [])
    for _ in range(200):
        assert sum(1 for _ in source.search("time machine")) == 10


@pytest.mark.parametrize("key", KEYS.values(), ids=KEYS.keys())
def test_a_book_found_by_title_and_by_author_comes_once(key):
    source = _source(_books(key), _books(key))
    assert len(list(source.search("time machine"))) == 10
