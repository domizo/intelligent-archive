import init, { BrowserArchive } from "./pkg/aiarc_web.js";

let module;
let archive;
const emptyIo = {reads: 0, bytes: 0, dataBytes: 0};

function close() {
  archive?.free();
  archive = undefined;
}

function transferResult(id, value, io) {
  const transfer = value instanceof Uint8Array ? [value.buffer] : [];
  self.postMessage({id, ok: true, value, io}, transfer);
}

function optionalPath(text) {
  if (text == null || text === "") return undefined;
  if (typeof text !== "string" || text.length > 4096) {
    throw new Error("Invalid archive path");
  }
  return text;
}

function dispatch(request) {
  switch (request.method) {
    case "open":
      if (!(request.file instanceof Blob)) throw new Error("Choose a local archive file");
      close();
      archive = new BrowserArchive(request.file);
      return JSON.parse(archive.inspect());
    case "list": {
      const limit = request.limit ?? 50;
      if (!Number.isSafeInteger(limit) || limit < 1 || limit > 100) {
        throw new Error("List page size must be 1–100");
      }
      return JSON.parse(archive.list(optionalPath(request.prefix), optionalPath(request.after), limit));
    }
    case "read_range": {
      const {offset, length} = request;
      const path = optionalPath(request.path);
      if (!path || !Number.isSafeInteger(offset) || offset < 0 ||
          !Number.isSafeInteger(length) || length < 0 || length > 1024 * 1024) {
        throw new Error("Invalid file path or byte range (up to 1 MiB per read)");
      }
      return archive.read_range(path, BigInt(offset), BigInt(length));
    }
    case "verify":
      archive.verify(request.full === true);
      return request.full === true ? "full" : "structure";
    case "close":
      close();
      return null;
    default:
      throw new Error("Unsupported archive operation");
  }
}

self.addEventListener("message", async ({data: request}) => {
  if (!request || !Number.isSafeInteger(request.id)) return;
  const id = request.id;
  try {
    if (request.method === "open") await (module ??= init());
    if (!archive && request.method !== "open" && request.method !== "close") {
      throw new Error("There is no open archive");
    }
    const value = dispatch(request);
    const io = archive ? JSON.parse(archive.take_io()) : emptyIo;
    transferResult(id, value, io);
  } catch (error) {
    if (error instanceof WebAssembly.RuntimeError) {
      self.postMessage({id, ok: false, fatal: true, error: "The WebAssembly reader stopped unexpectedly"});
      self.close();
      return;
    }
    const io = archive ? JSON.parse(archive.take_io()) : emptyIo;
    self.postMessage({id, ok: false, error: error.message ?? String(error), io});
  }
});
