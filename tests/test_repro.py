"""REPRO ONLY, not for merging: the linked-page test many times over, to measure how often it hangs on a CI runner."""
import os

import pytest
from test_smoke import browser, close_contexts  # noqa: F401  (fixtures)
from test_smoke import test_a_link_in_an_article_opens_its_page_over_the_reader as linked_page


@pytest.mark.skipif(not os.environ.get("SMOKE_URL"), reason="needs the dev server")
@pytest.mark.parametrize("n", range(400))
def test_repro(browser, n):
    linked_page(browser)
