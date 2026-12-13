// Exercise the browser's retrieval model without network or storage access.
const assert = require("node:assert/strict");
global.window = {};
require("../literature-assistant.js");
const {ask, recommend} = window.LiteratureAssistant;
const first = {title:"Nickel photoredox coupling", title_zh:"镍催化偶联",
  abstract:"We report an efficient coupling. Mechanistic evidence supports radicals.",
  doi:"10.1234/a/v1", tags:["Photocatalysis"], date:"2026-12-08"};
const second = {title:"Nickel photoredox radical coupling", title_zh:"镍催化自由基偶联",
  doi:"10.1234/a/v2", tags:["Photocatalysis","Electrochemistry"], date:"2026-12-09",
  added_at:"2026-12-10", toc_url:"fixture"};
const third = {title:"Electrochemical rearrangement", doi:"10.1234/c",
  date:"2026-12-14", tags:["Electrochemistry"]};
const fourth = {title:"Nickel photoredox coupling", doi:"10.1234/d", tags:[],date:"2026-12-07"};
const papers = [first,second,third,fourth];
const favorites = new Set(), read = new Set();
const library = {paperKey:p=>p.doi, isFavorite:k=>favorites.has(k),isRead:k=>read.has(k)};
window.literaturePapers = papers;
window.LiteratureAI = {"10.1234/a/v2":{summary_zh:"测试",novelty_points:["贡献"],significance_zh:"意义"}};
const query = text => ask(text, papers, library, new Date(2026,11,13));
assert.equal(query("本周有多少篇光催化论文？").count,2);
assert.equal(query("What are the recent photocatalysis papers?").count,2);
assert.equal(query("光催化和电化学").count,1);
assert.equal(query("光催化或电化学").count,3);
assert.equal(query("电化学有哪些新进展？").count,2);
assert.equal(query("光催化有哪些值得关注的最新论文？").count,2);
assert.equal(query("本周入库多少篇").count,1);
assert.equal(query("过去7天的电化学").count,1);
assert.equal(query("2026年12月9日的论文").count,1);
assert.equal(query("有TOC的论文").count,1);
assert.equal(query("没有图文摘要的论文").count,3);
assert.equal(query("哪些文献涉及星际旅行").count,0);
assert.equal(query("10.1234/A/v1 的机理").sources[0].text,"摘要摘录 · Mechanistic evidence supports radicals.");
assert.equal(query("10.1234/a/v2 的研究意义").sources[0].text,"AI 解读 · 意义");
assert.match(query("光催化的创新点").sources[0].text,/贡献/);
assert.equal(recommend(papers,library).size,0);
favorites.add(first.doi);
assert.equal(query("已收藏的论文").count,1);
const ranked = recommend(papers,library);
assert.ok(ranked.has(fourth)); // Shared content even with no matching tag.
assert.ok(!ranked.has(first) && !ranked.has(third));
assert.ok(ranked.get(second).reasons.includes("Nickel".toLowerCase()));
read.add(second.doi);
assert.equal(query("推荐给我").sources[0].paper,fourth);
assert.equal(query("未读的论文").count,3);
assert.equal(ask("比较这些论文的创新点",[first,second],library).count,2);
console.log("Literature assistant tests passed.");
