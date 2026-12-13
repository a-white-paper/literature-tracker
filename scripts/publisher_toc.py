"""Discover publisher-provided graphical abstracts through public journal feeds.

Only explicit graphical-abstract evidence is accepted. RSS/Atom items are
matched to already-admitted papers by DOI, never by title similarity. Images
are linked, not downloaded or republished in the repository.
"""

import html
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlparse, urlunparse
from urllib.request import Request, urlopen

# Official feed URLs and documented publisher feed patterns. Each feed is fetched
# once per run, rather than requesting the same feed for every paper.
FEEDS = {
    "JACS": ("acs", "https://pubs.acs.org/rss/jacsat/asap.xml"),
    "Organic Letters": ("acs", "https://pubs.acs.org/rss/orlef7/asap.xml"),
    "ACS Catalysis": ("acs", "https://pubs.acs.org/rss/accacs/asap.xml"),
    "JOC": ("acs", "https://pubs.acs.org/rss/joceah/asap.xml"),
    "Angewandte Chemie International Edition": ("wiley", "https://onlinelibrary.wiley.com/feed/15213773/most-recent"),
    "Chemical Science": ("rsc", "https://feeds.rsc.org/rss/SC"),
    "Chemical Communications": ("rsc", "https://feeds.rsc.org/rss/CC"),
    "Green Chemistry": ("rsc", "https://feeds.rsc.org/rss/GC"),
    "Organic & Biomolecular Chemistry": ("rsc", "https://feeds.rsc.org/rss/OB"),
    "Nature Chemistry": ("nature", "https://www.nature.com/nchem.rss"),
    "Nature Catalysis": ("nature", "https://www.nature.com/natcatal.rss"),
    "Nature Synthesis": ("nature", "https://www.nature.com/natsynth.rss"),
    "Chem": ("elsevier", "https://www.cell.com/chem/inpress.rss"),
    "ChemRxiv": ("chemrxiv", "https://chemrxiv.org/action/showFeed?type=latest&format=rss"),
}

DOI_PATTERN = re.compile(r"10\.\d{4,9}/[^\s<>\"?#]+", re.I)
# The URL suffix is evidence only for the corresponding publisher family.
PUBLISHER_GRAPHIC_PATTERNS = {
    "rsc": re.compile(r"[-_]ga\.(?:jpg|jpeg|png|gif|webp)$", re.I),
    "wiley": re.compile(r"[-_](?:toc|gabs)(?:[-_]\d+)?\.(?:jpg|jpeg|png|gif|webp)$", re.I),
    "acs": re.compile(r"(?:[-_/]toc(?:[-_/]|\.)|[-_]ga\.)", re.I),
    "elsevier": re.compile(r"[-_]ga\d*\.(?:jpg|jpeg|png|gif|webp)$", re.I),
}
# A filename alone is evidence only on the corresponding publisher domain.
PUBLISHER_DOMAINS = {
    "rsc": ("rsc.org",),
    "wiley": ("wiley.com", "wiley-vch.de"),
    "acs": ("acs.org",),
    "elsevier": ("sciencedirect.com", "elsevier.com", "elseviercontent.com", "cell.com", "els-cdn.com"),
}
EXPLICIT_LABEL = re.compile(
    r"graphical[\s_-]*abstract|graphic[\s_-]*abstract|abstract[\s_-]*graphic|"
    r"toc[\s_-]*(?:graphic|image|figure)|table[\s_-]*of[\s_-]*contents[\s_-]*(?:graphic|image)",
    re.I,
)
REJECT = re.compile(r"favicon|logo|placeholder|sprite|avatar|tracking|pixel|default[-_]image", re.I)
UA = "LiteratureTracker/1.0 (+https://github.com/a-white-paper/literature-tracker)"


def publisher_family(doi):
    """Identify a publisher family from the paper's DOI prefix."""
    return {
        "10.1021": "acs", "10.1039": "rsc", "10.1002": "wiley",
        "10.1038": "nature", "10.1016": "elsevier", "10.26434": "chemrxiv",
    }.get(str(doi).lower().split("/")[0], "")


def canonical_doi(value):
    """Extract and normalize a DOI from a feed identifier or article URL."""
    match = DOI_PATTERN.search(unquote(html.unescape(str(value or ""))))
    if not match:
        return ""
    # Strip common URL delimiters, not DOI version suffixes.
    return match.group().rstrip(".,;").lower()


def explicit_graphic(label, url, family=""):
    """Recognize an explicit label or a known publisher graphic filename."""
    path = unquote(urlparse(url).path)
    if REJECT.search(url):
        return False
    if EXPLICIT_LABEL.search(label):
        return True
    pattern = PUBLISHER_GRAPHIC_PATTERNS.get(family)
    host = urlparse(url).hostname or ""
    domains = PUBLISHER_DOMAINS.get(family, ())
    owned_host = any(host == d or host.endswith("." + d) for d in domains)
    return bool(owned_host and pattern and pattern.search(path))


def public_image_url(value, base):
    """Resolve a publisher image link without guessing or inventing a URL."""
    url = urljoin(base, html.unescape(str(value or "")).strip())
    p = urlparse(url)
    # Older RSS feeds sometimes use HTTP for a publisher's image URL. Only
    # upgrade known publisher hosts; other insecure URLs are rejected.
    known_hosts = {d for domains in PUBLISHER_DOMAINS.values() for d in domains}
    host = p.hostname or ""
    if p.scheme == "http" and any(host == d or host.endswith("." + d) for d in known_hosts):
        p = p._replace(scheme="https")
        url = urlunparse(p)
    if p.scheme != "https" or not p.hostname or p.username or p.password:
        return ""
    if not value or REJECT.search(url):
        return ""
    return url


class GraphicHTMLParser(HTMLParser):
    """Read images from feed descriptions or an explicitly labelled container."""

    def __init__(self, base, family):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.family = family
        self.images = []
        self.stack = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        label = " ".join(str(attrs.get(k) or "") for k in ("alt", "title", "class", "id", "aria-label"))
        parent_label = " ".join(row[1] for row in self.stack)
        if tag == "meta":
            key = attrs.get("name") or attrs.get("property") or attrs.get("itemprop") or ""
            url = public_image_url(attrs.get("content"), self.base)
            if url and EXPLICIT_LABEL.search(key):
                self.images.append(url)
        if tag == "img":
            for key in ("data-src", "data-original", "src"):
                url = public_image_url(attrs.get(key), self.base)
                if url and explicit_graphic(label + " " + parent_label, url, self.family):
                    self.images.append(url)
                    break
        # Track only normal containers; void tags never have a closing tag.
        if tag not in {"img", "br", "hr", "input", "meta", "link", "source", "area", "base", "embed", "param", "wbr", "col"}:
            self.stack.append((tag, label))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)


def local_name(tag):
    """Strip an XML namespace from a tag name."""
    return tag.rsplit("}", 1)[-1].lower()


def entry_doi(entry):
    """Read the DOI only from identifier/link fields, not cited references."""
    for key in ("doi", "identifier", "guid", "id", "link"):
        for node in entry:
            if local_name(node.tag) != key:
                continue
            for value in (node.text, node.get("href"), node.get("resource")):
                doi = canonical_doi(value)
                if doi:
                    return doi
    for key, value in entry.attrib.items():
        if local_name(key) == "about":
            doi = canonical_doi(value)
            if doi:
                return doi
    return ""


def entry_graphics(entry, base, family):
    """Extract only explicitly identified graphical abstracts from one item."""
    found = []
    for node in entry:
        name = local_name(node.tag)
        if name in {"description", "summary", "content", "encoded"}:
            # RSS descriptions may contain escaped HTML or actual XHTML nodes.
            fragment = (node.text or "") + "".join(
                ET.tostring(child, encoding="unicode") for child in node
            )
            # HTMLParser does not recognize XML namespace-prefixed HTML tags.
            fragment = re.sub(r"(<\/?)\w+:(img|div|figure|span|p)\b", r"\1\2", fragment)
            parser = GraphicHTMLParser(base, family)
            parser.feed(fragment)
            found.extend(parser.images)
        # Structured image elements are accepted only with an explicit label,
        # not merely because a media:thumbnail or enclosure is present.
        if name in {"thumbnail", "content", "enclosure", "image", "graphic", "graphical-abstract", "graphical_abstract", "toc-graphic"}:
            label = name + " " + " ".join(str(node.get(k) or "") for k in ("title", "description", "type", "role"))
            candidate = node.get("url") or node.get("href") or (node.text if name in {"graphical-abstract", "graphical_abstract", "toc-graphic"} else "")
            url = public_image_url(candidate, base)
            if url and explicit_graphic(label, url, family):
                found.append(url)
    return list(dict.fromkeys(found))


def parse_feed(raw, base, family):
    """Parse RSS 1/2 or Atom and return an index of DOI -> image URL."""
    # Reject DTD/entity declarations and cap downloaded bytes in fetch_feed.
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.I):
        raise ValueError("Feed contains a prohibited DTD/entity declaration")
    root = ET.fromstring(raw)
    if local_name(root.tag) not in {"rss", "rdf", "feed"}:
        raise ValueError("Response is not an RSS or Atom document")
    index = {}
    for entry in root.iter():
        if local_name(entry.tag) not in {"item", "entry"}:
            continue
        doi = entry_doi(entry)
        if not doi or publisher_family(doi) != family:
            continue
        images = entry_graphics(entry, base, family)
        if len(images) == 1:
            index.setdefault(doi, images[0])
    return index


def fetch_feed(item):
    """Fetch a public feed with a bounded timeout; failures do not stop updates."""
    name, (family, url) = item
    try:
        request = Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"})
        with urlopen(request, timeout=15) as response:
            raw = response.read(4_000_001)
            if len(raw) > 4_000_000:
                raise ValueError("Feed exceeds the size limit")
            images = parse_feed(raw, response.geturl(), family)
        print(f"Publisher feed {name}: {len(images)} explicitly identified graphical abstracts")
        return {doi: (image, url) for doi, image in images.items()}
    except Exception as exc:
        print(f"Publisher feed unavailable {name}: {exc}")
        return {}


def load_feed_index():
    """Fetch configured feeds concurrently and combine exact DOI matches."""
    index = {}
    with ThreadPoolExecutor(max_workers=4) as executor:
        for rows in executor.map(fetch_feed, FEEDS.items()):
            for doi, record in rows.items():
                index.setdefault(doi, record)
    print(f"Publisher feed index: {len(index)} distinct DOI matches")
    return index


if __name__ == "__main__":
    # Read-only smoke check: no paper data or repository files are changed.
    load_feed_index()
