"""Speed cases that are not fixed yet."""
import threading
import time

import pytest

from audiobooker.scrappers.goldenaudiobooks import GoldenAudioBooks
from test_partial_errors import _golden


@pytest.mark.xfail(strict=True, reason="book pages are read one at a time, see issue #51")
def test_golden_reads_the_book_pages_of_its_hits_side_by_side():
    _, site = _golden()
    running, most, lock, get = [0], [0], threading.Lock(), site.get

    def slow(*args, **kwargs):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.05)
        try:
            return get(*args, **kwargs)
        finally:
            with lock:
                running[0] -= 1

    site.get = slow
    list(GoldenAudioBooks(session=site).search_by_title("king"))
    assert 1 < most[0] <= 4
