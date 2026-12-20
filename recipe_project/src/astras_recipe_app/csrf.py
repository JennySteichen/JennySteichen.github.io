"""
Refusing forged form posts (CSRF): a request that changes something must come from this
app's own pages.

Two layers, so either alone would stop the attack:

- The session cookie is SameSite=Lax (sessions.py), so a browser doesn't send it with a
  form another website posts here.
- `is_same_origin` checks that a state-changing request (POST, PUT, PATCH, DELETE) names
  this app as where it came from. Browsers send an `Origin` header on form posts and pages
  can't forge it; when it is missing, the `Referer` must start with this app's address. A
  request with neither is refused.

The app's address is the configured APP_BASE_URL, not the request's Host header, so the
check still holds behind Nginx and the Cloudflare Tunnel.
"""

from collections.abc import Mapping
from urllib.parse import urlsplit

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def is_same_origin(method: str, headers: Mapping[str, str], app_base_url: str) -> bool:
    """True when a request may go ahead: it changes nothing, or it came from this app.

    Args:
        method: The HTTP method.
        headers: The request headers (case-insensitive lookups, as Starlette provides).
        app_base_url: This app's own address, such as https://recipes.example.com.
    """
    if method.upper() in SAFE_METHODS:
        return True
    expected = _origin(app_base_url)
    origin = headers.get("origin")
    if origin:
        return origin.lower() == expected
    referer = headers.get("referer")
    return bool(referer) and _origin(referer) == expected
