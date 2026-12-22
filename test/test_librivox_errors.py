"""A LibriVox failure raises; only the recorded "not found" answer is empty.

``end_of_catalogue.json`` is the live body of HTTP 404 for an offset past the end.
"""
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from audiobooker.base import AudioBook
from audiobooker.exceptions import ScrappingError
from audiobooker.index import BookIndex
from audiobooker.scrappers.librivox import Librivox

END = json.loads((Path(__file__).parent / "fixtures" / "librivox" / "end_of_catalogue.json").read_text())
BOOK = {"id": "1", "title": "Dracula", "url_rss": "https://librivox.org/rss/1", "authors": [], "sections": []}


def _resp(status, body):
    resp = MagicMock(status_code=status)
    if isinstance(body, str):
        resp.json.side_effect = lambda: json.loads(body)
    else:
        resp.json.return_value = body
    return resp


def _source(*answers):
    """A source whose API answers are ``answers`` in turn; an exception is raised."""
    queue = list(answers)

    def get(url, params=None, timeout=None):
        if params is None:  # the RSS feed of one book
            raise OSError("offline")
        answer = queue.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    session = MagicMock()
    session.get.side_effect = get
    return Librivox(session=session)


FAILURES = {
    "timeout": requests.Timeout("timed out"),
    "connection": requests.ConnectionError("refused"),
    "http 500": _resp(500, {"books": []}),
    "http 429": _resp(429, END),
    "html": _resp(200, "<html>busy</html>"),
    "broken json": _resp(200, '{"books": [{"id"'),
    "other 404": _resp(404, {"error": "no such endpoint"}),
    "200 without books": _resp(200, {"error": "database down"}),
    "200 with no book": _resp(200, {"books": []}),
    "200 with null books": _resp(200, {"books": None}),
    "200 with a dict of books": _resp(200, {"books": {"0": BOOK}}),
    "null": _resp(200, "null"),
    "a list": _resp(200, [BOOK]),
}


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES.keys())
def test_a_failed_page_raises_after_the_books_before_it(failure):
    books = _source(_resp(200, {"books": [BOOK]}), failure).iterate_all()
    assert next(books).title == "Dracula"
    with pytest.raises(ScrappingError) as error:
        next(books)
    if isinstance(failure, Exception):
        assert error.value.__cause__ is failure


@pytest.mark.parametrize("method", ["search_by_title", "search_by_author"])
def test_a_failed_search_raises(method):
    with pytest.raises(ScrappingError):
        list(getattr(_source(requests.Timeout()), method)("x"))


@pytest.mark.parametrize("fault", [{"totaltimesecs": "n/a"}, {"copyright_year": "MDCCC"}, {"authors": ["Stoker"]},
                                   {"sections": [{"playtime": "1:xx"}]}])
def test_a_malformed_book_raises_and_names_its_id(fault):
    answer = _resp(200, {"books": [BOOK, {**BOOK, "id": "4711", **fault}]})
    books = _source(answer).iterate_all()
    assert next(books).title == "Dracula"
    with pytest.raises(ScrappingError, match="4711"):
        next(books)
    for method in ("search_by_title", "search_by_author"):
        with pytest.raises(ScrappingError, match="4711"):
            list(getattr(_source(answer), method)("x"))


def test_a_record_that_is_no_book_raises():
    with pytest.raises(ScrappingError):
        list(_source(_resp(200, {"books": [None]})).iterate_all())


def test_the_not_found_answer_ends_the_catalogue():
    books = _source(_resp(200, {"books": [BOOK]}), _resp(404, END)).iterate_all()
    assert [b.title for b in books] == ["Dracula"]


def test_the_not_found_answer_is_an_empty_search():
    assert list(_source(_resp(404, END)).search_by_author("x")) == []


@pytest.mark.parametrize("method", ["build", "update"])
def test_a_failed_listing_keeps_the_index_as_it_was(tmp_path, method):
    index = BookIndex(tmp_path / "index.db")
    index.build(sources=[_source(_resp(200, {"books": [BOOK]}), _resp(404, END))], progress=False)
    new = dict(BOOK, id="2", title="Carmilla")
    with pytest.raises(ScrappingError):
        getattr(index, method)(sources=[_source(_resp(200, {"books": [new]}), requests.Timeout())], progress=False)
    index._con.commit()
    assert [b.title for b in index.iterate_all()] == ["Dracula"]


class _Other:
    """A second source with six books that match the same query."""

    def iterate_all(self):
        for n in range(6):
            yield AudioBook(title=f"Dracula, part {n}", source="_Other")


@pytest.mark.parametrize("error", [requests.Timeout(), KeyboardInterrupt()], ids=["timeout", "ctrl-c"])
def test_a_failed_build_keeps_the_books_in_the_search(tmp_path, error):
    index = BookIndex(tmp_path / "index.db")
    two = [BOOK, dict(BOOK, id="2", title="Dracula's Guest")]
    index.build(sources=[_Other(), _source(_resp(200, {"books": two}), _resp(404, END))], progress=False)
    before = sorted(b.title for b in index.search_by_title("Dracula"))
    assert len(before) == 8
    with pytest.raises((ScrappingError, KeyboardInterrupt)):
        index.build(sources=[_source(_resp(200, {"books": [BOOK]}), error)], progress=False)
    assert sorted(b.title for b in index.search_by_title("Dracula")) == before
    index._con.close()
    again = BookIndex(tmp_path / "index.db")
    assert sorted(b.title for b in again.search_by_title("Dracula")) == before
