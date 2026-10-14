import socket
from unittest.mock import patch

import httpx

from app.scraping.common.website_finder import (
    get_website,
    is_directory_url,
    search_website_on_startpage,
    search_website_via_api,
    verify_website_detailed,
)

_PUBLIC_ADDRINFO = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

STARTPAGE_RESULTS_HTML = """
<html><body>
<div class="w-gl__result">
  <a class="w-gl__result-title" href="https://www.facebook.com/joesplumbing"
     >Joe's Plumbing - Facebook</a>
</div>
<div class="w-gl__result">
  <a class="w-gl__result-title" href="https://joesplumbing.com/">Joe's Plumbing | Official Site</a>
</div>
<div class="w-gl__result">
  <a class="w-gl__result-title" href="https://www.yelp.com/biz/joes-plumbing"
     >Joe's Plumbing - Yelp</a>
</div>
</body></html>
"""


def _transport(handler):
    return httpx.MockTransport(handler)


async def test_get_website_returns_final_url_after_redirect() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "example.com":
            return httpx.Response(301, headers={"Location": "https://www.example.com/"})
        return httpx.Response(200, text="<html>ok</html>")

    async with httpx.AsyncClient(transport=_transport(handler), follow_redirects=True) as client:
        result = await get_website("example.com", client=client)

    assert result == "https://www.example.com/"


async def test_get_website_normalizes_missing_scheme() -> None:
    seen_urls = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, text="ok")

    async with httpx.AsyncClient(transport=_transport(handler)) as client:
        await get_website("www.example.com", client=client)

    assert seen_urls == ["https://www.example.com"]


async def test_get_website_returns_none_on_4xx() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="not found")

    async with httpx.AsyncClient(transport=_transport(handler)) as client:
        result = await get_website("https://dead-domain.example", client=client)

    assert result is None


async def test_get_website_returns_none_on_connection_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    async with httpx.AsyncClient(transport=_transport(handler)) as client:
        result = await get_website("https://unreachable.example", client=client)

    assert result is None


async def test_get_website_returns_none_for_blank_candidate() -> None:
    assert await get_website("") is None
    assert await get_website("   ") is None


async def test_search_website_on_startpage_skips_directory_sites() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.startpage.com":
            return httpx.Response(200, text=STARTPAGE_RESULTS_HTML)
        # Every candidate the search surfaces resolves fine.
        return httpx.Response(200, text="<html>ok</html>")

    async with httpx.AsyncClient(transport=_transport(handler)) as client:
        result = await search_website_on_startpage("Joe's Plumbing", "Austin, TX", client=client)

    assert result == "https://joesplumbing.com/"


async def test_search_website_on_startpage_falls_through_dead_links() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.startpage.com":
            return httpx.Response(200, text=STARTPAGE_RESULTS_HTML)
        if request.url.host == "joesplumbing.com":
            return httpx.Response(404, text="gone")
        return httpx.Response(200, text="<html>ok</html>")

    async with httpx.AsyncClient(transport=_transport(handler)) as client:
        result = await search_website_on_startpage("Joe's Plumbing", "Austin, TX", client=client)

    # Only the directory sites and the dead joesplumbing.com were candidates,
    # and directory sites are filtered before ever being fetched.
    assert result is None


async def test_search_website_on_startpage_returns_none_for_blank_query() -> None:
    assert await search_website_on_startpage("", "") is None


async def test_search_website_on_startpage_skips_subdomains_of_directory_sites() -> None:
    """`app.startpage.com` is not `startpage.com` to an exact-match check, and it
    is the first link on every results page -- so it used to win outright."""
    html = """
    <html><body>
      <a href="https://app.startpage.com?source=home-hamburger">Get the app</a>
      <a href="https://m.facebook.com/joesplumbing">Joe's Plumbing</a>
      <a href="https://joesplumbing.com/">Joe's Plumbing | Official Site</a>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.startpage.com":
            return httpx.Response(200, text=html)
        return httpx.Response(200, text="<html>ok</html>")

    async with httpx.AsyncClient(transport=_transport(handler)) as client:
        result = await search_website_on_startpage("Joe's Plumbing", "Austin, TX", client=client)

    assert result == "https://joesplumbing.com/"


async def test_search_website_on_startpage_treats_a_captcha_page_as_no_results() -> None:
    """The challenge page answers 200 and carries its own outbound links; mining
    them hands back a website that has nothing to do with the business."""
    captcha_html = (
        '<html><body><a href="https://www.reddit.com/r/StartpageSearch/">help</a></body></html>'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sp/search":
            return httpx.Response(
                302, headers={"Location": "https://www.startpage.com/sp/captcha-block?bc=PK"}
            )
        return httpx.Response(200, text=captcha_html)

    async with httpx.AsyncClient(transport=_transport(handler), follow_redirects=True) as client:
        result = await search_website_on_startpage("Joe's Plumbing", "Austin, TX", client=client)

    assert result is None


async def test_search_website_on_startpage_requires_business_name() -> None:
    assert await search_website_on_startpage("", "Austin, TX") is None
    assert await search_website_on_startpage("   ", "Austin, TX") is None


async def test_search_website_ignores_nav_links_when_organic_results_exist() -> None:
    html = """
    <html><body>
      <header><a href="https://random-ad-partner.example/promo">Promo</a></header>
      <div class="w-gl__result">
        <a class="w-gl__result-title" href="https://joesplumbing.com/">Joe's Plumbing</a>
      </div>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.startpage.com":
            return httpx.Response(200, text=html)
        return httpx.Response(200, text="<html>ok</html>")

    async with httpx.AsyncClient(transport=_transport(handler)) as client:
        result = await search_website_on_startpage("Joe's Plumbing", "Austin, TX", client=client)

    assert result == "https://joesplumbing.com/"


async def test_search_website_rejects_redirect_to_directory_domain() -> None:
    html = """
    <html><body>
      <div class="w-gl__result">
        <a class="w-gl__result-title" href="https://short.example/joes">Joe's</a>
      </div>
      <div class="w-gl__result">
        <a class="w-gl__result-title" href="https://joesreal.example/">Joe's Real Site</a>
      </div>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.startpage.com":
            return httpx.Response(200, text=html)
        if request.url.host == "short.example":
            return httpx.Response(302, headers={"Location": "https://www.facebook.com/joes"})
        return httpx.Response(200, text="<html>ok</html>")

    async with httpx.AsyncClient(transport=_transport(handler), follow_redirects=True) as client:
        with patch("app.marketing.webhook.socket.getaddrinfo", return_value=_PUBLIC_ADDRINFO):
            result = await search_website_on_startpage("Joe's", "Austin, TX", client=client)

    assert result == "https://joesreal.example/"


async def test_search_website_rejects_inline_200_challenge_html() -> None:
    html = """
    <html><body>
      <p>Please verify you are human to continue.</p>
      <a href="https://some-random-link.example/">continue</a>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=_transport(handler)) as client:
        assert await search_website_on_startpage("Joe's", "Austin", client=client) is None


async def test_verify_website_detailed_and_ssrf_guards() -> None:
    assert (await verify_website_detailed("mailto:info@acme.com")) == (None, "invalid")
    assert (await verify_website_detailed("http://127.0.0.1/admin")) == (None, "invalid")
    assert (await verify_website_detailed("http://169.254.169.254/latest/")) == (None, "invalid")
    assert (await verify_website_detailed("http://localhost:8000")) == (None, "invalid")
    assert is_directory_url("https://www.yelp.com/biz/joes") is True
    assert is_directory_url("https://joesplumbing.com") is False

    with patch("app.marketing.webhook.socket.getaddrinfo", return_value=_PUBLIC_ADDRINFO):
        def handler_403(request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, text="cloudflare challenge")

        async with httpx.AsyncClient(transport=_transport(handler_403)) as client:
            assert await verify_website_detailed("https://acme.example", client=client) == (
                None,
                "blocked",
            )

        def handler_404(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, text="gone")

        async with httpx.AsyncClient(transport=_transport(handler_404)) as client:
            assert await verify_website_detailed("https://acme.example", client=client) == (
                None,
                "dead",
            )

        def handler_timeout(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=request)

        async with httpx.AsyncClient(transport=_transport(handler_timeout)) as client:
            assert await verify_website_detailed("https://acme.example", client=client) == (
                None,
                "error",
            )


def test_search_website_via_api_skips_directories_and_validates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "google.serper.dev":
            return httpx.Response(
                200,
                json={
                    "organic": [
                        {"title": "Yelp", "link": "https://www.yelp.com/biz/acme"},
                        {"title": "Acme Official", "link": "https://acmeofficial.example/"},
                    ]
                },
            )
        return httpx.Response(200, text="<html>ok</html>")

    with (
        httpx.Client(transport=_transport(handler), follow_redirects=True) as client,
        patch("app.marketing.webhook.socket.getaddrinfo", return_value=_PUBLIC_ADDRINFO),
    ):
        url, provider = search_website_via_api(
            "Acme", "Austin", api_keys={"serper": "k"}, client=client
        )

    assert url == "https://acmeofficial.example/"
    assert provider == "serper"
