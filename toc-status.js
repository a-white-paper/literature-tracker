"use strict";
const el = id => document.getElementById(id);
const labels = {
  access_denied: "访问受限", request_failed: "请求失败", image_unreachable: "图片不可达",
  not_found: "未找到明确标记", pending: "等待补录", previously_verified: "已保留，复查失败", verified: "有图"
};
const statusOf = p => labels[p.toc_status] || (p.toc_url ? "有图" : "等待补录");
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
  for (const [key, group] of groups(papers, p => (p.date || "未知").slice(0, 7)).sort().reverse()) {
    row(el("months"), key, group.available, group.total);
  }
  for (const [key, group] of groups(papers, p => p.journal || "未知来源").sort((a,b) => b[1].missing - a[1].missing)) {
    row(el("journals"), key, group.available, group.total);
  }
  function filter() {
    const key = el("state").value, query = el("search").value.trim().toLowerCase();
    selected = papers.filter(p => {
      const pass = key === "missing" ? !p.toc_url : key === "backup" ? p.toc_backup_url :
        key === "related" ? p.toc_published_doi : (p.toc_status || "pending") === key;
      return pass && [p.title, p.title_zh, p.journal, p.doi].join(" ").toLowerCase().includes(query);
    });
    limit = PAGE_SIZE;
    showList();
  }
  el("state").onchange = el("search").oninput = filter;
  el("more").onclick = () => { limit += PAGE_SIZE; showList(); };
  el("download").onclick = () => {
    // Export public paper identifiers and diagnostic fields only.
    const fields = ["doi","date","toc_status","toc_reason","toc_checked","toc_published_doi"];
    const quote = v => '"' + String(v || "").replace(/^[\s=+@-]/, "'$&").replaceAll('"','""') + '"';
    const csv = [fields.join(","), ...selected.map(p => fields.map(k => quote(p[k])).join(","))].join("\r\n");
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
