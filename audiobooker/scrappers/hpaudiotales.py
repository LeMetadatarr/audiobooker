from dataclasses import dataclass

from audiobooker.base import AudioBook
from audiobooker.scrappers import AudioBookSource
from audiobooker.scrappers.wordpress import WordPressSource
from audiobooker.exceptions import ParseErrorException
from audiobooker.utils import get_soup


@dataclass
class HPTalesAudioBook:
    url: str
    session: object = None

    def parse_page(self, soup=None, **request):
        if soup is not None and request:
            raise TypeError(f"parse_page() takes {list(request)} only without a page")
        soup = soup or get_soup(self.url, **request)  # timeout= and the like
        if not soup:
            return None

        h1 = soup.find("h1", {"class": "entry-title"})
        if not h1:
            return None
        title = h1.text.strip()

        tags = ["Harry Potter", "Fantasy", "Magic"]

        root = soup.find("div", {"class": "audioigniter-root"})
        if not root or not root.get("data-tracks-url"):
            raise ParseErrorException("No player found")
        sess = self.session if self.session is not None else AudioBookSource.session
        tracks = sess.get(root["data-tracks-url"], timeout=30)
        tracks.raise_for_status()
        data = tracks.json()

        tags += list(set(s["subtitle"] for s in data if s.get("subtitle")))
        streams = [s["audio"] for s in data if s.get("audio")]

        return AudioBook(
            title=title,
            streams=streams,
            tags=tags,
            genres=["Fantasy"],
            language="en",
        )


class HPTalesAudioBooks(WordPressSource):
    base_url = "https://hpaudiotales.com"

    def read_book(self, url, soup):
        return HPTalesAudioBook(url=url, session=self.session).parse_page(soup)

    def iterate_popular(self):
        skipped = ("/category/", "/tag/", "/page/", "/#", "/wp-")
        yield from self._popular(href for href in self._links() if not any(x in href for x in skipped))

    def _urls(self):
        return self._sitemap_urls("https://hpaudiotales.com/wp-sitemap-posts-post-1.xml")
