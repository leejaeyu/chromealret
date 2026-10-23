from pathlib import Path


def test_next_dev_allows_loopback_browser_origin():
    """Keep client hydration working when the app is opened at 127.0.0.1."""
    config = (Path(__file__).parents[1] / "frontend" / "next.config.mjs").read_text()

    assert 'allowedDevOrigins: ["127.0.0.1"]' in config
