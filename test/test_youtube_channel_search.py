"""A channel source asks the search of the channel, through the real tutubo."""
import json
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


class Site:
    """One channel: ``pages`` are the pages of its search results."""

    def __init__(self, *pages, fail=False):
        self.pages, self.fail, self.asked = pages, fail, []

    def get(self, url, **kwargs):
        self.asked.append(url)
        if self.fail:
            raise OSError("refused")
        data = {"contents": {"twoColumnBrowseResultsRenderer": {"tabs": [{"expandableTabRenderer": {
            "content": {"sectionListRenderer": {"contents": self.pages[0]}}}}]}}}
        return _Resp(f"<script>var ytInitialData = {json.dumps(data)};</script>"
                     '<script>ytcfg.set({"INNERTUBE_API_KEY": "K"});</script>')

    def post(self, url, json=None, **kwargs):
        page = self.pages[int(json["continuation"])]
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


def test_a_failed_search_raises_after_one_retry():
    site = Site(NO_MATCH, fail=True)
    with pytest.raises(ScrappingError):
        _run(site, "search", "dagon")
    assert len(site.asked) == 2
