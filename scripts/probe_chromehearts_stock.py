"""Read-only, bounded stock-boundary research for a real product's sizes.

Run from the repository root: python -m scripts.probe_chromehearts_stock
Saves timestamped public responses; does not use accounts, carts or the DB.
The inferred boundary is storefront orderability, not audited warehouse stock.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from app.fetchers.http_fetcher import HttpMenuFetcher


PRODUCT_URL = "https://www.chromehearts.com/boxers-leggings/boxer-brief---shorts/158552BLKXXXXXX.html"
CAP = 1000
MAX_REQUESTS = 90
KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[1]


def now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def with_query(url: str, **changes: str) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update(changes)
    return urlunsplit(parts._replace(query=urlencode(query)))


def selected_options(product: dict) -> dict:
    return {
        attribute["id"]: value["value"]
        for attribute in product.get("variationAttributes") or []
        for value in attribute.get("values", [])
        if value.get("selected") is True
    }


class Capture:
    def __init__(self):
        stamp = datetime.now(KST).strftime("%Y%m%dT%H%M%S%f%z")
        self.directory = ROOT / "docs/research/captures/stock-boundary" / stamp
        self.directory.mkdir(parents=True, exist_ok=False)
        self.fetcher = HttpMenuFetcher()
        self.records = []
        self.report = {
            "started_at": now(), "source": PRODUCT_URL, "method": "GET only",
            "quantity_cap": CAP, "request_cap": MAX_REQUESTS,
            "interpretation": "inferred storefront orderability boundary; not a direct inventory field",
            "requests": self.records, "sizes": [],
        }
        self.last_request = 0.0

    def save(self):
        (self.directory / "summary.json").write_text(
            json.dumps(self.report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def get(self, url: str, label: str, json_expected: bool = True):
        parsed = urlsplit(url)
        allowed = parsed.path.endswith("/Product-Variation") or url == PRODUCT_URL
        if parsed.scheme != "https" or parsed.hostname != "www.chromehearts.com" or not allowed:
            raise ValueError("Request is outside the two allowed read-only resources")
        if len(self.records) >= MAX_REQUESTS:
            raise RuntimeError("Request budget exhausted; no stock number inferred")
        time.sleep(max(0, 1.0 - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()
        response = self.fetcher.client.get(url, headers={"Accept": "application/json" if json_expected else "text/html"})
        cookies = SimpleCookie()
        cookies.load(response.request.headers.get("cookie", ""))
        locale = {key: cookies[key].value if key in cookies else None for key in self.fetcher.US_COOKIES}
        filename = f"{len(self.records) + 1:03d}-{label}.{'json' if json_expected else 'html'}"
        record = {
            "at": now(), "url": url, "final_url": str(response.url), "method": "GET",
            "status": response.status_code, "locale_cookies": locale,
            "response_headers": {k: response.headers.get(k) for k in ("content-type", "date", "age", "cache-control")},
            "file": filename,
        }
        self.records.append(record)
        self.save()
        response.raise_for_status()  # includes 403/429: stop, never count as sold out
        if locale != self.fetcher.US_COOKIES:
            raise ValueError("US locale request verification failed")
        data = response.json() if json_expected else response.text
        (self.directory / filename).write_text(
            json.dumps(data, ensure_ascii=False, indent=2) if json_expected else data,
            encoding="utf-8",
        )
        return data

    def probe(self, url: str, size: str, quantity: int, expected: dict, variant: str | None = None):
        if not 1 <= quantity <= CAP:
            raise ValueError("Quantity is outside the bounded research range")
        data = self.get(with_query(url, quantity=str(quantity)), f"{size}-q{quantity}")
        p = data.get("product") or {}
        if p.get("productType") != "variant" or p.get("readyToOrder") is not True:
            raise ValueError("Response did not resolve to an order-ready variant")
        if p.get("online") is not True or p.get("selectedQuantity") != quantity:
            raise ValueError("Offline product or quantity was changed by server")
        if selected_options(p) != expected or (variant and p.get("id") != variant):
            raise ValueError("Selected color/size or variant ID changed")
        if not isinstance(p.get("available"), bool):
            raise ValueError("Response has no boolean orderability")
        messages = (p.get("availability") or {}).get("messages", [])
        if p["available"] and messages != ["In Stock"]:
            raise ValueError("Orderable response is not unambiguously In Stock")
        observation = {
            "quantity": quantity, "available": p["available"], "variant_id": p["id"],
            "selected": selected_options(p), "messages": messages,
            "max_order_quantity": p.get("maxOrderQuantity"), "at": now(),
            "file": self.records[-1]["file"],
        }
        self.records[-1]["observation"] = observation
        self.save()
        return observation

    def run(self):
        html = self.get(PRODUCT_URL, "product", False)
        soup = BeautifulSoup(html, "html.parser")
        metadata = next(
            (
                node
                for node in soup.select("[data-defaultvariant-url]")
                if node.get("data-defaultvariant-url")
            ),
            None,
        )
        if metadata is None:
            raise ValueError("Page has no observed variant URL")
        url = urljoin(PRODUCT_URL, metadata["data-defaultvariant-url"])
        base = self.get(url, "default-variant")["product"]
        selected = selected_options(base)
        self.report.update({"name": base.get("productName"), "selected_color": selected.get("colorVal")})
        size_attribute = next(a for a in base["variationAttributes"] if a["id"] == "size")
        base_query = dict(parse_qsl(urlsplit(url).query))
        size_key = next(key for key in base_query if key.startswith("dwvar_") and key.endswith("_size"))
        for option in size_attribute["values"]:
            size = option["value"]
            size_url = with_query(url, **{size_key: size})
            expected = {**selected, "size": size}
            first = self.probe(size_url, size, 1, expected)
            variant = first["variant_id"]
            row = {"size": option["displayValue"], "code": size, "variant_id": variant, "color": selected.get("colorVal")}
            if not first["available"]:
                second = self.probe(size_url, size, 1, expected, variant)
                row.update({"status": "unavailable_at_quantity_one" if not second["available"] else "unstable", "boundary": None})
            else:
                upper = self.probe(size_url, size, CAP, expected, variant)
                if upper["available"]:
                    row.update({"status": "lower_bound", "at_least": CAP, "boundary": None})
                else:
                    low, high = 1, CAP
                    while high - low > 1:
                        mid = (low + high) // 2
                        result = self.probe(size_url, size, mid, expected, variant)
                        if result["available"]:
                            low = mid
                        else:
                            high = mid
                    # Recheck both sides in reverse order too, detecting a moving boundary.
                    checks = [self.probe(size_url, size, q, expected, variant) for q in [low, high, high, low]]
                    stable = [item["available"] for item in checks] == [True, False, False, True]
                    row.update({"status": "confirmed_boundary" if stable else "unstable", "boundary": low if stable else None, "checks": checks})
            row["checked_at"] = now()
            self.report["sizes"].append(row)
            self.save()
            print(json.dumps(row, ensure_ascii=False), flush=True)


def main():
    capture = Capture()
    print(f"Evidence: {capture.directory}", flush=True)
    try:
        capture.run()
        capture.report["complete"] = True
    except Exception as exc:
        capture.report.update({"complete": False, "error": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        capture.report["finished_at"] = now()
        capture.save()
        capture.fetcher.close()


if __name__ == "__main__":
    main()
