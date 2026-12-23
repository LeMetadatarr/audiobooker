from dataclasses import dataclass

from audiobooker.base import AudioBook, BookAuthor
from audiobooker.scrappers.wordpress import WordPressSource
from audiobooker.utils import get_soup, normalize_name

_ROOT_SITEMAP = "https://goldenaudiobooks.com/sitemap_index.xml"
_FRONT_PAGE = "https://goldenaudiobooks.com"


@dataclass
class GoldenAudioBooksAudioBook:
    url: str

    def parse_page(self, soup=None, **request):
        if soup is not None and request:
            raise TypeError(f"parse_page() takes {list(request)} only without a page")
        soup = soup or get_soup(self.url, **request)  # timeout= and the like
        if not soup:
            return None

        h1 = soup.find("h1", {"class": "title-page"})
        if not h1:
            return None
        title = h1.text.replace(" Audiobook", "")

        cat = soup.find("span", {"class": "post-meta-category"})
        tags = [t for t in cat.text.split(" ") if len(t) > 2] if cat else []

        figure = soup.find("figure")
        img_tag = figure.find("img") if figure else None
        img = img_tag["src"] if img_tag else ""

        authors = []
        if "–" in title:
            pts = title.split("–")
            f, l = normalize_name(pts[0])
            authors = [BookAuthor(first_name=f, last_name=l)]
            title = " ".join(pts[1:])

        streams = []
        for audio in soup.find_all("audio"):
            a = audio.find("a")
            if a:
                streams.append(a.text)

        return AudioBook(
            title=title.strip(),
            streams=streams,
            image=img,
            tags=tags,
            authors=authors,
            language="en",
        )


class GoldenAudioBooks(WordPressSource):
    base_url = _FRONT_PAGE

    def read_book(self, url, soup):
        return GoldenAudioBooksAudioBook(url=url).parse_page(soup)

    def iterate_popular(self):
        """Yield books featured on the front page (curated selection)."""
        def posts():
            for href in self._links():
                # a book link has a slug-style path with no query string
                path = href.replace(_FRONT_PAGE, "").strip("/")
                if path and not ("?" in path or "." in path or "/" in path):
                    yield href

        yield from self._popular(posts())

    def _urls(self):
        skipped = ("/category/", "/tag/", "/author/", "/page/", "/wp-content/")
        return (url for url in self._sitemap_urls(_ROOT_SITEMAP)
                if not any(p in url for p in skipped) and url.rstrip("/") != _FRONT_PAGE)
