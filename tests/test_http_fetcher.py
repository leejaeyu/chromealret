import httpx

from app.fetchers.http_fetcher import HttpMenuFetcher


def _cookie_header(request: httpx.Request) -> dict[str, str]:
    raw = request.headers.get("cookie", "")
    return dict(part.strip().split("=", 1) for part in raw.split(";") if "=" in part)


def test_http_fetcher_forces_us_cookies_through_redirects_and_set_cookie():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(
                302,
                headers={
                    "Location": "https://www.chromehearts.com/shop",
                    "Set-Cookie": "esw.location=KR; Domain=.chromehearts.com; Path=/",
                },
                request=request,
            )
        return httpx.Response(
            200,
            text="<html><nav id='shop'>SHOP</nav></html>",
            headers={
                "Set-Cookie": "esw.currency=KRW; Domain=.chromehearts.com; Path=/",
            },
            request=request,
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    fetcher = HttpMenuFetcher(client=client)

    result = fetcher.fetch()

    assert result.status_code == 200
    assert result.final_url == "https://www.chromehearts.com/shop"
    assert len(requests) == 2
    for request in requests:
        assert _cookie_header(request) == HttpMenuFetcher.US_COOKIES
    assert all(
        fetcher.client.cookies.get(name, domain=HttpMenuFetcher.COOKIE_DOMAIN, path="/") == value
        for name, value in HttpMenuFetcher.US_COOKIES.items()
    )


def test_http_fetcher_preserves_unrelated_session_cookies():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="<html></html>",
            headers={
                "Set-Cookie": "session=keep-me; Domain=.chromehearts.com; Path=/; HttpOnly",
            },
            request=request,
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    fetcher = HttpMenuFetcher(client=client)
    fetcher.fetch()

    assert fetcher.client.cookies.get("session", domain=HttpMenuFetcher.COOKIE_DOMAIN, path="/") == "keep-me"
    for name, value in HttpMenuFetcher.US_COOKIES.items():
        assert fetcher.client.cookies.get(name, domain=HttpMenuFetcher.COOKIE_DOMAIN, path="/") == value
