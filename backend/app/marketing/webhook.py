"""Validation, safe template rendering, and response mapping for HTTP / Webhook nodes."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.marketing.tokens import render_template

VALID_WEBHOOK_METHODS = ("POST", "PUT", "PATCH")
ALLOWED_WEBHOOK_SAVE_FIELDS = (
    "email",
    "phone",
    "mobile_phone",
    "website",
    "decision_maker",
    "linkedin",
    "tech_stack",
    "pain_points",
    "tags",
)
DEFAULT_WEBHOOK_TIMEOUT_SECONDS = 12.0
MIN_WEBHOOK_TIMEOUT_SECONDS = 1.0
MAX_WEBHOOK_TIMEOUT_SECONDS = 30.0

_BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal"}
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")
_NON_CANONICAL_NUMERIC_HOST_RE = re.compile(
    r"^(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*$"
)


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _parse_numeric_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    # Catch non-canonical IPv4 encodings (decimal integer, hex, octal, short dotted like 127.1).
    if _NON_CANONICAL_NUMERIC_HOST_RE.match(host):
        try:
            packed = socket.inet_aton(host)
            return ipaddress.IPv4Address(packed)
        except OSError:
            return None
    return None


def validate_webhook_url(
    raw_url: str | None, *, resolve_dns: bool = False
) -> tuple[str | None, str | None]:
    """Validate an outbound webhook URL and guard against SSRF.

    Returns `(normalized_url, error_message)`.
    When `resolve_dns=True`, blocks hostnames that resolve to private/loopback/metadata IPs
    and fails closed if DNS resolution fails.
    """
    url = str(raw_url or "").strip()
    if not url:
        return None, "Webhook URL is required"
    if not url.lower().startswith(("https://", "http://")):
        return None, "Webhook URL must start with https:// or http://"

    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        return None, "Webhook URL must start with https:// or http://"
    if parsed.username or parsed.password:
        return None, "Webhook URL must not include embedded credentials"

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or any(ch.isspace() for ch in host):
        return None, "Webhook URL has an invalid hostname"
    if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_HOST_SUFFIXES):
        return None, "Webhook URL must not point to a local or internal host"

    literal_ip = _parse_numeric_ip(host)
    if literal_ip is not None:
        if _is_disallowed_ip(literal_ip):
            return None, "Webhook URL must not point to a private, loopback, or metadata IP"
        # Reject non-canonical numeric encodings even if not private (e.g. 0x08080808).
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return None, "Webhook URL must not use non-canonical numeric IP encoding"
    elif "." not in host:
        return None, "Webhook URL must use a public hostname"
    elif resolve_dns:
        try:
            default_port = 443 if parsed.scheme.lower() == "https" else 80
            infos = socket.getaddrinfo(host, parsed.port or default_port)
        except OSError:
            return None, "Webhook URL hostname could not be resolved"
        if not infos:
            return None, "Webhook URL hostname could not be resolved"
        for info in infos:
            addr = info[4][0]
            try:
                resolved_ip = ipaddress.ip_address(addr)
            except ValueError:
                continue
            if _is_disallowed_ip(resolved_ip):
                return None, "Webhook URL resolves to a blocked private or internal IP"

    return url, None


_SENSITIVE_REDIRECT_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie"})


def _url_origin(url: str) -> tuple[str, str | None, int | None]:
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    port = parsed.port
    if port is None:
        port = 443 if scheme == "https" else (80 if scheme == "http" else None)
    return (scheme, (parsed.hostname or "").lower(), port)


def _strip_cross_origin_headers(kwargs: dict[str, Any], from_url: str, to_url: str) -> None:
    if _url_origin(from_url) == _url_origin(to_url):
        return
    headers = kwargs.get("headers")
    if not headers:
        return
    kwargs["headers"] = {
        k: v for k, v in dict(headers).items() if str(k).lower() not in _SENSITIVE_REDIRECT_HEADERS
    }


def safe_httpx_request(
    method: str,
    url: str,
    *,
    client: httpx.Client | None = None,
    max_redirects: int = 5,
    max_bytes: int = 512 * 1024,
    resolve_dns: bool = True,
    timeout: float = DEFAULT_WEBHOOK_TIMEOUT_SECONDS,
    **kwargs: Any,
) -> tuple[httpx.Response, bytes]:
    """Perform an outbound HTTP request with SSRF validation on every redirect hop.

    Always forces `follow_redirects=False` and reads response body with a hard byte cap.
    """
    current_url = url
    own_client = client is None
    http = client if client is not None else httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        for _ in range(max_redirects + 1):
            safe_url, err = validate_webhook_url(current_url, resolve_dns=resolve_dns)
            if err or not safe_url:
                raise httpx.InvalidURL(err or "Blocked outbound URL")
            kwargs["follow_redirects"] = False
            with http.stream(method, safe_url, **kwargs) as resp:
                if resp.status_code in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("location")
                    if not location:
                        return resp, b""
                    next_url = urljoin(str(resp.url), location)
                    _strip_cross_origin_headers(kwargs, safe_url, next_url)
                    current_url = next_url
                    if resp.status_code == 303 and method.upper() not in {"GET", "HEAD"}:
                        method = "GET"
                        kwargs.pop("json", None)
                        kwargs.pop("data", None)
                        kwargs.pop("content", None)
                    continue
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes():
                    if not chunk:
                        continue
                    remaining = max_bytes - total
                    if remaining <= 0:
                        break
                    if len(chunk) > remaining:
                        chunks.append(chunk[:remaining])
                        total += remaining
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                return resp, b"".join(chunks)
        raise httpx.TooManyRedirects(f"Exceeded max redirects ({max_redirects})")
    finally:
        if own_client:
            http.close()


async def async_safe_httpx_request(
    method: str,
    url: str,
    *,
    client: httpx.AsyncClient | None = None,
    max_redirects: int = 5,
    max_bytes: int = 512 * 1024,
    resolve_dns: bool = True,
    timeout: float = DEFAULT_WEBHOOK_TIMEOUT_SECONDS,
    **kwargs: Any,
) -> tuple[httpx.Response, bytes]:
    """Async counterpart to `safe_httpx_request`."""
    current_url = url
    own_client = client is None
    http = (
        client if client is not None else httpx.AsyncClient(timeout=timeout, follow_redirects=False)
    )
    try:
        for _ in range(max_redirects + 1):
            safe_url, err = validate_webhook_url(current_url, resolve_dns=resolve_dns)
            if err or not safe_url:
                raise httpx.InvalidURL(err or "Blocked outbound URL")
            kwargs["follow_redirects"] = False
            async with http.stream(method, safe_url, **kwargs) as resp:
                if resp.status_code in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("location")
                    if not location:
                        return resp, b""
                    next_url = urljoin(str(resp.url), location)
                    _strip_cross_origin_headers(kwargs, safe_url, next_url)
                    current_url = next_url
                    if resp.status_code == 303 and method.upper() not in {"GET", "HEAD"}:
                        method = "GET"
                        kwargs.pop("json", None)
                        kwargs.pop("data", None)
                        kwargs.pop("content", None)
                    continue
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    if not chunk:
                        continue
                    remaining = max_bytes - total
                    if remaining <= 0:
                        break
                    if len(chunk) > remaining:
                        chunks.append(chunk[:remaining])
                        total += remaining
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                return resp, b"".join(chunks)
        raise httpx.TooManyRedirects(f"Exceeded max redirects ({max_redirects})")
    finally:
        if own_client:
            await http.aclose()


def clamp_webhook_timeout(raw: Any) -> float:
    if raw is None or raw == "":
        return DEFAULT_WEBHOOK_TIMEOUT_SECONDS
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_WEBHOOK_TIMEOUT_SECONDS
    if val != val:  # NaN
        return DEFAULT_WEBHOOK_TIMEOUT_SECONDS
    return max(MIN_WEBHOOK_TIMEOUT_SECONDS, min(MAX_WEBHOOK_TIMEOUT_SECONDS, val))


def _render_json_templates(value: Any, ctx: dict[str, Any]) -> Any:
    if isinstance(value, str):
        return render_template(value, ctx, resolve_spintax=False)
    if isinstance(value, list):
        return [_render_json_templates(item, ctx) for item in value]
    if isinstance(value, dict):
        return {str(k): _render_json_templates(v, ctx) for k, v in value.items()}
    return value


def parse_webhook_headers(
    raw_headers: str | None, ctx: dict[str, Any] | None = None
) -> tuple[dict[str, str], str | None]:
    """Parse `headersJson` into a safe header dict, rejecting invalid JSON and CR/LF injection."""
    text = str(raw_headers or "").strip()
    if not text:
        return {}, None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {}, "Webhook headersJson is not valid JSON"
    if not isinstance(parsed, dict):
        return {}, "Webhook headersJson must be a JSON object"

    out: dict[str, str] = {}
    for raw_k, raw_v in parsed.items():
        if raw_v is None:
            continue
        key = str(raw_k).strip()
        if not key or "\r" in key or "\n" in key:
            return {}, f"Invalid webhook header name: {key!r}"
        val = str(raw_v)
        if ctx is not None:
            val = render_template(val, ctx, resolve_spintax=False)
        if "\r" in val or "\n" in val:
            return {}, f"Webhook header '{key}' contains invalid newline characters"
        out[key] = val
    return out, None


def build_webhook_body(
    raw_body: str | None,
    ctx: dict[str, Any],
    default_payload: dict[str, Any],
) -> tuple[Any, bool]:
    """Build webhook JSON payload without letting `{{tokens}}` corrupt JSON syntax.

    Returns `(payload, used_plain_text_fallback)`.
    """
    text = str(raw_body or "").strip()
    if not text:
        return default_payload, False
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        rendered = render_template(text, ctx, resolve_spintax=False)
        return {"text": rendered}, True
    return _render_json_templates(parsed, ctx), False


def extract_json_path(payload: Any, path: str) -> Any:
    """Resolve a flat key or dotted path (e.g. `data.contact.email` or `items.0.email`)."""
    if isinstance(payload, dict) and path in payload:
        return payload[path]
    curr = payload
    for part in str(path).split("."):
        if not part:
            return None
        if isinstance(curr, dict) and part in curr:
            curr = curr[part]
        elif isinstance(curr, list):
            try:
                idx = int(part)
            except ValueError:
                return None
            if 0 <= idx < len(curr):
                curr = curr[idx]
            else:
                return None
        else:
            return None
    return curr


def format_webhook_mapped_value(value: Any) -> str | None:
    """Convert a JSON response value to a clean lead field string (or None to skip)."""
    if value is None or isinstance(value, (bool, dict)):
        return None
    if isinstance(value, list):
        items = [
            str(item).strip()
            for item in value
            if isinstance(item, (str, int, float)) and not isinstance(item, bool)
            and str(item).strip()
        ]
        joined = ", ".join(items)
        return joined[:500] or None
    if isinstance(value, (str, int, float)):
        cleaned = str(value).strip()
        return cleaned[:500] or None
    return None
