"""``Librivox.search`` gives matches only, on a stand-in for the API.

The stand-in matches as the live API does: ``title=X`` a whole title, ``title=^X``
the start of one, ``author=X`` a last name. It ignores every other filter and
then answers with the whole catalogue.
"""
from unittest.mock import MagicMock

import pytest

from audiobooker.scrappers.librivox import Librivox

API = "https://librivox.org/api/feed/audiobooks"


def _record(ident, title, first, last):
    return {"id": ident, "title": title, "url_rss": f"https://librivox.org/rss/{ident}",
            "authors": [{"first_name": first, "last_name": last}],
            "sections": [{"title": f"Chapter {n}", "playtime": "60", "listen_url": f"https://archive.org/{ident}_{n}.mp3"}
                         for n in (1, 2)]}


CATALOGUE = [_record("1", "Dracula", "Bram", "Stoker"), _record("2", "Emma", "Jane", "Austen"),
             _record("3", "Northanger Abbey", "Jane", "Austen"), _record("4", "Poems", "John", "Smith"),
             _record("5", "Sermons", "Adam", "Smith"), _record("6", "Time Machine", "H. G.", "Wells"),
             _record("7", "Villette", "Charlotte", "Bront\u00eb"), _record("8", "Agnes Grey", "Anne", "Bront\u00eb"),
             _record("9", "Crime", "Carolyn", "Wells")]


def _fold(name):
    """``author=bronte`` gives the books of Bront\u00eb on the live API."""
    return name.lower().replace("\u00eb", "e")


def _source():
    def get(url, params=None, timeout=None):
        assert url == API, f"unexpected request: {url}"
        title, author = params.get("title"), params.get("author")
        books = CATALOGUE
        if title is not None:
            if title.startswith("^"):
                books = [b for b in books if b["title"].lower().startswith(title[1:].lower())]
            else:
                books = [b for b in books if b["title"].lower() == title.lower()]
        if author is not None:
            books = [b for b in books if _fold(b["authors"][0]["last_name"]) == _fold(author)]
        resp = MagicMock(status_code=200 if books else 404)
        resp.json.return_value = {"books": books} if books else {"error": "Audiobooks could not be found"}
        return resp

    session = MagicMock()
    session.get.side_effect = get
    return Librivox(session=session)


def _ids(books):
    return sorted({b.external_ids["librivox_id"] for b in books})


@pytest.mark.parametrize("query, ids", [("zzzzqqq", []), ("", []), ("   ", []), ("dracula", ["1"]),
                                        ("jane austen", ["2", "3"]), ("austen", ["2", "3"]),
                                        ("Austen, Jane", []), ("john smith", ["4"]), ("mary smith", [])])
def test_search_gives_matches_only(query, ids):
    assert _ids(_source().search(query)) == ids


@pytest.mark.parametrize("query, ids", [
    ("hg wells", ["6"]), ("H.G. Wells", ["6"]), ("h g wells", ["6"]), ("h wells", ["6"]), ("wells", ["6", "9"]),
    ("charlotte bronte", ["7"]), ("Charlotte Bront\u00eb", ["7"]), ("gh wells", [])])
def test_accents_and_the_form_of_initials_make_no_difference(query, ids):
    assert _ids(_source().search_by_author(query)) == ids


@pytest.mark.parametrize("method", ["search_by_tag", "search_by_narrator"])
def test_an_ignored_filter_is_not_sent(method):
    source = _source()
    assert list(getattr(source, method)("horror")) == []
    assert not source.session.get.called


def test_streams_come_from_the_api_answer():
    source = _source()
    book = next(iter(source.search_by_title("Dracula")))
    assert book.streams == ["https://archive.org/1_1.mp3", "https://archive.org/1_2.mp3"]
    assert [(c.title, c.runtime) for c in book.chapters] == [("Chapter 1", 60.0), ("Chapter 2", 60.0)]
    assert {c.args[0] for c in source.session.get.call_args_list} == {API}
