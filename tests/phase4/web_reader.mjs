// Browser integration check. Playwright is needed only to drive the test.
import assert from "node:assert/strict";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [url, fixturesDir, resultsDir, sparsePath] = process.argv.slice(2);
if (!url || !fixturesDir || !resultsDir) {
  throw new Error("Usage: node web_reader.mjs <loopback URL> <fixtures dir> <new results dir> [sparse fixture]");
}
const origin = new URL(url);
assert.equal(origin.protocol, "http:");
assert.equal(origin.hostname, "127.0.0.1");
const modulePath = process.env.PLAYWRIGHT_MODULE;
const { chromium, firefox, webkit } = await import(modulePath ? pathToFileURL(resolve(modulePath)) : "playwright");
const engine = process.env.WEB_READER_ENGINE || "chromium";
const executablePath = process.env.WEB_READER_BROWSER;
const browser = await { chromium, firefox, webkit }[engine].launch({ executablePath });
const output = resolve(resultsDir);
const ref = JSON.parse(await readFile(resolve(fixturesDir, "reference.json"), "utf8"));
const checks = [];
const samples = {};
const errors = [];
const requests = [];
const page = await browser.newPage({ viewport: { width: 1360, height: 920 } });
page.setDefaultTimeout(15000);
page.on("pageerror", error => errors.push(error.message));
page.on("console", msg => {
  if (["error", "warning"].includes(msg.type())) errors.push(msg.text());
});
page.on("request", req => requests.push({ method: req.method(), url: req.url() }));
const picker = page.locator("#archive-file");
const workerPicker = page.locator("#worker-fixture");

async function workerCall(operations) {
  return await page.evaluate(async (operations) => {
    const selected = document.querySelector("#worker-fixture").files[0];
    if (!selected) throw new Error("Browser did not receive the local fixture");
    const worker = new Worker("./reader-worker.js", { type: "module" });
    try {
      const steps = [];
      for (const [id, operation] of operations.entries()) {
        const start = performance.now();
        const result = await new Promise((accept, reject) => {
          const timeout = setTimeout(() => reject(new Error("Worker response timed out")), 35000);
          worker.onmessage = ({ data }) => {
            if (data.id === id) {
              clearTimeout(timeout);
              accept(data);
            }
          };
          worker.onerror = (event) => {
            clearTimeout(timeout);
            reject(new Error(event.message || "Worker error"));
          };
          worker.postMessage({ id, ...operation, ...(operation.method === "open" ? { file: selected } : {}) });
        });
        if (result.value instanceof Uint8Array) {
          result.hex = Array.from(result.value, b => b.toString(16).padStart(2, "0")).join("");
          delete result.value;
        }
        steps.push({ ...result, ms: performance.now() - start });
      }
      return steps;
    } finally {
      worker.terminate();
    }
  }, operations);
}

function ok(result) {
  assert.equal(result.ok, true, result.error);
  assert.ok(Number.isSafeInteger(result.io.bytes));
  assert.ok(Number.isSafeInteger(result.io.reads));
  assert.ok(Number.isSafeInteger(result.io.dataBytes));
  assert.ok(result.io.dataBytes <= result.io.bytes);
  return result.value;
}

function record(label, result) {
  samples[label] = { ...result.io, ms: Math.round(result.ms * 100) / 100 };
}

const op = (method, values = {}) => ({ method, ...values });
const select = async name => workerPicker.setInputFiles(resolve(fixturesDir, name));
const verified = result => {
  const value = ok(result);
  return typeof value === "string" ? value : value.verified;
};

try {
  await mkdir(output, { recursive: true });
  await page.goto(url);
  assert.match(await page.title(), /Intelligent Archive/);
  assert.equal(new URL(page.url()).origin, origin.origin);
  await picker.waitFor({ state: "visible" });
  await picker.setInputFiles(resolve(fixturesDir, "mixed.aiarc"));
  await page.getByRole("button", { name: "raw.bin", exact: true }).click();
  await page.locator("#range-offset").fill(String(ref.ranges[0].offset));
  await page.locator("#range-length").fill("16");
  await page.locator("#read-range").click();
  await page.waitForFunction((hex) => document.querySelector("#range-hex").textContent.toLowerCase()
    .replace(/\s/g, "").includes(hex), ref.ranges[0].hex.slice(0, 32));
  checks.push("見える一覧からファイルを選び16 Bを部分読み込み");
  await page.getByRole("button", { name: "日本語.txt", exact: true }).click();
  await page.locator("#range-length").fill("40");
  await page.locator("#read-range").click();
  await page.getByText("40 Bを取得", { exact: true }).waitFor();
  const excerpt = page.locator("#range-text");
  assert.match(await excerpt.textContent(), /^スケッチノート <b>plain text<\/b>/);
  assert.equal(await excerpt.locator("b").count(), 0);
  await page.screenshot({ path: resolve(output, "reader-desktop.png") });
  await page.locator("#verify-structure").click();
  await page.getByText("開くときに構造を検証しました。", { exact: true }).waitFor();
  await page.locator("#verify-full").click();
  await page.getByText("全件検証に成功しました。", { exact: true }).waitFor();
  checks.push("画面から構造検証と全件検証を実行");

  // Give the direct worker checks their own real browser File selection.
  await page.evaluate(() => {
    const input = document.createElement("input");
    input.type = "file";
    input.id = "worker-fixture";
    input.hidden = true;
    document.body.append(input);
  });
  await select("mixed.aiarc");

  const [open, first, second, raw, repeated, text, empty, structure, full, beyond, oversize] = await workerCall([
    op("open"),
    op("list", { limit: 2 }),
    op("list", { limit: 2, after: ref.pages[0].next_cursor }),
    op("read_range", ref.ranges[0]),
    op("read_range", ref.ranges[0]),
    op("read_range", ref.ranges[1]),
    op("read_range", ref.ranges[2]),
    op("verify"),
    op("verify", { full: true }),
    op("read_range", { path: "empty.txt", offset: 0, length: 1 }),
    op("read_range", { path: "raw.bin", offset: 0, length: (1 << 20) + 1 }),
  ]);
  const metadata = ok(open);
  for (const key of ["archive_size", "entry_count", "zstd_chunks", "raw_chunks", "profile"]) {
    assert.equal(metadata[key], ref.overview[key]);
  }
  assert.equal(open.io.dataBytes, 0);
  assert.ok(open.io.bytes > 0 && open.io.bytes < metadata.archive_size / 100);
  record("open", open);
  checks.push("既存CLIと概要が一致し、開くときにDATAを読まない");
  for (const [i, result] of [first, second].entries()) {
    assert.deepEqual(ok(result), ref.pages[i]);
    assert.equal(result.io.bytes, 0);
  }
  checks.push("2ページの一覧とカーソルがCLIと一致し、追加の読み込みは0 B");
  for (const [i, result] of [raw, text, empty].entries()) {
    ok(result);
    assert.equal(result.hex, ref.ranges[i].hex);
  }
  assert.ok(raw.io.dataBytes > 0 && raw.io.dataBytes < metadata.archive_size / 4);
  assert.ok(text.io.dataBytes > 0 && text.io.dataBytes < 65536);
  assert.equal(empty.io.bytes, 0);
  record("raw_range", raw);
  record("zstd_range", text);
  checks.push("RAWとZstandardの範囲・空ファイルが原本と一致");
  ok(repeated);
  assert.equal(repeated.hex, raw.hex);
  assert.equal(repeated.io.bytes, 0);
  checks.push("同じ範囲の再取得で追加I/O 0 B");
  assert.equal(verified(structure), "structure");
  assert.equal(structure.io.dataBytes, 0);
  assert.equal(verified(full), "full");
  assert.ok(full.io.dataBytes > 0);
  record("verify_full", full);
  checks.push("構造検証と原本を読む完全検証が成功");
  assert.equal(beyond.ok, false);
  assert.equal(oversize.ok, false);
  assert.equal(beyond.io.bytes, 0);
  assert.equal(oversize.io.bytes, 0);
  checks.push("範囲外と読み出し上限超過を拒否");

  await select("damaged-data.aiarc");
  const damaged = await workerCall([op("open"), op("verify"), op("verify", { full: true })]);
  ok(damaged[0]);
  assert.equal(verified(damaged[1]), "structure");
  assert.equal(damaged[2].ok, false);
  checks.push("構造が正しくても、完全検証で破損したDATAを拒否");
  await select("invalid.aiarc");
  const [invalid] = await workerCall([op("open")]);
  assert.equal(invalid.ok, false);
  checks.push("不正ヘッダーを拒否");
  await select("preview-1.aiarc");
  const [preview, previewBytes, previewCheck] = await workerCall([
    op("open"), op("read_range", { path: "docs/a.txt", offset: 0, length: 6 }), op("verify", { full: true }),
  ]);
  assert.equal(ok(preview).profile, ref.preview.profile);
  ok(previewBytes);
  assert.equal(previewBytes.hex, "68656c6c6f0a");
  assert.equal(verified(previewCheck), "full");
  checks.push("Preview固定ベクトルの原本と完全検証が成功");

  if (sparsePath) {
    await workerPicker.setInputFiles(resolve(sparsePath));
    const [large, tail, deniedFull] = await workerCall([
      op("open"), op("read_range", { path: "sparse-8GiB.bin", offset: 6 * 2**30 + 31, length: 16 }),
      op("verify", { full: true }),
    ]);
    assert.ok(ok(large).archive_size >= 8 * 2**30);
    assert.equal(large.io.dataBytes, 0);
    assert.ok(large.io.bytes < 2**20);
    ok(tail);
    assert.equal(tail.hex, "00".repeat(16));
    assert.ok(tail.io.dataBytes > 0 && tail.io.dataBytes <= 2**20);
    assert.equal(deniedFull.ok, false);
    assert.equal(deniedFull.io.bytes, 0);
    record("sparse_open", large);
    record("sparse_range", tail);
    checks.push("8 GiBの疎アーカイブの6 GiB以降を部分読み込み、上限を超す全件検証は0 Bで拒否");
  }

  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  await picker.setInputFiles(resolve(fixturesDir, "mixed.aiarc"));
  await page.getByRole("button", { name: "raw.bin", exact: true }).waitFor();
  await page.screenshot({ path: resolve(output, "reader-mobile.png") });
  assert.deepEqual(errors, []);
  assert.ok(requests.length > 0);
  const assets = new Set(["/", "/app.js", "/style.css", "/reader-worker.js", "/pkg/aiarc_web.js", "/pkg/aiarc_web_bg.wasm"]);
  assert.ok(requests.every(request => {
    const address = new URL(request.url);
    return request.method === "GET" && address.origin === origin.origin && assets.has(address.pathname) && !address.search;
  }), JSON.stringify(requests));
  checks.push("390 px幅の表示とコンソール、通信先を確認");
  const report = { engine, version: browser.version(), passed: checks, io: samples, requests, console: errors };
  const json = JSON.stringify(report, null, 2) + "\n";
  await writeFile(resolve(output, "browser.json"), json);
  process.stdout.write(json);
} finally {
  await browser.close();
}
