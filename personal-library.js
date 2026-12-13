/*
 * Personal library and research utilities for Literature Tracker.
 *
 * Personal annotations are stored in this browser only. They are not written
 * into the public papers.json archive and are not visible to other visitors.
 * Users can export/import a JSON backup to move their personal data manually.
 */
(function () {
  "use strict";

  const STORAGE_KEY = "literature-tracker.personal.v1";
  const DEFAULT_STATE = {
    version: 1,
    favorites: [],
    read: [],
    notes: {},
    paperCategories: {},
    customCategories: [],
    selected: [],
    zoteroSynced: []
  };

  let state = loadState();

  /** Return a stable paper key, preferring the canonical DOI. */
  function paperKey(paper) {
    const doi = String(paper.doi || "").trim()
      .replace(/^https?:\/\/doi\.org\//i, "").toLowerCase();
    if (doi) return "doi:" + doi;
    const title = String(paper.title || "").trim().toLowerCase();
    return "title:" + encodeURIComponent(title);
  }

  /** Escape metadata before placing it into generated HTML. */
  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>'"]/g, character => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;"
    })[character]);
  }

  /** Load and normalize the personal state without failing the public site. */
  function loadState() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
      return {
        ...DEFAULT_STATE,
        ...saved,
        favorites: Array.isArray(saved.favorites) ? saved.favorites : [],
        read: Array.isArray(saved.read) ? saved.read : [],
        notes: saved.notes && typeof saved.notes === "object" ? saved.notes : {},
        paperCategories: saved.paperCategories && typeof saved.paperCategories === "object"
          ? saved.paperCategories : {},
        customCategories: Array.isArray(saved.customCategories) ? saved.customCategories : [],
        selected: Array.isArray(saved.selected) ? saved.selected : [],
        zoteroSynced: Array.isArray(saved.zoteroSynced) ? saved.zoteroSynced : []
      };
    } catch (error) {
      console.warn("Personal library data could not be read; using an empty library.", error);
      return { ...DEFAULT_STATE };
    }
  }

  /** Persist personal state in localStorage, isolated from the public archive. */
  function saveState() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
      return true;
    } catch (error) {
      console.error("Could not save personal library data.", error);
      return false;
    }
  }

  /** Return whether a paper is in the personal favorites list. */
  function isFavorite(key) {
    return state.favorites.includes(key);
  }

  /** Add or remove a paper from favorites. */
  function toggleFavorite(key) {
    state.favorites = isFavorite(key)
      ? state.favorites.filter(item => item !== key)
      : [...state.favorites, key];
    saveState();
    return isFavorite(key);
  }

  /** Return whether a paper has been marked as read. */
  function isRead(key) {
    return state.read.includes(key);
  }

  /** Toggle a paper between read and unread. */
  function toggleRead(key) {
    state.read = isRead(key)
      ? state.read.filter(item => item !== key)
      : [...state.read, key];
    saveState();
    return isRead(key);
  }

  /** Return a saved reading note for a paper. */
  function getNote(key) {
    return state.notes[key] || "";
  }

  /** Save or remove a reading note. */
  function setNote(key, note) {
    const value = String(note || "").trim();
    if (value) state.notes[key] = value;
    else delete state.notes[key];
    saveState();
  }

  /** Return the custom categories assigned to a paper. */
  function getPaperCategories(key) {
    return state.paperCategories[key] || [];
  }

  /** Return the complete set of user-defined category names. */
  function getCustomCategories() {
    return [...state.customCategories].sort((a, b) => a.localeCompare(b));
  }

  /** Replace a paper's categories and register any new category names. */
  function setPaperCategories(key, names) {
    const cleaned = [...new Set((names || [])
      .map(name => String(name).trim().slice(0, 48))
      .filter(Boolean))];
    if (cleaned.length) state.paperCategories[key] = cleaned;
    else delete state.paperCategories[key];
    state.customCategories = [...new Set([...state.customCategories, ...cleaned])].sort();
    saveState();
    return cleaned;
  }

  /** Rename or remove a category and update every affected paper. */
  function renameCategory(oldName, newName) {
    const replacement = String(newName || "").trim().slice(0, 48);
    if (!replacement) {
      state.customCategories = state.customCategories.filter(name => name !== oldName);
      Object.keys(state.paperCategories).forEach(key => {
        state.paperCategories[key] = state.paperCategories[key].filter(name => name !== oldName);
        if (!state.paperCategories[key].length) delete state.paperCategories[key];
      });
    } else {
      state.customCategories = [...new Set(state.customCategories.map(
        name => name === oldName ? replacement : name
      ))].sort();
      Object.keys(state.paperCategories).forEach(key => {
        state.paperCategories[key] = [...new Set(state.paperCategories[key].map(
          name => name === oldName ? replacement : name
        ))];
      });
    }
    saveState();
  }

  /** Return whether a paper matches the selected personal-library view. */
  function matchesView(paper, view, category, allPapers) {
    const key = paperKey(paper);
    if (view === "favorites" && !isFavorite(key)) return false;
    if (view === "read" && !isRead(key)) return false;
    if (view === "unread" && isRead(key)) return false;
    if (view === "recommended" &&
        (isFavorite(key) || isRead(key) || recommendationScore(paper, allPapers || []) <= 0)) {
      return false;
    }
    if (category && !getPaperCategories(key).includes(category)) return false;
    return true;
  }

  /** Render card-level personal actions without inline JavaScript handlers. */
  function renderActions(paper) {
    const key = paperKey(paper);
    const favorite = isFavorite(key);
    const read = isRead(key);
    const selected = state.selected.includes(key);
    const noteExists = Boolean(getNote(key));
    const categoryCount = getPaperCategories(key).length;

    return [
      '<div class="personal-actions">',
      '<label class="select-paper"><input class="paper-select" type="checkbox" data-paper-key="' + escapeHtml(key) + '"' +
        (selected ? " checked" : "") + ' aria-label="Select paper for export"><span>Select</span></label>',
      '<button type="button" class="personal-btn ' + (favorite ? "is-active" : "") +
        '" data-action="favorite" data-paper-key="' + escapeHtml(key) + '" aria-pressed="' + favorite + '">' +
        (favorite ? "★ Saved" : "☆ Save") + '</button>',
      '<button type="button" class="personal-btn ' + (read ? "is-active" : "") +
        '" data-action="read" data-paper-key="' + escapeHtml(key) + '" aria-pressed="' + read + '">' +
        (read ? "✓ Read" : "○ Unread") + '</button>',
      '<button type="button" class="personal-btn ' + (noteExists ? "is-active" : "") +
        '" data-action="note" data-paper-key="' + escapeHtml(key) + '">' +
        (noteExists ? "Edit note" : "Add note") + '</button>',
      '<button type="button" class="personal-btn" data-action="category" data-paper-key="' +
        escapeHtml(key) + '">Categories' + (categoryCount ? " (" + categoryCount + ")" : "") + '</button>',
      '<button type="button" class="personal-btn" data-action="similar" data-paper-key="' +
        escapeHtml(key) + '">Similar</button>',
      '</div>'
    ].join("");
  }

  /** Add or remove a paper from the current batch selection. */
  function setSelected(key, selected) {
    state.selected = selected
      ? [...new Set([...state.selected, key])]
      : state.selected.filter(item => item !== key);
    saveState();
  }

  /** Select all papers currently visible in the result list. */
  function selectPapers(papers) {
    state.selected = [...new Set([...state.selected, ...papers.map(paperKey)])];
    saveState();
  }

  /** Clear the batch selection. */
  function clearSelection() {
    state.selected = [];
    saveState();
  }

  /** Return selected records in the order of the supplied archive. */
  function getSelectedPapers(papers) {
    const selected = new Set(state.selected);
    return papers.filter(paper => selected.has(paperKey(paper)));
  }

  /** Return the number of selected papers. */
  function selectedCount() {
    return state.selected.length;
  }

  /** Mark successfully exported records as sent to Zotero in this browser. */
  function markZoteroSynced(keys) {
    state.zoteroSynced = [...new Set([...state.zoteroSynced, ...keys])];
    saveState();
  }

  /** Return whether a record was previously sent to Zotero from this browser. */
  function wasZoteroSynced(key) {
    return state.zoteroSynced.includes(key);
  }

  /** Score a paper against tags from the user's saved and read papers. */
  function recommendationScore(paper, papers) {
    const profile = new Map();
    papers.forEach(candidate => {
      const key = paperKey(candidate);
      const weight = isFavorite(key) ? 3 : (isRead(key) ? 1 : 0);
      if (!weight) return;
      (candidate.tags || []).forEach(tag => profile.set(tag, (profile.get(tag) || 0) + weight));
    });

    const tags = paper.tags || [];
    // Do not call relevance-only sorting a personal recommendation before a profile exists.
    if (!profile.size) return 0;
    const affinity = tags.reduce((sum, tag) => sum + (profile.get(tag) || 0), 0);
    if (!affinity) return 0;
    const maxAffinity = [...profile.values()].reduce((sum, value) => sum + value, 0);
    return (affinity / Math.max(1, maxAffinity)) * 100 + Number(paper.relevance || 0) / 10;
  }

  /** Find related papers using transparent topic-tag and title-term overlap. */
  function getSimilarPapers(target, papers, limit) {
    const targetKey = paperKey(target);
    const targetTags = new Set(target.tags || []);
    const targetTerms = new Set(String(target.title || "").toLowerCase()
      .split(/[^a-z0-9]+/).filter(term => term.length > 3));
    return papers.filter(paper => paperKey(paper) !== targetKey)
      .map(paper => {
        const tags = new Set(paper.tags || []);
        const tagIntersection = [...targetTags].filter(tag => tags.has(tag)).length;
        const tagUnion = new Set([...targetTags, ...tags]).size;
        const terms = new Set(String(paper.title || "").toLowerCase()
          .split(/[^a-z0-9]+/).filter(term => term.length > 3));
        const termIntersection = [...targetTerms].filter(term => terms.has(term)).length;
        const termUnion = new Set([...targetTerms, ...terms]).size;
        const score = (tagUnion ? tagIntersection / tagUnion : 0) * 0.75 +
          (termUnion ? termIntersection / termUnion : 0) * 0.25;
        return { paper, score };
      })
      .filter(item => item.score > 0)
      .sort((a, b) => b.score - a.score || (b.paper.relevance || 0) - (a.paper.relevance || 0))
      .slice(0, limit || 5);
  }

  /** Summarize publication volume by month and research tag. */
  function getTrendData(papers, months) {
    const buckets = new Map();
    papers.forEach(paper => {
      const date = String(paper.date || "");
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return;
      const month = date.slice(0, 7);
      if (!buckets.has(month)) buckets.set(month, { month, total: 0, tags: {} });
      const bucket = buckets.get(month);
      bucket.total += 1;
      (paper.tags || []).forEach(tag => {
        bucket.tags[tag] = (bucket.tags[tag] || 0) + 1;
      });
    });
    return [...buckets.values()].sort((a, b) => a.month.localeCompare(b.month)).slice(-(months || 12));
  }

  /** Create a rule-based weekly digest that can be downloaded as Markdown. */
  function makeWeeklyReport(papers) {
    const now = new Date();
    const start = new Date(now);
    start.setDate(start.getDate() - 6);
    const startText = start.toISOString().slice(0, 10);
    const endText = now.toISOString().slice(0, 10);
    const recent = papers.filter(paper => paper.date >= startText && paper.date <= endText)
      .sort((a, b) => (b.relevance || 0) - (a.relevance || 0));
    const tagCounts = new Map();
    recent.forEach(paper => (paper.tags || []).forEach(tag => {
      tagCounts.set(tag, (tagCounts.get(tag) || 0) + 1);
    }));
    const lines = [
      "# Literature Tracker — Weekly Digest", "",
      "Period: " + startText + " to " + endText,
      "Papers found: " + recent.length, "", "## Topic distribution",
      ...[...tagCounts.entries()].sort((a, b) => b[1] - a[1])
        .map(([tag, count]) => "- " + tag + ": " + count),
      "", "## Selected papers",
      ...recent.slice(0, 20).map((paper, index) =>
        (index + 1) + ". **" + paper.title + "** (" + (paper.journal || "Unknown journal") +
        ", " + paper.date + ")" +
        (paper.doi ? " — https://doi.org/" + paper.doi.replace(/^https?:\/\/doi\.org\//i, "") : "") +
        (paper.abstract ? "\n   " + paper.abstract.slice(0, 450).replace(/\s+/g, " ") : "")
      ),
      "", "_Generated from the tracked archive. This is a rule-based digest, not an AI-generated scientific assessment._"
    ];
    return lines.join("\n");
  }

  /** Return a JSON backup of all personal data stored by this browser. */
  function exportBackup() {
    return JSON.stringify({ ...state, exportedAt: new Date().toISOString() }, null, 2);
  }

  /** Validate and import a personal-data backup. */
  function importBackup(payload) {
    if (!payload || payload.version !== 1 ||
        !Array.isArray(payload.favorites) || !Array.isArray(payload.read) ||
        !payload.notes || typeof payload.notes !== "object" ||
        !payload.paperCategories || typeof payload.paperCategories !== "object") {
      throw new Error("This file is not a supported Literature Tracker backup.");
    }
    state = {
      ...DEFAULT_STATE,
      ...payload,
      favorites: payload.favorites,
      read: payload.read,
      notes: payload.notes,
      paperCategories: payload.paperCategories,
      customCategories: Array.isArray(payload.customCategories) ? payload.customCategories : [],
      selected: Array.isArray(payload.selected) ? payload.selected : [],
      zoteroSynced: Array.isArray(payload.zoteroSynced) ? payload.zoteroSynced : []
    };
    saveState();
  }

  window.LiteraturePersonal = Object.freeze({
    paperKey, isFavorite, toggleFavorite, isRead, toggleRead,
    getNote, setNote, getPaperCategories, getCustomCategories,
    setPaperCategories, renameCategory, matchesView, renderActions,
    setSelected, selectPapers, clearSelection, getSelectedPapers, selectedCount,
    markZoteroSynced, wasZoteroSynced, recommendationScore, getSimilarPapers,
    getTrendData, makeWeeklyReport, exportBackup, importBackup
  });
})();
