"""The stdio MCP servers must serve both protocol eras.

2026-07-28 removed the initialize handshake: a modern client declares its
protocol version in per-request `_meta`, servers MUST implement
`server/discover`, and every result carries `resultType`. A legacy client
still opens with `initialize` and never announces a version per request.

The spec's compatibility matrix has exactly one server kind that works with
both client eras -- dual-era -- so these tests pin both paths at once. The
legacy half matters most: it is what the currently deployed clients speak,
and a regression there takes the temporal layer down in three harnesses.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

MCP_DIR = Path(__file__).resolve().parent.parent / "mcp"
SERVERS = ["temporal-pattern", "temporal-staleness", "temporal-future"]
MODERN = "2026-07-28"
LEGACY = "2024-11-05"
INTERMEDIATE = ["2025-11-25", "2025-06-18", "2025-03-26"]
SERVER_INFO_KEY = "io.modelcontextprotocol/serverInfo"
PROTOCOL_KEY = "io.modelcontextprotocol/protocolVersion"


def modern_meta(version=MODERN):
    return {
        "_meta": {
            PROTOCOL_KEY: version,
            "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
        }
    }


def talk(server, messages):
    """Feed newline-delimited JSON-RPC to a server, return parsed replies by id."""
    proc = subprocess.run(
        [sys.executable, str(MCP_DIR / f"{server}.py")],
        input="\n".join(json.dumps(m) for m in messages) + "\n",
        capture_output=True,
        text=True,
        timeout=120,
    )
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return {r.get("id"): r for r in replies}


@pytest.fixture(scope="module", params=SERVERS)
def replies(request):
    """One process per server, exercised across both eras."""
    server = request.param
    out = talk(server, [
        {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": modern_meta()},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": modern_meta()},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 4, "method": "initialize",
         "params": {"protocolVersion": LEGACY, "capabilities": {}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/list",
         "params": {"_meta": {PROTOCOL_KEY: "1900-01-01"}}},
    ])
    return server, out


def test_discover_is_implemented(replies):
    server, out = replies
    result = out[1]["result"]
    assert MODERN in result["supportedVersions"]
    assert LEGACY in result["supportedVersions"], "legacy clients must stay served"
    assert result["capabilities"]["tools"] == {}
    assert result["_meta"][SERVER_INFO_KEY]["name"] == server
    assert result["instructions"]


def test_every_modern_result_declares_completion(replies):
    _server, out = replies
    assert out[1]["result"]["resultType"] == "complete"
    assert out[2]["result"]["resultType"] == "complete"


def test_list_results_are_cacheable(replies):
    _server, out = replies
    result = out[2]["result"]
    assert result["ttlMs"] > 0
    assert result["cacheScope"] in ("public", "private")


def test_tools_are_ordered_deterministically(replies):
    _server, out = replies
    names = [t["name"] for t in out[2]["result"]["tools"]]
    assert names and names == sorted(names)


def test_legacy_request_without_meta_is_not_rejected(replies):
    """Absence of a declared version is the legacy era, never a mismatch."""
    _server, out = replies
    assert "error" not in out[3]
    assert out[3]["result"]["tools"] == out[2]["result"]["tools"]


def test_initialize_still_negotiates_and_stays_legacy_shaped(replies):
    _server, out = replies
    result = out[4]["result"]
    assert result["protocolVersion"] == LEGACY
    assert result["serverInfo"]["version"] == announced_server_version()
    # A legacy client is the only thing that sees this result; leave it alone.
    assert "resultType" not in result
    assert "_meta" not in result


def test_unsupported_version_is_refused_with_a_retry_path(replies):
    _server, out = replies
    error = out[5]["error"]
    assert error["code"] == -32022
    assert error["data"]["requested"] == "1900-01-01"
    # `supported` is what lets the client pick a version and retry.
    assert MODERN in error["data"]["supported"]


@pytest.mark.parametrize("server,call", [
    ("temporal-pattern",
     {"name": "temporal_pattern_query", "arguments": {"metric": "overview", "days_back": 7}}),
    ("temporal-future",
     {"name": "temporal_future_query", "arguments": {}}),
])
def test_tool_calls_still_work_under_the_modern_envelope(server, call):
    params = dict(call)
    params.update(modern_meta())
    out = talk(server, [{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}])
    result = out[1]["result"]
    assert result["resultType"] == "complete"
    assert not result.get("isError"), result
    assert json.loads(result["content"][0]["text"])


# One stray line on stdin used to end the server: a blank line or invalid JSON
# read as end of input, and "params": null raised on the first .get(). The
# tools then vanished for the rest of the session with nothing in the log.


@pytest.mark.parametrize("server", SERVERS)
def test_server_survives_junk_lines_and_null_params(server):
    lines = [
        "",
        "   ",
        "this is not json",
        "[1, 2, 3]",
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": None}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": None}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "nope", "arguments": None}}),
        json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": "junk"}),
        json.dumps({"jsonrpc": "2.0", "id": 5, "method": "ping"}),
        json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/list"}),
    ]
    proc = subprocess.run([sys.executable, str(MCP_DIR / f"{server}.py")],
                          input="\n".join(lines) + "\n", capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    replies = list(map(json.loads, filter(str.strip, proc.stdout.splitlines())))
    out = {r["id"]: r for r in replies if r.get("id") is not None}
    assert sorted(out) == [1, 2, 3, 4, 5, 6], "every request after the junk must be answered"
    # Since 0.14.3 the junk itself is answered too: a parse error and an invalid request.
    assert [r["error"]["code"] for r in replies if r.get("id") is None] == [-32700, -32600]
    assert out[1]["result"]["protocolVersion"] == LEGACY
    assert out[2]["result"]["isError"] is True
    assert out[3]["result"]["isError"] is True
    assert out[4]["result"]["tools"]
    assert "error" not in out[5]
    assert out[6]["result"]["tools"]


# The published revisions between the two eras (2025-03-26, 2025-06-18) still
# open with initialize, so the legacy path serves them. They must be accepted:
# a client negotiating one of them worked before the version gate existed, and
# refusing it now would be a silent regression rather than a compatibility win.


@pytest.mark.parametrize("server", SERVERS)
@pytest.mark.parametrize("version", INTERMEDIATE)
def test_intermediate_revision_is_served_not_refused(server, version):
    out = talk(server, [
        {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": modern_meta(version)},
        {"jsonrpc": "2.0", "id": 3, "method": "initialize",
         "params": {"protocolVersion": version, "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"}}},
    ])
    assert version in out[1]["result"]["supportedVersions"]
    assert "error" not in out[2], out[2]
    assert out[2]["result"]["tools"]
    # initialize echoes what the client proposed rather than downgrading it.
    assert out[3]["result"]["protocolVersion"] == version


# The gate is a range, not a list. Refusing every revision the servers had
# not heard of broke working clients twice, so an unnamed revision inside
# the handshake era is now served rather than rejected.


@pytest.mark.parametrize("server", SERVERS)
def test_unnamed_in_range_revision_is_served(server):
    out = talk(server, [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
         "params": modern_meta("2025-09-09")},
    ])
    assert "error" not in out[1], out[1]
    assert out[1]["result"]["tools"]


@pytest.mark.parametrize("server", SERVERS)
def test_revision_newer_than_modern_is_refused(server):
    out = talk(server, [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
         "params": modern_meta("2027-01-01")},
    ])
    error = out[1]["error"]
    assert error["code"] == -32022
    assert MODERN in error["data"]["supported"]


@pytest.mark.parametrize("server", SERVERS)
@pytest.mark.parametrize("bogus", ["1900-01-01", "not-a-version", "2025-6-18"])
def test_malformed_or_pre_legacy_is_refused(server, bogus):
    out = talk(server, [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
         "params": modern_meta(bogus)},
    ])
    assert out[1].get("error", {}).get("code") == -32022, out[1]


# A literal here pinned the drift it was supposed to catch: 0.9.1 and 0.10.0
# both announced server-version bumps that never reached SERVER_VERSION, and
# because this assertion hardcoded the stale value, making the correct change
# turned the suite red. The announcement in the CHANGELOG is the thing the
# code has to match, so read it from there instead of repeating it.


def announced_server_version():
    """The newest 'Server versions bump to X.Y.Z' in the CHANGELOG."""
    changelog = Path(__file__).resolve().parent.parent / "CHANGELOG.md"
    found = re.search(r"Server versions bump to (\d+\.\d+\.\d+)",
                      changelog.read_text(encoding="utf-8"))
    assert found, "no server-version announcement found in CHANGELOG.md"
    return found.group(1)


@pytest.mark.parametrize("server", SERVERS)
def test_server_version_matches_what_the_changelog_announced(server):
    """Every server reports the announced version -- and all three agree."""
    out = talk(server, [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": LEGACY, "capabilities": {}}},
    ])
    assert out[1]["result"]["serverInfo"]["version"] == announced_server_version()


def test_the_startup_banner_does_not_carry_its_own_version_literal():
    """The banner used to hardcode a second copy, which is how the two drifted."""
    for name in SERVERS:
        source = (MCP_DIR / f"{name}.py").read_text(encoding="utf-8")
        versions = set(re.findall(r"\d+\.\d+\.\d+", source))
        assert len(versions) == 1, (
            f"{name}: expected one version literal, found {sorted(versions)}")
