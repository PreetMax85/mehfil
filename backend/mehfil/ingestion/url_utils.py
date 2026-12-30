"""URL extraction from messy Android share text, tracking parameter stripping, and domain normalization."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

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
