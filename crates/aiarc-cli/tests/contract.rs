#[cfg(feature = "intelligence")]
#[path = "../../../tests/support/private_index.rs"]
mod private_index;

use serde_json::Value;
use std::path::Path;
use std::process::{Command, Output};
fn run(args: &[&str]) -> Output {
    // Offline Windows validation runs the same suite beside a relocated release CLI.
    let executable =
        std::env::var_os("AIARC_TEST_CLI").unwrap_or_else(|| env!("CARGO_BIN_EXE_aiarc").into());
    Command::new(executable).args(args).output().unwrap()
}
fn path(p: &Path) -> &str {
    p.to_str().unwrap()
}
fn json(bytes: &[u8]) -> Value {
    serde_json::from_slice(bytes).unwrap()
}
fn failure(args: &[&str], code: i32) {
    let o = run(args);
    assert_eq!(o.status.code(), Some(code), "{:?}", o);
    assert!(o.stdout.is_empty());
    assert_eq!(json(&o.stderr)["error"]["code"], code);
}

#[cfg(feature = "remote")]
#[test]
fn remote_diagnostics_hide_signed_urls_and_preserve_existing_stats() {
    let url = "http://127.0.0.1/fixture.aiarc?signature=private-test-value";
    for args in [
        vec!["remote", url, "--json"],
        vec!["remote", "inspect", url, "--json"],
    ] {
        let result = run(&args);
        assert!(!result.status.success() && result.stdout.is_empty());
        assert!(json(&result.stderr)["error"]["message"].is_string());
        assert!(!String::from_utf8_lossy(&result.stderr).contains("private-test-value"));
    }
    let dir = tempfile::tempdir().unwrap();
    let output = dir.path().join("stats.json");
    std::fs::write(&output, b"keep").unwrap();
    failure(
        &["remote", "--stats", path(&output), "inspect", url, "--json"],
        7,
    );
    assert_eq!(std::fs::read(output).unwrap(), b"keep");
}
#[test]
fn json_pagination_binary_stream_and_exit_codes() {
    let tmp = tempfile::tempdir().unwrap();
    let work = tmp.path().canonicalize().unwrap();
    let input = work.join("input");
    std::fs::create_dir(&input).unwrap();
    std::fs::create_dir(input.join("assets")).unwrap();
    for name in ["assets/a", "assets/b", "assets2", "name\u{202e}ext"] {
        std::fs::write(input.join(name), [0, 255, 4]).unwrap();
    }
    let f = work.join("project.aiarc");
    let arc = path(&f);
    let o = run(&["pack", path(&input), "--output", arc, "--json"]);
    assert!(o.status.success(), "{:?}", o);
    assert_eq!(json(&o.stdout)["packed"], true);
    failure(&["pack", path(&input), "--output", arc, "--json"], 7);
    let o = run(&["list", arc, "--prefix", "assets/", "--limit", "2", "--json"]);
    let page = json(&o.stdout);
    assert_eq!(page["schema_version"], 1);
    assert_eq!(page["entries"].as_array().unwrap().len(), 2);
    assert_eq!(page["next_cursor"], "assets/a");
    let o = run(&[
        "list", arc, "--prefix", "assets", "--after", "assets/a", "--json",
    ]);
    assert_eq!(json(&o.stdout)["entries"][0]["path"], "assets/b");
    assert_eq!(json(&o.stdout)["next_cursor"], Value::Null);
    let o = run(&[
        "read", arc, "--path", "assets/a", "--offset", "1", "--length", "1",
    ]);
    assert!(o.status.success());
    assert_eq!(o.stdout, [255]);
    assert!(o.stderr.is_empty());
    assert_eq!(
        run(&["read", arc, "--path", "assets/a", "--offset", "0"])
            .status
            .code(),
        Some(2)
    );
    let o = run(&["list", arc]);
    let display = String::from_utf8(o.stdout).unwrap();
    assert!(display.contains(r"name\u{202e}ext"));
    assert!(!display.contains('\u{202e}'));
    let o = run(&["list", arc, "--prefix", "name\u{202e}ext", "--json"]);
    assert_eq!(json(&o.stdout)["entries"][0]["path"], "name\u{202e}ext");
    failure(&["list", arc, "--prefix", &"x".repeat(256), "--json"], 6);
    failure(&["list", arc, "--limit", "0", "--json"], 2);
    failure(&["verify", arc, "--structure", "--full", "--json"], 2);
    assert_eq!(
        json(&run(&["verify", arc, "--json"]).stdout)["verified"],
        "structure"
    );
    assert_eq!(
        json(&run(&["verify", arc, "--full", "--json"]).stdout)["verified"],
        "full"
    );
    let dst = work.join("out");
    assert!(
        run(&[
            "extract",
            arc,
            "--output",
            path(&dst),
            "--path",
            "assets/a",
            "--json"
        ])
        .status
        .success()
    );
    assert_eq!(std::fs::read(dst.join("assets/a")).unwrap(), [0, 255, 4]);
    assert!(!dst.join("assets/b").exists());
    failure(&["extract", arc, "--output", path(&dst), "--json"], 7);
    let bad = work.join("bad");
    failure(&["inspect", path(&bad), "--json"], 5);
    std::fs::write(&bad, b"short").unwrap();
    failure(&["inspect", path(&bad), "--json"], 3);
    let mut bytes = std::fs::read(&f).unwrap();
    bytes[10] = 2;
    std::fs::write(&bad, &bytes).unwrap();
    failure(&["inspect", path(&bad), "--json"], 3);
    bytes[10] = 3;
    std::fs::write(&bad, bytes).unwrap();
    failure(&["inspect", path(&bad), "--json"], 4);
}
#[test]
fn empty_archive_ratios_are_null() {
    let tmp = tempfile::tempdir().unwrap();
    let work = tmp.path().canonicalize().unwrap();
    let input = work.join("empty");
    std::fs::create_dir(&input).unwrap();
    let dst = work.join("zero.aiarc");
    assert!(
        run(&["pack", path(&input), "--output", path(&dst)])
            .status
            .success()
    );
    let o = run(&["inspect", path(&dst), "--json"]);
    assert!(o.status.success());
    let report = json(&o.stdout);
    assert_eq!(report["entry_count"], 0);
    for field in ["size_fraction", "compression_ratio", "saving"] {
        assert!(report[field].is_null());
    }
}

#[cfg(feature = "intelligence")]
#[test]
fn basic_direct_access_uses_unchanged_originals_and_explicit_sidecars() {
    let tmp = tempfile::tempdir().unwrap();
    let folder = tmp.path().canonicalize().unwrap();
    let arc = folder.join("existing basic.aiarc");
    let index = private_index::create(&folder).join("private.iaidx");
    let bytes = include_bytes!("../../../fixtures/basic-0.1.aiarc");
    std::fs::write(&arc, bytes).unwrap();
    let call = |args: &[&str]| {
        let output = run(args);
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        json(&output.stdout)
    };
    let a = path(&arc);
    let bootstrap = call(&["context", "bootstrap", a, "--json"]);
    assert_eq!(bootstrap["profile"], "basic");
    assert_eq!(bootstrap["capabilities"]["fulltext_search"], false);
    let hit = call(&[
        "search",
        a,
        "hello",
        "--mode",
        "literal",
        "--allow-scan",
        "--prefix",
        "docs",
        "--json",
    ]);
    let source = &hit["results"][0];
    assert_eq!(source["locator"]["start"], 0);
    assert_eq!(source["locator"]["end"], 5);
    let raw = run(&[
        "read",
        a,
        "--path",
        source["path"].as_str().unwrap(),
        "--offset",
        "0",
        "--length",
        "5",
    ]);
    assert!(raw.status.success());
    assert_eq!(raw.stdout, b"hello");
    assert!(!index.exists());
    assert!(
        !run(&["search", a, "hello", "--mode", "literal", "--allow-scan"])
            .status
            .success()
    );
    call(&[
        "index",
        a,
        "--index-path",
        path(&index),
        "--include",
        "docs/a.txt",
        "--json",
    ]);
    let saved = std::fs::read(&index).unwrap();
    assert!(
        !run(&["index", a, "--index-path", path(&index), "--all"])
            .status
            .success()
    );
    assert_eq!(std::fs::read(&index).unwrap(), saved);
    let fts = call(&[
        "search",
        a,
        "hello",
        "--mode",
        "fulltext",
        "--index-path",
        path(&index),
        "--json",
    ]);
    assert_eq!(source["source_digest"], fts["results"][0]["source_digest"]);
    assert_eq!(std::fs::read(arc).unwrap().as_slice(), bytes);
}
