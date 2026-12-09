// Real browser regression for the opt-in Zstandard dictionary profile.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [url, fixturesDir, resultsDir] = process.argv.slice(2);
if (!url || !fixturesDir || !resultsDir) {
  throw new Error("Usage: node web_dictionary.mjs <loopback URL> <fixtures dir> <new results dir>");
}
const address = new URL(url);
assert.equal(address.protocol, "http:");
assert.equal(address.hostname, "127.0.0.1");
assert.equal(address.href, `${address.origin}/`);
const output = resolve(resultsDir);
const vector = "dictionary-0.1.aiarc";
const damaged = "damaged-dictionary.aiarc";
const basic = "basic-0.1.aiarc";
const originalHashes = {
  "windows.aiarc": "a6dedaa18fb4648689f473c8a188394a483c1284b6dfa10bd5b9918366b3bfcf",
  [vector]: "4d92a5cbb68d99a853617655f5345a8d622d32f49eb5465b9591989776058edc",
  [basic]: "1f08a350f309c9c933e2a3372549b81f524028ce6300a0ce7616c27971580caf",
};
for (const [name, expected] of Object.entries(originalHashes)) {
  assert.equal(createHash("sha256").update(await readFile(resolve(fixturesDir, name))).digest("hex"), expected, name);
}

const modulePath = process.env.PLAYWRIGHT_MODULE;
const { chromium } = await import(modulePath ? pathToFileURL(resolve(modulePath)) : "playwright");
const allowedAssets = new Set([
  "/", "/app.js", "/style.css", "/reader-worker.js", "/pkg/aiarc_web.js", "/pkg/aiarc_web_bg.wasm",
]);
const desktop = { width: 1360, height: 920 };
const mobile = { width: 390, height: 844 };
const requests = [];
const errors = [];
const passed = [];
const samples = {};

await mkdir(output);
const browser = await chromium.launch({ executablePath: process.env.WEB_READER_BROWSER });
try {
  const context = await browser.newContext({ viewport: desktop, serviceWorkers: "block" });
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  context.on("request", request => {
    requests.push({ method: request.method(), url: request.url() });
  });
  function allowed(method, url) {
    const target = new URL(url);
    return method === "GET" && target.origin === address.origin &&
      allowedAssets.has(target.pathname) && target.search === "";
  }
  await context.route("**/*", route => {
    const request = route.request();
    return allowed(request.method(), request.url()) ? route.continue() : route.abort();
  });
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (["error", "warning"].includes(message.type())) errors.push(message.text());
  });
  const picker = page.locator("#archive-file");
  const result = page.locator("#range-result");
  const status = page.locator("#status");
  const rows = page.locator("#entries tr");
  const dictionaryLabel = "RAW / Zstd / 辞書付きZstdチャンク";
  const standardLabel = "RAW / Zstdチャンク";
  const repeated = (number, count) => Buffer.from(`def transform_${number}(value):\n    return value + ${number}\n`.repeat(count));
  const dictA = repeated(4, 5);
  const dictB = repeated(6, 7);

  async function io() {
    const selector = name => page.locator(`#io-${name}`).getAttribute("data-value");
    const values = await Promise.all([selector("reads"), selector("bytes"), selector("data-bytes")]);
    assert.ok(values.every(value => value !== null && /^\d+$/.test(value)), JSON.stringify(values));
    const [reads, bytes, dataBytes] = values.map(Number);
    assert.ok(dataBytes <= bytes);
    return { reads, bytes, dataBytes };
  }

  async function open(name, paths) {
    await picker.setInputFiles(resolve(fixturesDir, name));
    await page.getByRole("heading", { name, exact: true }).waitFor();
    await page.getByText("アーカイブを開きました。", { exact: true }).waitFor();
    assert.deepEqual(await rows.locator(".entry-path").allTextContents(), paths);
    const counts = await io();
    assert.ok(counts.bytes > 0);
    assert.equal(counts.dataBytes, 0);
    return counts;
  }

  function overview(label) {
    return page.getByText(label, { exact: true }).locator("xpath=following-sibling::dd");
  }

  async function requestRange(path, offset, length) {
    await page.getByRole("button", { name: path, exact: true }).click();
    await page.locator("#range-offset").fill(String(offset));
    await page.locator("#range-length").fill(String(length));
    await page.locator("#read-range").click();
  }

  async function readRange(path, offset, expected) {
    await requestRange(path, offset, expected.length);
    await page.getByText("指定した範囲を読み込みました。", { exact: true }).waitFor();
    await result.waitFor({ state: "visible" });
    assert.equal(await page.locator("#range-size").getAttribute("data-bytes"), String(expected.length));
    const hex = (await page.locator("#range-hex").textContent()).replace(/\s/g, "");
    assert.equal(hex, expected.toString("hex"), path);
    return io();
  }

  async function verify(full) {
    const selector = full ? "#verify-full" : "#verify-structure";
    await page.locator(selector).click();
    await page.getByText(full ? "全件検証に成功しました。" : "開くときに構造を検証しました。", { exact: true }).waitFor();
  }

  await page.goto(address.href);
  assert.equal(page.url(), address.href);
  assert.equal(await page.title(), "Intelligent Archive Web Reader");
  await page.getByRole("heading", { name: "Intelligent Archive Web Reader", exact: true }).waitFor();
  await picker.waitFor({ state: "visible" });
  assert.equal(await page.locator("nextjs-portal, vite-error-overlay, #webpack-dev-server-client-overlay").count(), 0);
  passed.push("ローカルのWeb Readerとファイル選択欄が表示された");

  const fixedPaths = ["dict-a.py", "dict-b.py", "plain.txt", "raw.bin"];
  const windowsPaths = [
    ...fixedPaths,
    ...Array.from({ length: 20 }, (_, index) => `m${String(index).padStart(2, "0")}.bin`),
    "z-duplicate.py",
  ].sort();
  samples.windows_open = await open("windows.aiarc", windowsPaths);
  assert.equal(await overview(dictionaryLabel).textContent(), "21 / 1 / 2");
  samples.windows_partial = await readRange("dict-b.py", 7, dictB.subarray(7, 36));
  assert.equal(await page.locator("#range-text").textContent(), dictB.subarray(7, 36).toString("utf8"));
  await page.screenshot({ path: resolve(output, "dictionary-desktop.png") });
  await verify(true);
  passed.push("Windows実機作成のアーカイブで25項目・原本範囲・完全検証が一致");

  samples.vector_open = await open(vector, fixedPaths);
  assert.equal(await overview(dictionaryLabel).textContent(), "1 / 1 / 2");
  // Separate real Worker to measure listing without counting the initial open.
  const listIo = await page.evaluate(async () => {
    const worker = new Worker("./reader-worker.js", { type: "module" });
    const file = document.querySelector("#archive-file").files[0];
    function invoke(operation) {
      return new Promise((accept, reject) => {
        const timer = setTimeout(() => reject(new Error("Worker response timed out")), 15000);
        worker.onmessage = ({ data }) => {
          clearTimeout(timer);
          if (data.id !== operation.id || !data.ok) reject(new Error(data.error || "Unexpected Worker reply"));
          else accept(data.io);
        };
        worker.onerror = (error) => {
          clearTimeout(timer);
          reject(new Error(error.message));
        };
        worker.postMessage(operation);
      });
    }
    try {
      await invoke({ id: 0, method: "open", file });
      return await invoke({ id: 1, method: "list", limit: 4 });
    } finally {
      worker.terminate();
    }
  });
  assert.deepEqual(listIo, { reads: 0, bytes: 0, dataBytes: 0 });
  samples.vector_list = listIo;
  samples.vector_first_range = await readRange("dict-a.py", 2, dictA.subarray(2, 18));
  assert.deepEqual(samples.vector_first_range, { reads: 2, bytes: 4125, dataBytes: 29 });
  samples.vector_second_range = await readRange("dict-b.py", 7, dictB.subarray(7, 36));
  assert.deepEqual(samples.vector_second_range, { reads: 1, bytes: 29, dataBytes: 29 });
  await verify(true);
  passed.push("固定ベクトルの一覧は追加0 B、辞書は初回4,096 Bだけ取得して再利用");

  await open(damaged, fixedPaths);
  await verify(false);
  await readRange("raw.bin", 0, Buffer.from("002149f1b563", "hex"));
  await requestRange("dict-a.py", 0, 16);
  const digestError = page.locator("#status[data-state=error]").filter({ hasText: /dictionary digest mismatch/i });
  await digestError.waitFor();
  await result.waitFor({ state: "hidden" });
  assert.equal(await page.locator("#io-operation").textContent(), "失敗した操作の読み込み");
  samples.vector_damaged_range = await io();
  assert.deepEqual(samples.vector_damaged_range, { reads: 2, bytes: 4125, dataBytes: 29 });
  await status.scrollIntoViewIfNeeded();
  await page.screenshot({ path: resolve(output, "dictionary-damaged.png") });
  await page.locator("#verify-full").click();
  await digestError.waitFor();
  await readRange("raw.bin", 0, Buffer.from("002149f1b563", "hex"));
  passed.push("辞書が壊れても構造検証と独立したRaw読み取りは成功し、辞書依存の読み取りと完全検証は失敗");

  await open(basic, ["docs", "docs/a.txt"]);
  assert.equal(await overview(standardLabel).textContent(), "1 / 0");
  assert.equal(await overview(dictionaryLabel).count(), 0);
  await readRange("docs/a.txt", 0, Buffer.from("hello\n"));
  await verify(true);
  passed.push("エラー後に旧Basicを開き直して既存表示・原本・完全検証を確認");

  await page.setViewportSize(mobile);
  await open("windows.aiarc", windowsPaths);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), mobile.width);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: resolve(output, "dictionary-mobile.png") });
  passed.push("390 px幅で横方向にはみ出さず一覧を表示");

  assert.deepEqual(errors, []);
  assert.ok(requests.some(request => new URL(request.url).pathname === "/pkg/aiarc_web_bg.wasm"));
  assert.ok(requests.every(request => allowed(request.method, request.url)), JSON.stringify(requests));
  passed.push("ブラウザの警告・例外は0件、通信はローカルの静的資産を取得するGETだけ");

  const report = { engine: "chromium", version: browser.version(), url: address.href, desktop, mobile,
    passed, io: samples, fixture_sha256: originalHashes, requests, console: errors };
  await writeFile(resolve(output, "browser.json"), JSON.stringify(report, null, 2) + "\n", { flag: "wx" });
  console.log(`${passed.length} checks passed in Chromium ${browser.version()}`);
} finally {
  await browser.close();
}
