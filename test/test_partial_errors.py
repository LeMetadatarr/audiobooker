"""A search that reads several parts yields what the good parts give, then raises
one :class:`ScrappingError` that names the failed ones. No network."""
import asyncio
import json
import socket
import threading
from unittest.mock import patch

import pytest
from click.testing import CliRunner

import audiobooker
from audiobooker.search import search_by_title
from audiobooker.base import AudioBook, BookAuthor
from audiobooker.exceptions import ScrappingError
from audiobooker.cli import cli
from audiobooker.index import BookIndex
from audiobooker.index import main as index_main
from audiobooker.scrappers import AudioBookSource, librivox, youtube
from audiobooker.scrappers.audioanarchy import AudioAnarchy
from audiobooker.scrappers.darkerprojects import DarkerProjects
from audiobooker.scrappers.goldenaudiobooks import GoldenAudioBooks
from audiobooker.scrappers.hpaudiotales import HPTalesAudioBooks
from audiobooker.scrappers.librivox import Librivox
from audiobooker.scrappers.loyalbooks import LoyalBooks, from_rss
from test_search_requests import (AA, DARKER, GOLDEN, HP, LOYAL, SITEMAPS, Loyal, Site,
                                  _anarchy, _book, _listing, _urlset)


def _drain(books):
    """The books given, and the error that ended them or ``None``."""
    got = []
    try:
        for book in books:
            got.append(book)
    except ScrappingError as exc:
        return got, exc
    return got, None


def _books(cls, site, method, *args):
    with patch.object(AudioBookSource, "session", site):
        return _drain(getattr(cls(), method)(*args))


class Api:
    """LibriVox that answers 500 to every author request."""
    headers = {}

    def get(self, url, params=None, **kwargs):
        record = {"id": "1", "title": "Emma", "authors": [{"first_name": "Jane", "last_name": "Austen"}]}

        class Reply:
            status_code = 500 if "author" in params else 200

            def json(self):
                return {"error": "server"} if "author" in params else {"books": [record]}

        return Reply()


def test_librivox_keeps_the_title_hit_when_the_author_request_fails():
    got, error = _drain(Librivox(session=Api()).search("Emma"))
    assert [b.title for b in got] == ["Emma"]
    assert "search_by_author" in str(error) and "500" in str(error)


def test_a_caller_that_takes_the_first_hit_sees_no_error():
    assert next(iter(Librivox(session=Api()).search("Emma"))).title == "Emma"


def test_librivox_asks_the_other_title_patterns_after_a_failed_one():
    class Flaky(Api):
        def get(self, url, params=None, **kwargs):
            if params.get("title") == "Emma":
                raise OSError("timed out")
            return super().get(url, params, **kwargs)

    got, error = _drain(Librivox(session=Flaky()).search_by_title("Emma"))
    assert [b.title for b in got] == ["Emma"] and "timed out" in str(error)


def _golden(**answers):
    """Three books called King, the answers of some replaced."""
    urls = [f"{GOLDEN}/{n}/" for n in "abc"]
    pages = {u: _book(u, f"King {u[-2]}") for u in urls}
    pages[f"{GOLDEN}/?s=king"] = _listing({u: f"King {u[-2]}" for u in urls})
    pages[SITEMAPS["golden"]] = _urlset(urls)
    pages.update({f"{GOLDEN}/{name}/": answer for name, answer in answers.items()})
    return urls, Site(pages)


@pytest.mark.parametrize("method, args", [("search", ["king"]), ("search_by_title", ["king"]), ("iterate_all", [])])
def test_a_failed_book_page_costs_that_book_only(method, args, caplog):
    urls, site = _golden(b=503)
    got, error = _books(GoldenAudioBooks, site, method, *args)
    assert [b.title for b in got] == ["King a", "King c"]
    assert error is None
    assert urls[1] in caplog.text and "1 of 3 book pages failed" in caplog.text
    assert site.asked.count(urls[1]) == 1


def test_a_failed_results_page_leaves_the_books_of_the_catalogue():
    urls, site = _golden()
    site.pages[f"{GOLDEN}/?s=king"] = 503
    got, error = _books(GoldenAudioBooks, site, "search_by_title", "king")
    assert [b.title for b in got] == ["King a", "King b", "King c"]
    assert f"{GOLDEN}/?s=king" in str(error) or f"{GOLDEN}/" in str(error)


def test_a_failed_sitemap_of_the_index_costs_its_books_only():
    urls, site = _golden()
    good, bad = f"{GOLDEN}/good.xml", f"{GOLDEN}/bad.xml"
    site.pages[SITEMAPS["golden"]] = (
        f"<sitemapindex><sitemap><loc>{bad}</loc></sitemap><sitemap><loc>{good}</loc></sitemap></sitemapindex>")
    site.pages[good], site.pages[bad] = _urlset(urls), 503
    got, error = _books(GoldenAudioBooks, site, "iterate_all")
    assert len(got) == 3 and bad in str(error)


def test_a_dead_site_is_given_up_after_ten_pages_in_a_row():
    urls = [f"{GOLDEN}/{n}/" for n in range(40)]
    site = Site({SITEMAPS["golden"]: _urlset(urls), **{u: 503 for u in urls}})
    got, error = _books(GoldenAudioBooks, site, "iterate_all")
    assert got == [] and error and len(site.asked) == 11


def test_a_failed_loyalbooks_feed_costs_that_book_only(caplog):
    urls = [f"http://www.loyalbooks.com/book/emma-{n}" for n in range(6)]
    site = Loyal({u.split("/")[-1]: f"Emma {u[-1]}" for u in urls})
    site.pages[f"{LOYAL}/sitemap.xml"] = _urlset(urls)
    site.pages[f"{urls[1]}/feed"] = 503
    got, error = _books(LoyalBooks, site, "search", "emma")
    assert [b.title for b in got] == ["Emma 0", "Emma 2", "Emma 3", "Emma 4", "Emma 5"]
    assert error is None and urls[1] in caplog.text and "1 of 6 book pages failed" in caplog.text


def test_a_failed_genre_page_leaves_the_other_genres():
    site = Loyal()
    book = "http://www.loyalbooks.com/book/x"
    site.pages[f"{LOYAL}/genre/Fiction"] = 503
    site.pages[f"{LOYAL}/genre/Historical_Fiction"] = f'<a href="{book}">x</a>'
    got, error = _books(LoyalBooks, site, "search_by_tag", "historical fiction")
    assert len(got) == 1 and "genre/Fiction" in str(error)


@pytest.mark.parametrize("part", ["section", "book page"])
def test_a_failed_audio_anarchy_page_leaves_the_others(part, caplog):
    failed = AA if part == "section" else _anarchy()[0][0]
    urls, site = _anarchy(**{failed: 503})
    got, error = _books(AudioAnarchy, site, "search", "anarchy")
    assert len(got) == (1 if part == "section" else len(urls))
    assert failed in (str(error) if part == "section" else caplog.text)
    assert (error is None) == (part != "section")


def test_a_source_whose_book_pages_all_fail_raises():
    urls, site = _golden(a=503, b=503, c=503)
    got, error = _books(GoldenAudioBooks, site, "iterate_all")
    assert got == [] and all(url in str(error) for url in urls)


def test_a_list_of_a_search_keeps_the_books_beside_a_bad_page():
    urls, site = _golden(b=503)
    with patch.object(AudioBookSource, "session", site):
        assert [b.title for b in list(GoldenAudioBooks().search("king"))] == ["King a", "King c"]


def test_youtube_gives_the_held_back_hits_before_it_raises():
    class Channel(youtube.YoutubeChannelSource):
        def _hits(self, query, match, configured=()):
            yield AudioBook(title="Other", authors=[BookAuthor(last_name="Emma")], streams=["a"])
            raise ScrappingError("listing failed")

    got, error = _drain(Channel(channel_url="u").search("Emma"))
    assert [b.title for b in got] == ["Other"] and "listing failed" in str(error)


class _Broken(AudioBookSource):
    def iterate_all(self):
        raise ScrappingError("down")


class _Fine(AudioBookSource):
    def iterate_all(self):
        yield AudioBook(title="Emma", streams=["a"])


class _Stuck(AudioBookSource):
    def iterate_all(self):
        threading.Event().wait(5)
        yield from ()


def test_the_parallel_search_says_which_source_did_not_finish(caplog):
    books = list(search_by_title("Emma", sources=[_Fine(), _Broken(), _Stuck()], timeout=0.5))
    assert [b.title for b in books] == ["Emma"]
    assert "_Broken" in caplog.text and "_Stuck" in caplog.text


@pytest.fixture(params=["short body", "cut chunk", "no status line"])
def cut(request):
    """The address of a server that cuts its answer."""
    answer = {"short body": b"HTTP/1.1 200 OK\r\nContent-Length: 900\r\n\r\n<rss>",
              "cut chunk": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n100\r\n<rss>",
              "no status line": b"garbage\r\n"}[request.param]
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()

    def run():
        while True:
            try:
                client, _ = server.accept()
            except OSError:
                return
            client.recv(4096)
            client.sendall(answer)
            client.close()

    threading.Thread(target=run, daemon=True).start()
    yield f"http://127.0.0.1:{server.getsockname()[1]}/"
    server.close()


@pytest.mark.parametrize("read", [
    lambda url: list(from_rss(url)),
    lambda url: AudioBookSource()._get(url),
    lambda url: librivox._api_get({"title": "x"}),
], ids=["loyalbooks feed", "html source page", "librivox"])
def test_a_cut_answer_raises_a_scrapping_error(cut, read, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(librivox, "_API", cut)
    with pytest.raises(ScrappingError):
        read(cut)


def test_a_good_sitemap_between_failed_ones_starts_the_count_again():
    urls, site = _golden()
    good = [f"{GOLDEN}/good{i}.xml" for i in range(12)]
    bad = [f"{GOLDEN}/bad{i}.xml" for i in range(12)]
    locs = "".join(f"<sitemap><loc>{loc}</loc></sitemap>" for pair in zip(bad, good) for loc in pair)
    site.pages[SITEMAPS["golden"]] = f"<sitemapindex>{locs}</sitemapindex>"
    for loc in bad:
        site.pages[loc] = 503
    for loc in good:
        site.pages[loc] = _urlset(urls)
    got, error = _books(GoldenAudioBooks, site, "iterate_all")
    assert "12 part(s) failed" in str(error)
    assert all(loc in site.asked for loc in good)


def test_when_every_source_fails_the_search_raises_and_names_each():
    with pytest.raises(ScrappingError) as error:
        list(search_by_title("Emma", sources=[_Broken(), _Stuck()], timeout=0.5))
    assert "_Broken: down" in str(error.value)
    assert "_Stuck: no full answer within 0.5s" in str(error.value)


def test_a_source_that_answers_with_nothing_is_no_failure():
    class Empty(AudioBookSource):
        def iterate_all(self):
            yield from ()

    assert list(search_by_title("Emma", sources=[Empty(), _Broken()])) == []


def test_the_hits_of_failed_sources_come_before_the_error():
    class Cut(AudioBookSource):
        def iterate_all(self):
            yield AudioBook(title="Emma", streams=["a"])
            raise ScrappingError("cut")

    got, error = _drain(search_by_title("Emma", sources=[Cut()]))
    assert [b.title for b in got] == ["Emma"] and "Cut: cut" in str(error)


def test_two_channels_are_named_apart(caplog):
    class Channel(youtube.YoutubeChannelSource):
        def iterate_all(self):
            raise ScrappingError("down")

    sources = [Channel(channel_url="https://youtube.example/@a"), Channel(channel_url="https://youtube.example/@b")]
    with pytest.raises(ScrappingError) as error:
        list(search_by_title("Emma", sources=sources))
    for url in ("@a", "@b"):
        assert url in str(error.value) and url in caplog.text


def test_two_sources_of_one_class_are_named_apart():
    with pytest.raises(ScrappingError, match="_Broken #1.*_Broken #2"):
        list(search_by_title("Emma", sources=[_Broken(), _Broken()]))


@pytest.mark.parametrize("method", ["search", "search_by_title"])
def test_a_search_whose_only_hit_is_a_failed_page_raises(method):
    urls, site = _golden()
    bad = f"{GOLDEN}/dracula/"
    site.pages[bad] = 503
    site.pages[f"{GOLDEN}/?s=dracula"] = _listing({bad: "Dracula"})
    site.pages[SITEMAPS["golden"]] = _urlset([bad, *urls])
    got, error = _books(GoldenAudioBooks, site, method, "dracula")
    assert got == [] and bad in str(error)


def test_a_search_by_tag_over_the_catalogue_raises_without_a_hit():
    urls, site = _golden(b=503)
    got, error = _books(GoldenAudioBooks, site, "search_by_tag", "qzxqzx")
    assert got == [] and urls[1] in str(error)


def test_an_audio_anarchy_search_without_a_hit_raises_for_a_failed_page():
    failed = _anarchy()[0][0]
    urls, site = _anarchy(**{failed: 503})
    got, error = _books(AudioAnarchy, site, "search", "qzxqzxqzx")
    assert got == [] and failed in str(error)


class _Shelf(AudioBookSource):
    """One book, and one page that fails: the searches of the base class."""

    iterate_popular = search_by_narrator = lambda self, *args: iter([])

    def _catalogue(self, failed):
        failed.ok(True)
        yield AudioBook(title="Emma", streams=["a"])
        failed.skip("http://x/bad", ScrappingError("503"))


@pytest.mark.parametrize("query, titles", [("Emma", ["Emma"]), ("qzxqzx", [])])
def test_the_base_search_raises_only_without_a_hit(query, titles):
    got, error = _drain(_Shelf().search(query))
    assert [b.title for b in got] == titles
    assert (error is None) == bool(titles)


@pytest.mark.parametrize("method, arg", [("iterate_by_author", "qzxqzx"), ("iterate_by_tag", "qzxqzx")])
def test_a_filtered_listing_without_a_hit_raises_for_a_failed_page(method, arg):
    urls, site = _golden(b=503)
    got, error = _books(GoldenAudioBooks, site, method, arg)
    assert got == [] and urls[1] in str(error)


def _rebuild(index, cls, site):
    with patch.object(AudioBookSource, "session", site):
        index.build(sources=[cls()], progress=False)
    return sorted(book.title for book in index.iterate_all())


def test_a_rebuild_with_a_failed_page_keeps_the_old_records(tmp_path, caplog):
    urls, site = _golden()
    with BookIndex(tmp_path / "index.db") as index:
        books = _rebuild(index, GoldenAudioBooks, site)
        assert books == ["King a", "King b", "King c"]
        site.pages[urls[1]] = 503
        assert _rebuild(index, GoldenAudioBooks, site) == books
        assert "1 page(s) skipped" in caplog.text
        site.pages[urls[1]] = 404  # gone: it leaves at a clean build
        assert _rebuild(index, GoldenAudioBooks, site) == ["King a", "King c"]


def test_a_rebuild_of_loyalbooks_with_a_failed_feed_keeps_the_old_records(tmp_path):
    urls = [f"http://www.loyalbooks.com/book/emma-{n}" for n in range(3)]
    site = Loyal({u.split("/")[-1]: f"Emma {u[-1]}" for u in urls})
    site.pages[f"{LOYAL}/sitemap.xml"] = _urlset(urls)
    with BookIndex(tmp_path / "index.db") as index:
        books = _rebuild(index, LoyalBooks, site)
        assert len(books) == 3
        site.pages[f"{urls[1]}/feed"] = 503
        assert _rebuild(index, LoyalBooks, site) == books


@pytest.mark.parametrize("entry", ["click", "module"])
def test_index_build_with_a_skipped_page_saves_and_exits_1(entry, tmp_path, capsys):
    urls, site = _golden(b=503)
    db = str(tmp_path / "index.db")
    with patch.object(AudioBookSource, "session", site):
        if entry == "click":
            with patch("audiobooker.cli._resolve_sources", return_value=[GoldenAudioBooks()]):
                result = CliRunner().invoke(cli, ["index", "--db", db, "build", "-s", "golden"])
            code, out = result.exit_code, result.output
        else:
            with patch("audiobooker.index._resolve_sources", return_value=[GoldenAudioBooks()]), \
                    patch("sys.argv", ["index", "--db", db, "build", "--sources", "golden"]):
                code = 0
                try:
                    index_main()
                except SystemExit as exc:
                    code = exc.code
            out = capsys.readouterr().out
    assert code == 1 and "1 page(s) skipped" in out
    with BookIndex(db) as index:
        assert sorted(b.title for b in index.iterate_all()) == ["King a", "King c"]


@pytest.mark.parametrize("entry", ["click", "module"])
def test_index_update_with_a_skipped_page_saves_all_and_exits_1(entry, tmp_path, capsys):
    class Other:
        def iterate_all(self):
            yield AudioBook(title="Other", streams=["a"])

    urls, site = _golden(b=503)
    db = str(tmp_path / "index.db")
    found = [GoldenAudioBooks(), Other()]
    with patch.object(AudioBookSource, "session", site):
        if entry == "click":
            with patch("audiobooker.cli._resolve_sources", return_value=found):
                result = CliRunner().invoke(cli, ["index", "--db", db, "update", "-s", "golden"])
            code, out = result.exit_code, result.output
        else:
            with patch("audiobooker.index._resolve_sources", return_value=found), \
                    patch("sys.argv", ["index", "--db", db, "update", "--sources", "golden"]):
                code = 0
                try:
                    index_main()
                except SystemExit as exc:
                    code = exc.code
            out = capsys.readouterr().out
    assert code == 1 and "1 page(s) skipped" in out
    with BookIndex(db) as index:
        assert sorted(b.title for b in index.iterate_all()) == ["King a", "King c", "Other"]


def _listing_of(site):
    return [book.title for book in GoldenAudioBooks(session=site).iterate_all()]


def test_skipped_pages_names_the_pages_that_a_listing_left_out():
    urls, site = _golden(b=503)
    with audiobooker.skipped_pages() as skipped:
        assert len(_listing_of(site)) == 2
    assert skipped == [urls[1]]


@pytest.mark.parametrize("answer", [404, None])
def test_skipped_pages_is_empty_for_a_complete_listing(answer):
    _, site = _golden(**({"b": answer} if answer else {}))
    with audiobooker.skipped_pages() as skipped:
        _listing_of(site)
    assert skipped == []


def test_skipped_pages_holds_for_a_listing_read_in_a_worker_thread():
    urls, site = _golden(b=503)

    async def sync():
        with audiobooker.skipped_pages() as skipped:
            await asyncio.to_thread(_listing_of, site)
        return skipped

    assert asyncio.run(sync()) == [urls[1]]


def test_two_listings_at_the_same_time_do_not_mix_their_skipped_pages():
    urls, broken = _golden(b=503)
    _, whole = _golden()

    async def sync(site):
        with audiobooker.skipped_pages() as skipped:
            await asyncio.to_thread(_listing_of, site)
        return skipped

    async def both():
        return await asyncio.gather(sync(broken), sync(whole))

    assert asyncio.run(both()) == [[urls[1]], []]


def test_skipped_pages_around_an_index_build_sees_the_pages_too(tmp_path):
    urls, site = _golden(b=503)
    with BookIndex(tmp_path / "index.db") as index, audiobooker.skipped_pages() as skipped:
        index.build(sources=[GoldenAudioBooks(session=site)], progress=False)
    assert skipped == [urls[1]]


def test_skipped_pages_sees_the_pages_of_a_search_over_the_sources():
    urls, site = _golden(b=503)
    with audiobooker.skipped_pages() as skipped:
        books = list(search_by_title("king", sources=[GoldenAudioBooks(session=site)]))
    assert len(books) == 2 and skipped == [urls[1]]


@pytest.mark.parametrize("sitemap, titles", [
    ("<urlset></urlset>", []),
    (_urlset([f"{GOLDEN}/a/", f"{GOLDEN}/b/"])[:-len("</url></urlset>")], ["King a", "King b"]),
])
def test_a_listing_raises_after_an_empty_or_a_cut_sitemap(sitemap, titles):
    _, site = _golden()
    site.pages[SITEMAPS["golden"]] = sitemap
    got, error = _drain(GoldenAudioBooks(session=site).iterate_all())
    assert [b.title for b in got] == titles
    assert "sitemap" in str(error)


def test_an_empty_sitemap_in_an_index_is_no_failure():
    urls, site = _golden()
    site.pages[SITEMAPS["golden"]] = (
        f"<sitemapindex><loc>{GOLDEN}/none.xml</loc><loc>{GOLDEN}/post.xml</loc></sitemapindex>")
    site.pages[f"{GOLDEN}/none.xml"] = "<urlset></urlset>"
    site.pages[f"{GOLDEN}/post.xml"] = _urlset(urls)
    got, error = _drain(GoldenAudioBooks(session=site).iterate_all())
    assert len(got) == 3 and error is None


@pytest.mark.parametrize("cls, home", [(GoldenAudioBooks, GOLDEN), (DarkerProjects, DARKER), (HPTalesAudioBooks, HP)])
def test_a_front_page_without_a_book_raises(cls, home):
    site = Site({home: f'<html><body class="home"><a href="{home}/contact/">Contact</a></body></html>',
                 f"{home}/contact/": '<html><body class="page"><h1>Contact</h1></body></html>'})
    got, error = _drain(cls(session=site).iterate_popular())
    assert got == [] and error is not None


def test_a_post_cut_before_its_audio_is_a_skipped_page():
    urls, site = _golden()
    site.pages[urls[1]] = _book(urls[1], "King b").split("<audio>")[0]
    with audiobooker.skipped_pages() as skipped:
        assert len(_listing_of(site)) == 2
    assert skipped == [urls[1]]


def test_a_whole_post_without_audio_is_no_book():
    urls, site = _golden()
    head, tail = _book(urls[1], "King b").split("<audio>")
    site.pages[urls[1]] = head + tail.split("</audio>")[1].split('<div class="audioigniter')[0] + "</body></html>"
    with audiobooker.skipped_pages() as skipped:
        assert len(_listing_of(site)) == 2
    assert skipped == []


LOYAL_FEED = "<rss><channel><title>Emma by Jane Austen</title>"


@pytest.mark.parametrize("feed, missing", [(LOYAL_FEED, 1), (LOYAL_FEED + "</channel></rss>", 0)])
def test_a_feed_cut_before_its_first_entry_is_a_skipped_page(feed, missing):
    urls = [f"{LOYAL}/book/emma-{n}" for n in range(2)]
    site = Loyal()
    site.pages[f"{LOYAL}/sitemap.xml"] = _urlset(urls)
    site.pages[f"{urls[0]}/feed"] = feed
    with audiobooker.skipped_pages() as skipped:
        assert len(list(LoyalBooks(session=site).iterate_all())) == 1
    assert skipped == [urls[0]][:missing]


@pytest.mark.parametrize("method, args", [("iterate_all", []), ("search", ["emma"])])
def test_a_cut_sitemap_of_loyalbooks_raises_after_its_books(method, args):
    urls = [f"{LOYAL}/book/emma-{n}" for n in range(2)]
    site = Loyal()
    site.pages[f"{LOYAL}/sitemap.xml"] = _urlset(urls)[:-len("</urlset>")]
    got, error = _drain(getattr(LoyalBooks(session=site), method)(*args))
    assert len(got) == 2 and "sitemap" in str(error)


def _cut(page, link):
    """*page* up to the end of its first *link*."""
    head, tail = page.split(link, 1)
    return head + link + tail.split("</a>")[0] + "</a>"


def test_a_cut_front_page_raises_after_its_books():
    urls, site = _golden()
    page = '<html><body class="home">' + "".join(f'<a href="{u}">King</a>' for u in urls) + "</body></html>"
    site.pages[GOLDEN] = _cut(page, urls[0])
    got, error = _drain(GoldenAudioBooks(session=site).iterate_popular())
    assert [b.title for b in got] == ["King a"] and "cut" in str(error)
    site.pages[GOLDEN] = page
    got, error = _drain(GoldenAudioBooks(session=site).iterate_popular())
    assert len(got) == 3 and error is None


def test_a_cut_front_page_of_loyalbooks_raises_after_its_books():
    page = "<html><body>" + "".join(f'<a href="/book/emma-{n}">Emma</a>' for n in range(2)) + "</body></html>"
    site = Loyal()
    site.pages[LOYAL] = _cut(page, "/book/emma-0")
    got, error = _drain(LoyalBooks(session=site).iterate_popular())
    assert len(got) == 1 and "cut" in str(error)
    site.pages[LOYAL] = page
    got, error = _drain(LoyalBooks(session=site).iterate_popular())
    assert len(got) == 2 and error is None


def test_a_cut_results_page_raises_after_its_books():
    urls, site = _golden()
    page = f"{GOLDEN}/?s=king"
    site.pages[page] = _cut(site.pages[page], urls[0])
    got, error = _drain(GoldenAudioBooks(session=site).search("king"))
    assert "King a" in [b.title for b in got] and "cut" in str(error)


def test_a_cut_page_of_the_kind_page_is_a_skipped_page():
    urls, site = _golden()
    site.pages[urls[1]] = '<html><body class="page"><h1>King b</h1>'
    with audiobooker.skipped_pages() as skipped:
        assert len(_listing_of(site)) == 2
    assert skipped == [urls[1]]


def test_a_cut_section_of_audio_anarchy_raises_after_its_books():
    urls, site = _anarchy()
    first = urls[0].removeprefix(AA + "/")
    site.pages[AA] = _cut(site.pages[AA], first)
    got, error = _drain(AudioAnarchy(session=site).iterate_all())
    assert len(got) == 2 and "cut" in str(error)  # the first of the cut section and the radio play
