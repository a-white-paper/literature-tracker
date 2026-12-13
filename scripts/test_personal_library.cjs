// Node.js regression tests for browser-local personal library behavior.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const saved = new Map();
const sandbox = {
  window: {},
  localStorage: {
    getItem: key => saved.has(key) ? saved.get(key) : null,
    setItem: (key, value) => saved.set(key, value)
  },
  console,
  Date,
  Set,
  Map,
  JSON,
  String,
  Array,
  Object,
  Boolean,
  Number
};
vm.createContext(sandbox);
const source = fs.readFileSync("personal-library.js", "utf8");
vm.runInContext(source, sandbox);
const library = sandbox.window.LiteraturePersonal;

const paperA = {
  title: "Visible-light photocatalytic coupling",
  doi: "https://doi.org/10.1021/example.1",
  date: "2026-12-10",
  tags: ["Photocatalysis", "C–C Coupling"],
  relevance: 90
};
const paperB = {
  title: "Electrochemical decarboxylation",
  doi: "10.1021/example.2",
  date: "2026-12-11",
  tags: ["Electrochemistry", "C–C Coupling"],
  relevance: 75
};

assert.match(library.paperKey({ title: "有机光催化研究" }), /^title:/);
const keyA = library.paperKey(paperA);
assert.equal(library.recommendationScore(paperA, [paperA, paperB]), 0);
assert.equal(keyA, "doi:10.1021/example.1");
assert.equal(library.toggleFavorite(keyA), true);
assert.equal(library.isFavorite(keyA), true);
assert.equal(library.toggleRead(keyA), true);
assert.equal(library.isRead(keyA), true);
assert.ok(library.recommendationScore(paperB, [paperA, paperB]) > 0);
assert.equal(library.matchesView(paperA, "recommended", "", [paperA, paperB]), false);
assert.equal(library.matchesView(paperB, "recommended", "", [paperA, paperB]), true);

library.setNote(keyA, "Compare the radical pathway with the iron-mediated pathway.");
assert.match(library.getNote(keyA), /radical pathway/);
library.setPaperCategories(keyA, ["Mechanism", "Follow-up"]);
assert.deepEqual(JSON.parse(JSON.stringify(library.getPaperCategories(keyA))), ["Mechanism", "Follow-up"]);
assert.deepEqual(JSON.parse(JSON.stringify(library.getCustomCategories())), ["Follow-up", "Mechanism"]);

library.setSelected(keyA, true);
library.selectPapers([paperB]);
assert.equal(library.selectedCount(), 2);
assert.equal(library.getSelectedPapers([paperA, paperB]).length, 2);
library.setSelected(keyA, false);
assert.equal(library.selectedCount(), 1);

assert.equal(library.getSimilarPapers(paperA, [paperA, paperB], 5).length, 1);
assert.ok(library.getTrendData([paperA, paperB], 12).length > 0);
assert.ok(library.makeWeeklyReport([paperA, paperB]).includes("Weekly Digest"));

const backup = JSON.parse(library.exportBackup());
assert.equal(backup.version, 1);
assert.ok(backup.favorites.includes(keyA));
library.importBackup(backup);
assert.equal(library.isFavorite(keyA), true);
assert.ok(saved.size > 0);

assert.equal(library.matchesView({ ...paperB, tags: ["Unrelated"] }, "recommended", "", [paperA, paperB]), false);

sandbox.document = { readyState: "loading", addEventListener() {} };
sandbox.fetch = async () => ({ ok: true, json: async () => ({ papers: {} }) });
vm.runInContext(fs.readFileSync("research-tools.js", "utf8"), sandbox);
const { serializePapers } = sandbox.window.LiteratureTools;
const sample = [{ ...paperA, authors: [] }, { ...paperB, authors: ["Jane Chen"] }];
const csv = serializePapers(sample, "csv");
assert.equal(csv.split("\r\n").length, 3);
const ris = serializePapers(sample, "ris");
assert.match(ris, /^TY  - JOUR\r\nTI  - Visible-light/);
assert.equal(ris.split("ER  - \r\n").length, 3);
const bib = serializePapers(sample, "bibtex");
assert.match(bib, /^@article\{paper2026Visiblelight0,\n  title/);
assert.match(bib, /\n\}\n\n@article\{Chen2026/);
assert.deepEqual(JSON.parse(serializePapers(sample, "json")), sample);

console.log("Personal library and export tests passed.");

