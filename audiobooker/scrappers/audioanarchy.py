from dataclasses import dataclass
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from audiobooker.base import AudioBook, BookAuthor
from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource, _check_end, _Failures
from audiobooker.utils import get_soup, fuzzy_match

_BASE = "https://www.audioanarchy.org"

# AudioAnarchy has two sections with books
_SECTIONS = [_BASE, _BASE + "/radio/"]


@dataclass
class AudioAnarchyAudioBook:
    url: str
    image: str = ""
    tags: list = None

    def __post_init__(self):
        if self.tags is None:
            self.tags = ["Anarchy"]

    def parse_page(self, soup=None, **request) -> AudioBook:
        if soup is not None and request:
            raise TypeError(f"parse_page() takes {list(request)} only without a page")
        soup = soup or get_soup(self.url, **request)  # timeout= and the like
        if not soup:
            return None

        streams = []
        for a in soup.find_all("a"):
            href = a.get("href", "")
            if href.endswith(".mp3"):
                streams.append(_BASE + "/" + href.lstrip("/"))

        title_tag = soup.find("title")
        title = title_tag.text.split(" - ")[-1].split(" :: ")[-1] if title_tag else ""

        return AudioBook(
            title=title,
            streams=streams,
            image=self.image,
            tags=self.tags,
            authors=[BookAuthor(last_name="Audio Anarchy")],
            language="en",
        )


class AudioAnarchy(AudioBookSource):

    def _page(self, url):
        """A page of the site, or ``None`` when there is no such page."""
        resp = self._get(url)
        if resp is None:
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        if not soup.find("div", {"id": "frame"}):
            raise ScrappingError(f"{url} did not give the expected page, maybe a bot challenge")
        soup.text_read = resp.text
        return soup

    def _section(self, section_url, tags, failed):
        soup = self._page(section_url)
        entries = soup.find_all("div", {"id": "album"}) if soup else []
        if not entries:
            raise ScrappingError(f"no albums found at {section_url}")
        # Ensure section_url ends with / so relative hrefs resolve correctly
        base = section_url.rstrip("/") + "/"
        for entry in entries:
            a, img = entry.find("a"), entry.find("img")
            if not a:
                continue
            url = urljoin(base, a["href"].lstrip("/"))
            try:
                page = self._page(url)
                failed.ok(page is not None)
            except ScrappingError as exc:
                failed.skip(url, exc)
                continue
            if page:
                yield AudioAnarchyAudioBook(
                    url=url,
                    image=_BASE + "/" + img["src"].lstrip("/") if img else "",
                    tags=tags,
                ).parse_page(page)
        _check_end(section_url, soup.text_read)

    def _catalogue(self, failed):
        for url, tags in ((_BASE, ["Anarchy"]), (_BASE + "/radio/", ["Anarchy", "Radio Drama"])):
            for b in failed.part(url, self._section(url, tags, failed)):
                yield self._tag(b)

    def iterate_all(self):
        failed = _Failures()
        yield from self._catalogue(failed)
        failed.raise_if_any()

    def search(self, query):
        # one pass: the base search reads every page once for each field
        yield from self._filtered(
            lambda b: (fuzzy_match(query, b.title) or self._by_author(query, b)
                       or any(fuzzy_match(query, t) for t in b.tags)))

    def iterate_popular(self):
        # Front page listing is already the curated catalogue
        return self.iterate_all()
