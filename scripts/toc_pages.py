"""Restrict local page checks to publisher routes verified against registered DOIs."""
import re
from urllib.parse import urlparse

from fetch_toc import publisher_url_candidates
from publisher_toc import publisher_family

# Patterns describe the full DOI, never fragments found in titles or references.
# Use publishers' registered landing paths, never infer an image filename.
ROUTES = (
    (r"10\.26434/chemrxiv\.\d+/v\d+", "https://chemrxiv.org/doi/full/{doi}"),
    (r"10\.31635/ccschem\.\d+\.\d+", "https://www.chinesechemsoc.org/doi/{doi}"),
    (r"10\.21203/rs\.3\.(rs-\d+/v\d+)", "https://www.researchsquare.com/article/{0}"),
    (r"10\.3389/[a-z]+\.\d{4}\.\d+", "https://www.frontiersin.org/articles/{doi}/full"),
    (r"10\.22541/authorea\.\d+/v\d+", "https://www.authorea.com/doi/full/{doi}"),
    (r"10\.1080/\d+\.\d{4}\.\d+", "https://www.tandfonline.com/doi/full/{doi}"),
    (r"10\.1126/sciadv\.[a-z0-9]+", "https://www.science.org/doi/{doi}"),
    (r"10\.1055/a-\d{4}-\d{4}", "https://www.thieme-connect.de/DOI/DOI?{doi}"),
    (r"10\.70401/(cc\.\d{4}\.\d+)", "https://www.sciexplor.com/cc/articles/{0}"),
)
# Reject other publishers' images even if an unrelated image is labelled.
CDNS = {
    "www.nature.com": {"media.springernature.com"},
    "link.springer.com": {"media.springernature.com"},
    "pubs.acs.org": {"acs.silverchair-cdn.com"},
    "pubs.rsc.org": {"rscj.silverchair-cdn.com"},
    "onlinelibrary.wiley.com": {"chemistry-europe.onlinelibrary.wiley.com",
                                "advanced.onlinelibrary.wiley.com", "aces.onlinelibrary.wiley.com"},
    "www.mdpi.com": {"mdpi-res.com"},
    "www.sciexplor.com": {"oss.sciexplor.com"},
}
PAGE_HOSTS = {urlparse(template).hostname for _, template in ROUTES} | set(CDNS)
IMAGE_HOSTS = PAGE_HOSTS.union(*CDNS.values())


def article_url(doi):
    """Return one HTTPS article URL for a recognized DOI, preserving version suffixes."""
    if not re.fullmatch(r"10\.\d{4,9}/[a-z0-9._-]+(?:/v\d+)?", doi):
        return ""
    for pattern, template in ROUTES:
        match = re.fullmatch(pattern, doi)
        if match:
            return template.format(*match.groups(), doi=doi)
    if match := re.fullmatch(r"10\.1039/[a-z]\d(gc|cc|ob|fd|sc|ra)\d+[a-z]", doi):
        return f"https://pubs.rsc.org/{match[1].upper()}/article-lookup/doi/{doi.upper()}"
    if match := re.fullmatch(r"10\.3390/(molecules|catal)(\d{2})(\d{2})(\d{4})", doi):
        issn = {"molecules": "1420-3049", "catal": "2073-4344"}[match[1]]
        return f"https://www.mdpi.com/{issn}/{int(match[2])}/{int(match[3])}/{int(match[4])}"
    return next(iter(publisher_url_candidates(doi)), "")


def paired_source(page, image, doi):
    """Check that the original page owns the image or uses a known matching CDN."""
    host = urlparse(page).netloc
    target = urlparse(image).netloc
    if host not in PAGE_HOSTS or target not in {host, *CDNS.get(host, ())}:
        return False
    expected = article_url(doi)
    if not expected or urlparse(expected).netloc != host:
        return False
    if publisher_family(doi) == "chemrxiv":
        return page == expected and host == target
    return True
