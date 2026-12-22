"""A search reads the pages of its hits, not the whole catalogue.

``fixtures/search`` holds the post lists of one live ``?s=`` page of each
WordPress site. The book pages are minimal stand-ins.
"""
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource
from audiobooker.scrappers.audioanarchy import AudioAnarchy
from audiobooker.scrappers.darkerprojects import DarkerProjects
from audiobooker.scrappers.goldenaudiobooks import GoldenAudioBooks
from audiobooker.scrappers.hpaudiotales import HPTalesAudioBooks
from audiobooker.scrappers.loyalbooks import LoyalBooks
from audiobooker.scrappers.stephenkingaudiobooks import StephenKingAudioBooks

FIXTURES = Path(__file__).parent / "fixtures" / "search"


def _listing(name):
    return (FIXTURES / f"{name}.html").read_text()


class Site:
    """A session that answers from ``pages`` and records each URL."""

    def __init__(self, pages, default=""):
        self.pages, self.default, self.asked = pages, default, []

    def get(self, url, params=None, **kwargs):
        if params and "s" in params:
            url = f"{url}?s={params['s']}"
        self.asked.append(url)
        resp = MagicMock(status_code=200, text=self.pages.get(url, self.default))
        resp.json.return_value = [{"audio": "http://x/1.mp3"}]
        return resp


def _run(cls, site, method, query):
    """Run one search offline; a catalogue scan would read the sitemap's books."""
    scan = [f"http://catalogue/{n}" for n in range(30)]
    module = cls.__module__
    with patch.object(AudioBookSource, "session", site), \
            patch(f"{module}.iter_sitemap_urls", return_value=scan, create=True):
        return list(getattr(cls(), method)(query))


def _book(title, h1_class="title-page"):
    return (f'<title>{title}</title><h1 class="{h1_class}">{title}</h1><span class="post-meta-category">Horror</span>'
            '<div class="post-single clearfix"><p>d</p><audio><a>http://x/1.mp3</a></audio></div>'
            '<div class="audioigniter-root" data-tracks-url="http://x/tracks"></div>')


CASES = [
    (GoldenAudioBooks, "https://goldenaudiobooks.com/?s=dracula", "goldenaudiobooks_dracula", "dracula",
     "https://goldenaudiobooks.com/bram-stoker-dracula-audio-book/", "Bram Stoker – Dracula Audiobook", "title-page"),
    (HPTalesAudioBooks, "https://hpaudiotales.com/?s=goblet of fire", "hpaudiotales_goblet", "goblet of fire",
     None, "Harry Potter and the Goblet of Fire Audiobook", "entry-title"),
    (StephenKingAudioBooks, "https://stephenkingaudiobooks.com/?s=shining", "stephenking_shining", "shining",
     "https://stephenkingaudiobooks.com/the-shining/", "Stephen King – The Shining Audiobook", "title-page"),
]


@pytest.mark.parametrize("cls, search_url, fixture, query, hit, title, h1", CASES,
                         ids=["golden", "hptales", "stephenking"])
@pytest.mark.parametrize("method", ["search", "search_by_title"])
def test_a_title_search_reads_the_listing_and_its_hits(cls, search_url, fixture, query, hit, title, h1, method):
    site = Site({search_url: _listing(fixture)}, default=_book(title, h1))
    books = _run(cls, site, method, query)
    assert books
    assert all(query in b.title.lower() for b in books)
    pages = [u for u in site.asked if u not in (search_url, "http://x/tracks") and "/page/" not in u]
    assert len(pages) == len(books) <= 3
    if hit:
        assert pages == [hit]


def test_darker_projects_reads_only_the_matching_post():
    site = Site({"https://darkerprojects.com/?s=ships and stars": _listing("darkerprojects_star")},
                default=_book("TFB – EP 007: Of Ships and Stars"))
    books = _run(DarkerProjects, site, "search_by_title", "ships and stars")
    assert [b.title for b in books] == ["TFB – EP 007: Of Ships and Stars"]
    assert len(site.asked) == 2


@pytest.mark.parametrize("cls", [GoldenAudioBooks, HPTalesAudioBooks, DarkerProjects, StephenKingAudioBooks])
def test_a_failed_listing_raises(cls):
    site = MagicMock()
    site.get.side_effect = OSError("refused")
    with pytest.raises(ScrappingError):
        _run(cls, site, "search", "dracula")


def test_audio_anarchy_reads_each_page_once_for_a_search():
    base = "https://www.audioanarchy.org"
    listing = '<div id="album"><a href="one.html">x</a></div><div id="album"><a href="two.html">x</a></div>'
    site = Site({base: listing, base + "/radio/": "<p></p>",
                 base + "/one.html": '<title>One</title><a href="1.mp3">a</a>'}, default="<title>Two</title>")
    books = _run(AudioAnarchy, site, "search", "One")
    assert [b.title for b in books] == ["One"]
    assert len(site.asked) == len(set(site.asked)) == 4


def test_loyalbooks_popular_gives_each_book_once():
    link = '<a href="/book/dracula"><img></a><a href="/book/dracula">Dracula</a><a href="/book/dracula"></a>'
    site = Site({"https://www.loyalbooks.com": link})
    book = MagicMock(source="")
    with patch("audiobooker.scrappers.loyalbooks.from_rss", side_effect=lambda url: iter([book])) as feed:
        with patch.object(AudioBookSource, "session", site):
            books = list(LoyalBooks().iterate_popular())
    assert len(books) == 1
    assert feed.call_count == 1
