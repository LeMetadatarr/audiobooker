"""LibriVox title search, on answers recorded from the live API.

``fixtures/librivox`` holds the JSON of ``title=^...`` requests. The API ignores
``search=`` and answers it with the start of the catalogue, and it answers 404
when nothing matches.
"""
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from audiobooker.scrappers.librivox import Librivox

FIXTURES = Path(__file__).parent / "fixtures" / "librivox"


def _answer(name, status=200):
    resp = MagicMock(status_code=status)
    resp.json.return_value = json.loads((FIXTURES / f"{name}.json").read_text())
    return resp


RECORDED = {
    "^Adventures of Sherlock Holmes": "adventures_of_sherlock_holmes",
    "^Alice's Adventures": "alices_adventures",
    "^Prejudice": "prejudice",
}


def _source(recorded=RECORDED):
    def get(url, params=None, timeout=None):
        if params is None:  # the RSS feed of one book
            raise OSError("offline")
        if "title" not in params:  # an ignored filter: the listing comes back
            return _answer("prejudice")
        if params["title"] in recorded:
            return _answer(recorded[params["title"]])
        return _answer("not_found", 404)

    session = MagicMock()
    session.get.side_effect = get
    return Librivox(session=session)


def _titles(query, **kwargs):
    return [b.title for b in _source(**kwargs).search_by_title(query)]


def _asked(source):
    return [c.kwargs["params"]["title"] for c in source.session.get.call_args_list if c.kwargs.get("params")]


@pytest.mark.parametrize("query", ["Adventures of Sherlock Holmes", "The Adventures of Sherlock Holmes",
                                   "  the Adventures of Sherlock Holmes "])
def test_a_title_is_found_with_or_without_its_article(query):
    titles = _titles(query)
    assert titles[0] == "Adventures of Sherlock Holmes"
    assert len(titles) == 7


def test_a_curly_apostrophe_is_the_straight_one():
    assert _titles("Alice\u2019s Adventures")[0] == "Alice's Adventures in Wonderland"


def test_only_the_start_of_a_title_matches():
    assert _titles("Prejudice") == ["Prejudices, First Series", "Prejudices, Second Series"]


@pytest.mark.parametrize("query", ["Les Mis\u00e9rables", "", "   "])
def test_no_match_gives_no_books(query):
    assert _titles(query) == []


def test_a_title_that_keeps_its_article_is_asked_for_as_written():
    source = _source(recorded={"^A Prejudice": "prejudice"})
    assert len(list(source.search_by_title("A Prejudice"))) == 2
    assert _asked(source) == ["Prejudice", "^Prejudice", "A Prejudice", "^A Prejudice"]


def test_the_exact_title_comes_first_and_once():
    # "title=" without "^" matches the whole title; 4135 is second in the recorded prefix answer
    listing = json.loads((FIXTURES / "adventures_of_sherlock_holmes.json").read_text())["books"]
    answers = {"Adventures of Sherlock Holmes (version 2)": [listing[1]],
               "^Adventures of Sherlock Holmes (version 2)": listing}

    def get(url, params=None, timeout=None):
        if params is None:
            raise OSError("offline")
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"books": answers[params["title"]]}
        return resp

    session = MagicMock()
    session.get.side_effect = get
    books = list(Librivox(session=session).search_by_title("Adventures of Sherlock Holmes (version 2)"))
    assert books[0].external_ids["librivox_id"] == "4135"
    assert len(books) == 7
