from dataclasses import dataclass

from audiobooker.base import AudioBook, BookAuthor
from audiobooker.scrappers import AudioBookSource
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

    def parse_page(self) -> AudioBook:
        soup = get_soup(self.url)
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


def _scrape_section(section_url, tags):
    soup = get_soup(section_url)
    if not soup:
        return
    # Ensure section_url ends with / so relative hrefs resolve correctly
    base = section_url.rstrip("/") + "/"
    for entry in soup.find_all("div", {"id": "album"}):
        try:
            a = entry.find("a")
            img = entry.find("img")
            if not a:
                continue
            href = a["href"].lstrip("/")
            # Absolute URLs pass through; relative ones resolve against section base
            if href.startswith("http"):
                url = href
            else:
                url = base + href
            book = AudioAnarchyAudioBook(
                url=url,
                image=_BASE + "/" + img["src"].lstrip("/") if img else "",
                tags=tags,
            ).parse_page()
            if book:
                yield book
        except Exception:
            continue


class AudioAnarchy(AudioBookSource):

    def iterate_all(self):
        for b in _scrape_section(_BASE, ["Anarchy"]):
            yield self._tag(b)
        for b in _scrape_section(_BASE + "/radio/", ["Anarchy", "Radio Drama"]):
            yield self._tag(b)

    def search(self, query):
        # one pass: the base search reads every page once for each field
        for b in self.iterate_all():
            if (fuzzy_match(query, b.title) or self._by_author(query, b)
                    or any(fuzzy_match(query, t) for t in b.tags)):
                yield b

    def iterate_popular(self):
        # Front page listing is already the curated catalogue
        return self.iterate_all()
