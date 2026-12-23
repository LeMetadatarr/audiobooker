"""Unified parallel search across all audiobooker sources."""
import contextvars
import logging
import queue
import threading
import time
from typing import Iterable, List, Optional, Type

from audiobooker.base import AudioBook
from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource
from audiobooker.utils import score_book
from audiobooker.scrappers.librivox import Librivox
from audiobooker.scrappers.loyalbooks import LoyalBooks
from audiobooker.scrappers.goldenaudiobooks import GoldenAudioBooks
from audiobooker.scrappers.audioanarchy import AudioAnarchy
from audiobooker.scrappers.darkerprojects import DarkerProjects
from audiobooker.scrappers.hpaudiotales import HPTalesAudioBooks
from audiobooker.scrappers.stephenkingaudiobooks import StephenKingAudioBooks

_SENTINEL = object()
LOG = logging.getLogger(__name__)

ALL_SOURCES: List[Type[AudioBookSource]] = [
    Librivox,
    LoyalBooks,
    StephenKingAudioBooks,
    GoldenAudioBooks,
    AudioAnarchy,
    DarkerProjects,
    HPTalesAudioBooks,
]

# YouTube sources are optional — included only when tutubo is installed
try:
    from audiobooker.scrappers.youtube import TheCybrarian, HorrorBabble
    ALL_SOURCES += [TheCybrarian, HorrorBabble]
except ImportError:
    pass


def _worker(source: AudioBookSource, method: str, query: Optional[str],
            result_queue: queue.Queue, max_results: int,
            stop: threading.Event, index: int, name: str) -> None:
    error = None
    try:
        count = 0
        fn = getattr(source, method)
        iterable = fn(query) if query is not None else fn()
        for book in iterable:
            if stop.is_set():
                break
            result_queue.put(book)
            count += 1
            if 0 < max_results <= count:
                break
    except Exception as e:
        error = e
        LOG.warning("%s stopped: %s", name, e)
    finally:
        result_queue.put((_SENTINEL, index, error))


def _parallel_search(method: str, query: Optional[str],
                     sources: Optional[List[AudioBookSource]],
                     max_per_source: int,
                     timeout: Optional[float],
                     deduplicate: bool = True,
                     min_score: float = 0.45) -> Iterable[AudioBook]:
    if sources is None:
        sources = [cls() for cls in ALL_SOURCES]

    result_queue: queue.Queue = queue.Queue()
    stop_events = []
    names = [source.instance_name for source in sources]
    names = [n if names.count(n) == 1 else f"{n} #{i + 1}" for i, n in enumerate(names)]

    for index, source in enumerate(sources):
        stop = threading.Event()
        stop_events.append(stop)
        threading.Thread(
            target=contextvars.copy_context().run,
            args=(_worker, source, method, query, result_queue, max_per_source, stop, index, names[index]),
            daemon=True,
        ).start()

    deadline = time.monotonic() + timeout if timeout is not None else None
    done = 0
    running = dict(enumerate(names))
    failed: dict = {}
    seen: set = set()
    collected: List[AudioBook] = []

    while done < len(sources):
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                LOG.warning("no full answer within %ss from: %s", timeout, ", ".join(running.values()))
                failed.update(dict.fromkeys(running, f"no full answer within {timeout}s"))
                for s in stop_events:
                    s.set()
                break
            try:
                item = result_queue.get(timeout=min(remaining, 1.0))
            except queue.Empty:
                continue
        else:
            item = result_queue.get()

        if isinstance(item, tuple) and item[0] is _SENTINEL:
            done += 1
            running.pop(item[1])
            if item[2] is not None:
                failed[item[1]] = item[2]
        else:
            if deduplicate:
                key = hash(item)
                if key in seen:
                    continue
                seen.add(key)
            if query is not None:
                item.score = score_book(query, item, method)
                if item.score < min_score:
                    continue
            collected.append(item)

    if query is not None:
        collected.sort(key=lambda b: b.score, reverse=True)
    yield from collected
    if sources and len(failed) == len(sources):
        causes = "; ".join(f"{names[i]}: {cause}" for i, cause in sorted(failed.items()))
        raise ScrappingError(f"all sources failed: {causes}")


def search(query: str,
           sources: Optional[List[AudioBookSource]] = None,
           max_per_source: int = 10,
           timeout: Optional[float] = 30.0,
           deduplicate: bool = True) -> Iterable[AudioBook]:
    """Search all sources in parallel, yielding results as they arrive.

    Args:
        query: Search string matched against title, author, and tag.
        sources: Instantiated source objects. Defaults to all sources.
        max_per_source: Max results per source (0 = unlimited).
        timeout: Seconds before cancelling slow sources (default 30s).
        deduplicate: Skip books with identical title+author seen from another source.

    Raises:
        ScrappingError: all sources failed or did not finish in time. The books
            that arrived are yielded first.
    """
    yield from _parallel_search("search", query, sources, max_per_source, timeout, deduplicate)


def search_by_title(query: str,
                    sources: Optional[List[AudioBookSource]] = None,
                    max_per_source: int = 10,
                    timeout: Optional[float] = 30.0,
                    deduplicate: bool = True) -> Iterable[AudioBook]:
    """Search by title across all sources in parallel."""
    yield from _parallel_search("search_by_title", query, sources, max_per_source, timeout, deduplicate)


def search_by_author(query: str,
                     sources: Optional[List[AudioBookSource]] = None,
                     max_per_source: int = 10,
                     timeout: Optional[float] = 30.0,
                     deduplicate: bool = True) -> Iterable[AudioBook]:
    """Search by author across all sources in parallel."""
    yield from _parallel_search("search_by_author", query, sources, max_per_source, timeout, deduplicate)


def search_by_narrator(query: str,
                       sources: Optional[List[AudioBookSource]] = None,
                       max_per_source: int = 10,
                       timeout: Optional[float] = 30.0,
                       deduplicate: bool = True) -> Iterable[AudioBook]:
    """Search by narrator across all sources in parallel."""
    yield from _parallel_search("search_by_narrator", query, sources, max_per_source, timeout, deduplicate)


def search_by_tag(query: str,
                  sources: Optional[List[AudioBookSource]] = None,
                  max_per_source: int = 10,
                  timeout: Optional[float] = 30.0,
                  deduplicate: bool = True) -> Iterable[AudioBook]:
    """Search by tag across all sources in parallel."""
    yield from _parallel_search("search_by_tag", query, sources, max_per_source, timeout, deduplicate)
