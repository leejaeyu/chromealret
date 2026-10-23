from __future__ import annotations

from pathlib import Path
from .base import FetchResult


class FixtureMenuFetcher:
    def __init__(self, path: Path) -> None:
        self.path = path

    def fetch(self, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
        return FetchResult(200, self.path.read_text(encoding="utf-8"))

    def fetch_url(self, url: str, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
        """Fixture-friendly page fetch hook used by the page scanner.

        A menu fixture is also a valid page fixture.  Tests that need several
        pages can use :class:`FixturePageFetcher` below instead.
        """
        return self.fetch(etag, last_modified)

    def close(self) -> None:
        pass


class FixturePageFetcher:
    """Map deterministic local URLs to HTML files without touching prod DB."""

    def __init__(self, pages: dict[str, Path] | None = None, default: Path | None = None) -> None:
        self.pages = pages or {}
        self.default = default

    def fetch_url(self, url: str, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
        path = self.pages.get(url, self.default)
        if path is None:
            raise FileNotFoundError(f"no fixture mapped for {url}")
        return FetchResult(200, path.read_text(encoding="utf-8"))

    def close(self) -> None:
        pass
