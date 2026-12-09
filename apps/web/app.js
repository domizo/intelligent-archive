const pageSize = 50;
const rangeLimit = 1 << 20;
const displayLimit = 256;
const timeout = 90_000;
const format = new Intl.NumberFormat("ja");
const ui = Object.fromEntries(
  Array.from(document.querySelectorAll("[id]"), (element) => [element.id, element]),
);

let archive = null;
let page = null;
let cursors = [null];
let selected = null;
let busy = false;

function status(message, state = "ready") {
  ui.status.textContent = message;
  ui.status.dataset.state = state;
}

function visiblePath(path) {
  return path.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, (character) =>
    String.raw`\u{${character.codePointAt(0).toString(16)}}`,
  );
}

function updateControls() {
  const available = Boolean(archive && page && !busy);
  ui["verify-structure"].disabled = !available;
  ui["verify-full"].disabled = !available;
  ui["previous-page"].disabled = !available || cursors.length <= 1;
  ui["next-page"].disabled = !available || !page?.next_cursor;
  for (const button of ui.entries.querySelectorAll("button")) {
    button.disabled = !available;
  }
  const readable = available && selected !== null;
  for (const id of ["range-offset", "range-length", "read-range"]) {
    ui[id].disabled = !readable;
  }
}

function newArchive() {
  const worker = new Worker(new URL("./reader-worker.js", import.meta.url), { type: "module" });
  let pending = null;
  let id = 0;
  function fail(error) {
    if (pending) {
      clearTimeout(pending.timer);
      pending.reject(error);
      pending = null;
    }
  }
  worker.addEventListener("message", ({ data }) => {
    if (!pending || data?.id !== pending.id) return;
    if (data.fatal) {
      loseArchive(data.error);
      return;
    }
    clearTimeout(pending.timer);
    if (data.ok) pending.resolve(data);
    else pending.reject(Object.assign(new Error(data.error), { io: data.io }));
    pending = null;
  });
  function dispose() {
    worker.terminate();
    fail(new Error("読み込みを終了しました。"));
  }
  const client = {
    dispose,
    request(method, options) {
      return new Promise((resolve, reject) => {
        const requestId = ++id;
        const timer = setTimeout(() => {
          loseArchive("処理が時間内に完了しませんでした。アーカイブをもう一度開いてください。");
        }, timeout);
        pending = { id: requestId, timer, resolve, reject };
        try {
          worker.postMessage({ id: requestId, method, ...options });
        } catch (error) {
          fail(error);
        }
      });
    },
  };
  function loseArchive(message) {
    if (client !== archive) return;
    resetArchive();
    status(message, "error");
  }
  worker.addEventListener("error", (event) => {
    event.preventDefault();
    loseArchive("WebAssemblyの読み込みまたは実行に失敗しました。");
  });
  worker.addEventListener("messageerror", () => {
    loseArchive("読み取り処理からの応答を取得できませんでした。");
  });
  return client;
}

function resetArchive(clearFile = true) {
  archive?.dispose();
  archive = null;
  page = null;
  cursors = [null];
  selected = null;
  busy = false;
  if (clearFile) ui["archive-file"].value = "";
  ui["archive-content"].hidden = true;
  ui.entries.replaceChildren();
  ui["range-result"].hidden = true;
  updateControls();
}

function displayOverview(inspection) {
  const chunkCounts = [inspection.raw_chunks, inspection.zstd_chunks];
  const dictionaryChunks = inspection.zstd_dictionary_chunks;
  let chunkLabel = "RAW / Zstdチャンク";
  if (dictionaryChunks !== undefined) {
    chunkLabel = "RAW / Zstd / 辞書付きZstdチャンク";
    chunkCounts.push(dictionaryChunks);
  }
  const properties = [
    ["プロファイル", inspection.profile],
    ["形式バージョン", inspection.format_version],
    ["項目数", format.format(inspection.entry_count)],
    ["アーカイブのサイズ", `${format.format(inspection.archive_size)} B`],
    ["原本の合計", `${format.format(inspection.logical_size)} B`],
    [chunkLabel, chunkCounts.map((count) => format.format(count)).join(" / ")],
  ];
  ui.overview.replaceChildren(...properties.map(([label, value]) => {
    const group = document.createElement("div");
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    term.textContent = label;
    detail.textContent = value;
    group.append(term, detail);
    return group;
  }));
}

function selectEntry(entry) {
  selected = entry;
  ui["selected-path"].textContent = entry ? visiblePath(entry.path) : "一覧からファイルを選んでください。";
  ui["range-offset"].value = "0";
  ui["range-length"].value = String(entry ? Math.min(entry.size, displayLimit) : 0);
  ui["range-result"].hidden = true;
  for (const button of ui.entries.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.path === entry?.path));
  }
  updateControls();
}

function displayPage(value, position) {
  page = value;
  cursors = position;
  ui.entries.replaceChildren(...value.entries.map((entry) => {
    const row = document.createElement("tr");
    const label = document.createElement(entry.kind === "directory" ? "span" : "button");
    label.className = "entry-path";
    label.textContent = visiblePath(entry.path);
    if (entry.kind === "file") {
      label.type = "button";
      label.dataset.path = entry.path;
      label.addEventListener("click", () => selectEntry(entry));
    }
    row.insertCell().append(label);
    row.insertCell().textContent = entry.kind === "directory" ? "—" : format.format(entry.size);
    return row;
  }));
  ui["page-info"].textContent = `ページ ${cursors.length}・${value.entries.length} 件`;
  selectEntry(null);
}

function displayIo(operation, { reads, bytes, dataBytes }) {
  ui["io-operation"].textContent = operation;
  for (const [id, value] of [
    ["io-reads", reads],
    ["io-bytes", bytes],
    ["io-data-bytes", dataBytes],
  ]) {
    ui[id].textContent = format.format(value);
    ui[id].dataset.value = String(value);
  }
}

async function run(message, action) {
  if (busy || !archive) return;
  const client = archive;
  busy = true;
  status(message, "busy");
  updateControls();
  try {
    await action(client);
  } catch (error) {
    if (archive === client) {
      if (error.io) displayIo("失敗した操作の読み込み", error.io);
      status(error.message, "error");
    }
  } finally {
    if (archive === client) {
      busy = false;
      updateControls();
    }
  }
}

ui["archive-file"].addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  resetArchive(false);
  try {
    archive = newArchive();
  } catch (error) {
    status(error.message, "error");
    return;
  }
  await run("アーカイブを開いています。", async (client) => {
    try {
      const opened = await client.request("open", { file });
      const firstPage = await client.request("list", { limit: pageSize });
      if (archive !== client) return;
      ui["archive-name"].textContent = visiblePath(file.name);
      displayOverview(opened.value);
      displayPage(firstPage.value, [null]);
      displayIo("アーカイブを開く", opened.io);
      ui["archive-content"].hidden = false;
      status("アーカイブを開きました。");
    } catch (error) {
      if (archive !== client) return;
      resetArchive();
      status(error.message, "error");
    }
  });
});

function loadPage(position) {
  return run("一覧を読み込んでいます。", async (client) => {
    const after = position[position.length - 1];
    const { value, io } = await client.request("list", { limit: pageSize, after });
    if (archive !== client) return;
    displayPage(value, position);
    displayIo("一覧を表示", io);
    status("一覧を表示しました。");
  });
}
ui["previous-page"].addEventListener("click", () => loadPage(cursors.slice(0, -1)));
ui["next-page"].addEventListener("click", () => loadPage([...cursors, page.next_cursor]));

ui["range-form"].addEventListener("submit", (event) => {
  event.preventDefault();
  if (!selected || busy) return;
  ui["range-result"].hidden = true;
  const offset = ui["range-offset"].valueAsNumber;
  const length = ui["range-length"].valueAsNumber;
  if (!Number.isSafeInteger(offset) || !Number.isSafeInteger(length) ||
      offset < 0 || length < 0 || length > rangeLimit) {
    status("開始位置と長さは0以上の整数で指定してください。長さの上限は1 MiBです。", "error");
    return;
  }
  run("指定した範囲を読み込んでいます。", async (client) => {
    const { value, io } = await client.request("read_range", { path: selected.path, offset, length });
    if (archive !== client) return;
    const preview = value.subarray(0, displayLimit);
    ui["range-text"].textContent = new TextDecoder().decode(preview);
    ui["range-hex"].textContent = Array.from(preview, (byte) => byte.toString(16).padStart(2, "0")).join(" ");
    const count = `${format.format(value.length)} B`;
    ui["range-size"].textContent = value.length > displayLimit ? `${count}を取得（先頭${displayLimit} Bを表示）` : `${count}を取得`;
    ui["range-size"].dataset.bytes = String(value.length);
    displayIo("原本の部分読み込み", io);
    ui["range-result"].hidden = false;
    status("指定した範囲を読み込みました。");
  });
});

function verify(full) {
  const operation = full ? "全件を検証" : "開いたときの構造検証結果を確認";
  return run("整合性を検証しています。", async (client) => {
    const { value, io } = await client.request("verify", { full });
    if (archive !== client) return;
    displayIo(operation, io);
    status(value === "full" ? "全件検証に成功しました。" : "開くときに構造を検証しました。");
  });
}
ui["verify-structure"].addEventListener("click", () => verify(false));
ui["verify-full"].addEventListener("click", () => verify(true));
updateControls();
