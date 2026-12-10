"""0.14.3: the request loop of all three servers survives hostile input.

The loops are copies of one another, so every case runs against each server.
A stray or malformed line must never end the server or leave a request
unanswered; what cannot be parsed is answered with a JSON-RPC error.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

MCP_DIR = Path(__file__).resolve().parent.parent / "mcp"
SERVERS = ["temporal-pattern", "temporal-staleness", "temporal-future"]
PROTOCOL_KEY = "io.modelcontextprotocol/protocolVersion"
PING = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}).encode()


def run(server, payload: bytes, env=None):
    proc = subprocess.run([sys.executable, str(MCP_DIR / f"{server}.py")],
                          input=payload, capture_output=True, timeout=120, env=env)
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return proc, replies


def by_id(replies):
    return {r.get("id"): r for r in replies if r.get("id") is not None}


def null_id_errors(replies):
    return [r["error"]["code"] for r in replies if r.get("id") is None and "error" in r]


def lines(*objs) -> bytes:
    return b"".join((o if isinstance(o, bytes) else json.dumps(o).encode()) + b"\n" for o in objs)


@pytest.mark.parametrize("server", SERVERS)
def test_meta_that_is_not_an_object_is_the_legacy_case(server):
    proc, replies = run(server, lines(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": "x"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": [1, 2]}},
        PING))
    out = by_id(replies)
    assert out[1]["result"]["tools"] and out[2]["result"]["tools"]
    assert 99 in out


@pytest.mark.parametrize("server", SERVERS)
@pytest.mark.parametrize("version", [20260728, ["2026-07-28"], {"v": 1}, None, True])
def test_protocol_version_that_is_not_a_string(server, version):
    proc, replies = run(server, lines(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": version, "capabilities": {}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list",
         "params": {"_meta": {PROTOCOL_KEY: version}}},
        PING))
    out = by_id(replies)
    assert out[1]["result"]["protocolVersion"] == "2024-11-05"
    if version is None:
        assert out[2]["result"]["tools"]
    else:
        assert out[2]["error"]["code"] == -32022
        assert out[2]["error"]["data"]["requested"] is None
    assert 99 in out


@pytest.mark.parametrize("server", SERVERS)
def test_invalid_utf8_is_a_parse_error_not_a_crash(server):
    proc, replies = run(server, b'{"jsonrpc": "2.0", "id": 1, "method": "ping\xff\xfe"}\n' + PING + b"\n")
    assert proc.returncode == 0, proc.stderr
    assert null_id_errors(replies) == [-32700]
    assert 99 in by_id(replies)


@pytest.mark.parametrize("server", SERVERS)
def test_invalid_json_and_arrays_are_answered_with_errors(server):
    proc, replies = run(server, b"this is not json\n[1, 2, 3]\n42\n" + PING + b"\n")
    assert null_id_errors(replies) == [-32700, -32600, -32600]
    assert 99 in by_id(replies)


@pytest.mark.parametrize("server", SERVERS)
def test_oversized_line_is_refused_and_drained(server):
    big = b'{"jsonrpc": "2.0", "id": 1, "method": "ping", "pad": "' + b"x" * (3 << 20) + b'"}\n'
    proc, replies = run(server, big + PING + b"\n")
    assert proc.returncode == 0, proc.stderr
    assert null_id_errors(replies) == [-32600]
    out = by_id(replies)
    assert 1 not in out and 99 in out


@pytest.mark.parametrize("server", SERVERS)
def test_deep_nesting_and_huge_numbers(server):
    deep = b'{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": ' + b"[" * 100000 + b"]" * 100000 + b"}"
    huge_int = b'{"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {"n": ' + b"9" * 5000 + b"}}"
    huge_id = b'{"jsonrpc": "2.0", "id": ' + b"9" * 4000 + b', "method": "ping"}'
    float_args = lines({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "x", "arguments": {"horizon_days": 1e308 * 10}}})
    proc, replies = run(server, deep + b"\n" + huge_int + b"\n" + huge_id + b"\n" + float_args + PING + b"\n")
    assert proc.returncode == 0, proc.stderr
    out = by_id(replies)
    assert 99 in out
    assert 3 in out
    assert len(null_id_errors(replies)) >= 2


@pytest.mark.parametrize("server", SERVERS)
def test_ids_that_are_not_strings_or_numbers_are_refused(server):
    proc, replies = run(server, lines(
        {"jsonrpc": "2.0", "id": {"a": 1}, "method": "ping"},
        {"jsonrpc": "2.0", "id": [1], "method": "ping"},
        {"jsonrpc": "2.0", "id": 5, "method": {"x": 1}},
        PING))
    assert null_id_errors(replies) == [-32600, -32600]
    out = by_id(replies)
    assert out[5]["error"]["code"] == -32600
    assert 99 in out


@pytest.mark.parametrize("server", SERVERS)
def test_tool_name_that_is_not_a_string(server):
    proc, replies = run(server, lines(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": {"x": 1}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": ["a"]}},
        PING))
    out = by_id(replies)
    assert out[1]["result"]["isError"] is True
    assert out[2]["result"]["isError"] is True
    assert 99 in out


def test_the_three_loops_are_one_copy():
    """The protocol section is shared by copy; a fix in one must reach all."""
    def section(name):
        src = (MCP_DIR / f"{name}.py").read_text(encoding="utf-8")
        start = src.index("def _is_dated_revision(")
        end = src.index("\n\n\n", src.index("def main():"))
        body = src[start:end]
        return "\n".join(l for l in body.splitlines()
                         if not l.startswith(("SERVER_NAME =", "SERVER_INSTRUCTIONS =")))
    first = section(SERVERS[0])
    for other in SERVERS[1:]:
        assert section(other) == first, other
