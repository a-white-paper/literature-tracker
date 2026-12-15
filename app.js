/*
 * Literature Tracker frontend controller.
 *
 * Responsibilities:
 * 1. Load literature data from papers.json.
 * 2. Render topic filters, statistics, and paper cards.
 * 3. Apply keyword search and sorting in the browser.
 * 4. Show bilingual title / corresponding-author affiliation metadata.
 * 5. Show verified publisher-provided TOC graphics when available.
 * 6. Browse the accumulated archive by publication date or date range.
 * 7. Keep all dynamic page updates in one place.
 *
 * The frontend deliberately does not fetch papers from external APIs directly.
 * External literature retrieval and enrichment are handled by the Python
 * scripts under scripts/ through GitHub Actions, which keep papers.json current.
 */

// Topics shown as filter buttons above the paper list.
const TOPICS = [
  "All",
  "Electrochemistry",
  "Photocatalysis",
  "Fe Catalysis",
  "Cu Catalysis",
  "Skeletal Editing",
  "Boron Chemistry",
  "Difluoromethylation",
  "Decarboxylative Coupling"
];

// In-memory copy of the literature dataset loaded from papers.json.
let papers = [];
let recommendations = null;
const assistant = window.LiteratureAssistant;

// The currently selected topic filter. "All" disables topic filtering.
let activeTopic = "All";
let selectedResearchTags = new Set();
window.selectedResearchTags = selectedResearchTags;
let activeNoteKey = "";

/**
 * Return a DOM element by its id.
 *
 * @param {string} id - Element id defined in index.html.
 * @returns {HTMLElement|null} The matching DOM element.
 */
const el = id => document.getElementById(id);

/**
 * Load the generated literature dataset and initialize the interface.
 *
 * papers.json is produced by scripts/fetch_papers.py and then enriched with
 * bilingual/corresponding-author metadata and verified TOC metadata. The
 * no-store cache option helps ensure that visitors see the newest dataset.
 *
 * @returns {Promise<void>}
 */
async function loadPapers() {
  try {
    const response = await fetch("papers.json", { cache: "no-store" });

    if (!response.ok) {
      throw new Error("Failed to load papers.json");
    }

    const data = await response.json();
    papers = Array.isArray(data.papers) ? data.papers : [];
    // Expose the read-only archive to the personal-library helper for recommendations.
    window.literaturePapers = papers;
    el("askButton").disabled = !papers.length;
    el("lastUpdated").textContent = `Updated ${data.updated || "recently"}`;
  } catch (error) {
    console.error(error);
    papers = [];
    el("lastUpdated").textContent = "Data unavailable";
  }

  renderFilters();
  renderTagFilters();
  renderCategoryFilter();
  renderArchiveCoverage();
  render();
}

/**
 * Render topic filter buttons and attach their click handlers.
 */
function renderFilters() {
  const box = el("filters");

  box.innerHTML = TOPICS.map(topic =>
    `<button class="filter-btn ${topic === activeTopic ? "active" : ""}" data-topic="${topic}">${topic}</button>`
  ).join("");

  box.querySelectorAll(".filter-btn").forEach(button => {
    button.addEventListener("click", () => {
      activeTopic = button.dataset.topic;
      renderFilters();
      render();
    });
  });
}

/**
 * Apply the current topic filter, search text, and sort order.
 *
 * Both English and Chinese title/affiliation metadata are searchable so users
 * can find a paper using either language.
 *
 * @returns {Array<Object>} A new filtered and sorted paper array.
 */
function filteredPapers() {
  const query = el("searchInput").value.trim().toLowerCase();
  const sort = el("sortSelect").value;
  const startDate = el("startDate").value;
  const endDate = el("endDate").value;
  const addedStart = el("addedStartDate").value;
  const addedEnd = el("addedEndDate").value;
  const personalView = el("personalView").value;
  const category = el("categoryFilter").value;
  const onlyWithToc = el("onlyTocFilter").checked;
  const onlyWithAnalysis = el("onlyAiFilter").checked;
  // Fit once per render, not once for each card. The model uses the entire
  // archive so date or subject filters cannot erase the reader's preferences.
  recommendations = personalView === "recommended"
    ? assistant.recommend(papers, window.LiteraturePersonal) : null;
  el("sortSelect").disabled = Boolean(recommendations);
  const includeUnknownAddedDate = el("includeUnknownAddedDate").checked;
  const matchMode = el("tagMatchMode").value;

  // Reject either invalid date range rather than returning misleading results.
  if ((startDate && endDate && startDate > endDate) ||
      (addedStart && addedEnd && addedStart > addedEnd)) {
    return [];
  }

  const result = papers.filter(paper => {
    const paperTags = paper.tags || [];
    const topicMatch = activeTopic === "All" || paperTags.includes(activeTopic);
    const selectedTags = [...selectedResearchTags];
    const multiTagMatch = !selectedTags.length || (
      matchMode === "all"
        ? selectedTags.every(tag => paperTags.includes(tag))
        : selectedTags.some(tag => paperTags.includes(tag))
    );

    const paperDate = paper.date || "";
    const publicationDateMatch =
      (!startDate || (paperDate && paperDate >= startDate)) &&
      (!endDate || (paperDate && paperDate <= endDate));

    // Legacy records have no reliable intake timestamp and remain identifiable as unknown.
    const addedDate = paper.added_at || "";
    const addedDateMatch = (!addedStart && !addedEnd) ||
      (addedDate && (!addedStart || addedDate >= addedStart) &&
        (!addedEnd || addedDate <= addedEnd)) ||
      (!addedDate && includeUnknownAddedDate);

    const tocMatch = !onlyWithToc || Boolean(paper.toc_url);
    if (onlyWithAnalysis && !assistant.note(paper)) return false;
    if (recommendations && !recommendations.has(paper)) return false;
    const personalMatch = window.LiteraturePersonal.matchesView(
      paper, recommendations ? "all" : personalView, category, papers
    );

    const haystack = [
      paper.title, paper.title_zh, paper.journal,
      (paper.authors || []).join(" "),
      (paper.corresponding_authors || []).join(" "),
      (paper.corresponding_affiliations || []).join(" "),
      (paper.corresponding_affiliations_zh || []).join(" "),
      paper.abstract, paperTags.join(" "),
      window.LiteraturePersonal.getNote(window.LiteraturePersonal.paperKey(paper))
    ].join(" ").toLowerCase();

    return topicMatch && multiTagMatch && publicationDateMatch && addedDateMatch &&
      tocMatch && personalMatch && (!query || haystack.includes(query));
  });

  if (recommendations) {
    result.sort((a, b) => recommendations.get(b).score - recommendations.get(a).score ||
      (b.date || "").localeCompare(a.date || ""));
  } else if (sort === "relevance-desc") {
    result.sort((a, b) =>
      (b.relevance || 0) - (a.relevance || 0) ||
      new Date(b.date) - new Date(a.date)
    );
  } else if (sort === "journal") {
    result.sort((a, b) => (a.journal || "").localeCompare(b.journal || ""));
  } else {
    result.sort((a, b) => new Date(b.date) - new Date(a.date));
  }

  return result;
}

/**
 * Render selectable multi-topic filters from tags present in the archive.
 */
function renderTagFilters() {
  const tags = [...new Set(papers.flatMap(paper => paper.tags || []))].sort();
  const box = el("tagFilters");
  box.innerHTML = tags.map(tag =>
    '<label class="tag-filter-option"><input type="checkbox" data-research-tag="' +
    escapeHTML(tag) + '"' + (selectedResearchTags.has(tag) ? " checked" : "") +
    '><span>' + escapeHTML(tag) + '</span></label>'
  ).join("");
}

/**
 * Populate the personal-category filter without discarding its current choice.
 */
function renderCategoryFilter() {
  const select = el("categoryFilter");
  const current = select.value;
  const categories = window.LiteraturePersonal.getCustomCategories();
  select.innerHTML = '<option value="">All my categories</option>' +
    categories.map(name => '<option value="' + escapeHTML(name) + '">' +
      escapeHTML(name) + '</option>').join("");
  select.value = categories.includes(current) ? current : "";
}

/**
 * Convert a numeric relevance score into a human-readable label and CSS class.
 */
function relevanceLabel(score = 0) {
  if (score >= 80) return ["Highly relevant", "rel-high"];
  if (score >= 50) return ["Relevant", "rel-medium"];
  return ["Peripheral", "rel-low"];
}

/**
 * Escape text before inserting external metadata into HTML templates.
 */
function escapeHTML(value = "") {
  return String(value).replace(/[&<>'"]/g, char => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    "'": "&#39;",
    '"': "&quot;"
  }[char]));
}

/**
 * Build the English + Chinese metadata immediately below the English title.
 *
 * OpenAlex must explicitly mark an authorship as corresponding before its
 * institution is shown here. Missing metadata is reported rather than guessed.
 */
function bilingualMetadataBlock(paper) {
  const affiliations = paper.corresponding_affiliations || [];
  const affiliationsZh = paper.corresponding_affiliations_zh || [];
  const titleZh = (paper.title_zh || "").trim();

  const affiliationEn = affiliations.length
    ? affiliations.join("; ")
    : "Reliable corresponding-author affiliation not available from metadata";

  const affiliationZh = affiliationsZh.length
    ? affiliationsZh.join("；")
    : "暂无可靠的通讯作者单位元数据";

  return `
    <div class="corresponding-affiliation-en">
      <span class="metadata-label">Corresponding author affiliation:</span>
      ${escapeHTML(affiliationEn)}
    </div>
    <div class="bilingual-block">
      <div class="paper-title-zh">${escapeHTML(titleZh || "中文标题翻译暂不可用")}</div>
      <div class="corresponding-affiliation-zh">
        <span class="metadata-label-zh">通讯作者单位：</span>${escapeHTML(affiliationZh)}
      </div>
    </div>`;
}

/**
 * Build the verified TOC / graphical-abstract region shown on each card.
 */
function tocMessage(paper) {
  const reason = paper.toc_reason || "";
  const stage = paper.toc_failure_stage || (paper.toc_page_failures && reason ? "article_page" : "");
  if (!paper.toc_url && stage) {
    const label = {article_page:"文章页", archive:"开放档案", publisher_metadata:"出版商元数据", image:"候选图片"}[stage];
    if (label && paper.toc_status === "access_denied") return "Access limited / " + label + "访问受限";
    if (label && paper.toc_status === "request_failed") return "Request failed / " + label + "请求失败";
  }
  if (!paper.toc_url && !stage && paper.toc_status === "image_unreachable") {
    return "Resource unavailable / 资源暂不可用";
  }
  if (reason === "expired_url") return "Link expired / 图片链接已过期";
  if (reason === "authentication_required") return "Sign-in required / 需要访问凭据";
  if (reason.includes("403")) return "Access denied / 采集时访问受限";
  if (reason.startsWith("redirect")) return "Redirect failed / 图片重定向失败";
  if (paper.toc_status === "request_failed") return "Request failed / 网络请求失败";
  if (["http_404", "http_410", "invalid_image_response", "invalid_url"].includes(reason)) {
    return "Invalid image link / 图片链接失效";
  }
  const messages = {
    access_denied: "Access denied / 采集时访问受限",
    image_unreachable: "Image unavailable / 图片链接失效",
    request_failed: "Request failed / 网络请求失败",
    not_found: "No confirmed graphic / 尚未确认图文摘要",
    previously_verified: "Image request failed / 图片请求失败",
    verified: "Image failed to load / 图片加载失败"
  };
  return messages[paper.toc_status] || (paper.toc_url
    ? messages.verified : "Awaiting backfill / 等待历史补录");
}

/** Try a separately verified backup once. Never keep looping on two failed sources. */
async function handleTocFailure(img) {
  const figure = img.closest(".toc-figure");
  const backup = img.dataset.backup;
  if (backup && backup !== img.src) {
    img.dataset.original = img.src;
    delete img.dataset.backup;
    img.src = backup;
    figure.querySelector("figcaption").textContent = "TOC · 备用来源";
    return;
  }
  if (!img.dataset.localTried && window.TocPrivate && img.dataset.doi) {
    img.dataset.localTried = "1";
    const copy = await window.TocPrivate.lookup(img.dataset.doi, img.dataset.original || img.src);
    if (!img.isConnected) return;
    if (copy) {
      img.src = copy;
      figure.querySelector("figcaption").textContent = "TOC · 本机备用图";
      return;
    }
  }
  figure.dataset.error = "本机暂时无法显示图片，可前往论文原文查看";
  figure.querySelector("figcaption").textContent = "TOC · 图片未加载";
  figure.classList.add("toc-load-error");
  img.remove();
}

/** Render the saved link even if the last automated check failed. */
function tocBlock(paper, targetUrl) {
  const reason = tocMessage(paper);
  const related = /^10\.26434\/chemrxiv\./i.test(paper.doi || "") &&
    /^10\.\d{4,9}\/[a-z0-9._\/-]+$/i.test(paper.toc_published_doi || "")
    ? '<a class="published-version" target="_blank" rel="noopener" href="https://doi.org/' +
      escapeHTML(paper.toc_published_doi) + '">查看正式发表版本 ↗</a>' : "";
  if (!paper.toc_url) {
    return `
      <div class="toc-unavailable" aria-label="TOC graphic unavailable">
        <span>TOC</span>
        <small>${escapeHTML(reason)}</small>
        ${related}
      </div>`;
  }

  return `
    <figure class="toc-figure" data-error="${escapeHTML(reason)}">
      <a href="${escapeHTML(targetUrl)}" target="_blank" rel="noopener">
        <img
          class="toc-image"
          data-doi="${escapeHTML(paper.doi || "")}"
          src="${escapeHTML(paper.toc_url)}"
          data-backup="${escapeHTML(/^https:\/\//i.test(paper.toc_backup_url || "") ? paper.toc_backup_url : "")}"
          alt="TOC graphic for ${escapeHTML(paper.title || "this paper")}" 
          loading="lazy"
          decoding="async"
          referrerpolicy="no-referrer"
          onerror="handleTocFailure(this)"
        >
      </a>
      <figcaption>${paper.toc_status === "previously_verified" ? "TOC / last check failed · 最近检查失败" : "TOC / graphical abstract"}</figcaption>
    </figure>`;
}

/**
 * Build the HTML for one literature card.
 */
function paperCard(paper) {
  const [label, relevanceClass] = relevanceLabel(paper.relevance);

  const doiUrl = paper.doi
    ? `https://doi.org/${encodeURIComponent(paper.doi.replace(/^https?:\/\/doi\.org\//, ""))}`
    : paper.url || "#";

  const titleUrl = paper.url || doiUrl;
  const abstract = paper.abstract || "Abstract not available from the current metadata source.";
  // Feed descriptions can be shorter than a full paper abstract.
  const summaryLabel = paper.abstract && paper.abstract_source === "publisher feed summary" ? "Publisher summary: " : "";
  const paperKey = window.LiteraturePersonal.paperKey(paper);
  const personalCategories = window.LiteraturePersonal.getPaperCategories(paperKey)
    .map(name => '<span class="personal-category-tag">' + escapeHTML(name) + '</span>').join("");
  const savedNote = window.LiteraturePersonal.getNote(paperKey);
  const personalNote = savedNote
    ? '<div class="personal-note-preview">' + escapeHTML(savedNote) + '</div>' : "";
  const personalActions = window.LiteraturePersonal.renderActions(paper);
  const addedDateMarkup = paper.added_at
    ? '<span class="added-date">Added to archive: ' + escapeHTML(paper.added_at) + '</span>' : "";
  const aiRecord = assistant.note(paper);
  const match = recommendations?.get(paper);
  const explanation = match ? '<p class="match-reason">与你收藏或读过的论文相似 · ' +
    escapeHTML(match.reasons.join(" · ")) + '</p>' : "";
  const aiBlock = aiRecord ? [
    '<details class="ai-analysis"><summary>AI-assisted paper analysis · AI辅助解读</summary>',
    '<p><strong>中文摘要：</strong>' + escapeHTML(aiRecord.summary_zh) + '</p>',
    '<p><strong>潜在贡献点（需阅读全文核实）：</strong></p><ul>' +
      (aiRecord.novelty_points || []).map(point => '<li>' + escapeHTML(point) + '</li>').join("") + '</ul>',
    '<p><strong>研究意义：</strong>' + escapeHTML(aiRecord.significance_zh) + '</p>',
    '<p><strong>需要核实：</strong>' + escapeHTML((aiRecord.caveats_zh || []).join("；")) + '</p>',
    '<small>' + escapeHTML(aiRecord.model || "AI") + ' · 仅依据标题和摘要生成，不替代阅读全文与文献检索</small>',
    '</details>'
  ].join("") : "";

  return `
    <article class="paper-card">
      <div class="paper-top">
        <span class="journal">${escapeHTML(paper.journal || "Unknown journal")}</span>
        <span class="date">${escapeHTML(paper.date || "")}</span>
      </div>
      <h3 class="paper-title">
        <a href="${escapeHTML(titleUrl)}" target="_blank" rel="noopener">${escapeHTML(paper.title || "Untitled")}</a>
      </h3>
      ${bilingualMetadataBlock(paper)}
      ${explanation}
      <div class="authors">${escapeHTML((paper.authors || []).join(", "))}</div>
      ${tocBlock(paper, titleUrl)}
      <p class="abstract">${escapeHTML(summaryLabel + (abstract.length > 320 ? abstract.slice(0, 320) + "…" : abstract))}</p>
      <div class="tags">
        ${(paper.tags || []).map(tag => `<span class="tag">${escapeHTML(tag)}</span>`).join("")}
      </div>
      <div class="personal-category-tags">${personalCategories}</div>
      ${personalNote}
      ${personalActions}
      ${aiBlock}
      <div class="paper-footer">
        <span class="relevance ${relevanceClass}">${label} · ${paper.relevance || 0}</span>
        ${addedDateMarkup}
        <a class="doi-link" href="${escapeHTML(doiUrl)}" target="_blank" rel="noopener">${paper.doi ? "DOI ↗" : "Paper ↗"}</a>
      </div>
    </article>`;
}

/**
 * Show the date span currently represented in papers.json.
 *
 * The website can filter only records that exist in the archive. The daily
 * data pipeline now preserves previously collected records so this span grows
 * over time instead of shrinking to the most recent 30 days.
 */
function renderArchiveCoverage() {
  const dates = papers
    .map(paper => paper.date || "")
    .filter(date => /^\d{4}-\d{2}-\d{2}$/.test(date))
    .sort();
  const coverage = el("archiveCoverage");

  if (!dates.length) {
    coverage.textContent = "No publication dates are currently available.";
    return;
  }

  coverage.textContent =
    `Available archive: ${dates[0]} to ${dates[dates.length - 1]} (${papers.length} papers). Dates outside this range are not currently stored; daily updates will retain older records as the archive grows.`;
}

/**
 * Format a Date as a local YYYY-MM-DD string without UTC timezone shifts.
 *
 * @param {Date} date - Date to format.
 * @returns {string} Local calendar date in ISO format.
 */
function localDateString(date) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

/**
 * Apply a quick date preset. "All dates" clears both date inputs.
 *
 * @param {string} range - One of today, 7, 30, year, or all.
 */
function setDatePreset(range) {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const todayString = localDateString(today);
  let startDate = "";
  let endDate = "";

  if (range === "today") {
    startDate = todayString;
    endDate = todayString;
  } else if (range === "7" || range === "30") {
    const start = new Date(today);
    start.setDate(start.getDate() - (range === "7" ? 6 : 29));
    startDate = localDateString(start);
    endDate = todayString;
  } else if (range === "year") {
    startDate = `${today.getFullYear()}-01-01`;
    endDate = todayString;
  }

  el("startDate").value = startDate;
  el("endDate").value = endDate;

  document.querySelectorAll(".date-preset").forEach(button => {
    button.classList.toggle("active", button.dataset.range === range);
  });

  render();
}

/**
 * Update the heading so the selected publication-date scope is clear.
 */
function updateResultsHeading(startDate, endDate, invalidRange) {
  const heading = el("resultsTitle");

  if (invalidRange || (!startDate && !endDate)) {
    heading.textContent = "Papers";
  } else if (startDate && endDate) {
    heading.textContent = startDate === endDate
      ? `Papers published on ${startDate}`
      : `Papers published ${startDate} – ${endDate}`;
  } else if (startDate) {
    heading.textContent = `Papers published from ${startDate}`;
  } else {
    heading.textContent = `Papers published through ${endDate}`;
  }
}

/**
 * Update summary counters shown above the search controls.
 */
function renderStats() {
  const today = new Date();
  const todayString = localDateString(today);
  const weekStart = new Date(today);
  weekStart.setDate(weekStart.getDate() - 6);
  const weekStartString = localDateString(weekStart);

  el("totalCount").textContent = papers.length;
  el("weekCount").textContent = papers.filter(p => {
    const publicationDate = p.date || "";
    return /^\d{4}-\d{2}-\d{2}$/.test(publicationDate) &&
      publicationDate >= weekStartString &&
      publicationDate <= todayString;
  }).length;
  el("highCount").textContent = papers.filter(p => (p.relevance || 0) >= 80).length;
}

/**
 * Render the current filtered paper list and associated summary UI.
 */
function render() {
  const startDate = el("startDate").value;
  const endDate = el("endDate").value;
  const addedStart = el("addedStartDate").value;
  const addedEnd = el("addedEndDate").value;
  const invalidPublicationRange = Boolean(startDate && endDate && startDate > endDate);
  const invalidAddedRange = Boolean(addedStart && addedEnd && addedStart > addedEnd);
  const result = filteredPapers();
  el("analysisCount").textContent = papers.filter(assistant.note).length + " 篇有 AI 中文解读";
  const archiveDates = papers
    .map(paper => paper.date || "")
    .filter(date => /^\d{4}-\d{2}-\d{2}$/.test(date))
    .sort();

  updateResultsHeading(startDate, endDate, invalidPublicationRange);
  el("resultCount").textContent = `${result.length} paper${result.length === 1 ? "" : "s"}`;
  el("paperGrid").innerHTML = result.map(paperCard).join("");
  el("emptyState").hidden = result.length > 0;

  if (invalidPublicationRange || invalidAddedRange) {
    el("dateFilterStatus").textContent = invalidPublicationRange
      ? "Publication start date must be on or before end date."
      : "Archive-entry start date must be on or before end date.";
    el("emptyState").textContent = "Please choose a valid date range.";
  } else {
    if (startDate && endDate) {
      el("dateFilterStatus").textContent = startDate === endDate
        ? `Date filter: ${startDate}.`
        : `Date filter: ${startDate} through ${endDate}.`;
    } else if (startDate) {
      el("dateFilterStatus").textContent = `Date filter: from ${startDate} onward.`;
    } else if (endDate) {
      el("dateFilterStatus").textContent = `Date filter: through ${endDate}.`;
    } else {
      el("dateFilterStatus").textContent = "Showing all dates available in the archive.";
    }

    let emptyMessage = "No matching papers found for the current filters.";
    if (recommendations && !recommendations.size) {
      emptyMessage = "请先收藏或标记读过的论文，再查看与其内容相似的未读文献。";
    }
    const outsideArchive = archiveDates.length > 0 && (
      (startDate && startDate > archiveDates[archiveDates.length - 1]) ||
      (endDate && endDate < archiveDates[0])
    );

    if (result.length === 0 && (startDate || endDate) && outsideArchive) {
      emptyMessage =
        `No papers match this selection. The current archive spans ${archiveDates[0]} to ${archiveDates[archiveDates.length - 1]}; dates outside this range are not currently stored.`;
    }
    el("emptyState").textContent = emptyMessage;
  }

  renderStats();
  if (window.LiteratureTools) window.LiteratureTools.updateSelectionControls();
}

el("searchInput").addEventListener("input", render);
el("sortSelect").addEventListener("change", render);

// Date inputs filter immediately; quick presets update both inputs together.
["startDate", "endDate"].forEach(id => {
  el(id).addEventListener("change", () => {
    document.querySelectorAll(".date-preset").forEach(button => button.classList.remove("active"));
    render();
  });
});

document.querySelectorAll(".date-preset").forEach(button => {
  button.addEventListener("click", () => setDatePreset(button.dataset.range));
});

/** Answer from the current snapshot, linking only to canonical DOI destinations. */
function askLibrary(event) {
  event.preventDefault();
  const question = el("question").value.trim();
  if (!question || !papers.length) return;
  const scope = el("askScope").value;
  const pool = scope === "current" ? filteredPapers() : scope === "selected"
    ? window.LiteraturePersonal.getSelectedPapers(papers) : papers;
  const result = assistant.ask(question, pool, window.LiteraturePersonal);
  el("answerPanel").hidden = false;
  el("answer").textContent = !pool.length && scope === "selected"
    ? "请先在文献卡片上勾选要分析的论文。" : result.answer;
  const list = el("sources");
  list.replaceChildren();
  for (const {paper, text, reasons} of result.sources) {
    const li = document.createElement("li");
    const link = document.createElement("a");
    const id = assistant.doi(paper);
    link.textContent = paper.title_zh || paper.title;
    if (id) {
      link.href = "https://doi.org/" + encodeURI(id).replace(/#/g, "%23").replace(/\?/g, "%3F");
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
    const meta = document.createElement("small");
    meta.textContent = [paper.journal, paper.date, id, reasons?.join(" · ")].filter(Boolean).join(" · ");
    const excerpt = document.createElement("p");
    excerpt.textContent = text;
    li.append(link, meta, excerpt);
    list.append(li);
  }
}
el("askForm").addEventListener("submit", askLibrary);
document.querySelectorAll(".suggestions button").forEach(button => {
  button.addEventListener("click", () => {
    el("question").value = button.textContent;
    el("askForm").requestSubmit();
  });
});
el("closeAnswer").addEventListener("click", () => {
  el("answerPanel").hidden = true;
  el("question").focus();
});
el("askScope").addEventListener("change", () => { el("answerPanel").hidden = true; });
loadPapers();
