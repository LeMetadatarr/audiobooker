"""A search reads the pages of its hits only, and a failed page raises. No network.

``fixtures/search/live`` holds recorded pages of each source, cut to the body
without scripts, styles and site chrome. Other book pages are minimal stand-ins.
"""
import json
import re
import threading
import time
from itertools import islice
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from bs4 import BeautifulSoup
from rapidfuzz import fuzz

from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource, _matches
from audiobooker.scrappers.audioanarchy import AudioAnarchy
from audiobooker.scrappers.darkerprojects import DarkerProjects
from audiobooker.scrappers.goldenaudiobooks import GoldenAudioBooks
from audiobooker.scrappers.hpaudiotales import HPTalesAudioBooks
from audiobooker.scrappers.loyalbooks import LoyalBooks
from audiobooker.scrappers.stephenkingaudiobooks import StephenKingAudioBooks
from audiobooker.scrappers.wordpress import WordPressSource

FIXTURES = Path(__file__).parent / "fixtures" / "search" / "live"
GOLDEN = "https://goldenaudiobooks.com"
SK = "https://stephenkingaudiobooks.com"
HP = "https://hpaudiotales.com"
DARKER = "https://darkerprojects.com"
AA = "https://www.audioanarchy.org"
LOYAL = "https://www.loyalbooks.com"
# what a challenge page looks like: status 200 and none of the site's markup
CHALLENGE = "<html><head><title>Just a moment...</title></head><body><div></div></body></html>"

# source, address, class of the book heading, recorded results page, the page
# for no result, and a query with 10 or more hits
SITES = {
    "golden": (GoldenAudioBooks, GOLDEN, "title-page", "golden_king1", "golden_none", "king"),
    "sk": (StephenKingAudioBooks, SK, "title-page", "sk_it1", "sk_none", "stephen king"),
    "hp": (HPTalesAudioBooks, HP, "entry-title", "hp_harry1", "hp_none", "harry potter"),
    "darker": (DarkerProjects, DARKER, "entry-title", "darker_star1", "darker_none", "st"),
}
SITEMAPS = {
    "golden": f"{GOLDEN}/sitemap_index.xml",
    "sk": f"{SK}/wp-sitemap-posts-post-1.xml",
    "hp": f"{HP}/wp-sitemap-posts-post-1.xml",
    "darker": f"{DARKER}/wp-sitemap-posts-post-1.xml",
}


def _fixture(name, ext="html"):
    return (FIXTURES / f"{name}.{ext}").read_text()


def _posts(name):
    """``url: title`` of a recorded results page."""
    soup = BeautifulSoup(_fixture(name), "html.parser")
    links = (a.select_one("h2 a[href], h4 a[href]") for a in soup.find_all("article"))
    return {a["href"]: a.get_text(strip=True).replace("\xa0", " ") for a in links if a}


def _listing(posts):
    articles = "".join(f'<article><h2><a href="{u}">{t}</a></h2></article>' for u, t in posts.items())
    return f'<body class="search {"search-results" if posts else "search-no-results"}">{articles}</body></html>'


def _urlset(urls):
    return "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>"


def _book(url, title, heading="title-page"):
    return (f'<html><head><title>{title}</title></head><body class="single"><h1 class="{heading}">{title}</h1>'
            f'<span class="post-meta-category">King</span>'
            f'<div class="post-single clearfix"><p>d</p><audio><a href="{url}1.mp3">{url}</a></audio></div>'
            f'<div class="audioigniter-root" data-tracks-url="{url}tracks"></div></body></html>')


class Site:
    """A session that answers from ``pages`` and records each URL. A page is a
    text, an HTTP status, or an exception. An unknown URL gives an empty page."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def answer(self, url):
        if url.endswith("/tracks") or url.endswith("tracks"):
            return json.dumps([{"audio": url[:-len("tracks")]}])
        return ""

    def get(self, url, params=None, **kwargs):
        if params and "s" in params:
            url = f"{url}?s={params['s']}"
        self.asked.append(url)
        page = self.pages[url] if url in self.pages else self.answer(url)
        if isinstance(page, Exception):
            raise page
        status = page if isinstance(page, int) else 200
        text = "" if isinstance(page, int) else page
        resp = MagicMock(status_code=status, text=text, content=text.encode())
        resp.json.side_effect = lambda: json.loads(text)
        if status >= 400:
            resp.raise_for_status.side_effect = OSError(str(status))
        return resp


def _run(cls, site, method, *args):
    with patch.object(AudioBookSource, "session", site):
        return list(getattr(cls(), method)(*args))


def _first(cls, site, method, query, count):
    with patch.object(AudioBookSource, "session", site):
        books = getattr(cls(), method)(query)
        first = list(islice(books, count))
        books.close()
        return first


def _site(base, query, heading, *listings, empty="golden_none"):
    """The recorded result pages in order, then an empty one, and a book per post."""
    pages = {}
    sitemap = next(SITEMAPS[n] for n, site in SITES.items() if site[1] == base)
    listed = [url for name in listings for url in _posts(name)]
    pages[sitemap] = _urlset(listed)
    for number, name in enumerate(listings + (empty,), start=1):
        page = re.sub(r'(/page/\d+/\?s=)[^"]*', rf"\g<1>{query}", _fixture(name))  # the links name the recorded query
        pages[f"{base}/?s={query}" if number == 1 else f"{base}/page/{number}/?s={query}"] = page
        for url, title in _posts(name).items():
            pages[url] = _book(url, title, heading)
    return Site(pages)


def _golden(query):
    return _site(GOLDEN, query, "title-page", "golden_king1", "golden_king2", "golden_king3")


# every live title of three "king" result pages with a word that starts "king" in title or author
KING = [
    "The Wolf King", "The Veiled Kingdom", "The Ashes and the Star-Cursed King", "King of Sloth",
    "Gin Fling", "Bourbon Bliss", "Highball Rush", "Homecoming King", "Stop People Pleasing",
    "Fairy Tale", "Gwendy\u2019s Final Task (Online)", "The Killings at Kingfisher Hill",
    "How to Defeat a Demon King in Ten Easy Steps", "A Kingdom of Flesh and Fire", "The Fisher King",
    "Kingdom of the Wicked", "Later", "King\u2019s Cage", "Deviant King", "Deacon King Kong",
    "King James Version The Complete Old & New Testament", "The Poisonwood Bible", "The Way of Kings",
    "The Last Kingdom", "Siddhartha\u2019s Brain", "Beauty\u2019s Kingdom", "End of Watch", "Mr. Mercedes",
    "A King\u2019s Ransom", "The Return of the King", "A Clash of Kings", "Revival", "Cujo",
    "The Long Walk", "Blockade Billy", "UR", "Under the Dome Free", "Throttle", "Morality",
    "Just After Sunset", "Duma Key", "Blaze", "Lisey\u2019s Story", "Cell",
]


def test_a_word_of_the_title_or_the_author_is_a_hit():
    titles = [b.title for b in _run(GoldenAudioBooks, _golden("king"), "search", "king")]
    assert titles[:len(KING)] == KING  # the approximate matches follow


@pytest.mark.parametrize("title", ["UR", "Blaze", "Cell"])
@pytest.mark.parametrize("method", ["search", "search_by_title"])
def test_a_short_exact_title_is_found(method, title):
    assert [b.title for b in _run(GoldenAudioBooks, _golden(title), method, title)][0] == title


def test_a_two_letter_title_is_found():
    titles = [b.title for b in _run(StephenKingAudioBooks, _site(SK, "It", "title-page", "sk_it1"),
                                    "search_by_title", "It")]
    assert "Stephen King \u2013 It" in titles
    assert "it" in titles[0].lower().split()


def test_a_one_word_title_is_found_on_golden():
    site = _site(GOLDEN, "dune", "title-page", "golden_dune")
    assert "Dune (Free Online)" in [b.title for b in _run(GoldenAudioBooks, site, "search_by_title", "dune")]


def test_an_author_search_takes_the_authors_only():
    titles = [b.title for b in _run(GoldenAudioBooks, _golden("kingsley"), "search_by_author", "kingsley")]
    assert titles[:3] == ["Gin Fling", "Bourbon Bliss", "Highball Rush"]


@pytest.mark.parametrize("name", ["golden", "sk", "hp"])
def test_the_next_results_page_of_each_site_is_read(name):
    cls, base, heading, listing, none, query = SITES[name]
    site = _site(base, query, heading, listing, empty=none)
    _run(cls, site, "search", query)
    assert [u for u in site.asked if "?s=" in u] == [f"{base}/?s={query}", f"{base}/page/2/?s={query}"]


@pytest.mark.parametrize("name", SITES)
def test_ten_books_cost_one_results_page_and_ten_book_pages(name):
    cls, base, heading, listing, none, query = SITES[name]
    site = _site(base, query, heading, listing, empty=none)
    assert len(_first(cls, site, "search", query, 10)) == 10
    pages = [u for u in site.asked if not u.endswith("tracks")]
    assert len(pages) == 11
    assert len(site.asked) - 11 == (10 if name == "hp" else 0)


@pytest.mark.parametrize("name", SITES)
def test_no_result_reads_the_search_and_then_each_listed_address_once(name):
    cls, base, *_, none, _ = SITES[name]
    url = f"{base}/gone/"
    site = Site({f"{base}/?s=qzxqzxqzx": _fixture(none), SITEMAPS[name]: _urlset([url, url]), url: 404})
    assert _run(cls, site, "search", "qzxqzxqzx") == []
    # StephenKingAudioBooks takes its approximate matches from the site's search
    rest = [] if name == "sk" else [SITEMAPS[name], url]
    assert site.asked == [f"{base}/?s=qzxqzxqzx"] + rest


def test_the_site_is_asked_shorter_queries_without_a_leading_article():
    sent = ["zzzzzz of qqqq", "zzzzzz qqqq", "zzzzzz", "qqqq"]
    site = Site({f"{GOLDEN}/?s={q}": _fixture("golden_none") for q in sent})
    site.pages[SITEMAPS["golden"]] = _urlset([GOLDEN])
    assert _run(GoldenAudioBooks, site, "search", "a zzzzzz of: qqqq") == []
    assert site.asked == [f"{GOLDEN}/?s={q}" for q in sent] + [SITEMAPS["golden"]]


class WordPress(Site):
    """``?s=`` as the live sites answer it: each word must be in the post title,
    single letters do not count, and a word with a sign finds nothing."""

    def __init__(self, base, posts, books):
        super().__init__(books)
        self.base, self.posts = base, posts

    def answer(self, url):
        if url in SITEMAPS.values():
            return _urlset(self.posts)
        if not url.startswith(f"{self.base}/?s="):
            return super().answer(url)
        terms = url.split("?s=", 1)[1].lower().split()
        terms = [t for t in terms if not re.fullmatch("[a-z]", t)] or terms
        hits = {u: t for u, t in self.posts.items()
                if all(re.fullmatch(r"\w+", w) and w in t.lower() for w in terms)}
        return _listing(hits)


@pytest.mark.parametrize("name, listings", [
    ("golden", ["golden_king1", "golden_king2", "golden_king3", "golden_dune"]),
    ("sk", ["sk_it1"]),
    ("hp", ["hp_harry1"]),
    ("darker", ["darker_star1"]),
])
def test_each_listed_book_is_found_again_by_its_title(name, listings):
    cls, base, heading = SITES[name][:3]
    posts = {u: t for listing in listings for u, t in _posts(listing).items()}
    # DarkerProjects takes the book title from <title>, which ends with the site name
    suffix = " \u2013 Darker Projects" if name == "darker" else ""
    books = {u: _book(u, t + suffix, heading) for u, t in posts.items()}
    lost = []
    for url in posts:
        with patch.object(AudioBookSource, "session", WordPress(base, posts, books)):
            book = cls()._book(url)
            if book and not any(b.streams == book.streams for b in cls().search_by_title(book.title)):
                lost.append(book.title)
    assert lost == []


@pytest.mark.parametrize("name, listing, book, part", [
    ("golden", "golden_king3", "golden_book", "-ur-"),
    ("sk", "sk_it1", "sk_book", "/it-book/"),
    ("hp", "hp_harry1", "hp_book", "goblet-of-fire"),
    ("darker", "darker_star1", "darker_book", "ships-and-stars"),
])
def test_a_recorded_book_page_is_read(name, listing, book, part):
    cls = SITES[name][0]
    url, title = next((u, t) for u, t in _posts(listing).items() if part in u)
    page = _fixture(book).replace("https://hpaudiotales.com/?audioigniter_playlist_id=684", "http://x/list")
    site = Site({url: page, "http://x/list": _fixture("hp_tracks", "json")})
    with patch.object(AudioBookSource, "session", site):
        assert cls()._book(url).streams


def test_a_page_without_audio_is_no_book():
    url = f"{DARKER}/about/"
    site = Site({f"{DARKER}/?s=about us": _listing({url: "About Us"}), url: _fixture("darker_about"),
                 SITEMAPS["darker"]: _urlset([url])})
    assert _run(DarkerProjects, site, "search_by_title", "about us") == []
    assert url in site.asked


@pytest.mark.parametrize("name", SITES)
@pytest.mark.parametrize("page", [CHALLENGE, "", 503, 404, OSError("timed out")],
                         ids=["challenge", "empty", "503", "404", "timeout"])
def test_a_results_page_that_fails_raises(name, page):
    cls, base = SITES[name][:2]
    with pytest.raises(ScrappingError):
        _run(cls, Site({f"{base}/?s=dracula": page}), "search", "dracula")


@pytest.mark.parametrize("name", SITES)
def test_results_without_readable_posts_raise(name):
    cls, base = SITES[name][:2]
    page = '<body class="search search-results"><div>new markup</div></body>'
    with pytest.raises(ScrappingError):
        _run(cls, Site({f"{base}/?s=dracula": page}), "search", "dracula")


def _one_book(name, answer):
    """A site whose results page and sitemap list one book page."""
    base = SITES[name][1]
    url = f"{base}/a-book/"
    sitemap = f"<urlset><url><loc>{url}</loc></url></urlset>"
    return url, Site({f"{base}/?s=book": _listing({url: "A Book"}), SITEMAPS[name]: sitemap, url: answer})


@pytest.mark.parametrize("name", SITES)
@pytest.mark.parametrize("method, args", [("search_by_title", ["book"]), ("iterate_all", [])])
@pytest.mark.parametrize("answer", [CHALLENGE, '<body class="single"></body>', 503, OSError("timed out")],
                         ids=["challenge", "no post", "503", "timeout"])
def test_a_book_page_that_fails_raises(name, method, args, answer):
    url, site = _one_book(name, answer)
    with pytest.raises(ScrappingError):
        _run(SITES[name][0], site, method, *args)


@pytest.mark.parametrize("name", SITES)
def test_a_book_page_that_is_gone_is_no_book(name):
    url, site = _one_book(name, 404)
    assert _run(SITES[name][0], site, "iterate_all") == []
    assert url in site.asked


@pytest.mark.parametrize("name", SITES)
@pytest.mark.parametrize("sitemap", [CHALLENGE, 503], ids=["challenge", "503"])
def test_a_sitemap_that_fails_raises(name, sitemap):
    with pytest.raises(ScrappingError):
        _run(SITES[name][0], Site({SITEMAPS[name]: sitemap}), "iterate_all")


def test_golden_reads_each_sitemap_of_the_index():
    part, index = f"{GOLDEN}/post-sitemap.xml", SITEMAPS["golden"]
    urls = re.findall(r"<loc>(.*?)</loc>", _fixture("golden_post_sitemap", "xml"))
    pages = {u: _book(u, "A \u2013 B") for u in urls}
    pages[index] = f"<sitemapindex><sitemap><loc>{part}</loc></sitemap></sitemapindex>"
    pages[part] = _fixture("golden_post_sitemap", "xml")
    books = _run(GoldenAudioBooks, Site(pages), "iterate_all")
    assert [b.streams[0] for b in books] == [u for u in urls if u.rstrip("/") != GOLDEN]
    assert books


def test_a_track_list_that_fails_raises():
    url = f"{HP}/a-book/"
    site = Site({f"{HP}/?s=book": _listing({url: "A Book"}), url: _book(url, "A Book", "entry-title"),
                 f"{url}tracks": CHALLENGE})
    with pytest.raises(ScrappingError):
        _run(HPTalesAudioBooks, site, "search_by_title", "book")


@pytest.mark.parametrize("name", SITES)
def test_the_front_page_listing_raises_for_a_failed_book(name):
    cls, base = SITES[name][:2]
    url = f"{base}/a-book/"
    front = f'<body class="home"><a href="{url}">A Book</a><a href="{base}/feed/">feed</a></body>'
    with pytest.raises(ScrappingError):
        _run(cls, Site({base: front, url: 503}), "iterate_popular")


def _anarchy(**pages):
    """The two sections of AudioAnarchy, with the recorded home page and book page."""
    urls = [f"{AA}/{a['href']}" for a in
            (d.find("a") for d in BeautifulSoup(_fixture("aa"), "html.parser").find_all("div", {"id": "album"}))]
    radio = f'<div id="frame"><div id="album"><a href="one.html"></a></div></div></html>'
    site = {AA: _fixture("aa"), f"{AA}/radio/": radio}
    site.update({u: _fixture("aa_book") for u in urls + [f"{AA}/radio/one.html"]})
    site.update(pages)
    return urls, Site(site)


def test_audio_anarchy_reads_each_page_once_for_a_search():
    urls, site = _anarchy()
    books = _run(AudioAnarchy, site, "search", "anarchy")
    assert len(books) == len(urls) + 1 == 8
    assert sorted(site.asked) == sorted([AA, f"{AA}/radio/", f"{AA}/radio/one.html"] + urls)


@pytest.mark.parametrize("url", [AA, f"{AA}/radio/"])
@pytest.mark.parametrize("answer", [CHALLENGE, 503], ids=["challenge", "503"])
def test_an_audio_anarchy_page_that_fails_raises(url, answer):
    _, site = _anarchy(**{url: answer})
    with pytest.raises(ScrappingError):
        _run(AudioAnarchy, site, "iterate_all")


def _feed(title):
    return _fixture("loyal_dracula_feed", "xml").replace("Dracula by Bram Stoker", title)


class Loyal(Site):
    """The recorded sitemap, and for each feed the title ``titles`` gives it."""

    def __init__(self, titles=None, **kwargs):
        super().__init__({f"{LOYAL}/sitemap.xml": _fixture("loyal_sitemap", "xml")})
        self.titles = titles or {}

    def answer(self, url):
        slug = url.split("/book/")[-1].removesuffix("/feed")
        return _feed(self.titles.get(slug, "Another Book by Nobody"))


def test_loyalbooks_reads_the_sitemap_and_the_feeds_of_the_hits():
    site = Loyal()
    assert len(_run(LoyalBooks, site, "search", "dracula")) == 4
    assert len(site.asked) == 5


def test_loyalbooks_without_a_hit_costs_one_request():
    site = Loyal()
    assert _run(LoyalBooks, site, "search", "qzxqzxqzx") == []
    assert len(site.asked) == 1


# address and feed title, as the live site gives them
TITLES = {
    "dracula-by-bram-stoker": "Dracula by Bram Stoker",
    "tarzan-of-the-apes": "Tarzan of the Apes by Edgar Rice Burroughs",
    "relativity-by-albert-einstein": "Relativity: The Special and General Theory by Albert Einstein",
    "maerchen-by-grimm-1": "M\u00e4rchen by Jacob and Wilhelm Grimm",
    "Smalcald-Articles-Martin-Luther": "The Smalcald Articles by Martin Luther",
    "Ottawa-Folk-Festival-Robert-Service": "Ottawa Folk Festival Robert Service Collection by Robert W. Service",
    "symbols-by-john-drinkwater": "Symbols by John Drinkwater",
}


@pytest.mark.parametrize("slug", TITLES)
def test_loyalbooks_finds_a_book_again_by_its_title(slug):
    title = TITLES[slug]
    site = Loyal({slug: title})
    assert _first(LoyalBooks, site, "search_by_title", title, 1)[0].title == title
    assert len(site.asked) <= 5


@pytest.mark.parametrize("answer", [CHALLENGE, 503], ids=["challenge", "503"])
def test_a_loyalbooks_feed_or_sitemap_that_fails_raises(answer):
    site = Loyal()
    site.pages[f"{LOYAL}/sitemap.xml"] = answer
    with pytest.raises(ScrappingError):
        _run(LoyalBooks, site, "search", "dracula")
    site = Loyal()
    site.pages["http://www.loyalbooks.com/book/dracula-by-bram-stoker/feed"] = answer
    assert len(_run(LoyalBooks, site, "search", "dracula")) == 3


def test_loyalbooks_popular_reads_each_feed_once():
    url = f"{LOYAL}/book/dracula-by-bram-stoker"
    site = Loyal({"dracula-by-bram-stoker": "Dracula"})
    site.pages[LOYAL] = 3 * '<a href="/book/dracula-by-bram-stoker">x</a>' + "</html>"
    assert len(_run(LoyalBooks, site, "iterate_popular")) == 1
    assert site.asked == [LOYAL, f"{url}/feed"]


@pytest.mark.parametrize("cls", [GoldenAudioBooks, HPTalesAudioBooks, DarkerProjects, StephenKingAudioBooks,
                                 LoyalBooks, AudioAnarchy])
def test_a_dead_site_raises(cls):
    for method, args in (("search", ["dracula"]), ("iterate_all", []), ("iterate_popular", [])):
        site = MagicMock()
        site.get.side_effect = OSError("refused")
        with pytest.raises(ScrappingError):
            _run(cls, site, method, *args)


def _golden_corpus():
    """``url: title`` and ``url: page`` of every recorded GoldenAudioBooks post."""
    names = ("golden_king1", "golden_king2", "golden_king3", "golden_dune")
    posts = {u: t for name in names for u, t in _posts(name).items()}
    return posts, {u: _book(u, t) for u, t in posts.items()}


def _written(text):
    """The other ways a person writes *text*: initials, and ``&`` as ``and``."""
    initials = lambda m: re.findall("[A-Z]", m.group())
    run = r"\b[A-Z]\.(?: ?[A-Z]\.)*"
    forms = {text, text.replace("&", "and"), text.replace("\u2019", ""), text.replace("\u2019", "'")}
    for join in ("{}.", "{} "):
        for between in ("", " "):
            forms.add(re.sub(run, lambda m: between.join(join.format(x).strip() for x in initials(m)) + " ", text))
    forms.add(re.sub(run, lambda m: "".join(initials(m)) + " ", text))
    return {" ".join(f.split()) for f in forms}


def test_every_golden_author_and_title_is_found_however_it_is_written():
    posts, pages = _golden_corpus()
    squash = lambda text: "".join(c for c in text.casefold().replace("&", "and") if c.isalnum())
    lost = []
    with patch.object(AudioBookSource, "session", WordPress(GOLDEN, posts, pages)):
        books = [b for b in map(GoldenAudioBooks()._book, posts) if b]
        authors = {f"{a.first_name} {a.last_name}".strip() for b in books for a in b.authors}
        for name in [b.title for b in books] + sorted(authors):
            # the books a plain reading of the page gives for this author or title
            wanted = {b.streams[0] for b in books if squash(name) == squash(b.title)
                      or any(squash(name) == squash(f"{a.first_name} {a.last_name}") for a in b.authors)}
            for query in _written(name):
                found = {b.streams[0] for b in GoldenAudioBooks().search(query)}
                if wanted - found:
                    lost.append((query, len(wanted), len(found)))
    assert lost == []


@pytest.mark.parametrize("query", [
    "George R.R. Martin", "George RR Martin", "N.K. Jemisin", "J. R. R. Tolkien", "JRR Tolkien",
    "old and new testament", "Gwendys Final Task", "kings cage",
])
def test_a_query_written_another_way_is_a_hit(query):
    posts, pages = _golden_corpus()
    with patch.object(AudioBookSource, "session", WordPress(GOLDEN, posts, pages)):
        assert list(GoldenAudioBooks().search(query))


@pytest.mark.parametrize("query", ["H.G. Wells", "H. G. Wells", "HG Wells"])
def test_loyalbooks_reads_both_ways_an_address_writes_initials(query):
    urls = [f"http://www.loyalbooks.com/book/{s}" for s in ("the-time-machine-by-hg-wells", "kipps-by-h-g-wells")]
    site = Loyal({u.split("/")[-1]: f"{u.split('/')[-1]} by H. G. Wells" for u in urls})
    site.pages[f"{LOYAL}/sitemap.xml"] = "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>"
    assert len(_run(LoyalBooks, site, "search", query)) == 2


class Slow(Loyal):
    """Feeds that answer after a pause; counts how many are read at once."""

    def __init__(self, count):
        super().__init__()
        self.urls = [f"http://www.loyalbooks.com/book/emma-{i}" for i in range(count)]
        self.titles = {u.split("/")[-1]: f"Emma {i}" for i, u in enumerate(self.urls)}
        self.pages[f"{LOYAL}/sitemap.xml"] = (
            "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in self.urls) + "</urlset>")
        self.running, self.most, self.lock = 0, 0, threading.Lock()

    def get(self, url, params=None, **kwargs):
        with self.lock:
            self.running += 1
            self.most = max(self.most, self.running)
        # later feeds answer sooner, so an unordered reader would show
        time.sleep(0.02 if url.endswith(("0/feed", "4/feed")) else 0.005)
        try:
            return super().get(url, params, **kwargs)
        finally:
            with self.lock:
                self.running -= 1


def test_loyalbooks_reads_four_feeds_at_a_time_and_keeps_the_order():
    site = Slow(42)
    assert [b.title for b in _run(LoyalBooks, site, "search", "emma")] == [f"Emma {i}" for i in range(42)]
    assert len(site.asked) == 43
    assert site.most == 4


def test_loyalbooks_reads_only_a_few_feeds_ahead():
    site = Slow(42)
    assert len(_first(LoyalBooks, site, "search", "emma", 10)) == 10
    assert len(site.asked) <= 1 + 10 + 3


def test_loyalbooks_leaves_no_request_running_when_the_caller_stops():
    site = Slow(42)
    assert len(_first(LoyalBooks, site, "search", "emma", 1)) == 1
    assert site.running == 0


def test_a_feed_that_fails_in_a_later_batch_costs_that_book_only():
    site = Slow(12)
    site.pages[f"{site.urls[9]}/feed"] = 503
    assert len(_run(LoyalBooks, site, "search", "emma")) == 11


def test_loyalbooks_reads_every_short_address_when_no_book_is_a_hit():
    urls = [f"http://www.loyalbooks.com/book/Ottawa-Folk-Festival-Robert-Service-{i}" for i in range(9)]
    title = "Ottawa Folk Festival Robert Service Collection"
    site = Loyal({u.split("/")[-1]: title for u in urls})
    site.pages[f"{LOYAL}/sitemap.xml"] = "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>"
    assert len(_run(LoyalBooks, site, "search_by_title", title)) == 9
    assert len(site.asked) == 10


def _near(query, text):
    """The rule of the search before it read the hits only: WRatio of 80 or more."""
    return fuzz.WRatio(query, text, processor=str.lower) >= 80


def _typed(name):
    """*name* as written, and as people mistype it."""
    word = max(re.findall(r"[^\W\d_]+", name) or [name], key=len)
    i = len(word) // 2
    typos = {"exact": name,
             "dropped": name.replace(word, word[:i] + word[i + 1:], 1),
             "swapped": name.replace(word, word[:i - 1] + word[i:i + 1] + word[i - 1:i] + word[i + 1:], 1),
             "doubled": name.replace(word, word[:i] + word[i] + word[i:], 1),
             "replaced": name.replace(word, word[:i] + ("x" if word[i] != "x" else "z") + word[i + 1:], 1),
             "article": f"the {name}"}
    first, _, rest = name.partition(" ")
    typos["initial"] = f"{first[0]}. {rest}" if rest else name
    return typos


def test_golden_finds_what_the_full_catalogue_match_finds():
    posts, pages = _golden_corpus()
    site = WordPress(GOLDEN, posts, pages)
    with patch.object(AudioBookSource, "session", site):
        books = {u: GoldenAudioBooks()._book(u) for u in posts}
        full = lambda a: f"{a.first_name} {a.last_name}".strip()

        def before(query, book):
            last = query.split()[-1]
            return (_near(query, book.title) or any(_near(query, t) for t in book.tags)
                    or any(_near(last, a.last_name) and (_near(query, full(a)) or _near(query, a.last_name))
                           for a in book.authors))

        found = [b for b in books.values() if b]
        names = [b.title for b in found] + sorted({full(a) for b in found for a in b.authors})
        lost = []
        with patch.object(WordPressSource, "_book", lambda self, url: books.get(url)):
            for name in names:
                for kind, query in _typed(name).items():
                    wanted = {b.streams[0] for b in found if before(query, b)}
                    got = {b.streams[0] for b in GoldenAudioBooks().search(query)}
                    if wanted - got:
                        lost.append((kind, query, len(wanted - got)))
    assert lost == []


def test_loyalbooks_finds_what_the_address_match_finds():
    entries = re.findall(r"<url>(.*?)</url>", _fixture("loyal_sitemap", "xml"), re.S)
    urls = [re.search(r"<loc>(.*?)</loc>", e)[1] for e in entries]
    names = set()
    for entry in entries:
        title = re.search(r"<image:title>(.*?)</image:title>", entry)
        if title:
            names.update(title[1].split(" By: "))
    lost = []
    for name in sorted(names):
        for kind, query in _typed(name).items():
            wanted = {f"{u}/feed" for u in urls if "/book/" in u and _near(query, u.split("/")[-1].replace("-", " "))}
            site = Loyal()
            _run(LoyalBooks, site, "search", query)
            assert len(site.asked) == len(set(site.asked)), query
            if wanted - set(site.asked):
                lost.append((kind, query, len(wanted - set(site.asked))))
    assert lost == []


def test_an_address_that_is_gone_is_asked_once():
    url = "http://www.loyalbooks.com/book/emma-by-jane-austen"
    site = Loyal()
    site.pages[f"{LOYAL}/sitemap.xml"] = _urlset([url, url])
    site.pages[f"{url}/feed"] = 404
    assert _run(LoyalBooks, site, "search", "Emma") == []
    assert site.asked == [f"{LOYAL}/sitemap.xml", f"{url}/feed"]


@pytest.mark.parametrize("query, title, hit", [
    ("Malcolm X", "Malcolm X: A Life of Reinvention", True),
    ("the King of Sloth", "King of Sloth", True),
    ("L. Palphreyman", "The Wolf King \u2013 Lauren Palphreyman", True),
    ("L. Palphreyman", "Palphreyman's Lamp", False),
    ("J.R.R. Tolkien", "John Ronald Reuel Tolkien", True),
])
def test_words_match_however_a_name_is_written(query, title, hit):
    assert _matches(query, title) is hit
