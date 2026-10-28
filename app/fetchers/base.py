from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class FetchResult:
    status_code: int
    html: str | None
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
    final_url: str | None = None


class MenuFetcher(Protocol):
    def fetch(self, etag: str | None = None, last_modified: str | None = None) -> FetchResult: ...

    def fetch_url(self, url: str, etag: str | None = None, last_modified: str | None = None) -> FetchResult: ...

    def close(self) -> None: ...
