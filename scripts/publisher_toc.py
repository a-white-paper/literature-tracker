"""Discover publisher-provided graphical abstracts through public journal feeds.

Only explicit graphical-abstract evidence is accepted. RSS/Atom items are
matched to already-admitted papers by DOI, never by title similarity. Images
are linked, not downloaded or republished in the repository.
"""

import html
import json
from pathlib import Path
from datetime import date, timedelta, timezone, datetime
import re
import time
from urllib.error import HTTPError, URLError
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlparse, urlunparse, parse_qs
from urllib.request import Request, urlopen

# Official feed URLs and documented publisher feed patterns. Each feed is fetched
# once per run, rather than requesting the same feed for every paper.
FEEDS = {
    "JACS": ("acs", "https://pubs.acs.org/rss/jacsat/asap.xml"),
    "Organic Letters": ("acs", "https://pubs.acs.org/rss/orlef7/asap.xml"),
    "ACS Catalysis": ("acs", "https://pubs.acs.org/rss/accacs/asap.xml"),
    "JOC": ("acs", "https://pubs.acs.org/rss/joceah/asap.xml"),
    "Angewandte Chemie International Edition": ("wiley", "https://onlinelibrary.wiley.com/feed/15213773/most-recent"),
    "Chemical Science": ("rsc", "http://feeds.rsc.org/rss/SC"),
    "Chemical Communications": ("rsc", "http://feeds.rsc.org/rss/CC"),
    "Green Chemistry": ("rsc", "http://feeds.rsc.org/rss/GC"),
    "Organic & Biomolecular Chemistry": ("rsc", "http://feeds.rsc.org/rss/OB"),
    "Nature Chemistry": ("nature", "https://www.nature.com/nchem.rss"),
    "Nature Catalysis": ("nature", "https://www.nature.com/natcatal.rss"),
    "Nature Synthesis": ("nature", "https://www.nature.com/natsynth.rss"),
    "Chem": ("elsevier", "https://www.cell.com/chem/inpress.rss"),
    "ChemRxiv": ("chemrxiv", "https://chemrxiv.org/action/showFeed?type=latest&format=rss"),
}

# Additional chemistry journals represented in the existing archive.
# Wiley uses the journal's electronic ISSN; ACS uses its journal code.
WILEY_FEEDS = {
    "Advanced Synthesis & Catalysis": "16154169",
    "European Journal of Organic Chemistry": "10990690",
    "Asian Journal of Organic Chemistry": "21935815",
    "Chemistry - A European Journal": "15213765",
    "Chinese Journal of Chemistry": "16147065",
    "ChemElectroChem": "21960216",
    "Advanced Science": "21983844",
    "Angewandte Chemie": "15213757",
    "ChemSusChem": "1864564X",
    "ChemBioChem": "14397633",
    "ChemistrySelect": "23656549",
    "The Chemical Record": "15280691",
}
ACS_FEEDS = {
    "ACS Omega": "acsodf", "JACS Au": "jaaucr",
    "Accounts of Chemical Research": "achre4",
    "ACS Central Science": "acscii",
    "Organic Process Research & Development": "oprdfk",
    "Inorganic Chemistry": "inocaj",
    "Organometallics": "orgnd7",
}
FEEDS.update({name: ("wiley", f"https://onlinelibrary.wiley.com/feed/{issn}/most-recent")
              for name, issn in WILEY_FEEDS.items()})
FEEDS.update({name: ("acs", f"https://pubs.acs.org/rss/{code}/asap.xml")
              for name, code in ACS_FEEDS.items()})
FEEDS.update({
    "RSC Advances": ("rsc", "http://feeds.rsc.org/rss/RA"),
    "Chemical Society Reviews": ("rsc", "http://feeds.rsc.org/rss/CS"),
    "Faraday Discussions": ("rsc", "http://feeds.rsc.org/rss/FD"),
    "RSC Medicinal Chemistry": ("rsc", "http://feeds.rsc.org/rss/MD"),
    "Materials Chemistry Frontiers": ("rsc", "http://feeds.rsc.org/rss/QM"),
    "Nature Communications": ("nature", "https://www.nature.com/ncomms.rss"),
})

# Current-issue feeds complement the short ASAP (advance publication) feeds.
# They are for backfill, not new-paper discovery, because issue dates can differ
# from online publication dates. The live probe reports unsupported endpoints.
ISSUE_FEEDS = {
    name + " (current issue)": ("acs", url.replace("/asap.xml", "/currentIssue.xml"))
    for name, (family, url) in FEEDS.items() if family == "acs"
}

# Alternative official publisher endpoints, used only when the primary feed
# fails or does not expose any explicit graphical abstracts.
FEED_ALTERNATIVES = {
    name: f"https://pubs.rsc.org/en/journals/rss?journalcode={code}"
    for name, code in {
        "Chemical Science": "sc", "Chemical Communications": "cc",
        "Green Chemistry": "gc", "Organic & Biomolecular Chemistry": "ob",
    }.items()
}
FEED_ALTERNATIVES.update({
    name: f"https://pubs.acs.org/action/showFeed?type=axatoc&feed=rss&jc={code}"
    for name, code in {
        "JACS": "jacsat", "Organic Letters": "orlef7",
        "ACS Catalysis": "accacs", "JOC": "joceah",
    }.items()
})

# Journal-specific publisher feeds may carry richer descriptions than the
# generic Wiley hostname. These alternatives use public, documented feed paths.
FEED_ALTERNATIVES.update({
    name: f"https://chemistry-europe.onlinelibrary.wiley.com/feed/{WILEY_FEEDS[name].lower()}/most-recent"
    for name in ("European Journal of Organic Chemistry", "ChemElectroChem",
                 "ChemSusChem", "ChemBioChem", "The Chemical Record")
})
FEED_ALTERNATIVES["Advanced Synthesis & Catalysis"] = (
    "https://advanced.onlinelibrary.wiley.com/feed/16154169/most-recent"
)

# The public ACS ASAP pages expose native graphical abstracts in article cards.
# These are a useful secondary source when the feed carries only text.
ACS_LISTINGS = {
    name: f"https://pubs.acs.org/{code}/latest-articles"
    for name, code in {
        "JACS": "jacsat", "Organic Letters": "orlef7",
        "ACS Catalysis": "accacs", "JOC": "joceah",
    }.items()
}

DOI_PATTERN = re.compile(r"10\.\d{4,9}/[^\s<>\"?#]+", re.I)
# The URL suffix is evidence only for the corresponding publisher family.
PUBLISHER_GRAPHIC_PATTERNS = {
    "rsc": re.compile(r"[-_]ga\.(?:jpg|jpeg|png|gif|webp)$", re.I),
    "wiley": re.compile(r"[-_](?:toc|gabs|gra)(?:[-_]\d+)?(?:[-_][a-z])?\.(?:jpg|jpeg|png|gif|webp|svg)$", re.I),
    "acs": re.compile(r"(?:[-_/]toc(?:[-_/]|\.)|[-_]ga\.)", re.I),
    "elsevier": re.compile(r"[-_]ga\d*\.(?:jpg|jpeg|png|gif|webp)$", re.I),
}
# A filename alone is evidence only on the corresponding publisher domain.
PUBLISHER_DOMAINS = {
    "rsc": ("rsc.org", "rscj.silverchair-cdn.com"),
    "wiley": ("wiley.com", "wiley-vch.de"),
    "acs": ("acs.org", "acs.silverchair-cdn.com"),
    "elsevier": ("sciencedirect.com", "elsevier.com", "elseviercontent.com", "cell.com", "els-cdn.com"),
}
EXPLICIT_LABEL = re.compile(
    r"graphical[\s_-]*abstract|graphic[\s_-]*abstract|abstract[\s_-]*graphic|"
    r"toc[\s_-]*(?:graphic|image|figure)|table[\s_-]*of[\s_-]*contents[\s_-]*(?:graphic|image)",
    re.I,
)
REJECT = re.compile(r"favicon|logo|placeholder|sprite|avatar|tracking|pixel|preloader|default[-_]image", re.I)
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
    if family == "rsc" and owned_host:
        # RSC publishes GA images through an explicit image-service route,
        # including older RSS links and the new Image/Get endpoint.
        parsed = urlparse(url)
        query = {key.lower(): values for key, values in parse_qs(parsed.query).items()}
        if path.lower().endswith("/imageservice/image/ga"):
            return True
        if path.lower().endswith("/image/get") and any(
            value.upper() == "GA" for value in query.get("imageinfo.imagetype", [])
        ):
            return True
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
        self.raw_images = []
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
                if url:
                    self.raw_images.append(url)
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


def is_acs_feed_graphic(url, doi):
    """Recognize the designated ACS RSS description graphic for this exact DOI."""
    parsed = urlparse(url)
    if parsed.hostname != "acs.silverchair-cdn.com" or not doi.startswith("10.1021/"):
        return False
    path = unquote(parsed.path).lower()
    # ACS publishes signed CDN URLs in the feed. Keep the complete supplied
    # URL intact; never generate a signature or guess a figure number.
    return ("/acs/content_public/journal/" in path
            and "/" + doi.replace("/", "_") + "/" in path
            and bool(re.search(r"\.(?:png|jpe?g|gif|webp|svg)$", path))
            and not REJECT.search(url))


def entry_graphics(entry, base, family):
    """Extract only explicitly identified graphical abstracts from one item."""
    found = []
    acs_feed_images = []
    doi = entry_doi(entry)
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
            if family == "acs" and urlparse(base).hostname == "pubs.acs.org" and name == "description":
                # ACS ASAP RSS supplies the article card graphic as a single
                # image in the description. Its CDN path embeds the exact DOI.
                # Do not extend this convention to ordinary article pages.
                acs_feed_images.extend(url for url in parser.raw_images
                                       if is_acs_feed_graphic(url, doi))
        # Structured image elements are accepted only with an explicit label,
        # not merely because a media:thumbnail or enclosure is present.
        if name in {"thumbnail", "content", "enclosure", "image", "graphic", "graphical-abstract", "graphical_abstract", "toc-graphic"}:
            label = name + " " + " ".join(str(node.get(k) or "") for k in ("title", "description", "type", "role"))
            candidate = node.get("url") or node.get("href") or (node.text if name in {"graphical-abstract", "graphical_abstract", "toc-graphic"} else "")
            url = public_image_url(candidate, base)
            if url and explicit_graphic(label, url, family):
                found.append(url)
    if not found and len(set(acs_feed_images)) == 1:
        found.extend(acs_feed_images)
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


class ACSListingParser(HTMLParser):
    """Match native ACS ASAP graphics to the DOI inside the same article card.

    A card with conflicting identifiers or images is ignored. Images outside
    article cards, including banners and covers, are never candidates.
    """

    VOID_TAGS = {"img", "br", "hr", "input", "meta", "link", "source", "area", "base", "embed", "param", "wbr", "col"}

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.stack = []
        self.card_depth = None
        self.dois = set()
        self.images = set()
        self.index = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if self.card_depth is None and "al-article-box" in classes and tag not in self.VOID_TAGS:
            self.card_depth = len(self.stack)
            self.dois = set()
            self.images = set()

        if self.card_depth is not None:
            # The DOI may appear as a link or a dedicated data attribute.
            for key in ("href", "data-doi"):
                doi = canonical_doi(attrs.get(key))
                if publisher_family(doi) == "acs":
                    self.dois.add(doi)
            if tag == "img":
                parent_classes = set().union(*(row[1] for row in self.stack[self.card_depth:]))
                labels = " ".join([attrs.get("alt") or "", " ".join(classes | parent_classes)])
                for key in ("data-src", "data-original", "src"):
                    url = public_image_url(attrs.get(key), self.base)
                    if url and ("featured-img-wrapper" in parent_classes or explicit_graphic(labels, url, "acs")):
                        self.images.add(url)
                        break

        if tag not in self.VOID_TAGS:
            self.stack.append((tag, classes))

    def handle_data(self, data):
        if self.card_depth is None:
            return
        value = data.strip()
        if value.lower().startswith(("https://doi.org/10.1021/", "http://dx.doi.org/10.1021/", "10.1021/")):
            doi = canonical_doi(value)
            if publisher_family(doi) == "acs":
                self.dois.add(doi)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] != tag:
                continue
            if self.card_depth is not None and i <= self.card_depth:
                if len(self.dois) == 1 and len(self.images) == 1:
                    self.index.setdefault(next(iter(self.dois)), next(iter(self.images)))
                self.card_depth = None
            del self.stack[i:]
            break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID_TAGS:
            self.handle_endtag(tag)


def fetch_feed(item):
    """Try configured public feed URLs with bounded timeouts."""
    name, (family, primary) = item
    for url in dict.fromkeys([primary, FEED_ALTERNATIVES.get(name)]):
        if not url:
            continue
        try:
            request = Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"})
            with urlopen(request, timeout=15) as response:
                raw = response.read(4_000_001)
                if len(raw) > 4_000_000:
                    raise ValueError("Feed exceeds the size limit")
                images = parse_feed(raw, response.geturl(), family)
            # Diagnostic counts distinguish a feed without images from an
            # inaccessible feed or one whose entries lack DOI identifiers.
            root = ET.fromstring(raw)
            entries = [node for node in root.iter() if local_name(node.tag) in {"item", "entry"}]
            identifiers = sum(bool(entry_doi(entry)) for entry in entries)
            print(f"Publisher feed {name} ({url}): {len(entries)} entries, {identifiers} DOI identifiers, {len(images)} explicitly identified graphical abstracts")
            if images:
                # The RSC directory has historically advertised HTTP feeds.
                # Do not trust arbitrary image hosts from an unencrypted feed.
                if urlparse(url).scheme == "http":
                    domains = PUBLISHER_DOMAINS.get(family, ())
                    images = {
                        doi: image for doi, image in images.items()
                        if any((urlparse(image).hostname or "") == domain
                               or (urlparse(image).hostname or "").endswith("." + domain)
                               for domain in domains)
                    }
                if images:
                    return {doi: (image, url) for doi, image in images.items()}
        except Exception as exc:
            print(f"Publisher feed unavailable {name} ({url}): {exc}")
    return {}


def fetch_acs_listing(item):
    """Read native TOC images from a public ACS ASAP article listing."""
    name, url = item
    try:
        request = Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
        with urlopen(request, timeout=15) as response:
            final = response.geturl()
            host = urlparse(final).hostname or ""
            if host != "pubs.acs.org":
                raise ValueError("Unexpected ACS listing redirect")
            raw = response.read(5_000_001)
            if len(raw) > 5_000_000:
                raise ValueError("Listing exceeds the size limit")
        parser = ACSListingParser(final)
        parser.feed(raw.decode("utf-8", errors="replace"))
        print(f"ACS native listing {name}: {len(parser.index)} exact DOI graphics")
        return {doi: (image, url) for doi, image in parser.index.items()}
    except Exception as exc:
        print(f"ACS native listing unavailable {name}: {exc}")
        return {}


def load_feed_index():
    """Index feeds first, then fill missing DOI links from native ACS listings."""
    index = {}
    with ThreadPoolExecutor(max_workers=4) as executor:
        for rows in executor.map(fetch_feed, {**FEEDS, **ISSUE_FEEDS}.items()):
            for doi, record in rows.items():
                index.setdefault(doi, record)
        feed_count = len(index)
        for rows in executor.map(fetch_acs_listing, ACS_LISTINGS.items()):
            for doi, record in rows.items():
                index.setdefault(doi, record)
    print(f"Publisher feed index: {feed_count} distinct feed DOI matches; {len(index) - feed_count} additional native-listing matches")
    return index


def image_access_status(image_url):
    """Return an actionable result; retry only transient network failures.

    Never retry a forbidden response or modify a publisher's signed URL.
    Validate the actual response bytes rather than trusting the filename.
    """
    for attempt in range(2):
        try:
            request = Request(image_url, headers={"User-Agent": UA, "Accept": "image/*"})
            with urlopen(request, timeout=12) as response:
                mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
                prefix = response.read(8192)
            valid = (prefix.startswith(b"\x89PNG\r\n\x1a\n") or
                     prefix.startswith(b"\xff\xd8\xff") or
                     prefix.startswith((b"GIF87a", b"GIF89a")) or
                     (mime == "image/svg+xml" and b"<svg" in prefix.lower()) or
                     (prefix.startswith(b"RIFF") and prefix[8:12] == b"WEBP"))
            return "verified" if mime.startswith("image/") and valid else "invalid_image_response"
        except HTTPError as exc:
            if exc.code not in {429, 500, 502, 503, 504} or attempt:
                return f"http_{exc.code}"
            # Respect short Retry-After values; defer longer waits to next run.
            wait = exc.headers.get("Retry-After", "2") if exc.headers else "2"
            try:
                delay = float(wait)
            except ValueError:
                return f"http_{exc.code}"
            if not 0 <= delay <= 10:
                return f"http_{exc.code}"
            time.sleep(max(1, delay))
        except (TimeoutError, URLError):
            if attempt:
                return "network_error"
            time.sleep(2)
        except Exception:
            return "request_error"
    return "request_error"


def image_is_accessible(image_url):
    """Compatibility wrapper for callers needing a boolean result."""
    return image_access_status(image_url) == "verified"


def retain_recent_feed_links(index, path, today=None):
    """Keep public feed URLs for 60 days while OpenAlex catches up with feeds.

    No image files are stored. Only entries with canonical DOI keys, a usable
    HTTPS image URL and a feed source from this run or a previous run are kept.
    """
    today = today or datetime.now(timezone.utc).date()
    cutoff = today - timedelta(days=60)
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        previous = {}
    if not isinstance(previous, dict):
        raise ValueError("TOC feed cache must contain a JSON object")

    retained = {}
    for doi, record in previous.items():
        if not isinstance(record, dict):
            continue
        try:
            seen = date.fromisoformat(record.get("seen", ""))
        except (ValueError, TypeError):
            continue
        if (cutoff <= seen <= today and canonical_doi(doi) == doi
                and public_image_url(record.get("image"), "")
                and record.get("source")):
            retained[doi] = record
    for doi, (image, source) in index.items():
        retained[doi] = {"image": image, "source": source, "seen": today.isoformat()}
    path.write_text(json.dumps(retained, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {doi: (r["image"], r["source"]) for doi, r in retained.items()}


if __name__ == "__main__":
    # Read-only smoke check: verify every matching archive image independently.
    index = load_feed_index()
    archive = Path(__file__).resolve().parents[1] / "papers.json"
    papers = json.loads(archive.read_text(encoding="utf-8")).get("papers", [])
    matches = [p for p in papers if canonical_doi(p.get("doi")) in index]
    print(f"Existing archive matched: {len(matches)}/{len(papers)} records")
    verified = 0
    for paper in matches:
        doi = canonical_doi(paper.get("doi"))
        accessible = image_is_accessible(index[doi][0])
        verified += int(accessible)
        print(f"Live archive graphic {publisher_family(doi)} {doi}: accessible={accessible}")
    print(f"Existing archive accessible images: {verified}/{len(matches)}")
    # Probe at least one image in any family not represented in the archive.
    tested = {publisher_family(canonical_doi(p.get("doi"))) for p in matches}
    for doi, (image, _) in index.items():
        family = publisher_family(doi)
        if family not in tested:
            tested.add(family)
            print(f"Live feed graphic {family} {doi}: accessible={image_is_accessible(image)}")
