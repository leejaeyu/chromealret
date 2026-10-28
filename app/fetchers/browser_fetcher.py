from __future__ import annotations

from .base import FetchResult


class BrowserMenuFetcher:
    """Lazy Playwright fallback. Keep one context alive, closing it at shutdown."""
    def __init__(self, url: str = "https://www.chromehearts.com/") -> None:
        self.url, self._playwright, self._browser, self._page = url, None, None, None

    def fetch(self, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
        return self.fetch_url(self.url, etag, last_modified)

    def fetch_url(self, url: str, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
        try:
            from playwright.sync_api import sync_playwright
            if self._page is None:
                self._playwright = sync_playwright().start()
                self._browser = self._playwright.chromium.launch(headless=True)
                self._page = self._browser.new_page()
            self._page.goto(url, wait_until="domcontentloaded", timeout=30000)
            self._page.wait_for_load_state("networkidle", timeout=10000)
            return FetchResult(200, self._page.content(), final_url=self._page.url)
        except Exception as exc:
            self.close()
            raise RuntimeError(f"browser fetch failed: {exc}") from exc

    def fetch_url_with_reveals(self, url: str) -> FetchResult:
        """Safely reveal read-only accordion/tab content when available.

        Controls that look state-changing (bag, buy, checkout, login, submit,
        delete, remove) are never clicked.  Navigation and form submission are
        also blocked by only clicking controls that advertise a collapsed
        disclosure state or a common tab/accordion data attribute.
        """
        result = self.fetch_url(url)
        if self._page is None:
            return result
        try:
            controls = self._page.locator("button[aria-expanded='false'], [role='button'][aria-expanded='false'], [data-toggle], [data-tab]")
            for index in range(min(controls.count(), 12)):
                control = controls.nth(index)
                label = ((control.get_attribute("aria-label") or "") + " " + (control.inner_text() or "")).casefold()
                if any(word in label for word in ("add to bag", "buy", "checkout", "login", "submit", "delete", "remove")):
                    continue
                try:
                    control.click(timeout=1500, no_wait_after=True)
                    self._page.wait_for_timeout(100)
                except Exception:
                    continue
            return FetchResult(200, self._page.content(), final_url=self._page.url)
        except Exception as exc:
            raise RuntimeError(f"browser reveal failed: {exc}") from exc

    def close(self) -> None:
        if self._browser:
            self._browser.close()
        if self._playwright:
            self._playwright.stop()
        self._playwright = self._browser = self._page = None
