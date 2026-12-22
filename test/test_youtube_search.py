"""``search`` on a YouTube playlist reads the listing once."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("tutubo")

from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers.youtube import YoutubePlaylistSource

# title and description: one book matches "dracula" by tag, one by author, one by title
VIDEOS = [("Poems #dracula", ""), ("Old Tales", "by Ann Dracula"), ("Dracula", ""), ("Night Songs", "")]


def _video(n, title, desc):
    return SimpleNamespace(video_id=str(n), title=title, duration_seconds=900,
                           thumbnail_url="", description=desc)


def _listing(*runs):
    """A stand-in for tutubo's ``Playlist``: request ``n`` plays ``runs[n]``,
    where an exception in the run is raised in its place."""
    asked = []

    class Listing:
        def __init__(self, url):
            self.run = runs[min(len(asked), len(runs) - 1)]
            asked.append(url)

        @property
        def videos(self):
            for item in self.run:
                if isinstance(item, Exception):
                    raise item
                yield item

    return Listing, asked


def _search(query, *runs):
    listing, asked = _listing(*runs)
    with patch("audiobooker.scrappers.youtube._YTPlaylist", listing), \
            patch("audiobooker.scrappers.youtube.time.sleep") as sleep:
        source = YoutubePlaylistSource(playlist_url="http://x")
        found, error = [], None
        try:
            for book in source.search(query):
                found.append(book.streams[0][-1])
        except ScrappingError as exc:
            error = exc
    return found, len(asked), sleep.call_count, error


GOOD = [_video(n, *v) for n, v in enumerate(VIDEOS)]


@pytest.mark.parametrize("query, ids", [("zzzzqqq", []), ("dracula", ["2", "1", "0"])],
                         ids=["no match", "title, author, tag"])
def test_a_search_is_one_listing_request(query, ids):
    assert _search(query, GOOD) == (ids, 1, 0, None)


def test_an_empty_query_sends_no_request():
    assert _search("  ", GOOD) == ([], 0, 0, None)


def test_a_listing_that_fails_once_is_asked_again():
    bad = [RuntimeError("ytInitialData not found in page HTML")]
    assert _search("dracula", bad, GOOD) == (["2", "1", "0"], 2, 1, None)


def test_a_listing_that_fails_twice_raises():
    found, asked, pauses, error = _search("dracula", [RuntimeError("refused")])
    assert (found, asked, pauses) == ([], 2, 1)
    assert "refused" in str(error)


def test_a_failure_after_the_first_book_is_not_retried():
    found, asked, pauses, error = _search("poems", [GOOD[0], RuntimeError("page 2")], GOOD)
    assert (found, asked, pauses) == (["0"], 1, 0)
    assert "page 2" in str(error)


def test_a_video_that_a_later_page_repeats_comes_once():
    # one video of each kind of hit comes again after the whole listing
    again = [GOOD[2], GOOD[1], GOOD[0]]
    assert _search("dracula", GOOD + again) == (["2", "1", "0"], 1, 0, None)
