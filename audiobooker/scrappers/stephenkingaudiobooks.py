from dataclasses import dataclass
from audiobooker.exceptions import ParseErrorException
from audiobooker.base import AudioBook, BookAuthor, AudiobookNarrator
from audiobooker.scrappers.wordpress import WordPressSource
from audiobooker.utils import get_soup, extractor_narrator, extract_year, fuzzy_match

_BASE = "https://stephenkingaudiobooks.com"
_SITEMAP = "https://stephenkingaudiobooks.com/wp-sitemap-posts-post-1.xml"


@dataclass
class StephenKingAudioBook:
    url: str

    def parse_page(self, soup=None, **request):
        if soup is not None and request:
            raise TypeError(f"parse_page() takes {list(request)} only without a page")
        soup = soup or get_soup(self.url, **request)  # timeout= and the like
        if not soup:
            return None

        tags = soup.find("span", {"class": "post-meta-category"})
        h1 = soup.find("h1", {"class": "title-page"})
        if not h1:
            return None
        title = h1.text.replace("\xa0", " ")

        content = soup.find("div", {"class": "post-single clearfix"})
        if not content:
            return None

        p = content.find("p")
        desc = p.text.replace("\xa0", " ") if p else ""

        img_tag = content.find("img")
        img = img_tag["src"] if img_tag else ""

        if tags and "Harry Potter" not in tags.text:
            authors = [BookAuthor(first_name="Stephen", last_name="King")]
        else:
            authors = [BookAuthor(first_name="J.K.", last_name="Rowling")]

        if tags and "Stephen Fry" in title and "Harry Potter" in tags.text:
            narrator = AudiobookNarrator(first_name="Stephen", last_name="Fry")
        else:
            narrator = extractor_narrator(title) or extractor_narrator(desc)

        streams = []
        for audio in content.find_all("audio"):
            a = audio.find("a")
            if a:
                streams.append(a.text)

        if not streams:
            raise ParseErrorException("No streams found")

        return AudioBook(
            title=title.replace(" Audiobook", ""),
            streams=streams,
            description=desc,
            narrator=narrator,
            image=img,
            tags=[],
            authors=authors,
            year=extract_year(title) or extract_year(desc),
            language="en",
        )


class StephenKingAudioBooks(WordPressSource):
    base_url = _BASE
    site_authors = ("Stephen King", "J.K. Rowling")

    def read_book(self, url, soup):
        return StephenKingAudioBook(url=url).parse_page(soup)

    def _urls(self):
        return self._sitemap_urls(_SITEMAP)

    def _near_urls(self, query, pages):
        # the site's own answer to the query as written
        return (url for url, _ in self._posts(query, pages))

    def _near_author(self, query, book):
        return any(fuzzy_match(query, f"{a.first_name} {a.last_name}") or fuzzy_match(query, a.last_name)
                   for a in book.authors)
