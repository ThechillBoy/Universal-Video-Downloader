// Optional end-to-end test. Run from the repo root with the Python environment active.
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { chromium } = require("playwright-core");

async function main() {
  const fixture = spawn("python", ["-u", "-c", [
    "import sys",
    "sys.path.insert(0, 'tests')",
    "from test_server import fixture_app",
    "with fixture_app() as app:",
    "    print(app)",
    "    input()"
  ].join("\n")], { stdio: ["pipe", "pipe", "inherit"] });
  let browser;
  try {
    const [address] = await once(fixture.stdout, "data");
    browser = await chromium.launch({ channel: "chrome" });
    const page = await browser.newPage({ acceptDownloads: true });
    const posts = [];
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("request", request => {
      if (request.method() === "POST") posts.push([new URL(request.url()).pathname, request.postDataJSON()]);
    });
    await page.goto(address.toString().trim());
    page.setDefaultTimeout(15000);
    const input = page.locator("#url-input");
    const url = "https://youtu.be/LocalSample";
    const paste = text => input.evaluate((field, value) => {
      const clipboardData = new DataTransfer();
      clipboardData.setData("text/plain", value);
      field.dispatchEvent(new ClipboardEvent("paste", { clipboardData, cancelable: true }));
    }, text);
    async function expectFile(action, extension) {
      const [file] = await Promise.all([page.waitForEvent("download"), action()]);
      assert.equal(await file.failure(), null);
      assert(file.suggestedFilename().endsWith("." + extension));
    }

    await expectFile(() => paste(url), "mp4");
    assert.deepEqual(posts, [["/api/download", { url, format: "mp4", quality: "1080" }]]);
    await expectFile(() => page.click("#save-link"), "mp4");
    assert.equal(posts.length, 1);

    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
    await page.click("#reset-btn");
    await page.selectOption("#format", "webm");
    await page.evaluate(link => {
      navigator.clipboard.readText = async () => "Shared video " + link;
    }, url);
    await expectFile(() => page.click("#paste-btn"), "webm");
    assert.equal(posts.length, 2);

    await page.click("#reset-btn");
    await page.click("#auto");
    await paste(url);
    assert.equal(posts.length, 2);
    await page.click("#analyze-btn");
    await page.waitForSelector("#preview");
    assert((await page.textContent("#preview")).includes("Sample"));
    await page.selectOption("#format", "mp3");
    assert(await page.locator("#quality").isHidden());
    await expectFile(() => input.press("Enter"), "mp3");

    await input.fill("youtu.be/private");
    assert(await page.locator("#preview").isHidden());
    await page.click("#download-btn");
    await page.waitForSelector("#status.error");
    assert((await page.textContent("#status")).includes("private"));
    await page.click("#auto");
    await paste("invalid");
    assert((await page.textContent("#status")).includes("single"));
    assert.equal(posts.length, 5);
    assert.deepEqual(errors, []);
    console.log("Browser checks passed");
  } finally {
    if (browser) await browser.close();
    fixture.stdin.end("\n");
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
