/*
 * Interactive research tools for the static Literature Tracker.
 *
 * This module handles browser-side export, Zotero submission, note dialogs,
 * similar-paper views, trend summaries and personal-data backup.
 * It deliberately does not send personal notes or API keys to this website.
 */
(function () {
  "use strict";

  const personal = window.LiteraturePersonal;
  const byId = id => document.getElementById(id);
  let activeNoteKey = "";

  // AI analysis is generated in GitHub Actions and served as a separate static data file.
  window.LiteratureAI = {};
  fetch("ai_enrichment.json", { cache: "no-store" })
    .then(response => {
      if (!response.ok) throw new Error("AI enrichment data is not available.");
      return response.json();
    })
    .then(data => {
      window.LiteratureAI = data && data.papers && typeof data.papers === "object" ? data.papers : {};
      if (window.render) window.render();
    })
    .catch(error => {
      byId("analysisCount").textContent = "中文解读暂不可用，可检索原始摘要";
      console.info("Optional AI paper analysis is not available yet.", error);
    });

  /** Escape untrusted paper metadata before inserting it into dialog HTML. */
  function escapeText(value) {
    return String(value ?? "").replace(/[&<>'"]/g, character => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;"
    })[character]);
  }

  /** Update the export button with the current selected-paper count. */
  function updateSelectionControls() {
    const count = personal.getSelectedPapers(window.literaturePapers || []).length;
    byId("exportSelectedBtn").textContent = "Export selected (" + count + ")";
    byId("exportSelectedBtn").disabled = count === 0;
  }

  /** Download a generated file locally without uploading its contents. */
  function downloadText(filename, content, mimeType) {
    const blob = new Blob([content], { type: mimeType + ";charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
  }

  /** Escape BibTeX-sensitive characters. */
  function bibtexEscape(value) {
    return String(value || "").replace(/([&%$#_{}])/g, "\\$1")
      .replace(/~/g, "\\textasciitilde{}").replace(/\^/g, "\\textasciicircum{}");
  }

  /** Build a stable citation key from author, year and title. */
  function citationKey(paper, index) {
    const firstAuthor = (paper.authors?.[0] || "paper").trim().split(/\s+/).pop();
    const year = (paper.date || "").slice(0, 4) || "nd";
    const firstWord = (paper.title || "paper").split(/\s+/)[0].replace(/[^A-Za-z0-9]/g, "");
    return (firstAuthor + year + firstWord + index).replace(/[^A-Za-z0-9]/g, "");
  }

  /** Serialize selected papers into RIS, BibTeX, CSV or JSON. */
  function serializePapers(selected, format) {
    if (format === "json") return JSON.stringify(selected, null, 2);
    if (format === "csv") {
      const columns = ["title", "title_zh", "authors", "journal", "date", "doi", "url", "abstract", "tags"];
      const quote = value => '"' + String(value ?? "").replace(/"/g, '""') + '"';
      return "\uFEFF" + [columns.join(","), ...selected.map(paper =>
        columns.map(column => quote(Array.isArray(paper[column]) ? paper[column].join("; ") : paper[column])).join(",")
      )].join("\r\n");
    }
    if (format === "bibtex") {
      return selected.map((paper, index) => {
        const fields = {
          title: paper.title,
          author: (paper.authors || []).join(" and "),
          journal: paper.journal,
          year: (paper.date || "").slice(0, 4),
          date: paper.date,
          doi: String(paper.doi || "").replace(/^https?:\/\/doi\.org\//i, ""),
          url: paper.url,
          abstract: paper.abstract
        };
        const body = Object.entries(fields).filter(([, value]) => value)
          .map(([key, value]) => "  " + key + " = {" + bibtexEscape(value) + "}")
          .join(",\n");
        return "@article{" + citationKey(paper, index) + ",\n" + body + "\n}";
      }).join("\n\n");
    }

    return selected.map(paper => {
      const lines = ["TY  - JOUR", "TI  - " + (paper.title || "")];
      (paper.authors || []).forEach(author => lines.push("AU  - " + author));
      if (paper.journal) lines.push("JO  - " + paper.journal);
      if (paper.date) lines.push("PY  - " + paper.date.slice(0, 4), "DA  - " + paper.date);
      if (paper.doi) lines.push("DO  - " + String(paper.doi).replace(/^https?:\/\/doi\.org\//i, ""));
      if (paper.url) lines.push("UR  - " + paper.url);
      if (paper.abstract) lines.push("AB  - " + paper.abstract.replace(/\s+/g, " "));
      (paper.tags || []).forEach(tag => lines.push("KW  - " + tag));
      lines.push("ER  - ", "");
      return lines.join("\r\n");
    }).join("\r\n");
  }

  /** Export the selected bibliography in the chosen format. */
  function exportSelectedPapers() {
    const archive = window.literaturePapers || [];
    const selected = personal.getSelectedPapers(archive);
    if (!selected.length) {
      alert("Select at least one paper first.");
      return;
    }
    const format = byId("exportFormat").value;
    const extensions = { ris: "ris", bibtex: "bib", csv: "csv", json: "json" };
    const mimeTypes = {
      ris: "application/x-research-info-systems",
      bibtex: "application/x-bibtex",
      csv: "text/csv",
      json: "application/json"
    };
    downloadText("literature-tracker-selected." + extensions[format],
      serializePapers(selected, format), mimeTypes[format]);
  }

  /** Open the note editor for a selected paper. */
  function openNoteEditor(key) {
    activeNoteKey = key;
    const archive = window.literaturePapers || [];
    const paper = archive.find(item => personal.paperKey(item) === key);
    byId("noteDialogTitle").textContent = paper ? "Reading note: " + paper.title : "Reading note";
    byId("noteEditor").value = personal.getNote(key);
    byId("noteDialog").showModal();
  }

  /** Show related records ranked by topic-tag and title-term overlap. */
  function openSimilarDialog(key) {
    const archive = window.literaturePapers || [];
    const target = archive.find(item => personal.paperKey(item) === key);
    if (!target) return;
    const similar = personal.getSimilarPapers(target, archive, 8);
    byId("similarDialogTitle").textContent = "Papers related to: " + target.title;
    byId("similarDialogContent").innerHTML = similar.length ? similar.map(item =>
      '<div class="similar-paper-row"><a href="' + escapeText(item.paper.url ||
        ("https://doi.org/" + String(item.paper.doi || "").replace(/^https?:\/\/doi\.org\//i, ""))) +
        '" target="_blank" rel="noopener">' + escapeText(item.paper.title) + '</a>' +
        '<div class="similar-paper-meta">' + escapeText(item.paper.journal || "") + " · " +
        escapeText(item.paper.date || "") + " · Similarity " + Math.round(item.score * 100) + "%</div></div>"
    ).join("") : "<p>No related papers were found from shared tags and title terms.</p>";
    byId("similarDialog").showModal();
  }

  /** Render monthly publication counts as a compact trend chart. */
  function renderTrendPanel() {
    const archive = window.literaturePapers || [];
    const data = personal.getTrendData(archive, 12);
    const panel = byId("trendPanel");
    if (!data.length) {
      panel.textContent = "No dated records are available for trend analysis.";
      return;
    }
    const max = Math.max(...data.map(item => item.total), 1);
    const topicCounts = new Map();
    data.forEach(item => Object.entries(item.tags).forEach(([tag, count]) => {
      topicCounts.set(tag, (topicCounts.get(tag) || 0) + count);
    }));
    const topicRows = [...topicCounts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8);
    panel.innerHTML = "<h3>Monthly publication volume</h3>" + data.map(item =>
      '<div class="trend-row"><span>' + escapeText(item.month) + '</span>' +
      '<div class="trend-bar-track"><div class="trend-bar" style="width:' +
      (item.total / max * 100) + '%"></div></div><strong>' + item.total + '</strong></div>'
    ).join("") + "<h3>Most frequent research tags</h3>" +
      (topicRows.length ? topicRows.map(([tag, count]) =>
        '<div class="trend-row"><span>' + escapeText(tag) + '</span>' +
        '<div class="trend-bar-track"><div class="trend-bar" style="width:' +
        (count / Math.max(...topicRows.map(row => row[1])) * 100) +
        '%"></div></div><strong>' + count + '</strong></div>'
      ).join("") : "<p>No research tags are available.</p>") +
      "<p class='dialog-help'>Counts reflect the current archive, not the entire literature of each field.</p>";
  }

  /** Convert author display strings into Zotero creator records conservatively. */
  function zoteroCreators(authors) {
    return (authors || []).map(author => {
      const value = String(author || "").trim();
      if (!value) return null;
      if (value.includes(",")) {
        const parts = value.split(",");
        return { creatorType: "author", lastName: parts[0].trim(), firstName: parts.slice(1).join(",").trim() };
      }
      const parts = value.split(/\s+/);
      return { creatorType: "author", firstName: parts.slice(0, -1).join(" "), lastName: parts[parts.length - 1] };
    }).filter(Boolean);
  }

  /**
   * Push selected records to the Zotero Web API.
   * The user API key remains in memory and is cleared after the operation.
   */
  async function sendSelectedToZotero(event) {
    event.preventDefault();
    const userId = byId("zoteroUserId").value.trim();
    const apiKey = byId("zoteroApiKey").value.trim();
    byId("zoteroApiKey").value = "";
    const archive = window.literaturePapers || [];
    const selected = personal.getSelectedPapers(archive);
    const unsynced = selected.filter(paper =>
      !personal.wasZoteroSynced(personal.paperKey(paper))
    );
    const status = byId("zoteroStatus");
    const submit = byId("zoteroSyncBtn");

    if (!/^\d+$/.test(userId) || !apiKey || !unsynced.length) {
      status.textContent = !unsynced.length
        ? "No unsynced selected papers. Previously sent items are skipped in this browser."
        : "Enter a valid numeric Zotero user ID and a write-enabled API key.";
      return;
    }

    submit.disabled = true;
    status.textContent = "Connecting to Zotero…";
    const base = "https://api.zotero.org";
    const headers = {
      "Zotero-API-Version": "3",
      "Zotero-API-Key": apiKey,
      "Accept": "application/json"
    };

    try {
      const versionResponse = await fetch(base + "/users/" + userId + "/items?limit=1", { headers });
      if (!versionResponse.ok) throw new Error("Zotero library check failed: HTTP " + versionResponse.status);
      let libraryVersion = versionResponse.headers.get("Last-Modified-Version");
      if (!libraryVersion) {
        throw new Error("The browser could not read Zotero's library version header. Use RIS/BibTeX export as a fallback.");
      }

      const templateResponse = await fetch(base + "/items/new?itemType=journalArticle", { headers });
      if (!templateResponse.ok) throw new Error("Could not retrieve Zotero journal-article template.");
      const template = await templateResponse.json();
      let sentCount = 0;

      for (let offset = 0; offset < unsynced.length; offset += 50) {
        const batch = unsynced.slice(offset, offset + 50).map(paper => ({
          ...template,
          itemType: "journalArticle",
          title: paper.title || "",
          creators: zoteroCreators(paper.authors),
          publicationTitle: paper.journal || "",
          date: paper.date || "",
          DOI: String(paper.doi || "").replace(/^https?:\/\/doi\.org\//i, ""),
          url: paper.url || (paper.doi ? "https://doi.org/" + paper.doi : ""),
          abstractNote: paper.abstract || "",
          tags: (paper.tags || []).map(tag => ({ tag })),
          extra: "Literature Tracker relevance: " + (paper.relevance || 0)
        }));

        const response = await fetch(base + "/users/" + userId + "/items", {
          method: "POST",
          headers: {
            ...headers,
            "Content-Type": "application/json",
            "If-Unmodified-Since-Version": String(libraryVersion)
          },
          body: JSON.stringify(batch)
        });
        if (!response.ok) throw new Error("Zotero write failed: HTTP " + response.status);
        const result = await response.json();
        const successful = Object.entries(result.successful || {});
        const sentKeys = [];
        successful.forEach(([index]) => {
          const paper = unsynced[offset + Number(index)];
          if (paper) sentKeys.push(personal.paperKey(paper));
        });
        sentCount += successful.length;
        // Persist each confirmed batch before another request can fail.
        personal.markZoteroSynced(sentKeys);

        const refreshed = await fetch(base + "/users/" + userId + "/items?limit=1", { headers });
        if (refreshed.ok) {
          libraryVersion = refreshed.headers.get("Last-Modified-Version") || libraryVersion;
        }
      }

      status.textContent = "Zotero accepted " + sentCount + " of " + unsynced.length +
        " item(s). The API key was not saved." +
        (sentCount < unsynced.length ? " Retry the remaining records or export RIS." : "");
    } catch (error) {
      console.error(error);
      status.textContent = error.message +
        " If the browser blocks the Zotero API request, download RIS and import it into Zotero instead.";
    } finally {
      submit.disabled = false;
    }
  }

  /** Download a portable backup of personal reading data. */
  function downloadPersonalBackup() {
    downloadText("literature-tracker-personal-backup.json",
      personal.exportBackup(), "application/json");
  }

  /** Restore a previously exported personal-library backup. */
  async function importPersonalBackup(file) {
    if (!file) return;
    try {
      const payload = JSON.parse(await file.text());
      if (!confirm("Import this backup and replace the personal data in this browser?")) return;
      personal.importBackup(payload);
      if (window.renderCategoryFilter) window.renderCategoryFilter();
      if (window.render) window.render();
      alert("Personal library backup restored.");
    } catch (error) {
      alert("Could not import backup: " + error.message);
    }
  }

  /** Let the user rename or remove one custom category at a time. */
  function managePersonalCategories() {
    const categories = personal.getCustomCategories();
    if (!categories.length) {
      const name = prompt("Enter a new personal category name:");
      if (name && name.trim()) {
        personal.setPaperCategories("__category_seed__", [name.trim()]);
        personal.setPaperCategories("__category_seed__", []);
        if (window.renderCategoryFilter) window.renderCategoryFilter();
      }
      return;
    }
    const oldName = prompt("Choose a category to rename or remove:\n" + categories.join("\n"));
    if (!oldName || !categories.includes(oldName)) return;
    const newName = prompt("Enter a new name, or leave blank to remove it:", oldName);
    if (newName === null) return;
    personal.renameCategory(oldName, newName);
    if (window.renderCategoryFilter) window.renderCategoryFilter();
    if (window.render) window.render();
  }

  /** Bind delegated card actions after the page structure is loaded. */
  function bindEvents() {
    byId("paperGrid").addEventListener("click", event => {
      const button = event.target.closest("[data-action]");
      if (!button) return;
      const key = button.dataset.paperKey;
      const action = button.dataset.action;
      if (action === "favorite") personal.toggleFavorite(key);
      else if (action === "read") personal.toggleRead(key);
      else if (action === "note") return openNoteEditor(key);
      else if (action === "similar") return openSimilarDialog(key);
      else if (action === "category") {
        const current = personal.getPaperCategories(key).join(", ");
        const entered = prompt("Enter categories separated by commas:", current);
        if (entered === null) return;
        personal.setPaperCategories(key, entered.split(","));
        if (window.renderCategoryFilter) window.renderCategoryFilter();
      }
      if (window.render) window.render();
    });

    byId("paperGrid").addEventListener("change", event => {
      if (!event.target.matches(".paper-select")) return;
      personal.setSelected(event.target.dataset.paperKey, event.target.checked);
      updateSelectionControls();
    });

    byId("tagFilters").addEventListener("change", event => {
      const tag = event.target.dataset.researchTag;
      if (!tag || !window.selectedResearchTags) return;
      if (event.target.checked) window.selectedResearchTags.add(tag);
      else window.selectedResearchTags.delete(tag);
      if (window.render) window.render();
    });

    byId("saveNoteBtn").addEventListener("click", () => {
      personal.setNote(activeNoteKey, byId("noteEditor").value);
      byId("noteDialog").close();
      if (window.render) window.render();
    });

    byId("selectVisibleBtn").addEventListener("click", () => {
      personal.selectPapers(window.filteredPapers ? window.filteredPapers() : []);
      if (window.render) window.render();
    });

    byId("clearSelectionBtn").addEventListener("click", () => {
      personal.clearSelection();
      if (window.render) window.render();
    });

    byId("exportSelectedBtn").addEventListener("click", exportSelectedPapers);
    byId("zoteroOpenBtn").addEventListener("click", () => {
      byId("zoteroStatus").textContent = "";
      byId("zoteroDialog").showModal();
    });
    byId("zoteroCancelBtn").addEventListener("click", () => {
      byId("zoteroDialog").close();
    });
    byId("zoteroDialog").addEventListener("close", () => {
      // Clear credentials on every close path, including Escape.
      byId("zoteroApiKey").value = "";
    });
    byId("zoteroForm").addEventListener("submit", sendSelectedToZotero);
    byId("backupPersonalBtn").addEventListener("click", downloadPersonalBackup);
    byId("restorePersonalBtn").addEventListener("click", () => byId("personalBackupFile").click());
    byId("personalBackupFile").addEventListener("change", event => importPersonalBackup(event.target.files[0]));
    byId("manageCategoriesBtn").addEventListener("click", managePersonalCategories);
    byId("weeklyReportBtn").addEventListener("click", async () => {
      try {
        const response = await fetch("weekly_report.md", { cache: "no-store" });
        if (!response.ok) throw new Error("The scheduled report is not available yet.");
        downloadText("literature-tracker-weekly-report.md", await response.text(), "text/markdown");
      } catch (error) {
        // Keep an on-demand local digest available if the scheduled report has not deployed.
        const archive = window.literaturePapers || [];
        downloadText("literature-tracker-weekly-digest.md",
          personal.makeWeeklyReport(archive), "text/markdown");
        console.info("Used local fallback for the weekly report.", error);
      }
    });
    byId("trendToggleBtn").addEventListener("click", () => {
      const panel = byId("trendPanel");
      panel.hidden = !panel.hidden;
      if (!panel.hidden) renderTrendPanel();
    });

    // Re-render whenever an advanced filter changes.
    [
      "personalView", "categoryFilter", "onlyTocFilter", "onlyAiFilter", "addedStartDate",
      "addedEndDate", "includeUnknownAddedDate", "tagMatchMode"
    ].forEach(id => byId(id).addEventListener("change", () => {
      if (window.render) window.render();
    }));

    byId("clearAdvancedFiltersBtn").addEventListener("click", () => {
      window.selectedResearchTags.clear();
      byId("personalView").value = "all";
      ["categoryFilter", "addedStartDate", "addedEndDate"].forEach(id => {
        byId(id).value = "";
      });
      byId("onlyTocFilter").checked = false;
      byId("onlyAiFilter").checked = false;
      byId("includeUnknownAddedDate").checked = false;
      byId("tagMatchMode").value = "any";
      if (window.renderTagFilters) window.renderTagFilters();
      if (window.render) window.render();
    });

    updateSelectionControls();
  }

  window.LiteratureTools = { updateSelectionControls, renderTrendPanel, serializePapers };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bindEvents, { once: true });
  } else {
    bindEvents();
  }
})();
