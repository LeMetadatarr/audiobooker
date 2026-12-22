"""Offline tests for audiobooker.scrappers.youtube — pure logic paths."""
import json
import unittest
from unittest.mock import MagicMock, patch

import pytest

tutubo = pytest.importorskip("tutubo")

from audiobooker.base import AudioBook, AudiobookNarrator, BookAuthor
from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers.youtube import (
    HorrorBabble,
    TheCybrarian,
    TheDustyTome,
    YoutubeChannelSource,
    YoutubePlaylistSource,
    _parse_name,
    _require_tutubo,
    _video_to_book,
    extract_yt_metadata,
)


class TestParseName(unittest.TestCase):
    def test_two_words(self):
        self.assertEqual(_parse_name("Mary Shelley"), ("Mary", "Shelley"))

    def test_three_words(self):
        self.assertEqual(_parse_name("H. P. Lovecraft"), ("H. P.", "Lovecraft"))

    def test_single_name(self):
        self.assertEqual(_parse_name("Plato"), ("", "Plato"))


class TestRequireTutubo(unittest.TestCase):
    def test_available(self):
        # Should not raise when tutubo is importable
        _require_tutubo()

    def test_missing(self):
        with patch("audiobooker.scrappers.youtube._TUTUBO_AVAILABLE", False):
            with self.assertRaises(ImportError):
                _require_tutubo()


class TestExtractMetadata(unittest.TestCase):
    def test_extracts_author(self):
        meta = extract_yt_metadata("Dracula by Bram Stoker", "")
        self.assertEqual(len(meta["authors"]), 1)
        self.assertEqual(meta["authors"][0].last_name, "Stoker")

    def test_extracts_two_authors(self):
        meta = extract_yt_metadata("Story by Mary Smith and John Doe", "")
        self.assertEqual(len(meta["authors"]), 2)

    def test_extracts_narrator(self):
        meta = extract_yt_metadata("Dracula narrated by Frank Muller", "")
        self.assertIsNotNone(meta["narrator"])
        self.assertEqual(meta["narrator"].last_name, "Muller")

    def test_extracts_year_from_desc(self):
        meta = extract_yt_metadata("Dracula", "Published in 1897")
        self.assertEqual(meta["year"], 1897)

    def test_extracts_year_from_title_when_desc_missing(self):
        meta = extract_yt_metadata("Dracula 1897", "")
        self.assertEqual(meta["year"], 1897)

    def test_no_year(self):
        meta = extract_yt_metadata("Dracula", "")
        self.assertEqual(meta["year"], 0)

    def test_strips_full_audiobook_suffix(self):
        meta = extract_yt_metadata("Dracula | FULL AUDIOBOOK", "")
        self.assertNotIn("AUDIOBOOK", meta["clean_title"].upper())

    def test_strips_brackets(self):
        meta = extract_yt_metadata("Dracula [REMASTERED]", "")
        self.assertNotIn("[", meta["clean_title"])

    def test_strips_horrorbabble_suffix(self):
        meta = extract_yt_metadata("The Outsider | HorrorBabble", "")
        self.assertNotIn("HorrorBabble", meta["clean_title"])

    def test_extracts_hashtags(self):
        meta = extract_yt_metadata("Dracula #horror #vampire #audiobook", "")
        # 'audiobook' is skipped, 'horror' and 'vampire' kept
        self.assertIn("horror", meta["extra_tags"])
        self.assertIn("vampire", meta["extra_tags"])
        self.assertNotIn("audiobook", meta["extra_tags"])

    def test_dedup_hashtags(self):
        meta = extract_yt_metadata("Dracula #horror #horror #horror", "")
        self.assertEqual(meta["extra_tags"].count("horror"), 1)


class TestVideoToBook(unittest.TestCase):
    def test_extract_metadata_default(self):
        v = {"id": "abc", "title": "Dracula by Bram Stoker", "desc": "1897",
             "runtime": 600, "thumb": "http://t/x.jpg"}
        b = _video_to_book(v, authors=[], tags=["Horror"], language="en")
        # extraction does not strip the "by Author" phrase from clean_title
        self.assertIn("Dracula", b.title)
        self.assertEqual(b.year, 1897)
        self.assertTrue(b.authors)
        self.assertEqual(b.runtime, 600)
        self.assertIn("youtube.com/watch?v=abc", b.streams[0])

    def test_extract_metadata_disabled(self):
        v = {"id": "abc", "title": "Dracula by Bram Stoker", "desc": "1897"}
        b = _video_to_book(v, authors=[BookAuthor(last_name="Configured")],
                           tags=["Horror"], language="en",
                           extract_metadata=False)
        # Title not cleaned
        self.assertIn("by Bram Stoker", b.title)
        self.assertEqual(b.authors[0].last_name, "Configured")
        self.assertEqual(b.year, 0)

    def test_configured_author_takes_precedence(self):
        v = {"id": "x", "title": "Story by Some Author", "desc": ""}
        b = _video_to_book(
            v, authors=[BookAuthor(last_name="ConfiguredOne")],
            tags=[], language="en")
        self.assertEqual(b.authors[0].last_name, "ConfiguredOne")

    def test_configured_narrator_takes_precedence(self):
        v = {"id": "x", "title": "Story narrated by Other Person",
             "desc": ""}
        n = AudiobookNarrator(first_name="Set", last_name="Narrator")
        b = _video_to_book(v, authors=[], tags=[], language="en", narrator=n)
        self.assertEqual(b.narrator.last_name, "Narrator")

    def test_hashtag_tags_override_default(self):
        v = {"id": "x", "title": "Story #weird #fiction", "desc": ""}
        b = _video_to_book(v, authors=[], tags=["DefaultTag"],
                           language="en")
        self.assertIn("weird", b.tags)
        self.assertNotIn("DefaultTag", b.tags)


class FakeYoutubeMixinSrc(YoutubePlaylistSource):
    """Subclass that yields canned books so we can hit search methods."""

    def __init__(self, books):
        super().__init__(
            playlist_url="http://x?list=1",
            authors=[],
            tags=[],
            language="en",
            min_runtime=0,
        )
        self._books = books

    def iterate_all(self):
        return iter(self._books)


class TestYtSourceMixinSearch(unittest.TestCase):
    def setUp(self):
        self.b1 = AudioBook(
            title="Dracula",
            authors=[BookAuthor(first_name="Bram", last_name="Stoker")],
            tags=["Horror"],
            narrator=AudiobookNarrator(first_name="Frank", last_name="Muller"),
        )
        self.b2 = AudioBook(
            title="Frankenstein",
            authors=[BookAuthor(first_name="Mary", last_name="Shelley")],
            tags=["Gothic"],
        )
        self.src = FakeYoutubeMixinSrc([self.b1, self.b2])

    def test_search_by_title(self):
        results = list(self.src.search_by_title("Dracula"))
        self.assertEqual(len(results), 1)

    def test_search_by_author(self):
        results = list(self.src.search_by_author("Stoker"))
        self.assertEqual(len(results), 1)

    def test_search_by_tag(self):
        results = list(self.src.search_by_tag("Horror"))
        self.assertEqual(len(results), 1)

    def test_search_by_narrator(self):
        results = list(self.src.search_by_narrator("Muller"))
        self.assertEqual(len(results), 1)

    def test_iterate_popular_alias(self):
        self.assertEqual(len(list(self.src.iterate_popular())), 2)


class TestYoutubeChannelSourceIterateAll(unittest.TestCase):
    def test_iterate_skips_short_and_blacklisted(self):
        videos = [
            {"id": "1", "title": "Short Video", "desc": "", "runtime": 60},
            {"id": "2", "title": "Bad Trailer Update", "desc": "",
             "runtime": 600},
            {"id": "3", "title": "Good Story by Author Name", "desc": "",
             "runtime": 600},
        ]
        src = YoutubeChannelSource(
            channel_url="http://x",
            authors=[],
            tags=[],
            language="en",
            min_runtime=120,
            title_blacklist=["trailer"],
        )
        with patch("audiobooker.scrappers.youtube._iter_channel_videos",
                   return_value=iter(videos)):
            results = list(src.iterate_all())
        # Only the 3rd video survives
        self.assertEqual(len(results), 1)
        self.assertIn("Good Story", results[0].title)


class TestYoutubePlaylistSourceIterateAll(unittest.TestCase):
    def test_iterate(self):
        videos = [
            {"id": "1", "title": "OK", "desc": "", "runtime": 600},
        ]
        src = YoutubePlaylistSource(
            playlist_url="http://x",
            authors=[],
            tags=[],
            language="en",
            min_runtime=60,
        )
        with patch("audiobooker.scrappers.youtube._iter_playlist_videos",
                   return_value=iter(videos)):
            results = list(src.iterate_all())
        self.assertEqual(len(results), 1)


class TestPreconfiguredChannels(unittest.TestCase):
    def test_cybrarian_constructs(self):
        src = TheCybrarian()
        self.assertIn("Cybrarian", src.channel_url)
        self.assertEqual(src.authors[0].last_name, "Howard")

    def test_horrorbabble_constructs(self):
        src = HorrorBabble()
        self.assertIn("HorrorBabble", src.channel_url)
        self.assertEqual(src.narrator.last_name, "Gordon")

    def test_dustytome_constructs(self):
        src = TheDustyTome()
        self.assertIn("DustyTome", src.channel_url)


def _renderer(video_id, title, length):
    return {"richItemRenderer": {"content": {"videoRenderer": {
        "videoId": video_id, "title": {"runs": [{"text": title}]},
        "lengthText": {"simpleText": length},
        "descriptionSnippet": {"runs": [{"text": "1897"}]},
    }}}}


def _channel_page(items):
    data = {"contents": {"twoColumnBrowseResultsRenderer": {"tabs": [{"tabRenderer": {
        "endpoint": {"commandMetadata": {"webCommandMetadata": {"url": "/@HorrorBabble/videos"}}},
        "content": {"richGridRenderer": {"contents": items}},
    }}]}}}
    return f"<html><script>var ytInitialData = {json.dumps(data)};</script></html>"


def _listing(cls, page=None, error=None):
    """The real tutubo class on a session that answers offline."""
    session = MagicMock()
    session.get.return_value = MagicMock(status_code=200, text=page, headers={})
    session.get.side_effect = error
    return lambda url: cls(url, session=session)


def _channel(source, **answer):
    with patch("audiobooker.scrappers.youtube._YTChannel", _listing(tutubo.Channel, **answer)):
        return list(source.iterate_all())


class TestYouTubeListings(unittest.TestCase):
    def test_a_channel_gives_its_books(self):
        page = _channel_page([_renderer("abc", "Dracula by Bram Stoker", "1:02:03"),
                              _renderer("short", "A Short One by Bram Stoker", "1:00")])
        for source in (HorrorBabble(), TheCybrarian()):
            books = _channel(source, page=page)
            book = books[0]
            self.assertEqual(book.runtime, 3723)
            self.assertEqual(book.streams, ["https://www.youtube.com/watch?v=abc"])
            self.assertIn("Dracula", book.title)
            self.assertEqual(book.year, 1897)

    def test_a_failed_request_raises_with_its_cause(self):
        error = OSError("refused")
        with self.assertRaises(ScrappingError) as raised:
            _channel(HorrorBabble(), error=error)
        self.assertIs(raised.exception.__cause__, error)

    def test_a_page_that_is_not_a_channel_raises(self):
        with self.assertRaises(ScrappingError):
            _channel(HorrorBabble(), page="<html>consent</html>")

    def test_a_channel_page_without_videos_raises(self):
        with self.assertRaises(ScrappingError):
            _channel(HorrorBabble(), page=_channel_page([]))

    def test_playlist_videos_without_titles_raise(self):
        source = YoutubePlaylistSource(playlist_url="https://www.youtube.com/playlist?list=PL1")
        listing = MagicMock()
        listing.return_value.videos = [tutubo.Video("abc", duration_seconds=600)]
        with patch("audiobooker.scrappers.youtube._YTPlaylist", listing):
            with self.assertRaises(ScrappingError):
                list(source.iterate_all())

    def test_a_playlist_with_titles_gives_its_books(self):
        source = YoutubePlaylistSource(playlist_url="https://www.youtube.com/playlist?list=PL1")
        listing = MagicMock()
        listing.return_value.videos = [tutubo.Video("abc", title="Dracula", duration_seconds=600)]
        with patch("audiobooker.scrappers.youtube._YTPlaylist", listing):
            self.assertEqual([(b.title, b.runtime) for b in source.iterate_all()], [("Dracula", 600)])


if __name__ == "__main__":
    unittest.main()
