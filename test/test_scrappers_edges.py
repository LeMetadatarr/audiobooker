"""Edge-case coverage for individual scraper modules (offline)."""
import unittest
from unittest.mock import MagicMock, patch

from bs4 import BeautifulSoup

from audiobooker.exceptions import ParseErrorException, ScrappingError
from audiobooker.scrappers import AudioBookSource
from audiobooker.scrappers.audioanarchy import (
    AudioAnarchy,
    AudioAnarchyAudioBook,
)
from audiobooker.scrappers.darkerprojects import (
    DarkerProjects,
    DarkerProjectsAudioBook,
)
from audiobooker.scrappers.goldenaudiobooks import (
    GoldenAudioBooksAudioBook,
    GoldenAudioBooks,
)
from audiobooker.scrappers.hpaudiotales import (
    HPTalesAudioBook,
    HPTalesAudioBooks,
)
from audiobooker.scrappers.librivox import Librivox
from audiobooker.scrappers.loyalbooks import LoyalBooks, calc_runtime, from_rss
from audiobooker.scrappers.stephenkingaudiobooks import (
    StephenKingAudioBook,
    StephenKingAudioBooks,
)


def _soup(html):
    return BeautifulSoup(html, "html.parser")


class TestAudioAnarchy(unittest.TestCase):
    def test_parse_page_returns_none_when_soup_none(self):
        with patch("audiobooker.scrappers.audioanarchy.get_soup",
                   return_value=None):
            self.assertIsNone(AudioAnarchyAudioBook(url="http://x").parse_page())

    def test_parse_page_basic(self):
        html = '<title>Site - Section :: My Book</title>' \
               '<a href="/audio.mp3">x</a>'
        with patch("audiobooker.scrappers.audioanarchy.get_soup",
                   return_value=_soup(html)):
            book = AudioAnarchyAudioBook(url="http://x").parse_page()
        self.assertEqual(book.title, "My Book")
        self.assertTrue(book.streams)

    def test_iterate_popular_alias(self):
        src = AudioAnarchy()
        with patch.object(src, "iterate_all", return_value=iter([])):
            self.assertEqual(list(src.iterate_popular()), [])


class TestDarkerProjects(unittest.TestCase):
    def test_parse_page_returns_none(self):
        with patch("audiobooker.scrappers.darkerprojects.get_soup",
                   return_value=None):
            self.assertIsNone(DarkerProjectsAudioBook(url="x").parse_page())

class TestGoldenAudioBooks(unittest.TestCase):
    def test_parse_returns_none_no_soup(self):
        with patch("audiobooker.scrappers.goldenaudiobooks.get_soup",
                   return_value=None):
            self.assertIsNone(GoldenAudioBooksAudioBook(url="x").parse_page())

class TestHPTales(unittest.TestCase):
    def test_parse_returns_none(self):
        with patch("audiobooker.scrappers.hpaudiotales.get_soup",
                   return_value=None):
            self.assertIsNone(HPTalesAudioBook(url="x").parse_page())

class TestStephenKing(unittest.TestCase):
    def test_parse_returns_none_no_soup(self):
        with patch("audiobooker.scrappers.stephenkingaudiobooks.get_soup",
                   return_value=None):
            self.assertIsNone(StephenKingAudioBook(url="x").parse_page())

    def test_parse_returns_none_when_no_h1(self):
        html = '<html></html>'
        with patch("audiobooker.scrappers.stephenkingaudiobooks.get_soup",
                   return_value=_soup(html)):
            self.assertIsNone(StephenKingAudioBook(url="x").parse_page())

    def test_parse_returns_none_when_no_content(self):
        html = '<h1 class="title-page">T</h1>'
        with patch("audiobooker.scrappers.stephenkingaudiobooks.get_soup",
                   return_value=_soup(html)):
            self.assertIsNone(StephenKingAudioBook(url="x").parse_page())

    def test_parse_raises_when_no_streams(self):
        html = ('<h1 class="title-page">My Title</h1>'
                '<div class="post-single clearfix"><p>desc</p></div>')
        with patch("audiobooker.scrappers.stephenkingaudiobooks.get_soup",
                   return_value=_soup(html)):
            with self.assertRaises(ParseErrorException):
                StephenKingAudioBook(url="x").parse_page()

    def test_parse_harry_potter_branch(self):
        html = (
            '<span class="post-meta-category">Harry Potter</span>'
            '<h1 class="title-page">Stephen Fry HP1 Audiobook</h1>'
            '<div class="post-single clearfix"><p>desc 1997</p>'
            '<audio><a>http://x/a.mp3</a></audio></div>'
        )
        with patch("audiobooker.scrappers.stephenkingaudiobooks.get_soup",
                   return_value=_soup(html)):
            b = StephenKingAudioBook(url="x").parse_page()
        self.assertEqual(b.authors[0].last_name, "Rowling")
        self.assertEqual(b.narrator.last_name, "Fry")
        self.assertEqual(b.year, 1997)

    def test_a_post_without_streams_is_no_book(self):
        src = StephenKingAudioBooks()
        with patch.object(src, "_sitemap_urls", return_value=iter(["http://x"])), \
             patch.object(src, "_get", return_value=MagicMock(text='<body class="single"></body></html>')), \
             patch.object(StephenKingAudioBook, "parse_page",
                          side_effect=ParseErrorException("no streams")):
            self.assertEqual(list(src.iterate_all()), [])


class TestLoyalBooks(unittest.TestCase):
    def test_calc_runtime_invalid_returns_zero(self):
        self.assertEqual(calc_runtime({"itunes_duration": "abc"}), 0)

    @patch.object(AudioBookSource, "_get", MagicMock(return_value=MagicMock(content=b"<rss></rss>")))
    def test_from_rss_no_chapters(self):
        with patch("audiobooker.scrappers.loyalbooks.feedparser.parse",
                   return_value={"feed": {"title": "B"}, "entries": []}):
            self.assertEqual(list(from_rss("http://x")), [])

    @patch.object(AudioBookSource, "_get", MagicMock())
    def test_from_rss_yields_book(self):
        feed = {
            "feed": {"title": "B", "language": "en", "summary": "d",
                     "tags": [{"term": "Horror"}],
                     "image": {"href": "http://i.jpg"}},
            "entries": [{
                "title": "Ch1",
                "authors": [{"name": "Mary Shelley"}, {"name": ""},
                            {"name": "Mary Shelley"}],
                "itunes_duration": "1:00",
                "links": [{"type": "audio/mpeg", "href": "http://a.mp3"}],
            }],
        }
        with patch("audiobooker.scrappers.loyalbooks.feedparser.parse",
                   return_value=feed):
            books = list(from_rss("http://x"))
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0].title, "B")
        self.assertEqual(len(books[0].authors), 1)

    @patch.object(AudioBookSource, "_get", MagicMock())
    def test_from_rss_calc_runtime_exception(self):
        # Provide an entry with an authors field that triggers no exception,
        # but force calc_runtime to fail by passing bad iterable.
        feed = {
            "feed": {"title": "B"},
            "entries": [{"title": "Ch1", "authors": [],
                         "itunes_duration": ["weird-list"]}],
        }
        with patch("audiobooker.scrappers.loyalbooks.feedparser.parse",
                   return_value=feed):
            books = list(from_rss("http://x"))
        # chap_runtime fell back to 0 — but a chapter was still appended
        self.assertEqual(len(books), 1)

    @patch.object(AudioBookSource, "_get", MagicMock())
    def test_from_rss_of_no_feed_raises(self):
        with patch("audiobooker.scrappers.loyalbooks.feedparser.parse",
                   return_value={"feed": {}, "entries": []}):
            with self.assertRaises(ScrappingError):
                list(from_rss("http://x"))

    def test_search_by_narrator_empty(self):
        self.assertEqual(list(LoyalBooks().search_by_narrator("any")), [])

    def test_search_by_tag_no_match(self):
        # No genre fuzzy-matches "ZZZNOMATCH"
        self.assertEqual(list(LoyalBooks().search_by_tag("ZZZNOMATCH")), [])

    def test_search_by_tag_with_match(self):
        # 'Mystery' is a genre of the site
        page = MagicMock(text='<a href="/book/dracula"></a>'
                              '<a href="http://www.loyalbooks.com/book/dracula"></a>'
                              '<a href="/other"></a></html>')
        with patch.object(AudioBookSource, "_get", return_value=page), \
             patch("audiobooker.scrappers.loyalbooks.from_rss",
                   return_value=iter([])) as from_rss_mock:
            list(LoyalBooks().search_by_tag("Mystery"))
        self.assertGreaterEqual(from_rss_mock.call_count, 1)


class TestLibrivox(unittest.TestCase):
    def test_iterate_all_handles_no_data(self):
        with patch("audiobooker.scrappers.librivox._api_get",
                   return_value={}):
            self.assertEqual(list(Librivox().iterate_all()), [])

    def test_iterate_all_paginates_without_recursion(self):
        """Regression: iterate_all() used to page via a recursive
        ``yield from self.iterate_all(offset + 50, ...)`` call. With the
        default max_offset=100000 (2000 pages of 50), that blew Python's
        default recursion limit (RecursionError) long before reaching the
        real end of a large catalogue. It must page iteratively instead."""
        calls = {"n": 0}

        def fake_api_get(params, session=None):
            calls["n"] += 1
            offset = params.get("offset", 0)
            if offset >= 60000:
                return {}
            return {"books": [{"title": f"book{offset}", "sections": [],
                               "authors": [], "url_rss": ""}]}

        with patch("audiobooker.scrappers.librivox._api_get",
                   side_effect=fake_api_get):
            books = list(Librivox().iterate_all(max_offset=100000))
        self.assertEqual(len(books), 1200)
        self.assertEqual(calls["n"], 1201)

    def test_iterate_all_stops_at_max_offset(self):
        with patch("audiobooker.scrappers.librivox._api_get",
                   return_value={"books": [{"title": "x", "sections": [],
                                            "authors": [], "url_rss": ""}]}):
            books = list(Librivox().iterate_all(offset=0, max_offset=100))
        # offsets 0, 50, 100 => 3 pages before offset (150) exceeds max_offset
        self.assertEqual(len(books), 3)


if __name__ == "__main__":
    unittest.main()
