from pathlib import Path
import pytest
from app.parsers import ParseError, ShopParser

FIXTURES = Path("fixtures")

def test_parses_observed_navigation_shape():
    items = ShopParser().parse((FIXTURES / "baseline.html").read_text())
    assert [(x.name, x.depth, x.parent) for x in items] == [
        ("Baccarat", 0, None), ("Underwear", 0, None), ("BOXERS & LEGGINGS", 1, "Underwear"),
        ("INTIMATES", 1, "Underwear"), ("Socks", 0, None)]

def test_invalid_page_never_looks_like_deletions():
    with pytest.raises(ParseError): ShopParser().parse((FIXTURES / "missing_shop.html").read_text())

def test_approved_homepage_snapshot_uses_same_parser():
    baseline = ShopParser().parse((FIXTURES / "chromehearts_baseline.html").read_text())
    changed = ShopParser().parse((FIXTURES / "chromehearts_new_menu.html").read_text())
    assert len(changed) == len(baseline) + 1
    assert changed[-1].name == "NEW COLLECTION"
