from dataclasses import dataclass

from audiobooker.base import AudioBook, BookAuthor
from audiobooker.scrappers.wordpress import WordPressSource
from audiobooker.utils import get_soup

_SITEMAP = "https://darkerprojects.com/wp-sitemap-posts-post-1.xml"
_BASE = "https://darkerprojects.com"


@dataclass
class DarkerProjectsAudioBook:
    url: str

    def parse_page(self, soup=None, **request):
        if soup is not None and request:
            raise TypeError(f"parse_page() takes {list(request)} only without a page")
        soup = soup or get_soup(self.url, **request)  # timeout= and the like
        if not soup or not soup.find("h1", {"class": "entry-title"}):
            return None

        title_tag = soup.find("title")
        title = title_tag.text if title_tag else self.url.split("/")[-1]

        desc = ""
        content = soup.find("div", {"class": "inner-entry-content"})
        if content:
            for d in content.find_all("i"):
                desc = d.text
                break

        img = ""
        imgs = soup.find_all("img")
        if len(imgs) > 1:
            img = imgs[1].get("src", "")

        streams = []
        for a in soup.find_all("a"):
            href = a.get("href", "")
            if href.endswith(".mp3") and href not in streams:
                streams.append(href)

        return AudioBook(
            title=title,
            streams=streams,
            image=img,
            tags=["audio drama"],
            genres=["Audio Drama"],
            description=desc,
            authors=[BookAuthor(last_name="Darker Projects")],
            language="en",
        )


class DarkerProjects(WordPressSource):
    base_url = _BASE
    site_authors = ("Darker Projects",)

    def read_book(self, url, soup):
        return DarkerProjectsAudioBook(url=url).parse_page(soup)

    def iterate_popular(self):
        """Yield shows listed on the DarkerProjects front page."""
        def posts():
            for href in self._links():
                path = href.replace(_BASE, "").strip("/")
                if path and not ("?" in path or "." in path):
                    yield href

        yield from self._popular(posts())

    def _urls(self):
        return self._sitemap_urls(_SITEMAP)
