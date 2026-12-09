"""Deterministic tests for the local Codex relay (no Codex or model subprocess)."""

from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from threading import Thread
import unittest
from unittest.mock import patch

from script.local_codex import ALIAS, TOOLS, flatten, local_relay, read_app_response, restore_namespace


KEY = "test-loopback-key"


def request_body():
    def tool(name):
        parameters = {"type": "object", "properties": {}}
        if name == "search":
            parameters["properties"]["mode"] = {
                "type": ["string", "null"],
                "enum": ["metadata", "literal", None],
            }
            parameters["properties"]["filters"] = {
                "type": "object", "properties": {"extension": {"type": ["string", "null"]}},
            }
            parameters["properties"]["allow_scan"] = {"type": "boolean"}
        return {"type": "function", "name": name, "parameters": parameters}

    return {
        "model": ALIAS,
        "stream": True,
        "tools": [
            {"type": "namespace", "name": "mcp__archive", "tools": [tool(name) for name in TOOLS]},
            {"type": "function", "name": "unrelated_tool", "parameters": {"type": "object"}},
        ],
        "input": [
            {"type": "function_call", "namespace": "mcp__archive", "name": "search",
             "call_id": "call_1", "arguments": '{"query":"notes","mode":"metadata"}'},
            {"type": "function_call_output", "call_id": "call_1", "output": "synthetic archive output"},
        ],
    }


def sse(event):
    return b"data: " + json.dumps(event).encode() + b"\n"


class ResponsesStub(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.received.append(json.loads(body))
        item = {"type": "function_call", "name": "archive_read_range", "call_id": "call_2",
                "arguments": '{"offset":0,"length":1}'}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(sse({"type": "response.output_item.done", "item": item}) + b"\n")
        self.wfile.write(sse({"type": "response.completed", "response": {"output": [item]}}) + b"\n")


@contextmanager
def upstream():
    with HTTPServer(("127.0.0.1", 0), ResponsesStub) as server:
        server.received = []
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def post(port, payload, *, path="/v1/responses", key=KEY):
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        headers = {"Content-Type": "application/json"}
        if key is not None:
            headers["Authorization"] = f"Bearer {key}"
        connection.request("POST", path, json.dumps(payload), headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


class AdapterTests(unittest.TestCase):
    def test_flat_catalog_and_call_history(self):
        request = request_body()
        mapping = flatten(request, adapt_schema=True)
        self.assertEqual({t["name"] for t in request["tools"]}, {f"archive_{name}" for name in TOOLS})
        self.assertEqual(mapping["archive_search"], ("mcp__archive", "search"))
        mode = next(t["parameters"]["properties"]["mode"] for t in request["tools"]
                    if t["name"] == "archive_search")
        self.assertEqual(mode, {"type": "string", "enum": ["metadata", "literal"]})
        self.assertEqual(request["input"][0]["name"], "archive_search")
        self.assertNotIn("namespace", request["input"][0])
        self.assertEqual(request["input"][1]["output"], "synthetic archive output")

    def test_restores_namespace_and_preserves_call_arguments(self):
        call = {"type": "function_call", "name": "archive_search", "call_id": "call_1",
                "arguments": '{"query":"archive_search"}'}
        event = {"type": "response.completed", "response": {"output": [call]}}
        mapping = {"archive_search": ("mcp__archive", "search")}
        restored = json.loads(restore_namespace(sse(event), mapping)[6:])["response"]["output"][0]
        self.assertEqual(restored, dict(call, namespace="mcp__archive", name="search"))
        self.assertEqual(restore_namespace(b": heartbeat\n", mapping), b": heartbeat\n")

    def test_rejects_unknown_function_call(self):
        event = {"type": "response.output_item.done",
                 "item": {"type": "function_call", "name": "unrelated_tool"}}
        with self.assertRaises(ValueError):
            restore_namespace(sse(event), {"archive_search": ("mcp__archive", "search")})

    def test_rejects_other_tools_in_call_history_and_result(self):
        request = request_body()
        request["input"][0]["namespace"] = "mcp__unrelated"
        with self.assertRaises(ValueError):
            flatten(request, adapt_schema=True)

        event = {"type": "response.output_item.done",
                 "item": {"type": "custom_tool_call", "name": "unrelated_tool"}}
        with self.assertRaises(ValueError):
            restore_namespace(sse(event), {"archive_search": ("mcp__archive", "search")})


class LocalEndpointTests(unittest.TestCase):
    def test_only_authorized_responses_reach_local_upstream(self):
        with upstream() as model, local_relay(KEY, model.server_port, relay_port=0) as relay:
            self.assertEqual(relay.server_address[0], "127.0.0.1")
            for path, key in [
                ("/v1/responses", None),
                ("/v1/responses", "wrong-key"),
                ("/v1/models", KEY),
            ]:
                with self.subTest(path=path, key=key):
                    status, _ = post(relay.server_port, request_body(), path=path, key=key)
                    self.assertIn(status, (400, 401, 403, 404, 405))
            for overrides in [{"model": "other-model"}, {"stream": False}]:
                with self.subTest(overrides=overrides):
                    status, _ = post(relay.server_port, request_body() | overrides)
                    self.assertEqual(status, 400)
            self.assertEqual(model.received, [])

            status, body = post(relay.server_port, request_body())
            self.assertEqual(status, 200)
            self.assertEqual(len(model.received), 1)
            self.assertEqual({t["name"] for t in model.received[0]["tools"]},
                             {f"archive_{name}" for name in TOOLS})
            schema = next(tool["parameters"] for tool in model.received[0]["tools"]
                          if tool["name"] == "archive_search")
            self.assertTrue({"mode", "allow_scan", "filters"} <= set(schema["required"]))
            events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith(b"data: ")]
            completed = events[0]["item"]
            self.assertEqual(completed["name"], "read_range")
            self.assertEqual(completed["namespace"], "mcp__archive")
            self.assertEqual(events[1]["response"]["output"][0], completed)


def completed_read(*, tool="read_text", path="docs/猫.txt", start=0, end=4, **changes):
    locator = {"type": "byte_range", "start": start, "end": end}
    args = {"archive_id": "archive-id", "file_id": 1, "offset": start}
    source = {
        "archive_id": "archive-id", "file_id": 1, "path": path, "locator": locator,
        "integrity": {"status": "chunks_verified"}, "is_derived": False,
    }
    if tool == "read_range":
        args["length"] = end - start
        locator["end_exclusive"] = end
        source.update(encoding="base64", data="54yrCg==", byte_length=4,
                      file={"file_id": 1, "path": path, "size": 4})
        result = {"content": [{"type": "text", "text": json.dumps(source | changes)}]}
    else:
        source["text"] = "猫\n"
        result = {"structured_content": source | changes}
    return {
        "type": "item.completed",
        "item": {
            "type": "mcp_tool_call", "server": "archive", "tool": tool, "status": "completed",
            "arguments": args, "error": None, "result": result,
        },
    }


def run_app_events(*reads, answer="This file contains a cat."):
    events = [
        *reads,
        {"type": "item.completed", "item": {"type": "agent_message", "text": answer}},
        {"type": "turn.completed"},
    ]
    return read_app_response(BytesIO(b"".join(json.dumps(event).encode() + b"\n" for event in events)))


class AppResponseTests(unittest.TestCase):
    def test_only_original_reads_supply_sources_and_dedupe_across_output_formats(self):
        answer = '{"sources": [{"path": "fake.txt", "start": 0, "end": 12}]}'
        response = run_app_events(completed_read(), completed_read(tool="read_range"), answer=answer)
        self.assertEqual(response["answer"], answer)
        self.assertEqual(response["sources"], [{"path": "docs/猫.txt", "start": 0, "end": 4}])

    def test_refuses_unsafe_paths_invalid_byte_windows_and_failed_or_derived_reads(self):
        failed = completed_read()
        failed["item"]["status"] = "failed"
        other_server = completed_read()
        other_server["item"]["server"] = "unrelated"
        response = run_app_events(
            completed_read(path="../secret"),
            completed_read(path="/private/secret"),
            completed_read(end=2),  # Two code points, but four UTF-8 bytes.
            completed_read(end=True),
            completed_read(is_derived=True),
            completed_read(integrity={"status": "structure_verified"}),
            completed_read(tool="read_range", start=2, end=6),  # Actual file is four bytes.
            completed_read(tool="read_range", data="????"),
            completed_read(archive_id="different-archive"),
            failed,
            other_server,
        )
        self.assertEqual(response["sources"], [])

    def test_requires_completed_turn_and_nonempty_answer(self):
        failed_turn = BytesIO(b'{"type":"turn.failed"}\n')
        with self.assertRaises(ValueError):
            read_app_response(failed_turn)
        with self.assertRaises(ValueError):
            run_app_events(answer="  ")

    def test_rejects_answer_or_combined_events_over_budget(self):
        with patch("script.local_codex.MAX_APP_ANSWER", 4):
            with self.assertRaises(ValueError):
                run_app_events(answer="日本")
        with patch("script.local_codex.MAX_APP_STREAM", 32):
            with self.assertRaises(ValueError):
                run_app_events()


if __name__ == "__main__":
    unittest.main()
