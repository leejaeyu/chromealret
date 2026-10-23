from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMETERS = {"gclid", "fbclid", "mc_cid", "mc_eid"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_name(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\xa0", " ")).strip().casefold()


def canonical_url(value: str | None) -> str | None:
    if not value or value.startswith("javascript:") or value == "#":
        return None
    parts = urlsplit(value)
    query = [(key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
             if key.casefold() not in TRACKING_PARAMETERS and not key.casefold().startswith("utm_")]
    # Keep the production host/path stable while removing only known tracking
    # parameters. A meaningful category query parameter remains part of the
    # identity.
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") or "/", urlencode(query), ""))


@dataclass(frozen=True)
class MenuItem:
    name: str
    normalized_name: str
    url: str | None
    parent: str | None
    parent_identifier: str | None
    depth: int
    position: int
    identity_key: str

    @classmethod
    def make(cls, name: str, url: str | None, parent: str | None, parent_identifier: str | None,
             depth: int, position: int) -> "MenuItem":
        normalized = normalize_name(name)
        cleaned_url = canonical_url(url)
        identity = f"url:{cleaned_url}" if cleaned_url else f"node:{parent_identifier or 'shop'}:{normalized}"
        return cls(name=" ".join(name.split()), normalized_name=normalized, url=cleaned_url,
                   parent=parent, parent_identifier=parent_identifier, depth=depth,
                   position=position, identity_key=identity)

    def payload(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Change:
    event_type: str
    menu_identity: str
    old: MenuItem | None
    new: MenuItem | None

    def payload(self) -> dict[str, Any]:
        return {"event_type": self.event_type, "menu_identity": self.menu_identity,
                "old": self.old.payload() if self.old else None,
                "new": self.new.payload() if self.new else None}


@dataclass(frozen=True)
class ObservedElement:
    page_url: str
    element_type: str
    identity_key: str
    text: str
    href: str | None
    parent_section: str | None
    action_type: str
    node_type: str
    payload_extra: dict[str, Any] | None = None
    aria_label: str | None = None

    def payload(self) -> dict[str, Any]:
        data = asdict(self)
        if self.payload_extra:
            data.update(self.payload_extra)
        return data


def snapshot_hash(items: list[MenuItem]) -> str:
    text = "\n".join(sorted(repr(item.payload()) for item in items))
    return hashlib.sha256(text.encode()).hexdigest()
