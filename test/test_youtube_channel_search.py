"""A channel source asks the search of the channel, through the real tutubo."""
import json
from itertools import islice
from unittest.mock import patch

import pytest

pytest.importorskip("tutubo")

from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers.youtube import HorrorBabble


def _result(ident, title):
    return {"itemSectionRenderer": {"contents": [{"videoRenderer": {
        "videoId": ident, "title": {"runs": [{"text": title}]},
        "descriptionSnippet": {"runs": [{"text": "by Some Body, published in 1931"}]},
        "lengthText": {"simpleText": "20:00"}}}]}}


def _more(token):
    return {"continuationItemRenderer": {"continuationEndpoint": {"continuationCommand": {"token": token}}}}


class _Resp:
    status_code = 200

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


def _grid(results):
    """Search results in the shape of the videos tab."""
    return [{"richItemRenderer": {"content": {"videoRenderer": r["itemSectionRenderer"]["contents"][0][
        "videoRenderer"]}}} for r in results]


class Site:
    """One channel: ``pages`` are the pages of its search results."""

    def __init__(self, *pages, fail=False, listing=(), listing_more=()):
        self.pages, self.fail, self.listing, self.asked = pages, fail, listing, []
        self.listing_more = listing_more

    def get(self, url, **kwargs):
        self.asked.append(url)
        if self.fail:
            raise OSError("refused")
        if "/search?" in url:
            tab = {"expandableTabRenderer": {"content": {"sectionListRenderer": {"contents": self.pages[0]}}}}
        else:  # the videos tab, and the channel page that tutubo reads for the keywords
            more = [_more("listing")] if self.listing_more else []
            tab = {"tabRenderer": {"endpoint": {"commandMetadata": {"webCommandMetadata": {
                "url": "/@HorrorBabble/videos"}}}, "content": {"richGridRenderer": {
                    "contents": _grid(self.listing) + more}}}}
        data = {"contents": {"twoColumnBrowseResultsRenderer": {"tabs": [tab]}}}
        return _Resp(f"<script>var ytInitialData = {json.dumps(data)};</script>"
                     '<script>ytcfg.set({"INNERTUBE_API_KEY": "K"});</script>')

    def post(self, url, json=None, **kwargs):
        token = json["continuation"]
        page = _grid(self.listing_more) if token == "listing" else self.pages[int(token)]
        self.asked.append(json["continuation"])
        return _Resp(__import__("json").dumps({"onResponseReceivedActions": [
            {"appendContinuationItemsAction": {"continuationItems": page}}]}))


def _run(site, method, query):
    with patch("tutubo.channel._new_session", return_value=site), \
            patch("audiobooker.scrappers.youtube.time.sleep"):
        return list(getattr(HorrorBabble(), method)(query))


NO_MATCH = [{"itemSectionRenderer": {"contents": [{"messageRenderer": {}}]}}]


@pytest.mark.parametrize("method", ["search", "search_by_title", "search_by_author"])
def test_a_search_without_a_match_is_one_request(method):
    site = Site(NO_MATCH)
    assert _run(site, method, "qzxvkjwq") == []
    assert site.asked == ["https://www.youtube.com/@HorrorBabble/search?query=qzxvkjwq"]


def test_loose_results_end_the_search_after_two_requests():
    pages = [[_result(f"a{n}", "Night Songs") for n in range(20)] + [_more("1")],
             [_result(f"b{n}", "Night Songs") for n in range(20)] + [_more("2")],
             [_result("c", "Dagon")]]
    site = Site(*pages)
    assert _run(site, "search_by_title", "qzxvkjwq") == []
    assert len(site.asked) == 2


def test_the_books_are_those_of_the_listing():
    site = Site([_result("x", "Dagon by H. P. Lovecraft"), _result("y", "Night Songs")])
    books = _run(site, "search", "dagon")
    assert [b.streams[0][-1] for b in books] == ["x"]
    # no description: the listing has none, and author and year must not differ
    assert (books[0].description, books[0].year, books[0].runtime) == ("", 0, 1200)
    assert [a.last_name for a in books[0].authors] == ["Lovecraft"]


SEARCH = "https://www.youtube.com/@HorrorBabble/search?query=lovecraft"


def _first(site, count, method="search"):
    with patch("tutubo.channel._new_session", return_value=site), \
            patch("audiobooker.scrappers.youtube.time.sleep"):
        return list(islice(getattr(HorrorBabble(), method)("lovecraft"), count))


def _ids(books):
    return [b.streams[0].rsplit("=", 1)[1] for b in books]


@pytest.mark.parametrize("method", ["search", "search_by_tag"])
def test_ten_hits_of_a_configured_tag_cost_one_request(method):
    # "lovecraft" is a configured tag of HorrorBabble; no title holds the word
    site = Site([_result(f"s{n}", "Night Songs") for n in range(30)])
    assert _ids(_first(site, 10, method)) == [f"s{n}" for n in range(10)]
    assert site.asked == [SEARCH]


@pytest.mark.parametrize("method", ["search", "search_by_tag"])
def test_the_rest_of_the_listing_follows_the_search_hits_without_repeats(method):
    listing = [_result("a", "Poems"), _result("s", "Dagon"), _result("b", "Letters")]
    site = Site([_result("s", "Dagon")], listing=listing)
    assert _ids(_first(site, None, method)) == ["s", "a", "b"]
    assert site.asked[0] == SEARCH


@pytest.mark.parametrize("method", ["search", "search_by_tag"])
def test_a_repeat_in_the_search_results_or_the_listing_comes_once(method):
    pages = [[_result("s", "Dagon"), _more("1")], [_result("s", "Dagon")]]
    site = Site(*pages, listing=[_result("a", "Poems"), _result("s", "Dagon")],
                listing_more=[_result("a", "Poems"), _result("b", "Letters")])
    assert _ids(_first(site, None, method)) == ["s", "a", "b"]


UNKNOWN = [{"itemSectionRenderer": {"contents": [{"newThingRenderer": {}}]}}]


@pytest.mark.parametrize("pages", [[UNKNOWN], [[_result("s", "Dagon"), _more("1")], UNKNOWN]],
                         ids=["first page", "later page"])
def test_a_search_page_that_cannot_be_read_gives_the_listing(pages, caplog):
    site = Site(*pages, listing=[_result("s", "Dagon"), _result("t", "Dagon Again"), _result("a", "Poems")])
    assert _ids(_run(site, "search", "dagon")) == ["s", "t"]
    assert "Channel search failed" in caplog.text


def test_a_search_without_a_match_does_not_read_the_listing(caplog):
    site = Site(NO_MATCH, listing=[_result("s", "Dagon")])
    assert _run(site, "search", "dagon") == []
    assert len(site.asked) == 1 and not caplog.text


@pytest.mark.parametrize("query", ["dagon", "lovecraft"], ids=["plain", "configured tag"])
def test_a_search_and_a_listing_that_both_fail_raise(query):
    site = Site(NO_MATCH, fail=True)
    with pytest.raises(ScrappingError):
        _run(site, "search", query)
    assert any("search?" in url for url in site.asked) and any("search?" not in url for url in site.asked)
