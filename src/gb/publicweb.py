"""Cookie-less public-web fetch helpers for ``gb fetch`` / ``gb web``.

Stdlib urllib only: no cookies, no auth prompts, no login-gated success path.
Login walls exit with code 3.
"""

from __future__ import annotations

import ipaddress
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

import trafilatura

USER_AGENT = "grokbot-comptools/gb-fetch"
FETCH_TIMEOUT = 20
LOGIN_WALL_EXIT = 3

# Last path segment (or well-known prefixes) that mean the page is a login wall.
_LOGIN_PATH_TAILS = frozenset(
    {
        "login",
        "log-in",
        "log_in",
        "signin",
        "sign-in",
        "sign_in",
        "signon",
        "sign-on",
        "wp-login.php",
        "sso",
    }
)
_LOGIN_PATH_MARKERS = (
    "/sso/",
    "/oauth/authorize",
    "/oauth2/authorize",
    "/saml2/",
    "/saml/",
    "/accounts/login",
    "/account/login",
    "/session/new",
)
_PASSWORD_INPUT = re.compile(r"<input\b[^>]*\btype\s*=\s*[\"']?password\b", re.I)
_LOGIN_TITLE = re.compile(
    r"<title[^>]*>\s*[^<]*(?:log\s*in|sign\s*in|sign\s*on|authenticate|\bsso\b)[^<]*</title>",
    re.I,
)
_LOGIN_HEADING = re.compile(
    r"<h[1-3][^>]*>\s*(?:log\s*in|sign\s*in|sign\s*on)\s*</h[1-3]>",
    re.I,
)
_LOGIN_FORM_ACTION = re.compile(
    r"<form\b[^>]*\baction\s*=\s*[\"'][^\"']*(?:log[-_]?in|sign[-_]?in|session|sso|auth)",
    re.I,
)


class PublicWebError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class FetchResult:
    body: bytes
    content_type: str
    final_url: str
    status: int
    headers: dict[str, str]
    hops: tuple[str, ...] = ()


class _RedirectLog(urllib.request.HTTPRedirectHandler):
    """Follow redirects but remember hops so a /login landing can fail closed."""

    def __init__(self) -> None:
        super().__init__()
        self.hops: list[str] = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        self.hops.append(str(newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def public_opener() -> tuple[urllib.request.OpenerDirector, _RedirectLog]:
    """Cookie-less, no-auth opener. Never prompts; never persists cookies."""
    redirects = _RedirectLog()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler(),
        urllib.request.HTTPHandler(),
        urllib.request.HTTPSHandler(),
        redirects,
    )
    opener.addheaders = [("User-Agent", USER_AGENT)]
    return opener, redirects


def _header_map(headers: object) -> dict[str, str]:
    if headers is None:
        return {}
    items = getattr(headers, "items", None)
    if callable(items):
        return {str(k): str(v) for k, v in items()}
    return {}


def path_looks_like_login(url: str) -> bool:
    parsed = urlparse(url)
    path = (parsed.path or "").lower().rstrip("/")
    last = path.split("/")[-1] if path else ""
    if last in _LOGIN_PATH_TAILS:
        return True
    return any(marker in path for marker in _LOGIN_PATH_MARKERS)


def _main_text_len(html: str) -> int:
    extracted = trafilatura.extract(
        html,
        include_tables=True,
        include_comments=False,
        favor_recall=True,
    )
    return len((extracted or "").strip())


def looks_like_login_html(html: str) -> bool:
    """True for a login wall, not a public article that merely has a sign-in widget."""
    if not html or html.startswith("%PDF"):
        return False
    has_password = _PASSWORD_INPUT.search(html) is not None
    titled = _LOGIN_TITLE.search(html) is not None
    headed = _LOGIN_HEADING.search(html) is not None
    form_login = _LOGIN_FORM_ACTION.search(html) is not None
    if titled and not has_password and len(html) < 20_000:
        return True
    if not has_password:
        return False
    if titled or headed or form_login:
        return True
    return _main_text_len(html) < 400


def login_wall_reason(
    *,
    url: str,
    final_url: str,
    status: int,
    headers: dict[str, str],
    body: bytes,
    hops: tuple[str, ...] = (),
) -> str | None:
    if status in {401, 403, 407}:
        return f"HTTP {status} (not public)"
    authenticate = headers.get("WWW-Authenticate") or headers.get("www-authenticate")
    if authenticate:
        return "WWW-Authenticate challenge (not public)"
    for candidate in (url, final_url, *hops):
        if path_looks_like_login(candidate):
            return f"login URL: {candidate}"
    text = body.decode("utf-8", errors="replace")
    if looks_like_login_html(text):
        return "page is a login wall (password form / sign-in); public-web only"
    return None


def _reject_non_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise PublicWebError(
            f"only public http(s) URLs are allowed, not {parsed.scheme or 'missing-scheme'!r}"
        )
    if parsed.username or parsed.password:
        raise PublicWebError(
            "login wall: URL contains credentials; public-web only (no logins)",
            code=LOGIN_WALL_EXIT,
        )
    host = (parsed.hostname or "").lower()
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        raise PublicWebError("LinkedIn URLs are not supported", code=LOGIN_WALL_EXIT)
    if host in {"localhost", "127.0.0.1", "::1"}:
        raise PublicWebError("only public http(s) URLs are allowed (not localhost)")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return
    if addr.is_private or addr.is_loopback or addr.is_link_local:
        raise PublicWebError(f"only public http(s) URLs are allowed (not private host {host})")


def fetch_public(url: str, *, timeout: float = FETCH_TIMEOUT) -> FetchResult:
    """GET a public URL. No cookies, no Authorization, no auth prompts."""
    _reject_non_public_url(url)
    opener, redirects = public_opener()
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT},
        method="GET",
        unverifiable=True,
    )
    # Never attach stored cookies or credentials.
    if request.has_header("Cookie"):
        request.remove_header("Cookie")
    if request.has_header("Authorization"):
        request.remove_header("Authorization")
    try:
        with opener.open(request, timeout=timeout) as resp:
            body = resp.read()
            status = int(getattr(resp, "status", 200) or 200)
            content_type = resp.headers.get("Content-Type", "")
            final_url = str(getattr(resp, "geturl", lambda: url)())
            headers = _header_map(resp.headers)
            hops = tuple(redirects.hops)
    except urllib.error.HTTPError as exc:
        body = exc.read() or b""
        headers = _header_map(exc.headers)
        final_url = str(getattr(exc, "url", url) or url)
        hops = tuple(redirects.hops)
        reason = login_wall_reason(
            url=url,
            final_url=final_url,
            status=int(exc.code),
            headers=headers,
            body=body,
            hops=hops,
        )
        if reason:
            raise PublicWebError(f"login wall: {reason}", code=LOGIN_WALL_EXIT) from exc
        raise PublicWebError(f"fetch failed: {url}: HTTP {exc.code}", code=1) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise PublicWebError(f"fetch failed: {url}: {exc}") from exc

    reason = login_wall_reason(
        url=url,
        final_url=final_url,
        status=status,
        headers=headers,
        body=body,
        hops=hops,
    )
    if reason:
        raise PublicWebError(f"login wall: {reason}", code=LOGIN_WALL_EXIT)
    return FetchResult(
        body=body,
        content_type=content_type,
        final_url=final_url,
        status=status,
        headers=headers,
        hops=hops,
    )


def looks_like_pdf(url: str, content_type: str = "", body: bytes = b"") -> bool:
    """True when the URL path, Content-Type, or magic bytes indicate a PDF."""
    path = urlparse(url).path.lower()
    if path.endswith(".pdf"):
        return True
    if "application/pdf" in (content_type or "").lower():
        return True
    return body.startswith(b"%PDF")
