"""REPRO ONLY, not for merging: the linked-page test after the four tests that run before it on its worker, many times over."""
import os

import pytest
import test_smoke as t
from test_smoke import browser  # noqa: F401  (fixture)

BEFORE = [t.test_reader_swaps_frames_without_a_blank_gap, t.test_reader_keeps_the_card_when_the_article_is_blocked,
          t.test_reader_message_follows_the_reason, t.test_reader_never_frames_the_original_page]


@pytest.mark.skipif(not os.environ.get("SMOKE_URL"), reason="needs the dev server")
@pytest.mark.parametrize("n", range(160))
def test_repro(browser, n):
    for test in BEFORE + [t.test_a_link_in_an_article_opens_its_page_over_the_reader]:
        test(browser)
        for ctx in browser.contexts:  # as close_contexts does between tests
            ctx.close()
