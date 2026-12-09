"""Same-origin guard for state-changing requests.

The server listens on 127.0.0.1 only, but any web page the student has open can still make their
browser send a POST to http://127.0.0.1:<port>/. Two cheap checks stop that:

* Host must be this machine (127.0.0.1, localhost or [::1]). A page that rebinds its own domain
  to 127.0.0.1 sends its own domain as the Host, so it fails here.
* Origin, when the browser sends one (it always does on a cross-site POST), must also be this
  machine. A request with no Origin (curl, the CLI) is fine: only browsers are the threat.

GET, HEAD and OPTIONS are never blocked. TEST_HOSTS is empty in production; the test suite adds
"testserver" (the Host Starlette's TestClient sends) in tests/conftest.py.
"""

from __future__ import annotations

from urllib.parse import urlsplit

LOCAL_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "[::1]", "::1"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
TEST_HOSTS: set[str] = set()


def _hostname(value: str) -> str:
    try:
        return (urlsplit("//" + value).hostname or "").lower()
    except ValueError:
        return ""


def _host_ok(host_header: str) -> bool:
    name = _hostname(host_header)
    return name in LOCAL_HOSTNAMES or name in TEST_HOSTS


def _origin_ok(origin: str) -> bool:
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and _host_ok(parts.netloc)


def rejection(method: str, host: str | None, origin: str | None) -> str | None:
    """None when the request may proceed, else a plain sentence saying why not."""
    if method.upper() in SAFE_METHODS:
        return None
    if not _host_ok(host or ""):
        return "This request did not come from this computer."
    if origin is not None and not _origin_ok(origin):
        return "This request came from another website, so it was blocked."
    return None
