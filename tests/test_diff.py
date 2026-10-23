from pathlib import Path
from app.parsers import ShopParser
from app.services.diff_engine import DiffEngine

def items(name): return ShopParser().parse((Path("fixtures") / name).read_text())

def types(before, after): return [x.event_type for x in DiffEngine().compare(items(before), items(after))]

def test_new_top_level(): assert "NEW_MENU" in types("baseline.html", "new_menu.html")
def test_new_submenu(): assert "NEW_MENU" in types("baseline.html", "new_submenu.html")
def test_rename_not_new():
    events = types("baseline.html", "renamed_menu.html")
    assert "RENAMED_MENU" in events and "NEW_MENU" not in events
def test_reorder_is_not_new():
    events = types("baseline.html", "reordered.html")
    assert "MOVED_MENU" in events and "NEW_MENU" not in events
def test_remove_is_not_new():
    events = types("baseline.html", "removed.html")
    assert "REMOVED_MENU" in events and "NEW_MENU" not in events

def test_name_and_url_change_is_unconfirmed():
    events = types("baseline.html", "renamed_and_url_changed.html")
    assert "UNCONFIRMED_CHANGE" in events and "NEW_MENU" not in events
