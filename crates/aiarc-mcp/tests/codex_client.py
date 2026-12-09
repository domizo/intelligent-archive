"""Use the installed Codex app-server MCP client with a disposable local configuration."""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile

from stdio import Rpc, TOOLS, fixture


def check(codex, binary, root):
    indexed, note = fixture(binary, root)
    basic = root / "basic.aiarc"
    settings = root / "codex-local"
    settings.mkdir()
    environment = {name: os.environ[name] for name in ("HOME", "PATH", "TMPDIR", "LANG", "SHELL", "USER")
                   if name in os.environ}
    environment.update(CODEX_HOME=str(settings), OTEL_SDK_DISABLED="true")
    # These API and telemetry settings are scoped to this temporary config.
    # A loopback-only provider with no running model cannot send a remote prompt.
    (settings / "config.toml").write_text(
        'model_provider = "local-test"\nmodel = "offline-test"\n'
        '[model_providers.local-test]\nname = "offline-test"\n'
        'base_url = "http://127.0.0.1:1/v1"\nwire_api = "responses"\n'
        '[analytics]\nenabled = false\n[feedback]\nenabled = false\n'
    )

    def cli(*args):
        return subprocess.run([codex, *args], cwd=root, env=environment,
                              capture_output=True, text=True, timeout=30, check=True).stdout

    version = cli("--version").strip()
    cli("mcp", "add", "aiarc-local-test", "--", binary, "mcp", "serve", "--allow-archive", indexed, "--allow-archive", basic)
    try:
        registration = json.loads(cli("mcp", "get", "aiarc-local-test", "--json"))
        assert registration["transport"]["type"] == "stdio"
        with (root / "app-server.log").open("wb") as stderr:
            p = subprocess.Popen([codex, "app-server"], cwd=root, env=environment, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=stderr)
            try:
                rpc = Rpc(p)

                def request(method, params):
                    reply = rpc.request(method, params, timeout=35)
                    if "error" in reply:
                        raise RuntimeError(f"{method}: {reply['error']}")
                    return reply["result"]

                request("initialize", {"clientInfo": {"name": "aiarc-local-test", "version": "1"},
                                       "capabilities": {"experimentalApi": True}})
                rpc.send({"method": "initialized"})
                session = request("thread/start", {"ephemeral": True, "cwd": str(root),
                                                   "approvalPolicy": "never", "sandbox": "read-only"})
                client_id = session["thread"]["id"]
                status = request("mcpServerStatus/list", {"threadId": client_id, "serverName": "aiarc-local-test"})
                inventory = status["data"][0]["tools"]
                assert set(inventory) == TOOLS, list(inventory)

                def call(name, args):
                    result = request("mcpServer/tool/call", {"server": "aiarc-local-test", "threadId": client_id,
                                                            "tool": name, "arguments": args})
                    assert not result.get("isError"), result
                    return json.loads(result["content"][0]["text"])

                archives = {a["display_name"]: a["archive_id"] for a in call("list_archives", {})["archives"]}
                auth = {"archive_id": archives[basic.name]}
                bootstrap = call("get_bootstrap", auth)
                assert bootstrap["profile"] == "basic" and bootstrap["request_io"]["original_data_bytes"] == 0
                basic_hit = call("search", dict(auth, query="鉱石の", mode="literal",
                                               allow_scan=True, filters={"prefix":"notes.md"}))["results"][0]
                loc = basic_hit["locator"]
                selector = dict(auth, file_id=basic_hit["file_id"], offset=loc["start"])
                text = call("read_text", dict(selector, max_bytes=loc["end"]-loc["start"]))
                raw = call("read_range", dict(selector, length=loc["end"]-loc["start"]))
                assert text["text"].encode() == base64.b64decode(raw["data"]) == note.encode()[loc["start"]:loc["end"]]
                assert basic_hit["source_digest"] == text["source_digest"] == raw["source_digest"]
                archive_id = archives[indexed.name]
                files = call("list_files", {"archive_id": archive_id})["entries"]
                assert [f["path"] for f in files] == ["block.bin", "notes.md"]
                evidence = call("search", {"archive_id": archive_id, "query": "鉱石の",
                                            "mode": "fulltext"})["results"][0]
                loc = evidence["locator"]
                original = call("read_range", {"archive_id": archive_id, "file_id": evidence["file_id"],
                                                "offset": loc["start"], "length": loc["end"] - loc["start"]})
                assert base64.b64decode(original["data"]) == note.encode()[loc["start"]:loc["end"]]
            finally:
                p.stdin.close()
                try:
                    p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.terminate()
                    try:
                        p.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait(timeout=3)
                p.stdout.close()
    finally:
        cli("mcp", "remove", "aiarc-local-test")
    assert not json.loads(cli("mcp", "list", "--json"))
    return {"codex": version, "transport": "stdio", "registered_tools": sorted(TOOLS),
            "tool_calls": ["list_archives", "get_bootstrap", "search", "read_text", "read_range", "list_files", "search", "read_range"],
            "basic_bootstrap_literal_text_range_match": True,
            "derived_segment_matches_original": True, "config_added_and_removed": True,
            "ephemeral_client_only": True, "model_turns_started": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("codex", type=Path)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="aiarc-codex-check-") as tmp:
        result = check(args.codex.resolve(strict=True), args.binary.resolve(strict=True), Path(tmp).resolve())
    report = json.dumps(result, indent=2) + "\n"
    if args.receipt:
        args.receipt.write_text(report)
    print(report, end="")


if __name__ == "__main__":
    main()
