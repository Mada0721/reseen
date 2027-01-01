"""Stable identifiers for the items of a list handled by the browser extension: videos, posts, and pages of any site."""
import re
from urllib.parse import SplitResult, urlsplit


_VIDEO = re.compile(r"[\w-]{11}", re.ASCII)
_POST = re.compile(r"/\w{1,15}/status/(\d{1,22})/?", re.ASCII)


def youtube_id(url: SplitResult) -> str | None:
    """Same watch, Shorts, live and short links as the extension."""
    host = url.hostname or ""
    video = ""
    if host == "youtube.com" or host.endswith(".youtube.com"):
        if url.path == "/watch":
            video = next((p[2:] for p in url.query.split("&") if p.startswith("v=")), "")
        elif match := re.match(r"/(?:shorts|live)/([^/]+)", url.path):
            video = match[1]
    elif host == "youtu.be":
        video = url.path[1:]
    return video if _VIDEO.fullmatch(video) else None


def public_page(value: str | None) -> bool:
    """A video, a post or a search on these two sites. Neither signs anyone in at such an address."""
    try:
        url = urlsplit(value or "")
        if (key := item_key({"url": value, "source": "browser"})) and key[0] != "web":
            return True
        return (url.scheme == "https" and url.username is None and url.port is None and
                (url.hostname, url.path) in {("www.youtube.com", "/results"), ("x.com", "/search")})
    except ValueError:
        return False


# The rule of canonical() in browser-extension/capture-policy.js, checked against it by tests/test_item_addresses.py.
_TRACKING = re.compile(r"(?:utm_.+|gclid|fbclid|msclkid|mc_eid|igshid)", re.IGNORECASE)
_SECRET = re.compile(r"token|secret|password|passwd|signature|session|api[_-]?key|^(?:key|sig|auth|code|state|sid|otp)$", re.IGNORECASE)
_NEVER_NAMES = re.compile(r"^(?:utm_|at_(?:medium|campaign|custom|link|format|bbc|ptr)|pk_|mtm_|mc_[ce]id$|_hs|hsa_|pf_rd|pd_rd|wt[._]|xtor$|igshi?d?$|srsltid$|spm$|s_kwcid$|dib(?:_tag)?$|yclid$|dclid$|gbraid$|wbraid$|twclid$|ttclid$)", re.IGNORECASE)
_COMES_FROM = re.compile(r"^(?:utm_|at_|pk_|mtm_|mc_|hs|_hs|pf_|pd_|wt[._]|trk|ref$|ref_|refer|src$|source|medium|cmp|spm$|scm$|xtor$|si$|smid$|ved$|usg$|ei$|sa$|share|from$|feature$|origin$|position$|pos$|rank$|algo|_encoding$|psc$|s_kwcid$|ns_|ito$|cid$|ncid$|ocid$|sr$|qid$|crid$)|click|clid$|visitor|session|campaign|track|affil|impression|_ref$", re.IGNORECASE)
_NAMES_ITEM = re.compile(r"^(?:id|v|p|t|f|q|s|k|no|num|sku|query|search|article|story|item|variant|product|topic|thread|post|news|doc|page|[a-z]{1,3}id)$|[_-]id$|[a-z]Id$")
_NO_PUBLIC = re.compile(r"(?:^|\.)(?:localhost|local|localdomain|internal|intranet|lan|home|corp|private|arpa|onion|test|invalid)$")
_HOST = re.compile(r"(?:[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?\.)+[a-z][a-z0-9-]*", re.ASCII)


def _names_item(path: str) -> bool:
    last = next((part for part in reversed(path.split("/")) if part), "")
    if last[:1] in ("@", "~") or re.search(r"\.(?:php|aspx?|jsp|cgi|do)$", last, re.IGNORECASE):
        return False
    return bool(re.search(r"[0-9]{4,}|(?:^|[-_.])[0-9]{3,}(?:$|[-_.])", last) or len(re.findall("[-_]", last)) >= 2 or
                re.fullmatch(r"(?=.*[0-9])(?=.*[A-Za-z])[\w-]{8,}", last, re.ASCII))


def _listed(tags) -> bool:
    """Saved from a list, as far as the row says. A page that was read keeps its usual grouping, by its title."""
    return tags is None or "item" in tags if isinstance(tags, (list, type(None))) else '"item"' in tags


def _is_canonical(url: SplitResult) -> bool:
    """An address written as the extension writes the one of an item: nothing left to remove."""
    if url.fragment or url.path in ("", "/") and not url.query or not _HOST.fullmatch(url.netloc) or _NO_PUBLIC.search(url.netloc):
        return False
    if (end := re.search(r"/([a-z]+)=[^/]*/?$", url.path, re.IGNORECASE)) and _COMES_FROM.search(end[1]):
        return False
    named = _names_item(url.path)
    for part in url.query.split("&") if url.query else ():
        name = part.split("=")[0]
        if not name or _TRACKING.fullmatch(name) or _NEVER_NAMES.search(name) or _SECRET.search(name):
            return False
        if named and "=" in part and (not _NAMES_ITEM.search(name) or _COMES_FROM.search(name)):
            return False
    return True


def item_key(row) -> tuple[str, str] | None:
    """Group only direct item links. Never infer an item from a title or a referring page."""
    value = row.get("url")
    if not value or row.get("source") not in ("browser", "youtube", "screen"):
        return None
    try:
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or url.username is not None or url.port is not None:
            return None
        if url.hostname in ("x.com", "www.x.com", "twitter.com", "www.twitter.com"):
            if post := _POST.fullmatch(url.path):
                return "x", post[1]
        elif video := youtube_id(url):
            return "youtube", video
        elif row["source"] == "browser" and _listed(row.get("tags")) and len(value) <= 1500 and value.isascii() and _is_canonical(url):
            return "web", value
    except ValueError:
        pass  # An unreadable address remains a separate search result.
    return None
