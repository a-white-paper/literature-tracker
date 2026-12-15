/** Optional private Wiley fallback. No upload, service worker or public storage. */
"use strict";
window.TocPrivate = (() => {
  const STORE = "images", MAX_FILE = 32 * 1024 * 1024, MAX_ITEM = 2 * 1024 * 1024;
  const MAX_TTL = 30 * 86400;
  const imageTypes = new Set(["image/png", "image/webp", "image/jpeg"]);
  let database;

  /** Keep this site's images separate from other projects on the same Pages domain. */
  function open() {
    if (!database) database = new Promise((resolve, reject) => {
      const req = indexedDB.open("literature-tracker.wiley.v1", 1);
      req.onupgradeneeded = () => req.result.createObjectStore(STORE, {keyPath: "doi"});
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    return database;
  }

  /** Resolve writes only after the whole transaction commits. */
  async function access(mode, operation) {
    const db = await open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      tx.onabort = () => reject(tx.error);
      let request;
      try { request = operation(tx.objectStore(STORE)); }
      catch (err) { tx.abort(); reject(err); return; }
      tx.oncomplete = () => resolve(request?.result);
    });
  }

  /** Keep only unexpired records for the currently published Wiley asset. */
  function matches(row, doi, url) {
    return row && row.doi === doi && row.image === url && imageTypes.has(row.mime)
      && /^10\.1002\//i.test(doi) && /^https:\/\/(?:[a-z-]+\.)?onlinelibrary\.wiley\.com\/cms\/asset\//.test(url)
      && Number.isInteger(row.expires) && row.expires > Date.now()/1000
      && row.expires <= Date.now()/1000 + MAX_TTL && typeof row.data === "string"
      && row.data.length > 0 && row.data.length <= MAX_ITEM;
  }

  /** Only render exact URL + DOI pairs. Never create a new paper or URL from a pack. */
  async function lookup(doi, url) {
    if (!/^10\.1002\//i.test(doi)) return "";
    try {
      const row = await access("readonly", store => store.get(doi));
      return matches(row, doi, url) ? "data:" + row.mime + ";base64," + row.data : "";
    } catch { return ""; }
  }

  /** Parse only bounded raster data. Check its digest and decode before storage. */
  async function validate(row) {
    const bytes = Uint8Array.from(atob(row.data), ch => ch.charCodeAt(0));
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    const hash = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
    if (row.sha256 !== hash) throw Error("checksum");
    const img = new Image();
    img.src = "data:" + row.mime + ";base64," + row.data;
    await img.decode();
    if (img.naturalWidth < 50 || img.naturalHeight < 30 || img.naturalWidth * img.naturalHeight > 16000000) {
      throw Error("dimensions");
    }
  }

  /** Ignore expired or rotated records. Reject corrupt imports before replacing any entries. */
  async function importFile(file, papers) {
    if (!file || file.size > MAX_FILE) throw Error("size");
    const pack = JSON.parse(await file.text());
    if (pack.version !== 1 || !Array.isArray(pack.records)) throw Error("format");
    const urls = new Map(papers.map(p => [p.doi, p.toc_url]));
    const accepted = new Map();
    for (const row of pack.records) {
      if (!urls.has(row.doi) || !matches(row, row.doi, urls.get(row.doi))) continue;
      if (accepted.has(row.doi)) throw Error("duplicate");
      await validate(row);
      const {doi, image, mime, expires, data} = row;
      accepted.set(doi, {doi, image, mime, expires, data});
    }
    if (accepted.size) await access("readwrite", store => {
      for (const item of accepted.values()) store.put(item);
    });
    return accepted.size;
  }

  /** Manage copies only on the diagnostic page and only on explicit user interaction. */
  async function setup(papers) {
    const input = document.getElementById("packFile");
    const clear = document.getElementById("clearPack");
    const status = document.getElementById("packStatus");
    const urls = new Map(papers.map(p => [p.doi, p.toc_url]));
    async function update(prefix) {
      await access("readwrite", store => {
        const request = store.openCursor();
        request.onsuccess = () => {
          const cursor = request.result;
          if (!cursor) return;
          const row = cursor.value;
          if (row.expires <= Date.now()/1000) cursor.delete();
          cursor.continue();
        };
      });
      const rows = await access("readonly", store => store.getAll());
      const valid = rows.filter(r => matches(r, r.doi, urls.get(r.doi))).length;
      status.textContent = prefix + "当前浏览器有 " + valid + " 张可用的本机备用图。";
      clear.disabled = !rows.length;
    }
    async function perform(task) {
      input.disabled = clear.disabled = true;
      try { await update(await task()); }
      catch {
        status.textContent = "操作未完成，请检查本机包、浏览器存储权限和剩余空间。";
        clear.disabled = false;
      } finally { input.value = ""; input.disabled = false; }
    }
    input.onchange = () => {
      if (input.files.length) perform(async () => {
        const count = await importFile(input.files[0], papers);
        return "已导入 " + count + " 张。";
      });
    };
    clear.onclick = () => perform(async () => {
      await access("readwrite", store => store.clear());
      return "已清除本机备用图。";
    });
    await perform(async () => "");
  }

  return {lookup, setup};
})();
