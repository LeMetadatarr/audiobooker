"""Extra coverage for audiobooker.utils."""
import unittest
from unittest.mock import patch, MagicMock

import requests

from audiobooker.base import AudioBook, BookAuthor, AudiobookNarrator
from audiobooker.exceptions import ScrappingError
from audiobooker.utils import (
    check_url_availability, get_html, get_soup, iter_sitemap_urls,
    random_user_agent, score_book, USER_AGENTS,
)


class TestUserAgent(unittest.TestCase):
    def test_returns_listed_agent(self):
        ua = random_user_agent()
        self.assertIn(ua, USER_AGENTS)


class TestGetHtml(unittest.TestCase):
    def test_returns_text_on_success(self):
        from audiobooker.scrappers import AudioBookSource
        with patch.object(AudioBookSource.session, "get") as g:
            g.return_value.text = "<html>"
            self.assertEqual(get_html("http://x"), "<html>")

    def test_falls_back_to_verify_false(self):
        from audiobooker.scrappers import AudioBookSource
        ok = MagicMock()
        ok.text = "<html2>"
        with patch.object(AudioBookSource.session, "get",
                          side_effect=[requests.exceptions.SSLError("expired"), ok]):
            self.assertEqual(get_html("http://x"), "<html2>")

    def test_raises_on_total_failure(self):
        from audiobooker.scrappers import AudioBookSource
        with patch.object(AudioBookSource.session, "get",
                          side_effect=Exception("nope")):
            with self.assertRaisesRegex(ScrappingError, "http://x"):
                get_html("http://x")

    def test_raises_on_an_error_status(self):
        from audiobooker.scrappers import AudioBookSource
        with patch.object(AudioBookSource.session, "get") as g:
            g.return_value = MagicMock(status_code=503, text="busy")
            g.return_value.raise_for_status.side_effect = OSError("503 busy")
            with self.assertRaisesRegex(ScrappingError, "503"):
                get_html("http://x")

    def test_returns_none_for_a_page_that_is_gone(self):
        from audiobooker.scrappers import AudioBookSource
        with patch.object(AudioBookSource.session, "get") as g:
            g.return_value = MagicMock(status_code=404, text="gone")
            self.assertIsNone(get_html("http://x"))

    def test_get_soup_returns_none_on_failure(self):
        with patch("audiobooker.utils.get_html", return_value=None):
            self.assertIsNone(get_soup("http://x"))

    def test_get_soup_parses(self):
        with patch("audiobooker.utils.get_html",
                   return_value="<html><body><p>hi</p></body></html>"):
            soup = get_soup("http://x")
            self.assertEqual(soup.p.text, "hi")


class TestCheckUrlAvailability(unittest.TestCase):
    def test_returns_true_for_2xx(self):
        from audiobooker.scrappers import AudioBookSource
        resp = MagicMock(status_code=200)
        with patch.object(AudioBookSource.session, "head", return_value=resp):
            self.assertTrue(check_url_availability("http://x"))

    def test_returns_false_for_4xx(self):
        from audiobooker.scrappers import AudioBookSource
        resp = MagicMock(status_code=404)
        with patch.object(AudioBookSource.session, "head", return_value=resp):
            self.assertFalse(check_url_availability("http://x"))

    def test_returns_false_on_exception(self):
        from audiobooker.scrappers import AudioBookSource
        with patch.object(AudioBookSource.session, "head",
                          side_effect=Exception("network")):
            self.assertFalse(check_url_availability("http://x"))


def _xml(root, *entries):
    return f'<{root} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{"".join(entries)}</{root}>'


def _urls(*locs):
    return _xml("urlset", *(f"<url><loc>{loc}</loc></url>" for loc in locs))


def _index(*locs):
    return _xml("sitemapindex", *(f"<sitemap><loc>{loc}</loc></sitemap>" for loc in locs))


def _downloads(*answers):
    """``requests.get`` that gives the next text, or raises the next error."""
    replies = [a if isinstance(a, Exception) else MagicMock(content=a.encode())
               for a in answers]
    return patch("requests.get", side_effect=replies)


class TestIterSitemapUrls(unittest.TestCase):
    def test_parser_failure_raises(self):
        with _downloads("not xml"):
            with self.assertRaisesRegex(ScrappingError, "sitemap.xml"):
                list(iter_sitemap_urls("http://x/sitemap.xml"))

    def test_a_failed_sitemap_of_the_index_raises_after_the_others(self):
        got = []
        with _downloads(_index("http://x/bad.xml", "http://x/good.xml"),
                        Exception("bad"), _urls("http://x/page")):
            with self.assertRaisesRegex(ScrappingError, "bad.xml"):
                for url in iter_sitemap_urls("http://x/index.xml"):
                    got.append(url)
        self.assertEqual(got, ["http://x/page"])

    def test_a_sitemap_with_bad_entries_raises_after_the_others(self):
        got = []
        busy = _xml("urlset", "<url><body>busy</body></url>")  # a well-formed error page
        with _downloads(_index("http://x/busy.xml", "http://x/good.xml"),
                        busy, _urls("http://x/page")):
            with self.assertRaisesRegex(ScrappingError, "busy.xml"):
                for url in iter_sitemap_urls("http://x/index.xml"):
                    got.append(url)
        self.assertEqual(got, ["http://x/page"])

    def test_the_sitemaps_before_a_malformed_entry_of_the_index_are_read(self):
        got = []
        with _downloads(_index("http://x/good.xml", "no url"), _urls("http://x/page")):
            with self.assertRaisesRegex(ScrappingError, "index.xml"):
                for url in iter_sitemap_urls("http://x/index.xml"):
                    got.append(url)
        self.assertEqual(got, ["http://x/page"])

    def test_the_error_of_a_malformed_index_names_the_failed_sitemaps_too(self):
        with _downloads(_index("http://x/bad.xml", "no url"), Exception("busy")):
            with self.assertRaisesRegex(ScrappingError, "bad.xml.*index.xml"):
                list(iter_sitemap_urls("http://x/index.xml"))

    def test_yields_urls(self):
        with _downloads(_urls("http://x/a", "http://x/b")):
            result = list(iter_sitemap_urls("http://x/s.xml"))
        self.assertEqual(result, ["http://x/a", "http://x/b"])

    def test_recurses_into_sitemap_index(self):
        with _downloads(_index("http://x/child.xml"), _urls("http://x/page1")):
            result = list(iter_sitemap_urls("http://x/index.xml"))
        self.assertEqual(result, ["http://x/page1"])


class TestScoreBookEdges(unittest.TestCase):
    def test_iterate_all_method_returns_zero(self):
        book = AudioBook(title="X")
        self.assertEqual(score_book("anything", book, "iterate_all"), 0.0)

    def test_unknown_method_falls_back_to_search(self):
        book = AudioBook(
            title="Dracula",
            authors=[BookAuthor(first_name="Bram", last_name="Stoker")],
        )
        score = score_book("Dracula", book, "totally_unknown_method")
        self.assertGreater(score, 0)


if __name__ == "__main__":
    unittest.main()
