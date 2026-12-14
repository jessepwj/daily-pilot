// Optional browser regression. Run from the repository root with playwright-core
// and a local Chromium. All state, including the generated album, is disposable.
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { mkdtempSync, readFileSync, rmSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { pathToFileURL } = require("node:url");

async function run() {
  const dir = mkdtempSync(join(tmpdir(), "daily-pilot-recall-"));
  let browser;
  try {
    execFileSync(process.env.PYTHON || "python3", ["-m", "daily_pilot", "story", "demo"], {
      env: { ...process.env, DAILY_PILOT_HOME: dir, DAILY_PILOT_NO_BG_UPDATE_CHECK: "1" },
      timeout: 60000
    });
    const url = pathToFileURL(join(dir, "story-demo", "story", "index.html")).href;
    browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
    for (const width of [390, 1240]) {
      const errors = [];
      const page = await browser.newPage({
        viewport: { width, height: 844 }, locale: "zh-CN", reducedMotion: "reduce",
        hasTouch: width < 600, isMobile: width < 600, acceptDownloads: true
      });
      page.setDefaultTimeout(5000);
      page.on("pageerror", e => errors.push(e.message));
      await page.route(/^https?:/, route => {
        errors.push("unexpected network request");
        return route.abort();
      });
      await page.goto(url);
      await page.locator(".recall").click();
      assert(await page.locator("#demo").isVisible());
      await page.locator("#reading").click();
      await page.locator("[data-choice=xl]").click();
      await page.locator("[data-choice=aurora]").click();
      await page.keyboard.press("Escape");
      await page.reload();
      assert.equal(await page.locator("#recall").getAttribute("data-size"), "xl");
      assert.equal(await page.locator("html").getAttribute("data-skin"), "aurora");
      assert.equal(await page.locator("#results .entry p").first().evaluate(n => getComputedStyle(n).fontSize), "22px");
      const search = page.locator("#q");
      const latest = await page.locator("#results article").first().getAttribute("data-day");
      const week = "日一二三四五六"[new Date(latest + "T12:00:00Z").getUTCDay()];
      await search.fill("星期" + week);
      assert.equal(await page.locator("#results article").first().getAttribute("data-day"), latest);
      await search.fill(latest);
      assert.equal(await page.locator("#results article").count(), 1);
      await page.locator("#active .literal").click();
      assert.equal(await search.inputValue(), "“" + latest + "”");
      await page.locator("[data-view=review]").click();
      await page.locator("#month-grid").click();
      assert.equal(await page.locator(".month-day[aria-pressed=true]").getAttribute("data-day"), latest);
      await page.locator("[data-metric=todo]").click();
      assert.match(await page.locator(".month-count").innerText(), /新待办/);
      assert.equal(await page.locator(".month-day[tabindex='0']").count(), 1);
      await page.locator(".month-book>button").click();
      assert.equal(await page.locator("#review-to").inputValue(), latest);
      await page.locator("[data-view=find]").click();
      await search.fill("周报");
      await page.locator(".topic-open").click();
      assert.deepEqual(await page.locator("#topic .tag").allTextContents(), ["待办", "此前待办", "办完"]);
      await page.locator("#topic .topic-tools .backline").click();
      assert((await page.locator("#one").inputValue()) < (await page.locator("#two").inputValue()));
      const chronology = await page.locator(".shared .lead-link small").first().innerText();
      await page.locator("#swap").click();
      assert.equal(await page.locator(".shared .lead-link small").first().innerText(), chronology);
      await page.locator("[data-view=find]").click();
      await search.fill("合同");
      await page.locator(".topic-open").click();
      await page.locator("#topic .ranges button").last().click();
      await page.locator("#topic .context").first().click();
      await page.locator("#detail .open-day").first().click();
      await page.waitForURL(/\d{4}-\d{2}-\d{2}\.html/);
      await page.goBack();
      await page.locator("#detail[open]").waitFor();
      assert.equal(await search.inputValue(), "合同");
      assert(!await page.evaluate(() => JSON.stringify(localStorage).includes("合同")));
      assert(!await page.evaluate(() => JSON.stringify(sessionStorage).includes("合同")));
      await page.keyboard.press("Escape");
      assert.deepEqual(await page.locator("#topic .tag").allTextContents(), ["决定", "待办", "办完"]);
      await page.locator("#topic .clip").first().click();
      await page.reload();
      await page.locator("[data-view=clips]").click();
      assert.equal(await page.locator("#saved .entry").count(), 1);
      const download = page.waitForEvent("download");
      await page.locator("#handout").click();
      const saved = join(dir, "selected-" + width + ".html");
      await (await download).saveAs(saved);
      const html = readFileSync(saved, "utf8");
      assert(!html.includes("<script") && !html.includes("退款"));
      await page.locator("[data-view=find]").click();
      await page.getByRole("button", { name: "见面前" }).click();
      await page.locator(".contact").filter({ hasText: "李姐" }).click();
      assert.match(await page.locator("#brief").innerText(), /第一版/);
      assert(await page.evaluate(() => window.dpRecallBusy()));
      await page.locator("#brief .primary").click();
      const picks = page.locator(".brief-picks");
      assert(await picks.evaluate(e => e.scrollWidth <= e.clientWidth + 1));
      assert(!(await picks.innerText()).includes("合同款分两期付"));
      const count = await picks.locator("input").count();
      assert(count >= 2);
      await picks.locator("input").first().uncheck();
      const another = page.waitForEvent("download");
      await page.locator(".brief-save button").click();
      const note = join(dir, "brief-" + width + ".html");
      await (await another).saveAs(note);
      const subset = readFileSync(note, "utf8");
      assert.equal((subset.match(/<article>/g) || []).length, count - 1);
      assert(!subset.includes("合同款分两期付") && !subset.includes("<script"));
      await page.keyboard.press("Escape");
      await page.locator("[data-view=find]").click();
      await page.locator("#q").fill("合同款");
      await page.locator("#results [data-revisit]").first().click();
      await page.locator("[data-phase=after]").click();
      await page.locator(".decision-search input").fill("分两期");
      await page.locator(".candidate .add-link").first().click();
      await page.reload();
      await page.locator("#revisit-shelf button").click();
      await page.locator("#inside .lead-link").click();
      await page.locator(".decision-tools .primary").click();
      assert.equal(await page.locator(".revisit-picked article").count(), 2);
      const decision = page.waitForEvent("download");
      await page.locator(".brief-save button").click();
      const file = join(dir, "decision-" + width + ".html");
      await (await decision).saveAs(file);
      const reviewed = readFileSync(file, "utf8");
      assert(reviewed.includes("当时的决定") && reviewed.includes("后来的记录"));
      assert(!reviewed.includes("退款") && !reviewed.includes("<script"));
      // Older companion versions cannot use browser download links. Keep a text fallback.
      await page.keyboard.press("Escape");
      await page.locator("[data-view=clips]").click();
      await page.evaluate(() => { window.DPApp = {}; });
      await page.locator("#handout").click();
      const fallback = await page.locator("#inside textarea").inputValue();
      assert(fallback.includes("合同款分两期付") && !fallback.includes("退款"));
      assert(await page.evaluate(() => window.dpRecallBack()));
      assert(!await page.locator("#detail").isVisible());
      // Restoring a code is an explicit, idempotent merge. It carries no text.
      await page.locator("#transfer").click();
      await page.locator("#show-code").click();
      const code = await page.locator("#inside textarea").inputValue();
      assert.equal(JSON.parse(code)[1], "demo-story");
      assert(!/[\u4e00-\u9fff]|\.html|[/@]/.test(code));
      await page.locator("#check-code").click();
      assert.match(await page.locator(".transfer .desc").textContent(), /已有 2 个/);
      assert.equal(await page.locator("#merge-code").count(), 0);
      await page.locator("#inside textarea").fill(code.slice(0, -1));
      await page.locator("#check-code").click();
      assert.match(await page.locator(".transfer .desc").textContent(), /无法识别/);
      await page.keyboard.press("Escape");
      // A temporarily shorter archive must not erase bookmarks from a different day.
      await page.evaluate(() => {
        const data = JSON.parse(document.getElementById("recall-data").textContent);
        const key = "dp-clips-v1-" + data.scope, links = "dp-revisit-v1-" + data.scope;
        const ids = JSON.parse(localStorage.getItem(key)), pairs = JSON.parse(localStorage.getItem(links));
        const missing = "a".repeat(24);
        ids.push(missing);
        pairs[0][1].push(missing);
        localStorage.setItem(key, JSON.stringify(ids));
        localStorage.setItem(links, JSON.stringify(pairs));
      });
      await page.reload();
      await page.locator("[data-view=clips]").click();
      assert.match(await page.locator("#saved-not-here").innerText(), /2 个标记/);
      await page.locator("#saved .clip").first().click();
      await page.locator("[data-view=find]").click();
      await page.locator("#revisit-shelf button").click();
      await page.locator("#inside .lead-link").click();
      page.once("dialog", d => d.accept());
      await page.locator(".decision-tools button").last().click();
      const left = await page.evaluate(() => {
        const s = JSON.parse(document.getElementById("recall-data").textContent).scope;
        return [JSON.parse(localStorage.getItem("dp-clips-v1-" + s)), JSON.parse(localStorage.getItem("dp-revisit-v1-" + s))];
      });
      assert.deepEqual(left[0], ["a".repeat(24)]);
      assert.deepEqual(left[1][0][1], ["a".repeat(24)]);
      await page.goto(pathToFileURL(saved).href);
      assert.equal(await page.evaluate(() => document.characterSet), "UTF-8");
      assert.match(await page.locator("article p").innerText(), /合同款分两期付/);
      assert.deepEqual(errors, []);
      await page.close();
      console.log("OK", width);
    }
  } finally {
    if (browser) await browser.close();
    rmSync(dir, { recursive: true, force: true });
  }
}
run().catch(e => { console.error(e); process.exitCode = 1; });
