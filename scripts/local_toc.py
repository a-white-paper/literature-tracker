"""Verify public TOCs in an isolated browser. Preview by default, never edit old images."""
import argparse
import base64
import hashlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from check_archive import check_archive
from fetch_toc import valid_candidate
from toc_pages import IMAGE_HOSTS, article_url, paired_source
from publisher_toc import (GraphicHTMLParser, canonical_doi, current_evidence,
                           image_matches_type, matches_image_doi, publisher_family,
                           public_image_url, springer_abstract_images)

ROOT = Path(__file__).resolve().parents[1]
PAPERS = ROOT / "papers.json"
INDEX = ROOT / "toc_feed_cache.json"
REPORT = ROOT / ".probe" / "toc-browser.json"
# Only stable public image hosts actually used by this repository.
HOSTS = IMAGE_HOSTS | {"europepmc.org", "ars.els-cdn.com", "www.beilstein-journals.org"}


def eligible(url, doi):
    """Check the image scheme, exact host, DOI and exclusion rules before contacting it."""
    try:
        return (bool(doi and url) and public_image_url(url, "") == url
                and urlparse(url).netloc in HOSTS and valid_candidate(url)
                and matches_image_doi(url, doi))
    except (ValueError, TypeError):
        return False


def from_page(markup, page, doi):
    """Return one explicit abstract from an exact-DOI publisher page, or empty."""
    family = publisher_family(doi)
    parser = GraphicHTMLParser(page, family)
    parser.feed(markup)
    if parser.article_dois != {doi}:
        return ""
    images = (springer_abstract_images(markup, page, doi)
              if family == "springer" else list(dict.fromkeys(parser.images)))
    if len(images) != 1 or not eligible(images[0], doi):
        return ""
    return images[0] if paired_source(page, images[0], doi) else ""


def browser_request(proc, kind, url):
    """Send one JSON request to the browser worker. Fail closed on worker errors."""
    proc.stdin.write(json.dumps({"type": kind, "url": url}) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError("浏览器未启动或已退出，请检查 Chrome、Edge 和 Playwright。")
    return json.loads(line)


def inspect_one(paper, cache, request, blocked, verify=False):
    """Verify a stored candidate first, otherwise inspect the DOI's public page.

    Return a small report row. No cookies, page HTML or image bytes are retained.
    Stop contacting each host after the first explicit denial in this session.
    """
    doi = canonical_doi(paper["doi"])
    row = {"doi": doi, "status": "no_candidate"}
    candidate = cache.get(doi, {})
    if verify:
        image, source = paper["toc_url"], paper.get("toc_source")
    elif candidate and current_evidence(doi, candidate) and candidate.get("source"):
        image, source = candidate.get("image"), candidate["source"]
    else:
        source = article_url(doi)
        if not source:
            return row
        host = urlparse(source).hostname
        if host in blocked:
            return dict(row, status="skipped_blocked_host")
        result = request("document", source)
        if result["status"] == "blocked":
            blocked.add(host)
        if result["status"] != "html":
            return dict(row, status=result["status"])
        image = from_page(result["html"], source, doi)
        if not image:
            return dict(row, status="no_explicit_graphic")
    if not eligible(image, doi):
        return dict(row, status="invalid_candidate")
    host = urlparse(image).hostname
    if host in blocked:
        return dict(row, status="skipped_blocked_host")
    result = request("image", image)
    if result["status"] == "blocked":
        blocked.add(host)
    if result["status"] != "decoded":
        return dict(row, status=result["status"])
    data = base64.b64decode(result["data"], validate=True)
    if not image_matches_type(result["mime"], data):
        return dict(row, status="invalid_image")
    return dict(row, status="verified", image=image, source=source,
                width=result["width"], height=result["height"],
                sha256=hashlib.sha256(data).hexdigest())


def fill_only(papers, rows, checked):
    """Return a copy with missing TOCs filled only from this scan's unique verified results."""
    updates = {r["doi"]: r for r in rows if r["status"] == "verified"}
    owners = {p["toc_url"] for p in papers if p.get("toc_url")}
    owners.update(p["toc_backup_url"] for p in papers if p.get("toc_backup_url"))
    seen = set()
    result = []
    for paper in papers:
        new = dict(paper)
        row = updates.get(canonical_doi(paper.get("doi")))
        if row and not paper.get("toc_url") and row["image"] not in owners and row["sha256"] not in seen:
            owners.add(row["image"])
            seen.add(row["sha256"])
            new.update(toc_url=row["image"], toc_source=row["source"], toc_kind="graphical abstract",
                       toc_checked=checked, toc_status="verified")
            for key in ("toc_reason", "toc_denied_link", "toc_page_failures", "toc_failure_stage"):
                new.pop(key, None)
        result.append(new)
    return result


def select_papers(papers, cache, verify, limit, doi, indexed_only=False):
    """Select indexed DOIs first, skipping unrelated records when asked for one DOI."""
    chosen = [p for p in papers if bool(p.get("toc_url")) == verify and p.get("doi")
              and (not doi or canonical_doi(p["doi"]) == doi)]
    if indexed_only:
        # Filter before limiting. Never fall through to article-page discovery.
        indexed = []
        for paper in chosen:
            key = canonical_doi(paper["doi"])
            candidate = cache.get(key)
            if (isinstance(candidate, dict) and candidate.get("source")
                    and current_evidence(key, candidate) and eligible(candidate.get("image"), key)):
                indexed.append(paper)
        return indexed[:limit]
    if not verify:
        chosen.sort(key=lambda p: canonical_doi(p["doi"]) not in cache)
    return chosen[:limit]


def run_browser(selected, cache, verify, collect=None):
    """Use a temporary, non-persistent Chrome or Edge profile and a single worker."""
    env = os.environ.copy()
    bundled = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules"
    if bundled.exists() and not env.get("NODE_PATH"):
        env["NODE_PATH"] = str(bundled)
    node = shutil.which("node") or str(bundled.parent / "bin/node.exe")
    rows, blocked = [], set()
    with subprocess.Popen([node, str(ROOT / "scripts/toc_browser.cjs")], cwd=ROOT, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as proc:
        def request(kind, url):
            """Pace public requests and pass the result to the Python validators."""
            time.sleep(0.4 if kind == "image" else 1.5)
            result = browser_request(proc, kind, url)
            if collect is not None and kind == "image":
                collect(url, result)
            return result

        try:
            for position, paper in enumerate(selected, 1):
                row = inspect_one(paper, cache, request, blocked, verify)
                if verify and paper.get("toc_backup_url"):
                    backup = dict(paper, toc_url=paper["toc_backup_url"], toc_source=paper["toc_backup_source"])
                    fallback = inspect_one(backup, cache, request, blocked, verify=True)
                    row["backup_status"] = fallback["status"]
                    if fallback.get("sha256"):
                        row["backup_sha256"] = fallback["sha256"]
                print(f"[{position}/{len(selected)}] {row['doi']}  {row['status']}", flush=True)
                rows.append(row)
        finally:
            proc.stdin.close()
    if proc.returncode:
        raise RuntimeError("浏览器进程异常，未更新文献库。")
    return rows


def git(*args):
    """Run a project Git command, raising CalledProcessError on failure."""
    return subprocess.run(["git", *args], cwd=ROOT, check=True, text=True,
                          stdout=subprocess.PIPE, encoding="utf-8").stdout.strip()


def ensure_publishable():
    """Allow user-requested publishing only from clean, current main in this repository."""
    if git("branch", "--show-current") != "main" or git("status", "--porcelain"):
        raise RuntimeError("仅支持在干净的 main 分支提交。请先保存现有改动。")
    urls = [git("remote", "get-url", "origin"),
            *git("remote", "get-url", "--push", "--all", "origin").splitlines()]
    allowed = {"https://github.com/a-white-paper/literature-tracker",
               "git@github.com:a-white-paper/literature-tracker"}
    if len(urls) != 2 or any(url.removesuffix(".git") not in allowed for url in urls):
        raise RuntimeError("origin 与文献库不一致，未推送。")
    git("fetch", "origin", "main")
    if git("rev-parse", "HEAD") != git("rev-parse", "FETCH_HEAD"):
        raise RuntimeError("main 不是最新版本，请先同步后重新检查。")


def main():
    """Run a read-only scan, verify existing images, or apply new verified links locally."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true", help="只检查已有图片")
    mode.add_argument("--apply", action="store_true", help="仅写入本次检查通过的新图片")
    mode.add_argument("--publish", action="store_true", help="核验并推送到新分支，主分支保持不变")
    parser.add_argument("--indexed-only", action="store_true", help="只核验已有候选图片的缺图论文，跳过文章页")
    parser.add_argument("--doi", help="只检查一个 DOI")
    parser.add_argument("--limit", type=int, default=None, help="最大文献数")
    args = parser.parse_args()
    if args.indexed_only and args.verify:
        parser.error("--indexed-only 只能检查缺图论文")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit 必须是正整数")
    doi = canonical_doi(args.doi)
    if args.doi and not doi:
        parser.error("无效 DOI")
    if args.publish:
        ensure_publishable()
    original = PAPERS.read_bytes()
    payload = json.loads(original)
    papers = payload["papers"]
    cache = json.loads(INDEX.read_bytes())
    selected = select_papers(papers, cache, args.verify, args.limit, doi, args.indexed_only)
    rows = run_browser(selected, cache, args.verify) if selected else []
    checked = datetime.now(timezone.utc).isoformat()
    updated = fill_only(papers, rows, checked)
    check_archive(papers, updated, cache)
    added = sum(a != b for a, b in zip(papers, updated))
    backup_count = sum(r.get("backup_status") == "verified" for r in rows)
    report = {"checked": checked, "verified_backups": backup_count, "verified": sum(r["status"] == "verified" for r in rows),
              "additions": added, "results": rows}
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"检查 {len(rows)} 篇，验证通过 {report['verified']} 张，可补录 {added} 张。报告 {REPORT}")
    if args.verify:
        print(f"备用图验证通过 {backup_count} 张。")
    if (args.apply or args.publish) and added:
        if args.publish:
            ensure_publishable()
            branch = "toc/browser-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            git("switch", "-c", branch)
        payload["papers"] = updated
        temp = PAPERS.with_suffix(".browser.tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        if PAPERS.read_bytes() != original:
            raise RuntimeError("扫描期间数据库发生变化，已停止写入。")
        temp.replace(PAPERS)
        print("已更新本地 papers.json。")
        if args.publish:
            git("add", "--", "papers.json")
            git("-c", "user.name=Literature Tracker", "-c", "user.email=actions@users.noreply.github.com",
                "commit", "-m", f"Verify {added} public graphical abstracts locally", "--", "papers.json")
            print(f"本地分支 {branch} 已保存，正在推送。")
            git("push", "-u", "origin", f"HEAD:refs/heads/{branch}")
            print(f"请审阅并创建 PR https://github.com/a-white-paper/literature-tracker/compare/main...{branch}")
    else:
        print("文献库保持不变。")


if __name__ == "__main__":
    main()
