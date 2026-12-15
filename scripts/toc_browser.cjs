// Browser worker for local_toc.py. One temporary profile, no sign-in or saved cookies.
"use strict";
const readline = require("node:readline");
const { chromium } = require("playwright");
const TIMEOUT = 18000;
const MAX_IMAGE = 8_000_000;
const MAX_HTML = 3_500_000;

async function launch() {
  for (const channel of ["chrome", "msedge", undefined]) {
    try { return await chromium.launch({channel, headless: true}); } catch {}
  }
  throw Error("Chrome, Edge or Playwright Chromium is required.");
}

async function inspect(browser, task) {
  const url = new URL(task.url);
  if (url.protocol !== "https:" || url.username || url.password || url.port) {
    return {status: "invalid_url"};
  }
  const context = await browser.newContext({serviceWorkers: "block", acceptDownloads: false});
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(TIMEOUT);
    // Only fetch the selected resource. Never click challenges, run publisher
    // scripts, follow sign-in flows, load trackers, or share a user's session.
    await page.route("**/*", async route => {
      const r = route.request();
      if (r.url() !== url.href || r.resourceType() !== task.type) return route.abort();
      if (task.type === "image") return route.continue();
      let response;
      try { response = await route.fetch({maxRedirects: 0, timeout: TIMEOUT}); }
      catch { return route.abort(); }
      const headers = response.headers();
      headers["content-security-policy"] = "default-src 'none'; frame-ancestors 'none'";
      if (response.status() >= 300 && response.status() < 400) {
        return route.fulfill({status: 409, body: "redirect"});
      }
      return route.fulfill({response, headers});
    });
    let response;
    if (task.type === "document") {
      response = await page.goto(url.href, {waitUntil: "domcontentloaded"});
    } else {
      const wait = page.waitForResponse(r => r.url() === url.href);
      await page.evaluate(src => {
        const img = new Image();
        img.referrerPolicy = "no-referrer";
        document.body.append(img);
        img.src = src;
      }, url.href);
      response = await wait;
    }
    if (!response || response.url() !== url.href) return {status: "redirect"};
    const code = response.status();
    if ([401, 403, 429].includes(code)) return {status: "blocked", code};
    if (code !== 200) return {status: code === 409 ? "redirect" : "http_error", code};
    const mime = (response.headers()["content-type"] || "").split(";")[0].toLowerCase();
    if (task.type === "document") {
      if (!mime.includes("html")) return {status: "invalid_html"};
      if (/just a moment|please wait|access denied|captcha/i.test(await page.title())) {
        return {status: "blocked", code};
      }
      const html = await page.content();
      return html.length > MAX_HTML ? {status: "oversize"} : {status: "html", html};
    }
    if (!mime.startsWith("image/")) return {status: "invalid_image"};
    const bytes = await response.body();
    if (bytes.length > MAX_IMAGE) return {status: "oversize"};
    const [width, height] = await page.locator("img").evaluate(async img => {
      await img.decode();
      return [img.naturalWidth, img.naturalHeight];
    });
    if (width < 50 || height < 30) return {status: "invalid_dimensions"};
    const headers = response.headers();
    return {status: "decoded", width, height, mime, data: bytes.toString("base64"),
      cacheControl: headers["cache-control"] || "", age: headers.age || "0"};
  } finally {
    await context.close();
  }
}

(async () => {
  const browser = await launch();
  try {
    const input = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
    for await (const line of input) {
      try { console.log(JSON.stringify(await inspect(browser, JSON.parse(line)))); }
      catch (err) { console.log(JSON.stringify({status: err.name === "TimeoutError" ? "timeout" : "load_failed"})); }
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error.message); process.exitCode = 1; });
