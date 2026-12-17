"""Backfill exact DOI matches from recent public copies of publisher RSS entries.

Feedly's unauthenticated stream returns at most 50 items, without pagination.
Query only journal URLs, never private reading data, and trust no mirror image
or thumbnail. All accepted assets still undergo the normal byte-level checks.
"""
import html
import json
import unicodedata
from datetime import date, datetime, timedelta, timezone
import re
import time
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import unquote, urlencode, urlparse
from urllib.request import Request, urlopen

from publisher_toc import GraphicHTMLParser, NON_ARTICLE, UA, canonical_doi, is_acs_feed_graphic

STREAM_API = "https://cloud.feedly.com/v3/streams/contents?"
MAX_BYTES = 3_000_000
MAX_ITEMS = 50
# The public stream only accepts newerThan within 31 days. Keep one day for clock skew.
HISTORY_DAYS = 30
REGISTRY_LIMIT = 30  # Keep the Crossref DOI filter within a single short URL.
# DOI journal prefix -> publisher feed code. Only audited entry formats.
ACS_CODES = {
    "jacs": "jacsat", "acs.orglett": "orlef7", "acs.joc": "joceah",
    "acscatal": "accacs", "jacsau": "jaaucr", "acscentsci": "acscii",
    "acs.organomet": "orgnd7", "acsmaterialsau": "amacgu",
    "acsomega": "acsodf", "acs.oprd": "oprdfk", "acs.inorgchem": "inocaj",
    "acs.jpclett": "jpclcd", "acs.macromol": "mamobx",
    "polymscitech": "pstoco", "cbe": "cbehb5",
}
WILEY_CODES = {
    "anie": ("15213773", "onlinelibrary.wiley.com", "gra"),
    "ange": ("15213757", "onlinelibrary.wiley.com", "gra"),
    "adsc": ("16154169", "advanced.onlinelibrary.wiley.com", "blkfxd"),
    "ejoc": ("10990690", "chemistry-europe.onlinelibrary.wiley.com", "blkfxd"),
    "cssc": ("1864564X", "chemistry-europe.onlinelibrary.wiley.com", "blkfxd"),
    "cmtd": ("26289725", "chemistry-europe.onlinelibrary.wiley.com", "blkfxd"),
    "chem": ("15213765", "chemistry-europe.onlinelibrary.wiley.com", "gra"),
    "cjoc": ("16147065", "onlinelibrary.wiley.com", "toc"),
    "slct": ("23656549", "chemistry-europe.onlinelibrary.wiley.com", "gra"),
    "aenm": ("16146840", "advanced.onlinelibrary.wiley.com", "gra"),
    "adfm": ("16163028", "advanced.onlinelibrary.wiley.com", "gra"),
    "smll": ("16136829", "onlinelibrary.wiley.com", "gra"),
    "smtd": ("23669608", "onlinelibrary.wiley.com", "gra"),
    "aoc": ("10990739", "onlinelibrary.wiley.com", "toc"),
    "celc": ("21960216", "chemistry-europe.onlinelibrary.wiley.com", "blkfxd"),
    "ajoc": ("21935815", "aces.onlinelibrary.wiley.com", "gra"),
}


def history_feed(doi):
    """Return a fixed official feed for an eligible canonical DOI, or empty."""
    prefix, _, suffix = doi.partition("/")
    journal = suffix.rpartition(".")[0]
    if prefix == "10.1021" and journal in ACS_CODES:
        return f"https://pubs.acs.org/rss/{ACS_CODES[journal]}/asap.xml"
    if prefix == "10.1002" and journal in WILEY_CODES:
        return f"https://onlinelibrary.wiley.com/feed/{WILEY_CODES[journal][0]}/most-recent"
    if match := re.fullmatch(r"10\.1039/[a-z]\d(gc|cc|ob|fd|sc|ra)\d+[a-z]", doi):
        return "http://feeds.rsc.org/rss/" + match[1].upper()
    return ""


def journal_feed(doi):
    """Use only audited publisher-specific Wiley streams for the same journal and ISSN."""
    source = history_feed(doi)
    if not source or not doi.startswith("10.1002/"):
        return ""
    journal = doi.partition("/")[2].rpartition(".")[0]
    issn, host, _ = WILEY_CODES[journal]
    if host == "onlinelibrary.wiley.com":
        return ""
    return f"https://{host}/feed/{issn.lower()}/most-recent"


def issue_feed(doi):
    """Map eligible ACS DOIs to the journal's separate issue stream."""
    feed = history_feed(doi)
    return feed.replace("/asap.xml", "/currentIssue.xml") if feed.endswith("/asap.xml") else ""


def title_key(value):
    """Normalize HTML typography and spacing for an exact (never fuzzy) title check."""
    text = unicodedata.normalize("NFKC", html.unescape(re.sub(r"<[^>]*>", "", value or "")))
    return "".join(c for c in text.casefold() if c.isalnum())


class ImageTitle(HTMLParser):
    """Collect the title attached to the sole image in a publisher RSS fragment."""

    def handle_starttag(self, tag, attrs):
        """Save the decoded alt attribute when parsing an image tag."""
        if tag == "img":
            self.alt = dict(attrs).get("alt")


def print_date(row):
    """Return the exact Crossref issue date or None for partial or malformed dates."""
    try:
        parts = row["published-print"]["date-parts"]
        if len(parts) == 1 and len(parts[0]) == 3 and all(type(n) is int for n in parts[0]):
            return date(*parts[0])
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        pass
    return None


def issue_registry(wanted, now=None, *, dates=None):
    """Bind up to 30 unresolved ACS DOIs to their exact registered issue URLs.

    Rotate the requested DOI set by UTC day. Optionally populate dates
    for unique registered links only. Query Crossref once. Ignore unrequested records,
    duplicate URLs, and unrecognized hosts. On transport failure the caller
    can still process the original DOI-bearing feeds.
    """
    keys = sorted(d for d in wanted if issue_feed(d))
    if not keys:
        return {}
    if len(keys) > REGISTRY_LIMIT:
        # Rotate one batch per UTC day so long-lived misses cannot starve later DOIs.
        today = (now or datetime.now(timezone.utc)).date()
        start = (today.toordinal() * REGISTRY_LIMIT) % len(keys)
        keys = (keys[start:] + keys[:start])[:REGISTRY_LIMIT]
    params = urlencode({"filter": ",".join("doi:" + d for d in keys), "rows": len(keys),
                        "select": "DOI,resource,published-print"})
    request = Request("https://api.crossref.org/works?" + params,
                      headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urlopen(request, timeout=10) as response:
            data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("Oversized Crossref metadata")
        rows = json.loads(data)["message"]["items"]
        records = {}
        printed = {}
        for row in rows:
            doi = row["DOI"].lower()
            url = row.get("resource", {}).get("primary", {}).get("URL", "")
            if doi not in keys:
                continue
            code = ACS_CODES[doi.split("/")[1].rpartition(".")[0]]
            if re.fullmatch(rf"https://pubs\.acs\.org/{code}/article/\d+/\d+/\d+/\d+/[\w-]+", url):
                records.setdefault(url, set()).add(doi)
                if day := print_date(row):
                    printed.setdefault(doi, set()).add(day)
        bound = {url: next(iter(ids)) for url, ids in records.items() if len(ids) == 1}
        if dates is not None:
            for doi in bound.values():
                if len(printed.get(doi, ())) == 1:
                    dates[doi] = next(iter(printed[doi]))
        return bound
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"ACS issue registration unavailable: {type(exc).__name__}")
        return {}


def article_graphic(item, feed, wanted, registry=None):
    """Return a (DOI, image) pair or None for an ambiguous or unrelated entry.

    Match originId and the publisher landing link independently. References
    in the article text and the mirror's own visual suggestions are ignored.
    """
    if item.get("origin", {}).get("streamId") != "feed/" + feed:
        return None
    links = item.get("alternate", [])
    if len(links) != 1 or NON_ARTICLE.search(item.get("title") or ""):
        return None
    link = links[0]["href"]
    page = urlparse(link)
    if page.scheme != "https":
        return None
    if page.netloc in {"pubs.acs.org", "pubs.rsc.org"}:
        parts = unquote(page.path).lower().split("/")
        if len(parts) < 7 or item.get("originId") != link:
            return None
        numbered = parts[2:4] != ["article", "doi"]
        if numbered:
            doi = (registry or {}).get(link)
            if not doi or page.netloc != "pubs.acs.org" or feed != issue_feed(doi):
                return None
        else:
            doi = "/".join(parts[4:6])
        if doi not in wanted or feed not in {history_feed(doi), issue_feed(doi)}:
            return None
        if page.netloc == "pubs.acs.org":
            if not feed.startswith(f"https://pubs.acs.org/rss/{parts[1]}/"):
                return None
            family = "acs"
        else:
            if feed != "http://feeds.rsc.org/rss/" + parts[1].upper():
                return None
            family = "rsc"
        fragment = item.get("summary", {}).get("content", "")
    else:
        doi = item.get("originId", "").lower()
        if doi not in wanted or not doi.startswith("10.1002/") or feed not in {history_feed(doi), journal_feed(doi)}:
            return None
        tags = [tag.lower() for tag in item.get("keywords", [])]
        allowed = {"research article", "review"}
        if doi.startswith(("10.1002/anie.", "10.1002/ange.")):
            allowed.update({"communication", "minireview"})
        if len(tags) != 1 or tags[0] not in allowed:
            return None
        journal, number = doi.split("/")[1].split(".")
        _, host, slot = WILEY_CODES[journal]
        if (page.netloc != host or page.path.lower() != "/doi/" + doi or not number.isdigit()):
            return None
        fragment = item.get("content", {}).get("content", "")
        family = "wiley"

    if len(re.findall(r"<img\b", fragment, re.I)) != 1:
        return None
    parser = GraphicHTMLParser(feed, family)
    parser.feed(fragment)
    if len(parser.raw_images) != 1:
        return None
    image = parser.raw_images[0]
    asset = urlparse(image)
    if family == "rsc":
        # Require a single dedicated GA, with the same journal, DOI folder and filename.
        suffix = doi.partition("/")[2]
        path = unquote(asset.path).lower()
        if (asset.netloc != "rscj.silverchair-cdn.com"
                or not path.startswith(f"/rscj/content_public/journal/{parts[1]}/")
                or "/" + doi.replace("/", "_") + "/" not in path
                or not re.fullmatch(r"(?:m_)?" + re.escape(suffix) + r"-ga\.(png|jpg|webp)", path.split("/")[-1])):
            return None
    elif family == "acs":
        # Numbered issue pages omit the DOI. Require the registered page,
        # the exact journal/volume/issue path AND an independently embedded DOI.
        if numbered and not unquote(asset.path).lower().startswith(
                f"/acs/content_public/journal/{parts[1]}/{parts[3]}/{parts[4]}/{doi.replace('/', '_')}/"):
            return None
        if (asset.netloc != "acs.silverchair-cdn.com" or not is_acs_feed_graphic(image, doi)
                or not asset.path.startswith(f"/acs/content_public/journal/{parts[1]}/")):
            return None
    else:
        # Angewandte uses an internal five-digit asset ID distinct from
        # the seven-digit DOI. Require both the image alt and feed title
        # to equal the archived title in addition to the two DOI checks.
        if journal in {"anie", "ange"} and len(number) == 7:
            title = title_key(wanted.get(doi, {}).get("title")) if isinstance(wanted, dict) else ""
            label = ImageTitle()
            label.feed(fragment)
            if not title or title_key(item.get("title")) != title or title_key(getattr(label, "alt", "")) != title:
                return None
            number = r"[0-9]{5}"
        path = rf"/cms/asset/[a-f0-9-]{{36}}/{journal}{number}-{slot}-0001-m\.png"
        if asset.netloc != host or asset.query or asset.fragment or not re.fullmatch(path, asset.path):
            return None
        if slot == "blkfxd" and not re.fullmatch(
                r"\s*<img\b[^>]+>\s*<p>.+?</p>\s*<br\s*/?>\s*<p>.+?</p>\s*", fragment, re.I | re.S):
            return None
    return doi, image


def stream_matches(items, feed, wanted, registry=None):
    """Index distinct verified-source candidates, dropping malformed items and conflicts."""
    candidates = {}
    for item in items[:MAX_ITEMS]:
        try:
            pair = article_graphic(item, feed, wanted, registry)
        except (TypeError, KeyError, ValueError, AttributeError, IndexError):
            continue
        if pair:
            doi, image = pair
            candidates.setdefault(doi, set()).add(image)
    return {doi: (next(iter(images)), feed) for doi, images in candidates.items() if len(images) == 1}


def stream_query(feed, wanted, now):
    """Choose one public sample per feed near the densest recent missing dates.

    Use a UTC datetime and a mapping of missing DOI to paper. Return only
    public feed parameters. An issue date can be much later than the feed
    crawl, so also cover the earliest accessible slice of the archive.
    """
    params = {"streamId": "feed/" + feed, "count": MAX_ITEMS, "unreadOnly": "false"}
    floor = now - timedelta(days=HISTORY_DAYS)
    days = []
    for paper in wanted.values():
        try:
            day = date.fromisoformat(paper.get("date", ""))
        except (ValueError, TypeError):
            continue
        if floor.date() <= day <= now.date() - timedelta(days=2):
            days.append(day)
    if not days and now.hour < 12:
        # "oldest" alone can return entries from the first year of the journal.
        # Alternate a bounded historical sample with the existing popular one.
        if now.date().toordinal() % 2 == 0:
            params.update(ranked="oldest", newerThan=int(floor.timestamp() * 1000))
        else:
            params["ranked"] = "engagement"
    elif days:
        # Morning UTC targets the oldest recent gap. Evening UTC focuses
        # on the densest cluster, breaking ties in favor of newer dates.
        target = min(days) if now.hour < 12 else max(sorted(set(days), reverse=True), key=days.count)
        start = datetime.combine(target, datetime.min.time(), timezone.utc)
        params.update(ranked="oldest", newerThan=int(max(start, floor).timestamp() * 1000))
    return urlencode(params)


def issue_query(feed, now, dates=()):
    """Return a single bounded ACS query for a feed, UTC clock and registered issue dates.

    Older online dates can precede a journal issue by weeks. Use the print
    date only to select a sample, never as evidence for an image.
    """
    params = {"streamId": "feed/" + feed, "count": MAX_ITEMS, "unreadOnly": "false"}
    floor = now - timedelta(days=HISTORY_DAYS)
    days = sorted({day for day in dates if floor.date() <= day < now.date()})
    if now.hour < 12:
        start = floor
    elif days:
        # A journal can post more than 50 papers at once. Aim near the
        # relevant issue instead of repeatedly sampling the latest issue.
        day = days[now.date().toordinal() % len(days)]
        start = datetime.combine(day, datetime.min.time(), timezone.utc)
    else:
        return urlencode(params)
    params.update(ranked="oldest", newerThan=int(max(start, floor).timestamp() * 1000))
    return urlencode(params)


def crawl_range(items):
    """Return the UTC crawl-date range of a public sample, ignoring malformed dates."""
    days = []
    for item in items[:MAX_ITEMS]:
        stamp = item.get("crawled") if isinstance(item, dict) else None
        if type(stamp) is not int or stamp <= 0:
            continue
        try:
            days.append(datetime.fromtimestamp(stamp / 1000, timezone.utc).date())
        except (ValueError, OSError, OverflowError):
            continue
    return f"{min(days)} to {max(days)}" if days else "unknown"


def history_index(papers, direct, now=None):
    """Resolve missing papers only, preserving direct hits and stopping on rate limits."""
    groups = {}
    for paper in papers:
        doi = canonical_doi(paper.get("doi"))
        if not paper.get("toc_url") and doi not in direct and (feed := history_feed(doi)):
            groups.setdefault(feed, {})[doi] = paper
            if extra := journal_feed(doi):
                groups.setdefault(extra, {})[doi] = paper
            if issue := issue_feed(doi):
                groups.setdefault(issue, {})[doi] = paper
    results = {}
    moment = now or datetime.now(timezone.utc)
    targets = {d for source, group in groups.items() if source.endswith("/currentIssue.xml") for d in group}
    dates = {}
    registry = issue_registry(targets, moment, dates=dates)
    print(f"Registered numbered ACS articles: {len(registry)}")
    for index, (feed, wanted) in enumerate(groups.items()):
        # The issue feed can still contain an article after it leaves ASAP.
        wanted = {d: p for d, p in wanted.items() if d not in results}
        if not wanted:
            continue
        if index:
            time.sleep(1)
        query = (issue_query(feed, moment, [dates[d] for d in wanted if d in dates])
                 if feed.endswith("/currentIssue.xml")
                 else stream_query(feed, wanted, moment))
        try:
            req = Request(STREAM_API + query, headers={"User-Agent": UA, "Accept": "application/json"})
            with urlopen(req, timeout=8) as response:
                data = response.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("Oversized feed history")
            items = json.loads(data)["items"]
            if isinstance(items, list):
                matches = stream_matches(items, feed, wanted, registry)
                results.update(matches)
                if feed.endswith("/currentIssue.xml"):
                    # Report the sampled volumes without logging signed URLs or article text.
                    issues = {match[1] for item in items[:MAX_ITEMS] if isinstance(item, dict)
                              if (match := re.match(r"https://pubs\.acs\.org/\w+/article/(\d+/\d+)/",
                                                    str(item.get("originId", ""))))}
                    print(f"ACS issues {feed}: {sorted(issues)}")
                print(f"History range {feed}: {crawl_range(items)}, {len(items)} entries, {len(matches)} matches")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"RSS history unavailable for {feed}: {type(exc).__name__} {getattr(exc, 'code', '')}")
            if isinstance(exc, HTTPError) and exc.code in {401, 403, 429}:
                break
    print(f"Publisher RSS history: {len(results)} additional candidates across {len(groups)} eligible feeds")
    return results
