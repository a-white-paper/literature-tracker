"use strict";
const el = id => document.getElementById(id);
const labels = {
  access_denied: "访问受限", request_failed: "请求失败", image_unreachable: "图片不可达",
  not_found: "未找到明确标记", pending: "等待补录", previously_verified: "已保留，复查失败", verified: "有图"
};
const statusOf = p => labels[p.toc_status] || (p.toc_url ? "有图" : "等待补录");
const archiveLabels = {
  no_archive_match: "未匹配开放档案", no_explicit_graphic: "档案中未定位到唯一摘要图",
  ineligible_media: "档案不符合开放图片条件", failed: "开放档案查询失败", matched: "档案已提供候选图", unchecked: "尚无档案检查结果"
};
const stages = {
  article_page: "文章页面", publisher_metadata: "出版商元数据", image: "候选图片", archive: "开放档案",
  unknown: "未记录失败环节", none: "无报错记录"
};
const archiveOf = p => p.toc_archive_result || "unchecked";
function stageOf(p) {
  if (p.toc_failure_stage) return p.toc_failure_stage;
  if (p.toc_page_failures && p.toc_reason) return "article_page";
  return p.toc_reason ? "unknown" : "none";
}
function localTime(iso) {
  const date = new Date(iso);
  return iso && Number.isFinite(date.getTime()) ? date.toLocaleString("zh-CN",
    {timeZone:"Asia/Shanghai", year:"numeric", month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", hour12:false}) : "";
}
const PAGE_SIZE = 30;
let selected = [], limit = PAGE_SIZE;

function append(parent, tag, value) {
  const node = document.createElement(tag);
  node.textContent = value;
  parent.append(node);
  return node;
}

function row(parent, title, count, total, ratio = true) {
  const r = append(parent, "div", "");
  r.className = "row";
  append(r, "span", title);
  const bar = append(r, "progress", "");
  bar.max = total || 1;
  bar.value = count;
  bar.setAttribute("aria-label", title);
  bar.title = (100 * count / (total || 1)).toFixed(1) + "%";
  append(r, "span", ratio ? count + " / " + total : count + " 篇");
}

function groups(papers, key) {
  const result = new Map();
  for (const p of papers) {
    const k = key(p);
    const counts = result.get(k) || {total: 0, available: 0, missing: 0};
    counts.total++;
    counts[p.toc_url ? "available" : "missing"]++;
    result.set(k, counts);
  }
  return [...result];
}

function showList() {
  const list = el("list");
  list.replaceChildren();
  for (const p of selected.slice(0, limit)) {
    const article = append(list, "article", "");
    const link = append(article, "a", p.title_zh || p.title);
    link.href = "https://doi.org/" + encodeURIComponent(p.doi).replaceAll("%2F", "/");
    link.target = "_blank";
    link.rel = "noopener";
    append(article, "small", [p.journal, p.date, p.doi, statusOf(p), p.toc_reason].filter(Boolean).join(" · "));
    if (checks.has(p)) append(article, "small", "本机实测 · " + checkLabels[checks.get(p)]);
    if (!p.toc_url) {
      const retry = localTime(p.toc_archive_retry);
      const details = [stages[stageOf(p)], archiveLabels[archiveOf(p)], retry && "档案复查最早 " + retry];
      append(article, "small", details.filter(Boolean).join(" · "));
    }
    if (p.toc_published_doi) {
      const published = append(article, "a", "查看正式发表版本 ↗");
      published.href = "https://doi.org/" + encodeURIComponent(p.toc_published_doi).replaceAll("%2F", "/");
      published.target = "_blank";
      published.rel = "noopener";
    }
  }
  el("total").textContent = "共 " + selected.length + " 篇，显示 " + Math.min(limit, selected.length) + " 篇";
  el("more").hidden = selected.length <= limit;
  el("download").disabled = !selected.length;
}

// Use the same loading policy as the paper cards. Never infer the HTTP
// status of a cross-origin image from a browser error or timeout.
const checks = new Map();
const checkLabels = {primary: "主图可显示", fallback: "备用图可显示", local: "本机备用图可显示", failed: "本机加载失败"};
function canDisplay(url, signal) {
  return new Promise(resolve => {
    if (signal.aborted || !/^https:\/\//i.test(url || "") && !/^data:image\/(png|webp|jpeg);base64,/.test(url || "")) return resolve(false);
    const img = new Image();
    img.referrerPolicy = "no-referrer";
    const cancel = () => finish(false);
    const timer = setTimeout(cancel, 15000);
    function finish(ok) {
      clearTimeout(timer);
      signal.removeEventListener("abort", cancel);
      img.onload = img.onerror = null;
      if (!ok) img.removeAttribute("src");
      resolve(ok);
    }
    signal.addEventListener("abort", cancel, {once:true});
    img.onload = () => finish(img.naturalWidth > 0 && img.naturalHeight > 0);
    img.onerror = cancel;
    img.src = url;
  });
}

function setupChecks(papers, filter) {
  const queue = papers.filter(p => p.toc_url);
  const start = el("check"), stop = el("stop"), bar = el("progress");
  start.disabled = !queue.length;
  bar.max = queue.length || 1;
  for (const [value, label] of Object.entries(checkLabels)) {
    const option = new Option(label, value);
    option.disabled = true;
    el("state").add(option);
  }
  start.onclick = async () => {
    const control = new AbortController();
    const counts = {primary:0, fallback:0, local:0, failed:0};
    let next = 0;
    checks.clear();
    start.disabled = true;
    stop.hidden = bar.hidden = false;
    stop.onclick = () => control.abort();
    for (const option of el("state").options) {
      if (option.value in checkLabels) option.disabled = true;
    }
    if (el("state").value in checkLabels) el("state").value = "saved";
    filter();
    function report(prefix) {
      bar.value = checks.size;
      el("checkResult").textContent = prefix + " " + checks.size + " / " + queue.length +
        " · 主图可显示 " + counts.primary + " · 备用图可显示 " + counts.fallback +
        " · 本机备用图可显示 " + counts.local + " · 加载失败 " + counts.failed + "。结果仅反映本机当前网络，可在下方筛选和导出。";
    }
    async function worker() {
      while (next < queue.length && !control.signal.aborted) {
        const p = queue[next++];
        let result = await canDisplay(p.toc_url, control.signal) ? "primary" :
          await canDisplay(p.toc_backup_url, control.signal) ? "fallback" : "failed";
        if (result === "failed" && !control.signal.aborted && window.TocPrivate) {
          const local = await window.TocPrivate.lookup(p.doi, p.toc_url);
          if (await canDisplay(local, control.signal)) result = "local";
        }
        if (control.signal.aborted) break;
        checks.set(p, result);
        counts[result]++;
        report("已检测");
      }
    }
    report("正在检测");
    await Promise.all([worker(), worker(), worker()]);
    report(control.signal.aborted ? "已停止" : "检测完成");
    start.disabled = false;
    stop.hidden = bar.hidden = true;
    for (const option of el("state").options) {
      if (option.value in counts) option.disabled = !counts[option.value];
    }
    filter();
  };
}

function render(data) {
  const papers = data.papers;
  const missing = papers.filter(p => !p.toc_url);
  const available = papers.length - missing.length;
  const backup = papers.filter(p => p.toc_backup_url).length;
  el("stamp").textContent = "文献库更新于 " + data.updated + " · 统计已保存的图文摘要链接，包含曾验证成功但最近复查失败的图片。";
  for (const [label, value] of [["全库覆盖率", (100 * available / (papers.length || 1)).toFixed(2) + "%"],
    ["已有图文摘要", available + " / " + papers.length], ["仍待补图", missing.length], ["已有备用来源", backup]]) {
    const box = append(el("stats"), "div", label);
    box.className = "stat";
    append(box, "strong", value);
  }
  for (const [code, label] of Object.entries(labels)) {
    if (["verified", "previously_verified"].includes(code)) continue;
    const count = missing.filter(p => statusOf(p) === label).length;
    if (count) {
      row(el("reasons"), label, count, missing.length, false);
      el("state").add(new Option(label, code));
    }
  }
  for (const [key, label] of Object.entries(archiveLabels)) {
    const count = missing.filter(p => archiveOf(p) === key).length;
    if (!count) continue;
    row(el("archives"), label, count, missing.length, false);
    el("archive").add(new Option(label, key));
  }
  for (const [key, label] of Object.entries(stages)) {
    const count = missing.filter(p => stageOf(p) === key).length;
    if (count) el("stage").add(new Option(label + "（" + count + "）", key));
  }
  for (const [key, group] of groups(papers, p => (p.date || "未知").slice(0, 7)).sort().reverse()) {
    row(el("months"), key, group.available, group.total);
  }
  for (const [key, group] of groups(papers, p => p.journal || "未知来源").sort((a,b) => b[1].missing - a[1].missing)) {
    row(el("journals"), key, group.available, group.total);
  }
  function filter() {
    const key = el("state").value, query = el("search").value.trim().toLowerCase();
    const showMissing = !(key in checkLabels) && !["backup", "related", "previously_verified", "saved"].includes(key);
    for (const id of ["stage", "archive"]) {
      el(id).hidden = !showMissing;
      if (!showMissing) el(id).value = "";
    }
    selected = papers.filter(p => {
      if (el("stage").value && stageOf(p) !== el("stage").value) return false;
      if (el("archive").value && archiveOf(p) !== el("archive").value) return false;
      const pass = key in checkLabels ? checks.get(p) === key : key === "saved" ? p.toc_url :
        key === "missing" ? !p.toc_url : key === "backup" ? p.toc_backup_url :
        key === "related" ? p.toc_published_doi : (p.toc_status || "pending") === key;
      return pass && [p.title, p.title_zh, p.journal, p.doi].join(" ").toLowerCase().includes(query);
    });
    limit = PAGE_SIZE;
    showList();
  }
  window.TocPrivate?.setup(papers);
  setupChecks(papers, filter);
  el("stage").onchange = el("archive").onchange = el("state").onchange = el("search").oninput = filter;
  el("more").onclick = () => { limit += PAGE_SIZE; showList(); };
  el("download").onclick = () => {
    // Export public paper identifiers and diagnostic fields only.
    const fields = ["doi","date","toc_status","toc_reason","toc_checked","toc_published_doi",
      "toc_failure_stage","toc_archive_result","toc_archive_checked","toc_archive_error","toc_archive_retry","browser_result"];
    const quote = v => '"' + String(v || "").replace(/^[\s=+@-]/, "'$&").replaceAll('"','""') + '"';
    const csv = [fields.join(","), ...selected.map(p => {
      const record = {...p, browser_result:checks.get(p)};
      if (!p.toc_url) record.toc_failure_stage = stageOf(p);
      return fields.map(k => quote(record[k])).join(",");
    })].join("\r\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob(["\uFEFF",csv], {type:"text/csv;charset=utf-8"}));
    a.download = "TOC-" + data.updated + ".csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  filter();
  document.querySelector("main").hidden = false;
}

fetch("./papers.json", {cache: "no-cache"}).then(r => r.json()).then(render)
  .catch(() => { el("stamp").textContent = "暂时无法加载文献库，请稍后刷新。"; });
