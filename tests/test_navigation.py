"""Links must open in the same tab so the browser's Back button works."""
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


@pytest.mark.parametrize("page", sorted(p.name for p in STATIC.glob("*.html")))
def test_no_forced_new_tabs(page):
    html = (STATIC / page).read_text(encoding="utf-8")
    for forbidden in ("_blank", "window.open", ".target=", "<base "):
        assert forbidden not in html
