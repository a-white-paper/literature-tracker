"""Build a private browser fallback from currently public Wiley graphics only."""
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from local_toc import PAPERS, ROOT, run_browser, eligible
from publisher_toc import canonical_doi
from validate_toc import is_verified_toc

MAX_AGE = 30 * 86400
MAX_BYTES = 32 * 1024 * 1024
MAX_ITEM = 2 * 1024 * 1024
MIMES = {"image/webp", "image/png", "image/jpeg"}


def public_lifetime(control, age):
    """Respect explicit public freshness, refusing ambiguous or restrictive directives."""
    parts = [s.strip().lower() for s in control.split(",")]
    names = {s.partition("=")[0].strip() for s in parts}
    if "public" not in parts or names & {"no-store", "no-cache", "private", "must-revalidate"}:
        return 0
    ages = [s for s in parts if s.partition("=")[0].strip() == "max-age"]
    if len(ages) != 1 or not re.fullmatch(r"max-age=[0-9]{1,10}", ages[0]) or not re.fullmatch(r"[0-9]{1,10}", age):
        return 0
    return max(0, min(MAX_AGE, int(ages[0].split("=")[1]) - int(age)))


def packable(paper):
    """Allow only previously admitted, verified Wiley assets with known provenance."""
    doi, url = canonical_doi(paper.get("doi")), paper.get("toc_url")
    return (doi.startswith("10.1002/") and is_verified_toc(paper) and paper.get("toc_source")
            and eligible(url, doi) and urlsplit(url).hostname.endswith(".wiley.com")
            and urlsplit(url).path.startswith("/cms/asset/") and not urlsplit(url).query)


def build_pack(papers):
    """Only export public, decoded images that pass the standard byte and DOI checks."""
    selected = [dict(p, toc_backup_url="") for p in papers if packable(p)]
    candidates = {}
    remaining = MAX_BYTES - 1024

    def collect(url, result):
        """Hold bounded public responses until the browser verifier confirms their signatures."""
        nonlocal remaining
        if result.get("status") != "decoded" or result.get("mime") not in MIMES:
            return
        ttl = public_lifetime(result.get("cacheControl", ""), result.get("age", "0"))
        size = len(result["data"])
        if not ttl or size > MAX_ITEM or size + 2048 > remaining:
            return
        remaining -= size + 2048
        candidates[url] = {"mime": result["mime"], "data": result["data"],
                           "expires": int(time.time()) + ttl}

    rows = run_browser(selected, {}, True, collect) if selected else []
    records = []
    for row in rows:
        if row["status"] != "verified" or row["image"] not in candidates:
            continue
        item = candidates[row["image"]]
        if item["expires"] <= time.time():
            continue
        records.append(dict(item, doi=row["doi"], image=row["image"], sha256=row["sha256"]))
    return {"version": 1, "records": records}


def main():
    """Write a new timestamped local file without touching Git data or earlier packs."""
    pack = build_pack(json.loads(PAPERS.read_bytes())["papers"])
    if not pack["records"]:
        raise SystemExit("当前无可缓存图片，原有本机文件保持不变。")
    content = json.dumps(pack, separators=(",", ":")).encode()
    if len(content) > MAX_BYTES:
        raise ValueError("Image pack exceeds the local import limit")
    folder = ROOT / ".probe"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    path = folder / f"Wiley-TOC-{stamp}.json"
    with path.open("xb") as output:
        output.write(content)
    print(f"已保存 {len(pack['records'])} 张本机备用图。请在 TOC 覆盖情况页导入，勿上传或公开分享。")
    print(path)
    print("SHA-256", hashlib.sha256(content).hexdigest())


if __name__ == "__main__":
    main()
