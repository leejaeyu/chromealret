from __future__ import annotations

import time
import httpx

from .base import FetchResult


class FetchError(RuntimeError):
    pass


class HttpMenuFetcher:
    """One reusable US-locale HTTP client; never bypasses access controls."""
    URL = "https://www.chromehearts.com/"
    US_COOKIES = {
        "esw.location": "US",
        "esw.currency": "USD",
        "esw.InternationalUser": "false",
    }
    COOKIE_DOMAIN = ".chromehearts.com"

    def __init__(self, url: str = URL, client: httpx.Client | None = None) -> None:
        self.url = url
        if client is None:
            self.client = httpx.Client(
                timeout=httpx.Timeout(20.0, connect=10.0), follow_redirects=True,
                headers={"User-Agent": "ChromeHeartsMenuMonitor/1.0 (+authorized monitoring)",
                         "Accept": "text/html,application/xhtml+xml",
                         "Accept-Language": "en-US,en;q=0.8"},
                event_hooks={"response": [self._on_response]},
            )
        else:
            self.client = client
            # Keep injected clients (tests and callers) on the same locale
            # policy, including intermediate redirect responses.
            self.client.event_hooks.setdefault("response", [])
            if self._on_response not in self.client.event_hooks["response"]:
                self.client.event_hooks["response"].append(self._on_response)
        self._enforce_us_cookies()

    def _enforce_us_cookies(self) -> None:
        """Keep the three locale cookies US even when the site sends Set-Cookie."""
        for name, value in self.US_COOKIES.items():
            # Remove host/path variants first. Otherwise a server cookie such
            # as esw.location=KR for www.chromehearts.com can win over the
            # broader .chromehearts.com cookie during redirect handling.
            self.client.cookies.delete(name)
            self.client.cookies.set(name, value, domain=self.COOKIE_DOMAIN, path="/")

    def _on_response(self, response: httpx.Response) -> None:
        # httpx invokes response hooks for each response in a redirect chain,
        # before the next redirected request is sent.
        self._enforce_us_cookies()

    def fetch(self, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
        return self.fetch_url(self.url, etag=etag, last_modified=last_modified)

    def fetch_url(self, url: str, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
        """Fetch another page using the same keep-alive client.

        The monitor intentionally shares one client for the homepage and
        discovered category/detail pages.  This keeps connection pooling and
        the existing retry/429 handling in one place.
        """
        self._enforce_us_cookies()
        headers: dict[str, str] = {}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = self.client.get(url, headers=headers)
                # Also enforce after the final response for callers that use a
                # custom transport without response hooks.
                self._enforce_us_cookies()
                if response.status_code == 304:
                    return FetchResult(304, None, etag, last_modified, True, str(response.url))
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After")
                    raise FetchError(f"HTTP 429; Retry-After={retry_after or 'not provided'}")
                if response.status_code >= 500:
                    raise FetchError(f"HTTP {response.status_code}")
                if response.status_code in {401, 403, 404}:
                    raise FetchError(f"HTTP {response.status_code}; response is not parsed")
                if response.status_code != 200:
                    raise FetchError(f"HTTP {response.status_code}; response is not parsed")
                return FetchResult(200, response.text, response.headers.get("ETag"),
                                   response.headers.get("Last-Modified"), final_url=str(response.url))
            except (httpx.HTTPError, FetchError) as exc:
                last_error = exc
                if isinstance(exc, FetchError) and "429" in str(exc):
                    break
                if attempt < 2 and not any(code in str(exc) for code in ("HTTP 401", "HTTP 403", "HTTP 404", "HTTP 429")):
                    # Respect a bounded Retry-After for rate limiting and use
                    # exponential backoff for transient server/network errors.
                    delay = 2 ** attempt
                    if isinstance(exc, FetchError) and "Retry-After=" in str(exc):
                        raw = str(exc).split("Retry-After=", 1)[1]
                        try:
                            delay = min(60, max(0, int(raw)))
                        except ValueError:
                            pass
                    time.sleep(delay)
        raise FetchError(str(last_error))

    def close(self) -> None:
        self.client.close()
