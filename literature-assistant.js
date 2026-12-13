/* Retrieval and content-based ranking. All user interactions stay in this tab. */
(function () {
  "use strict";
  const topics = [
    ["Photocatalysis", /光催化|光氧化还原|photocatalysis|photocatalytic|photoredox/gi],
    ["Electrochemistry", /电化学|电合成|electrochemistry|electrochemical|electrosynthesis/gi],
    ["Cu Catalysis", /铜催化|(?:copper|cu)[- ]catal(?:ysis|yzed)/gi],
    ["Fe Catalysis", /铁催化|(?:iron|fe)[- ]catal(?:ysis|yzed)/gi],
    ["Skeletal Editing", /骨架编辑|skeletal editing/gi],
    ["Boron Chemistry", /硼化学|boron chemistry/gi],
    ["Difluoromethylation", /二氟甲基化|difluoromethylation/gi],
    ["Decarboxylative Coupling", /脱羧(?:交叉)?偶联|decarboxylative (?:cross[- ])?coupling/gi]
  ];
  const stop = new Set(("about after also among based been both can could demonstrated different efficient " +
    "first from further have here herein into mild novel paper present report results show study such " +
    "synthesis that their these this through under using via was were which will with without").split(" "));
  const terms = text => (String(text || "").toLowerCase().match(/[a-z][a-z0-9]{3,}/g) || [])
    .filter(t => !stop.has(t));
  const doi = p => String(p.doi || "").trim().toLowerCase().replace(/^https?:\/\/doi\.org\//, "");
  const note = p => (window.LiteratureAI || {})[doi(p)];
  const add = (map, key, value) => map.set(key, (map.get(key) || 0) + value);
  const order = (a, b) => (b.date || "").localeCompare(a.date || "");

  function normalize(vector) {
    const length = Math.sqrt([...vector.values()].reduce((sum, n) => sum + n * n, 0)) || 1;
    vector.forEach((v, k) => vector.set(k, v / length));
    return vector;
  }

  // Learn inverse document frequencies once for each loaded archive. Give titles
  // and curated tags more weight than repeated words in a long abstract.
  const indexes = new WeakMap();
  function indexFor(papers) {
    if (indexes.has(papers)) return indexes.get(papers);
    const counts = new Map(), vectors = new Map();
    for (const paper of papers) {
      const vector = new Map();
      terms(paper.abstract).forEach(t => add(vector, t, 1));
      vector.forEach((n, t) => vector.set(t, 1 + Math.log(n)));
      terms(paper.title).forEach(t => add(vector, t, 4));
      (paper.tags || []).forEach(tag => vector.set(tag, 6));
      vector.forEach((_, t) => add(counts, t, 1));
      vectors.set(paper, vector);
    }
    for (const vector of vectors.values()) {
      vector.forEach((n, t) => vector.set(t, n * (1 + Math.log((papers.length + 1) / (1 + counts.get(t))))));
      normalize(vector);
    }
    indexes.set(papers, vectors);
    return vectors;
  }

  /** Fit a weighted centroid to favorites and read papers, never to user notes. */
  function recommend(papers, library) {
    const profile = new Map(), ranking = new Map(), learned = new Set();
    const vectors = indexFor(papers);
    for (const [paper, vector] of vectors) {
      const key = library.paperKey(paper);
      const weight = library.isFavorite(key) ? 3 : library.isRead(key) ? 1 : 0;
      if (!weight) continue;
      learned.add(key);
      vector.forEach((n, t) => add(profile, t, n * weight));
    }
    if (!profile.size) return ranking;
    normalize(profile);
    for (const [paper, vector] of vectors) {
      if (learned.has(library.paperKey(paper))) continue;
      let score = 0;
      const shared = [];
      vector.forEach((n, t) => {
        const contribution = n * (profile.get(t) || 0);
        if (!contribution) return;
        score += contribution;
        shared.push([t, contribution]);
      });
      if (score < 0.045) continue;
      const reasons = shared.sort((a, b) => b[1] - a[1]).slice(0, 3).map(row => row[0]);
      ranking.set(paper, { score, reasons });
    }
    return ranking;
  }

  /** Relative dates use the visitor's local calendar and exclude forthcoming papers. */
  function period(query, now) {
    const start = new Date(now), end = new Date(now);
    const days = query.match(/(?:近|过去|最近|last |past )\s*(\d{1,3})\s*(?:天|days?)/i);
    const explicit = query.match(/\b(20\d{2})[-年](\d{1,2})(?:[-月](\d{1,2}))?/);
    if (explicit) {
      const prefix = explicit.slice(1).filter(Boolean).map(s => s.padStart(2, "0")).join("-");
      return date => Boolean(date && date.startsWith(prefix));
    }
    const year = query.match(/\b(20\d{2})(?:年|\b)/)?.[1];
    if (year) return date => Boolean(date && date.startsWith(year + "-"));
    if (days) start.setDate(start.getDate() - Math.max(0, Number(days[1]) - 1));
    else if (/本周|这周|上周|this week|last week/i.test(query)) {
      start.setDate(start.getDate() - (start.getDay() + 6) % 7);
      if (/上周|last week/i.test(query)) {
        end.setTime(start.getTime());
        end.setDate(end.getDate() - 1);
        start.setDate(start.getDate() - 7);
      }
    } else if (/本月|这个月|this month/i.test(query)) start.setDate(1);
    else if (/今天|today/i.test(query)) start.setHours(0);
    else return () => true;
    const iso = d => [d.getFullYear(), d.getMonth() + 1, d.getDate()].map(n => String(n).padStart(2, "0")).join("-");
    const low = iso(start), high = iso(end);
    return date => Boolean(date && date >= low && date <= high);
  }

  function keywords(text) {
    // Keep domain terms, including Chinese terms that are not in the tag list.
    const stripped = text.toLowerCase().replace(/最新/g, " ")
      .replace(/值得关注|一些|给我推荐|为我推荐|根据我的?阅读记录|新进展|已收藏|有无|这个领域|新论文|20\d\d年(?!\d)|有关|几种|发表|包含|同时|最近的|这两篇|各自|分别|中的|帮忙|能不能|列出|关键|主要|请给出|一共|一共有|多少篇|能否|解读|概述|简述|讨论|最新的|基于|近一周/g, " ")
      .replace(/20\d\d[-年]\d{1,2}(?:[-月]\d{1,2}日?)?月?|(?:最近|过去|近|last |past )\s*\d+\s*(?:天|days?)|本周|这周|上周|本月|这个月|今天|this week|last week|this month|today/g, " ")
      .replace(/有哪些|哪几篇|多少篇?|几篇|哪些|主要|请问|能否|告诉我|帮我|介绍|一下|分析|总结|关于|最近|最新|近期|相关|同时|涉及|采用|使用|结合|用了|方法|是什么|什么|如何|为什么|有什么|分别|比较|对比|不同|区别|目前|这几篇|这篇|这些|文章|工作|文献|论文|研究|报道|进展|结果|机制|机理|意义|创新点?|贡献|摘要|亮点|结论|局限性?|限制|推荐|适合|读过|已读|未读|收藏|入库|新增|图文摘要|热点|趋势|方向|主题|数据库|文库|所有|全部|一共|共有|给我|[了的和或与及中吗呢是有个我在篇请]/g, " ")
      .replace(/\b(how|many|papers?|studies|articles?|what|which|there|are|any|find|list|recent|latest|new|please|summari[sz]e|explain|compare|mechanism|significance|contributions?|novelty|summary|trends?|topics?|recommend|for|from|show|about|related|using|published|library|favorites?|unread|read|toc|doi|the|and|or|this|results?|limitations?)\b/g, " ");
    return [...new Set(stripped.match(/[\u4e00-\u9fff]+|[a-z][a-z0-9]{2,}/g) || [])].filter(t => !stop.has(t));
  }

  /** Prefer a generated interpretation only for the requested field. Otherwise quote the abstract. */
  function evidence(paper, query, words) {
    const ai = note(paper);
    let field = "summary_zh", cue = /here|report|demonstrat|show|result|develop/i;
    if (/机理|机制|mechanism/i.test(query)) {
      field = null;
      cue = /mechanis|pathway|intermediate|suggest|support/i;
    } else if (/创新|贡献|亮点|novelty|contribution/i.test(query)) {
      field = "novelty_points"; cue = /first|novel|here|report|develop|enabl/i;
    } else if (/意义|significance/i.test(query)) {
      field = "significance_zh"; cue = /potential|application|highlight|provid|practical/i;
    } else if (/局限|限制|limitation/i.test(query)) {
      field = "caveats_zh"; cue = /limitation|challeng|however|restricted/i;
    }
    if (field && ai?.[field]) {
      const value = ai[field];
      return "AI 解读 · " + (Array.isArray(value) ? value.join("；") : value);
    }
    const sentences = (paper.abstract || "").split(/(?<=[.!?。])\s+/).filter(s => s.trim());
    const weight = s => (cue.test(s) ? 3 : 0) + words.filter(w => s.toLowerCase().includes(w)).length;
    const best = sentences.sort((a, b) => weight(b) - weight(a))[0];
    if (!best || (!field && !cue.test(best))) return "摘要中没有足够信息回答这一问题，请参阅原文。";
    const label = paper.abstract_source === "publisher feed summary" ? "出版商简介" : "摘要摘录";
    return label + " · " + best.slice(0, 460) + (best.length > 460 ? "…" : "");
  }

  function ask(question, papers, library, now = new Date()) {
    const query = question.trim();
    const exact = query.match(/10\.\d{4,9}\/[-._;()/:a-z0-9]+/i)?.[0].replace(/\.$/, "").toLowerCase();
    const tags = [];
    const tocPattern = /(?:没有|无|有)?\s*(?:图文摘要|\bTOC\b)/gi;
    let rest = query.replace(tocPattern, " ");
    for (const [tag, alias] of topics) {
      if (rest.search(alias) !== -1) {
        tags.push(tag);
        rest = rest.replace(alias, " ");
      }
    }
    const words = exact ? [] : keywords(rest);
    const inRange = period(query.replace("近一周", "近7天"), now);
    const intake = /入库|新增/.test(query);
    const personalized = /给我推荐|推荐给我|适合我|为我推荐|根据我|recommend.*for me/i.test(query);
    const ranking = personalized ? recommend(window.literaturePapers || papers, library) : null;
    const any = /或|\bor\b/i.test(query);
    const hasToc = query.search(tocPattern) !== -1;
    const missingToc = /(?:无|没有)\s*(?:图文摘要|toc)/i.test(query);
    const analytical = /创新|意义|贡献|亮点|摘要|局限|进展|总结|解读|novelty|significance|summary/i.test(query.replace(tocPattern, ""));
    const matches = [];
    for (const paper of papers) {
      if (exact && doi(paper) !== exact) continue;
      if (ranking && !ranking.has(paper)) continue;
      if (!inRange(intake ? paper.added_at : paper.date) || (intake && !paper.added_at)) continue;
      if (hasToc && Boolean(paper.toc_url) === missingToc) continue;
      if (!personalized) {
        const key = library.paperKey(paper);
        if (/收藏|favorites?/i.test(query) && !library.isFavorite(key)) continue;
        if (/未读|\bunread\b/i.test(query) && library.isRead(key)) continue;
        if (/已读|\bread\b/i.test(query) && !library.isRead(key)) continue;
      }
      const hasTag = tag => (paper.tags || []).includes(tag);
      if (tags.length && !(any ? tags.some(hasTag) : tags.every(hasTag))) continue;
      const title = [paper.title, paper.title_zh].join(" ").toLowerCase();
      const text = [title, paper.journal, paper.abstract, ...(paper.authors || [])].join(" ").toLowerCase();
      if (!words.every(w => text.includes(w))) continue;
      const score = ranking?.get(paper)?.score || (words.filter(w => title.includes(w)).length +
        (analytical && note(paper) && !/最新|latest/i.test(query) ? 1 : 0));
      matches.push({paper, score});
    }
    matches.sort((a, b) => b.score - a.score || order(a.paper, b.paper));
    const counts = new Map();
    for (const {paper} of matches) (paper.tags || []).forEach(t => add(counts, t, 1));
    const leaders = [...counts].sort((a,b) => b[1] - a[1]).slice(0, 3);
    const filters = [...tags, ...words, exact, hasToc && (missingToc ? "无 TOC" : "有 TOC"),
      intake && "已知入库日期"].filter(Boolean);
    const label = filters.length ? "（" + filters.join(" · ") + "）" : "";
    let answer = "找到 " + matches.length + " 篇" + label + "。";
    if (!matches.length) answer = ranking && !ranking.size
      ? "请先收藏或标记读过的论文，以便建立个人推荐。"
      : "没有匹配的文献" + label + "。请尝试更短的主题词或扩大范围。";
    else if (ranking) answer += "按与你收藏和已读文献的内容相似度排序。";
    else if (leaders.length && matches.length > 1) answer += "常见标签为 " +
      leaders.map(([tag,n]) => tag + "（" + n + " 篇）").join("、") + "，同一篇可有多个标签。";
    const sources = matches.slice(0, 5).map(({paper}) =>
      ({paper, text: evidence(paper, query, words), reasons: ranking?.get(paper)?.reasons}));
    if (sources.length && /比较|对比|区别|compare/i.test(query)) {
      const common = leaders.filter(([, n]) => n === matches.length).map(([tag]) => tag);
      answer = matches.length < 2 ? "只找到一篇，无法比较。请扩大范围。" :
        "比较 " + matches.length + " 篇。" + (common.length
          ? "共同标签为 " + common.join("、") + "。" : "这些论文没有共同的研究标签。") +
        "下方按来源列出各自的研究内容。";
    }
    return {answer, count: matches.length, sources};
  }

  window.LiteratureAssistant = {ask, recommend, doi, note};
})();
