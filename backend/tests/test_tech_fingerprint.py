import httpx

from app.scraping.common.tech_fingerprint import detect_tech_stack, fetch_tech_stack


def test_detects_wordpress() -> None:
    html = '<link rel="stylesheet" href="/wp-content/themes/x/style.css">'
    assert detect_tech_stack(html) == ["WordPress"]


def test_detects_multiple_signatures_in_order() -> None:
    html = """
    <script src="https://www.googletagmanager.com/gtag/js?id=G-XXX"></script>
    <script src="https://js.hs-scripts.com/12345.js"></script>
    <link rel="stylesheet" href="/wp-content/themes/x/style.css">
    """
    assert detect_tech_stack(html) == ["WordPress", "Google Analytics", "HubSpot"]


def test_no_signatures_is_empty_list() -> None:
    assert detect_tech_stack("<html><body>Plain site</body></html>") == []


def test_empty_html_is_empty_list() -> None:
    assert detect_tech_stack("") == []


async def test_fetch_tech_stack_detects_from_response_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text='<link href="/wp-content/style.css">', headers={"content-type": "text/html"}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await fetch_tech_stack("https://example.com", client=client) == ["WordPress"]


async def test_fetch_tech_stack_no_website_is_empty() -> None:
    assert await fetch_tech_stack(None) == []


async def test_fetch_tech_stack_network_error_is_empty() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await fetch_tech_stack("https://example.com", client=client) == []


def test_detects_pixels_booking_and_response_headers() -> None:
    html = """
    <script src="https://connect.facebook.net/en_US/fbevents.js"></script>
    <script src="https://www.googletagmanager.com/gtm.js?id=GTM-123"></script>
    <script src="https://assets.calendly.com/assets/external/widget.js"></script>
    <script src="https://js.stripe.com/v3/"></script>
    <p>Read our review of wix.com and squarespace.com</p>
    """
    detected = detect_tech_stack(
        html,
        headers={"Server": "cloudflare", "x-vercel-id": "iad1::abc"},
    )
    assert "Google Tag Manager" in detected
    assert "Meta Pixel" in detected
    assert "Calendly" in detected
    assert "Stripe" in detected
    assert "Cloudflare" in detected
    assert "Vercel" in detected
    # Plain prose mentions must NOT trigger false positives for Wix / Squarespace
    assert "Wix" not in detected
    assert "Squarespace" not in detected


async def test_fetch_tech_stack_handles_bare_domain_and_skips_directories() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text='<script src="https://cdn.shopify.com/s/files/x.js"></script>',
            headers={"content-type": "text/html", "x-shopify-stage": "production"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await fetch_tech_stack("acme-shop.example", client=client) == ["Shopify"]
        assert await fetch_tech_stack("https://www.facebook.com/acmeshop", client=client) == []
        assert await fetch_tech_stack("http://127.0.0.1:8000", client=client) == []
