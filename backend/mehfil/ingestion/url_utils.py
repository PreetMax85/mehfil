"""URL extraction from messy Android share text, tracking parameter stripping, and domain normalization."""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _is_blocked_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return True
    if isinstance(addr, ipaddress.IPv4Address) and addr in _TAILSCALE_CGNAT:
        return True
    return False


def assert_safe_public_url(url: str) -> None:
    """Reject non-http(s), local/internal hostnames, and private/loopback/Tailscale IPs."""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError(f"URL missing host: {url!r}")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError(f"Blocked internal hostname: {host!r}")

    # Direct IP literal check
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if _is_blocked_ip(ip_obj):
            raise ValueError(f"Blocked non-public IP address: {host!r}")
        return

    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve hostname {host!r}: {exc}") from exc

    if not infos:
        raise ValueError(f"Hostname {host!r} resolved to no addresses")
    for info in infos:
        ip_str = info[4][0]
        try:
            resolved = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise ValueError(f"Invalid resolved IP {ip_str!r} for {host!r}") from exc
        if _is_blocked_ip(resolved):
            raise ValueError(f"Blocked URL resolving to non-public IP {ip_str!r} ({host!r})")


_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_TRAILING_PUNCT = ".,)!?;:'\"]}"

_TRACKING_EXACT = frozenset(
    {
        "igsh",
        "igshid",
        "fbclid",
        "gclid",
        "dclid",
        "si",
        "ref",
        "ref_src",
        "ref_url",
        "feature",
        "share_id",
        "spm",
        "mc_cid",
        "mc_eid",
        "context",
        "_branch_match_id",
        "_branch_referrer",
        "s",
        "t",
    }
)


def extract_first_url(text: str | None) -> str | None:
    """Extract the first http(s) URL from free-form Android share text."""
    if not text:
        return None
    match = _URL_RE.search(text)
    if not match:
        return None
    url = match.group(0).rstrip(_TRAILING_PUNCT)
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return None
    return url


def canonicalize_url(raw_url: str) -> str:
    """Validate and canonicalize an HTTP(S) URL, stripping tracking query params."""
    cleaned = raw_url.strip().rstrip(_TRAILING_PUNCT)
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid HTTP(S) URL: {raw_url!r}")

    netloc = parsed.netloc.lower()
    # Normalize default ports
    if scheme == "https" and netloc.endswith(":443"):
        netloc = netloc[:-4]
    elif scheme == "http" and netloc.endswith(":80"):
        netloc = netloc[:-3]

    # Strip tracking params & sort remaining params deterministically
    kept_params: list[tuple[str, str]] = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=False):
        kl = k.lower()
        if kl.startswith("utm_") or kl in _TRACKING_EXACT:
            continue
        kept_params.append((k, v))
    kept_params.sort()

    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    query = urlencode(kept_params, doseq=True)
    return urlunparse((scheme, netloc, path, "", query, ""))


def extract_domain(url: str) -> str:
    """Return normalized throttling domain (instagram.com, reddit.com, youtube.com, ...)."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().strip(".")
    except ValueError:
        return "local"

    if not host:
        return "local"
    if host.startswith("www."):
        host = host[4:]

    if host == "instagram.com" or host.endswith(".instagram.com") or host == "instagr.am":
        return "instagram.com"
    if (
        host == "reddit.com"
        or host.endswith(".reddit.com")
        or host in ("redd.it", "v.redd.it", "i.redd.it")
    ):
        return "reddit.com"
    if host == "youtube.com" or host.endswith(".youtube.com") or host == "youtu.be":
        return "youtube.com"
    return host
