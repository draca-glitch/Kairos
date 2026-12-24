#!/usr/bin/env python3
"""
MCP server: temporal_pattern_query.

Lets Claude query the user's actual temporal activity patterns derived
from session transcripts. Sibling to kairos's hooks/temporal-state.py:
that one tells Claude what's happening *right now*, this one tells
Claude what the user's pattern *usually* looks like, so pacing/tone
decisions can be made against a baseline rather than heuristics.

Tool: temporal_pattern_query
  metric:
    overview                  - summary: session count, date range, peak hours, current state
    heatmap_hour              - activity counts bucketed 0-23 (UTC-local converted)
    heatmap_dow               - activity counts bucketed by day of week
    session_durations         - distribution of session length in minutes
    gap_distribution          - distribution of idle gaps between sessions
    current_state_vs_baseline - now vs historical baseline for this hour/dow
  days_back (default 60, clamped to 1-365): look-back window

Reads ~/.claude/projects/-<cwd>/*.jsonl (or any path under
~/.claude/projects/) and counts as a prompt every event of type "user"
with role "user" whose content is text: what the user typed, and also
what the harness writes in the user's name, such as a slash command or
an interruption marker. Not counted: tool results, task notifications,
events flagged isSidechain, isMeta or isCompactSummary, anything in a
subagents/ directory, a line that does not parse or has no timezone-aware
timestamp, a timestamp in the future, and a sessionId that is not a
string. With KAIROS_PATTERN_SOURCES including "ring", every prompt time an
adapter recorded in a thread ring counts as well (no content filter).
A session is a run of prompts in one transcript with no idle gap above
30 minutes, so a transcript resumed the next day counts as two sessions,
not one day-long one. Gaps between sessions are idle time: sessions that
overlap (parallel transcripts) are merged first. An empty window reports
"no data".

Pure stdlib. Newline-delimited JSON-RPC 2.0 over stdin/stdout.

Registration in ~/.claude.json (project-scoped mcpServers):
    "temporal-pattern": {
      "type": "stdio",
      "command": "python3",
      "args": ["~/.claude/mcp/temporal-pattern.py"]
    }
"""

import importlib.util
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path


PROJECTS_DIR = Path(os.environ.get("CLAUDE_PROJECTS_DIR") or str(Path.home() / ".claude" / "projects"))


# --- Transcript scanning ---


def _load_hook_module(name: str):
    """hooks/<name>.py from the sibling hooks dir, CLAUDE_KIT_HOOKS_DIR or
    ~/.claude/hooks, loaded by file path. sys.path is never searched, so a
    file of the same name in the working directory cannot stand in for it."""
    dirs = [Path(__file__).resolve().parent.parent / "hooks"]
    configured = os.environ.get("CLAUDE_KIT_HOOKS_DIR", "").strip()
    if configured:
        dirs.append(Path(configured).expanduser())
    dirs.append(Path.home() / ".claude" / "hooks")
    for d in dirs:
        if not d.is_absolute():
            continue
        path = d / f"{name}.py"
        if not path.is_file():
            continue
        loaded = sys.modules.get(name)
        loaded_file = getattr(loaded, "__file__", None)
        if loaded_file and Path(loaded_file).resolve() == path.resolve():
            return loaded
        try:
            spec = importlib.util.spec_from_file_location(f"_kairos_{name}", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        except Exception:
            continue
    return None


_LIB = _load_hook_module("temporal_lib")


def _import_is_real_user_prompt():
    """Reuse hooks/temporal_lib.is_real_user_prompt when reachable; the inline
    copy below keeps a standalone server (no hooks beside it) self-contained."""
    return getattr(_LIB, "is_real_user_prompt", None) if _LIB is not None else None


_shared_filter = _import_is_real_user_prompt()


def _setting_str(name: str, env_var: str, default: str) -> str:
    """Shared config when temporal_lib resolved, else env-or-default."""
    if _LIB is not None:
        try:
            value = _LIB.setting(name)
            if value is not None:
                return value
        except Exception:
            pass
    return os.environ.get(env_var, default)


def _setting_path(name: str, legacy_env: str, default: Path) -> Path:
    legacy = os.environ.get(legacy_env, "").strip()
    if legacy:
        return Path(legacy).expanduser()
    return Path(_setting_str(name, f"KAIROS_{name.upper()}", str(default))).expanduser()


NON_PROMPT_FLAGS = ("isSidechain", "isMeta", "isCompactSummary")


def _is_real_user_prompt(event: dict) -> bool:
    # Checked here as well as in temporal_lib so that a newer server next to
    # an older installed library still excludes agent traffic.
    if any(event.get(flag) for flag in NON_PROMPT_FLAGS):
        return False
    if _shared_filter is not None:
        return _shared_filter(event)
    # Inline fallback, only used when temporal_lib is not reachable.
    if event.get("type") != "user":
        return False
    msg = event.get("message") or {}
    if msg.get("role") != "user":
        return False
    content = msg.get("content")
    if isinstance(content, str):
        return "<task-notification>" not in content
    if isinstance(content, list):
        has_text = any(isinstance(c, dict) and c.get("type") == "text" for c in content)
        has_tool_result = any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content)
        if has_tool_result:
            return False
        if has_text:
            for c in content:
                if isinstance(c, dict) and c.get("type") == "text":
                    if "<task-notification>" in (c.get("text") or ""):
                        return False
            return True
    return False


def _parse_utc(value) -> datetime | None:
    """An aware timestamp, or None for anything else (a number, a naive time,
    an unparseable string)."""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def _iter_ring_prompts(days_back: int):
    """Yield (utc_dt, ring_stem) from thread-ring files (adapter harnesses:
    Codex, Grok). Opt-in via KAIROS_PATTERN_SOURCES containing 'ring'."""
    state_dir = _setting_path("state_dir", "CLAUDE_KIT_STATE_DIR",
                              Path.home() / ".claude" / "state")
    ring_dir = state_dir / "thread-rings"
    if not ring_dir.exists():
        return
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days_back)
    for ring in ring_dir.glob("*.json"):
        try:
            data = json.loads(ring.read_text(encoding="utf-8"))
            stamps = data.get("timestamps") if isinstance(data, dict) else None
        except Exception:
            continue
        for item in stamps if isinstance(stamps, list) else []:
            dt = _parse_utc(item)
            if dt is None or dt < cutoff or dt > now:
                continue
            yield (dt, f"ring:{ring.stem}")


def _prompt_from_line(line: str, cutoff: datetime, now: datetime, fallback_id: str):
    """(utc_dt, session_id) for one transcript line that is a user prompt
    inside the window, else None. Any oddity in the line skips that line
    only: a non-object, an unparseable or naive timestamp, a time in the
    future, a session id that is not a string."""
    try:
        e = json.loads(line)
        if not isinstance(e, dict) or not _is_real_user_prompt(e):
            return None
    except Exception:
        return None
    dt = _parse_utc(e.get("timestamp"))
    if dt is None or dt < cutoff or dt > now:
        return None
    session_id = e.get("sessionId")
    if session_id is None or session_id == "":
        session_id = fallback_id
    elif not isinstance(session_id, str):
        return None
    return (dt, session_id)


def _iter_user_prompts(days_back: int):
    """Yield (utc_dt, session_id) for each counted prompt within the window.

    Sources: Claude transcripts (always) plus, when KAIROS_PATTERN_SOURCES
    includes 'ring', the thread-ring timestamps written by harness adapters.
    Default stays transcripts-only."""
    sources = _setting_str("pattern_sources", "KAIROS_PATTERN_SOURCES", "transcripts")
    if "ring" in {s.strip() for s in sources.split(",")}:
        yield from _iter_ring_prompts(days_back)
    if not PROJECTS_DIR.exists():
        return
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days_back)
    for jsonl in PROJECTS_DIR.rglob("*.jsonl"):
        try:
            if "subagents" in jsonl.relative_to(PROJECTS_DIR).parts:
                continue
            mtime = datetime.fromtimestamp(jsonl.stat().st_mtime, tz=timezone.utc)
            if mtime < cutoff:
                continue
            with open(jsonl, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    found = _prompt_from_line(line, cutoff, now, jsonl.stem)
                    if found is not None:
                        yield found
        except OSError:
            continue


def _local(dt: datetime) -> datetime:
    return dt.astimezone()


# --- Metric computations ---


def _build_corpus(days_back: int):
    """Materialize one pass through the transcript corpus."""
    prompts = list(_iter_user_prompts(days_back))
    prompts.sort(key=lambda p: p[0])
    return prompts


SESSION_IDLE_GAP_MIN = 30
SESSION_DEFINITION = (
    f"a run of prompts in one transcript with no idle gap above {SESSION_IDLE_GAP_MIN} min"
)
NO_DATA_NOTE = "no data: no user prompts in the window"


def _split_sessions(prompts, idle_gap_min: int = SESSION_IDLE_GAP_MIN):
    """Working sessions as lists of prompt times, ordered by start.

    A transcript id alone is not a session: one resumed after a night spans
    days, and first-to-last prompt then measures the calendar, not the work.
    Each transcript is cut wherever two consecutive prompts are further apart
    than the idle gap."""
    by_id = defaultdict(list)
    for dt, sid in prompts:
        by_id[sid].append(dt)
    limit_s = idle_gap_min * 60
    sessions = []
    for dts in by_id.values():
        dts.sort()
        run = [dts[0]]
        for dt in dts[1:]:
            if (dt - run[-1]).total_seconds() > limit_s:
                sessions.append(run)
                run = [dt]
            else:
                run.append(dt)
        sessions.append(run)
    sessions.sort(key=lambda run: run[0])
    return sessions


def _metric_overview(prompts):
    if not prompts:
        return {"total_prompts": 0, "note": NO_DATA_NOTE}

    sessions = _split_sessions(prompts)

    session_durations_min = []
    for dts in sessions:
        if len(dts) >= 2:
            d = (dts[-1] - dts[0]).total_seconds() / 60
            session_durations_min.append(d)

    hours = Counter(_local(dt).hour for dt, _ in prompts)
    peak_hours = sorted(hours.items(), key=lambda kv: -kv[1])[:3]

    dows = Counter(_local(dt).strftime("%a") for dt, _ in prompts)
    peak_dows = sorted(dows.items(), key=lambda kv: -kv[1])[:3]

    first = _local(prompts[0][0])
    last = _local(prompts[-1][0])

    return {
        "total_prompts": len(prompts),
        "total_sessions": len(sessions),
        "session_definition": SESSION_DEFINITION,
        "date_range": {
            "first": first.strftime("%Y-%m-%d %H:%M %Z"),
            "last": last.strftime("%Y-%m-%d %H:%M %Z"),
        },
        "avg_session_duration_min": round(sum(session_durations_min) / len(session_durations_min), 1) if session_durations_min else None,
        "median_session_duration_min": round(sorted(session_durations_min)[len(session_durations_min) // 2], 1) if session_durations_min else None,
        "peak_hours_of_day": [{"hour": h, "count": c} for h, c in peak_hours],
        "peak_days_of_week": [{"day": d, "count": c} for d, c in peak_dows],
    }


def _metric_heatmap_hour(prompts):
    counts = Counter(_local(dt).hour for dt, _ in prompts)
    total = sum(counts.values()) or 1
    return {
        "scale": "local-hour-of-day (0-23)",
        "buckets": [{"hour": h, "count": counts.get(h, 0), "share": round(counts.get(h, 0) / total, 3)} for h in range(24)],
    }


def _metric_heatmap_dow(prompts):
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    counts = Counter(_local(dt).strftime("%a") for dt, _ in prompts)
    total = sum(counts.values()) or 1
    return {
        "scale": "day-of-week",
        "buckets": [{"day": d, "count": counts.get(d, 0), "share": round(counts.get(d, 0) / total, 3)} for d in days],
    }


def _metric_session_durations(prompts):
    durations_min = []
    for dts in _split_sessions(prompts):
        if len(dts) >= 2:
            durations_min.append((dts[-1] - dts[0]).total_seconds() / 60)

    if not durations_min:
        return {"sessions_with_multiple_prompts": 0, "session_definition": SESSION_DEFINITION,
                "note": "no data: no session in the window has two or more prompts"}

    durations_min.sort()
    n = len(durations_min)
    return {
        "session_definition": SESSION_DEFINITION,
        "sessions_with_multiple_prompts": n,
        "min_min": round(durations_min[0], 1),
        "p25_min": round(durations_min[n // 4], 1),
        "median_min": round(durations_min[n // 2], 1),
        "p75_min": round(durations_min[(3 * n) // 4], 1),
        "p90_min": round(durations_min[int(0.9 * n)], 1) if n >= 10 else None,
        "max_min": round(durations_min[-1], 1),
        "avg_min": round(sum(durations_min) / n, 1),
    }


def _active_spans(sessions):
    """Sessions as (start, end) spans with overlapping ones merged: the user
    works in parallel transcripts, and time covered by any session is not
    idle time."""
    spans = []
    for dts in sessions:
        start, end = dts[0], dts[-1]
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return spans


def _metric_gap_distribution(prompts):
    spans = _active_spans(_split_sessions(prompts))

    gaps_min = []
    for i in range(1, len(spans)):
        gap_s = (spans[i][0] - spans[i - 1][1]).total_seconds()
        if gap_s > 0:
            gaps_min.append(gap_s / 60)

    if not gaps_min:
        return {"between_sessions": 0, "session_definition": SESSION_DEFINITION,
                "note": "no data: fewer than two separate sessions in the window"}

    gaps_min.sort()
    n = len(gaps_min)
    return {
        "session_definition": SESSION_DEFINITION,
        "between_sessions": n,
        "min_min": round(gaps_min[0], 1),
        "p25_min": round(gaps_min[n // 4], 1),
        "median_min": round(gaps_min[n // 2], 1),
        "p75_min": round(gaps_min[(3 * n) // 4], 1),
        "max_min": round(gaps_min[-1], 1),
        "avg_min": round(sum(gaps_min) / n, 1),
    }


def _metric_current_vs_baseline(prompts):
    now_local = datetime.now().astimezone()
    h = now_local.hour
    dow = now_local.strftime("%a")

    hours_counter = Counter(_local(dt).hour for dt, _ in prompts)
    dow_counter = Counter(_local(dt).strftime("%a") for dt, _ in prompts)
    total = sum(hours_counter.values()) or 1

    hour_share = hours_counter.get(h, 0) / total
    dow_share = dow_counter.get(dow, 0) / total
    avg_hour_share = 1 / 24
    avg_dow_share = 1 / 7

    hour_ratio = hour_share / avg_hour_share if avg_hour_share > 0 else 0
    dow_ratio = dow_share / avg_dow_share if avg_dow_share > 0 else 0

    interpretation_hour = (
        "typical-or-busier" if hour_ratio >= 1.0
        else "below-typical" if hour_ratio >= 0.5
        else "rare-for-this-hour" if hour_ratio >= 0.2
        else "very-rare-for-this-hour"
    )
    interpretation_dow = (
        "typical-or-busier" if dow_ratio >= 1.0
        else "below-typical" if dow_ratio >= 0.5
        else "rare-for-this-dow" if dow_ratio >= 0.2
        else "very-rare-for-this-dow"
    )

    last_prompt = prompts[-1][0] if prompts else None
    gap_since_last_min = None
    if last_prompt:
        gap_since_last_min = round((datetime.now(timezone.utc) - last_prompt).total_seconds() / 60, 1)

    return {
        "now": now_local.strftime("%Y-%m-%d %H:%M %Z"),
        "current_hour": h,
        "current_dow": dow,
        "activity_at_this_hour": {
            "share_of_total": round(hour_share, 3),
            "ratio_vs_uniform": round(hour_ratio, 2),
            "interpretation": interpretation_hour,
        },
        "activity_on_this_dow": {
            "share_of_total": round(dow_share, 3),
            "ratio_vs_uniform": round(dow_ratio, 2),
            "interpretation": interpretation_dow,
        },
        "gap_since_last_prompt_min": gap_since_last_min,
        "total_prompts_in_window": len(prompts),
    }


METRICS = {
    "overview": _metric_overview,
    "heatmap_hour": _metric_heatmap_hour,
    "heatmap_dow": _metric_heatmap_dow,
    "session_durations": _metric_session_durations,
    "gap_distribution": _metric_gap_distribution,
    "current_state_vs_baseline": _metric_current_vs_baseline,
}


def _clamp_days_back(value) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError, OverflowError):
        days = 60
    return max(1, min(days, 365))


def tool_temporal_pattern_query(args: dict) -> dict:
    metric = args.get("metric") or "overview"
    days_back = _clamp_days_back(args.get("days_back", 60))
    if not isinstance(metric, str) or metric not in METRICS:
        shown = metric[:64] if isinstance(metric, str) else type(metric).__name__
        return {"error": f"unknown metric: {shown}. valid: {sorted(METRICS.keys())}"}
    prompts = _build_corpus(days_back)
    if not prompts:
        # Every metric would otherwise render zeros as a finding ("very rare
        # for this hour"), which reads as a pattern where there is none.
        result = {"total_prompts": 0, "note": NO_DATA_NOTE}
    else:
        result = METRICS[metric](prompts)
    return {"metric": metric, "days_back": days_back, "data": result}


# --- MCP protocol ---


TOOL_DEFINITIONS = [
    {
        "name": "temporal_pattern_query",
        "description": (
            "Query the user's actual temporal activity patterns derived from session transcripts. "
            "Lets Claude calibrate pacing/tone against the user's real rhythm rather than heuristics. "
            "Counts user-role text events: what the user typed plus what the harness writes in "
            "the user's name (slash commands, interruption markers); subagent transcripts, "
            "injected context, subagent hand-backs, compaction summaries, tool results and "
            "future-dated events are excluded. "
            "Metrics: overview (summary), heatmap_hour (activity by hour-of-day), heatmap_dow "
            "(by day-of-week), session_durations (distribution in minutes), gap_distribution "
            "(idle gaps between sessions, overlapping sessions merged), current_state_vs_baseline (now vs typical for this "
            "hour/dow + gap-since-last-prompt). A session is a run of prompts in one transcript "
            "with no idle gap above 30 minutes. days_back defaults to 60 and is clamped to 1-365. "
            "A window with no prompts returns a 'no data' note, not zeros."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "metric": {
                    "type": "string",
                    "enum": list(METRICS.keys()),
                    "default": "overview",
                },
                "days_back": {
                    "type": "integer",
                    "default": 60,
                    "minimum": 1,
                    "maximum": 365,
                },
            },
        },
    }
]


TOOLS = {"temporal_pattern_query": tool_temporal_pattern_query}


# --- MCP protocol support -------------------------------------------------
# Dual-era (spec 2026-07-28 "Backward Compatibility with Initialization-Based
# Versions"). 2026-07-28 removed the initialize handshake: a modern client
# declares its protocol version in per-request _meta, servers MUST implement
# server/discover, and every result carries resultType. A legacy client still
# opens with initialize and never announces a version per request, so absence
# of _meta is the legacy case and must not be treated as a mismatch.
# Serving both from one loop is what the spec's compatibility matrix calls a
# dual-era server -- the only server kind that works with both client eras.
PROTOCOL_MODERN = "2026-07-28"
PROTOCOL_LEGACY = "2024-11-05"
# Revisions we know by name, newest first. This list is what server/discover
# advertises -- it is documentation, not the gate. Using it AS the gate meant
# every revision we had not heard of was refused, which broke working clients
# twice: once for 2025-03-26/2025-06-18, again for 2025-11-25.
KNOWN_VERSIONS = [
    PROTOCOL_MODERN,
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    PROTOCOL_LEGACY,
]
SUPPORTED_VERSIONS = KNOWN_VERSIONS


def _is_dated_revision(version):
    if not isinstance(version, str):
        return False
    parts = version.split("-")
    return (
        len(version) == 10
        and len(parts) == 3
        and [len(p) for p in parts] == [4, 2, 2]
        and all(p.isdigit() for p in parts)
    )


def protocol_supported(version):
    """Serve any dated revision between the oldest we support and the newest we
    know, named or not.

    Every revision in that range shares one tools/list and tools/call wire
    format, so the legacy path answers correctly for the ones we have no name
    for. Anything newer than PROTOCOL_MODERN is still refused: we cannot know
    what it changed, and -32022 with the known list lets the client downgrade
    to something we do understand. ISO dates sort chronologically as strings.
    A value that is not a string is never supported.
    """
    return _is_dated_revision(version) and (
        PROTOCOL_LEGACY <= version <= PROTOCOL_MODERN
    )


SERVER_NAME = "temporal-pattern"
SERVER_VERSION = "1.3.2"
SERVER_INSTRUCTIONS = "Query temporal patterns in this user's own interaction history: session cadence, hour and weekday heatmaps, gap distribution, and current-vs-baseline drift."
META_PROTOCOL = "io.modelcontextprotocol/protocolVersion"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"
CACHE_TTL_MS = 3600000
ERR_UNSUPPORTED_PROTOCOL = -32022  # renumbered from -32004 in 2026-07-28
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INTERNAL = -32603
# One request per line; a longer line is drained and refused, never buffered.
MAX_LINE_BYTES = 1 << 20
ECHO_CHARS = 100


def _server_info():
    return {"name": SERVER_NAME, "version": SERVER_VERSION}


def _requested_version(params):
    """The protocol version a modern client declares on this request.

    None means the client declared nothing at all, which is the legacy era --
    never a mismatch, or we would reject every 2024-11-05 request. A `_meta`
    that is not an object declares nothing.
    """
    meta = params.get("_meta") if isinstance(params, dict) else None
    if not isinstance(meta, dict):
        return None
    return meta.get(META_PROTOCOL)


def _echo(value):
    """A client-supplied value safe to send back: short strings only."""
    return value[:ECHO_CHARS] if isinstance(value, str) else None


def _result(body):
    """Attach the fields 2026-07-28 requires to a result body.

    Purely additive, so one shape serves both eras: legacy clients ignore
    unknown keys, and the spec directs modern clients to read a missing
    resultType as "complete".
    """
    out = dict(body)
    out.setdefault("resultType", "complete")
    meta = dict(out.get("_meta") or {})
    meta.setdefault(META_SERVER_INFO, _server_info())
    out["_meta"] = meta
    return out


def _unsupported_version(id_, requested):
    """UnsupportedProtocolVersionError; `supported` is what lets a client retry."""
    return {
        "jsonrpc": "2.0", "id": id_,
        "error": {
            "code": ERR_UNSUPPORTED_PROTOCOL,
            "message": "Unsupported protocol version",
            "data": {"supported": SUPPORTED_VERSIONS, "requested": _echo(requested)},
        },
    }


def _error(id_, code, message):
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def _read_msg():
    """Next (message, error) pair; (None, None) at end of input.

    Blank lines are skipped. A line that is not valid UTF-8 JSON, is longer
    than MAX_LINE_BYTES, or is not a single JSON object (a batch array, a
    bare value) yields an error to answer with id null. Only EOF ends the
    server, since one stray line must not take the tools away mid-session.
    """
    stdin = sys.stdin.buffer
    while True:
        line = stdin.readline(MAX_LINE_BYTES + 1)
        if not line:
            return None, None
        if len(line) > MAX_LINE_BYTES:
            while line and not line.endswith(b"\n"):
                line = stdin.readline(MAX_LINE_BYTES + 1)
            return None, (ERR_INVALID_REQUEST, f"request longer than {MAX_LINE_BYTES} bytes")
        if not line.strip():
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return None, (ERR_PARSE, "Parse error")
        if not isinstance(msg, dict):
            return None, (ERR_INVALID_REQUEST, "Invalid Request: expected one JSON object")
        return msg, None


def _send(obj):
    # One wrap point rather than per-call-site: every result gains resultType
    # and serverInfo here. An initialize result is identified by its
    # protocolVersion field and left exactly as it was, since only a legacy
    # client ever sees one.
    res = obj.get("result")
    if isinstance(res, dict) and "protocolVersion" not in res:
        obj = dict(obj)
        obj["result"] = _result(res)
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _valid_id(id_):
    if isinstance(id_, bool):
        return False
    if isinstance(id_, float):
        return id_ - id_ == 0.0  # finite: inf and nan would not serialise as JSON
    return isinstance(id_, (str, int))


def _tool_error(id_, message):
    return {
        "jsonrpc": "2.0", "id": id_,
        "result": {
            "content": [{"type": "text", "text": json.dumps({"error": message})}],
            "isError": True,
        },
    }


def _handle(msg):
    """Answer one request object; notifications and responses get nothing."""
    if msg.get("id") is None:
        return
    id_ = msg["id"]
    if not _valid_id(id_):
        _send(_error(None, ERR_INVALID_REQUEST, "Invalid Request: id must be a string or a number"))
        return
    method = msg.get("method")
    if not isinstance(method, str):
        _send(_error(id_, ERR_INVALID_REQUEST, "Invalid Request: method must be a string"))
        return
    params = msg.get("params")
    if not isinstance(params, dict):
        params = {}

    requested = _requested_version(params)
    if requested is not None and not protocol_supported(requested):
        _send(_unsupported_version(id_, requested))
        return

    if method == "server/discover":
        # MUST-implement in 2026-07-28, and the stdio backward-compat probe:
        # a modern client sends it first and falls back to initialize on any
        # error that is not a recognized modern one.
        _send({"jsonrpc": "2.0", "id": id_, "result": {
            "supportedVersions": SUPPORTED_VERSIONS,
            "capabilities": {"tools": {}},
            "instructions": SERVER_INSTRUCTIONS,
            "ttlMs": CACHE_TTL_MS,
            "cacheScope": "public",
        }})
    elif method == "initialize":
        proposed = params.get("protocolVersion")
        _send({
            "jsonrpc": "2.0", "id": id_,
            "result": {
                "protocolVersion": proposed if protocol_supported(proposed) else PROTOCOL_LEGACY,
                "capabilities": {"tools": {}},
                "serverInfo": _server_info(),
            },
        })
    elif method == "ping":
        _send({"jsonrpc": "2.0", "id": id_, "result": {}})
    elif method == "tools/list":
        _send({"jsonrpc": "2.0", "id": id_, "result": {
            "tools": sorted(TOOL_DEFINITIONS, key=lambda t: t.get("name", "")),
            "ttlMs": CACHE_TTL_MS,
            "cacheScope": "public",
        }})
    elif method == "tools/call":
        tool_name = params.get("name")
        tool_args = params.get("arguments")
        if not isinstance(tool_args, dict):
            tool_args = {}
        handler = TOOLS.get(tool_name) if isinstance(tool_name, str) else None
        if handler is None:
            _send(_tool_error(id_, f"unknown tool: {_echo(tool_name)}"))
            return
        try:
            result = handler(tool_args)
        except Exception as e:
            _send(_tool_error(id_, str(e)[:500]))
            return
        envelope = {"content": [{"type": "text", "text": json.dumps(result)}]}
        if isinstance(result, dict) and "error" in result:
            envelope["isError"] = True
        _send({"jsonrpc": "2.0", "id": id_, "result": envelope})
    else:
        _send(_error(id_, ERR_METHOD_NOT_FOUND, f"Method not found: {_echo(method)}"))


def main():
    sys.stderr.write(f"{SERVER_NAME}-mcp v{SERVER_VERSION} starting (version range: " + ", ".join(SUPPORTED_VERSIONS) + ")\n")
    sys.stderr.flush()
    while True:
        msg, err = _read_msg()
        if msg is None and err is None:
            break
        if err is not None:
            _send(_error(None, *err))
            continue
        try:
            _handle(msg)
        except Exception:
            id_ = msg.get("id")
            if _valid_id(id_):
                _send(_error(id_, ERR_INTERNAL, "Internal error"))


def cli():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("metric", nargs="?", default="overview", choices=list(METRICS.keys()))
    parser.add_argument("--days-back", type=int, default=60)
    args = parser.parse_args()
    print(json.dumps(tool_temporal_pattern_query({"metric": args.metric, "days_back": args.days_back}), indent=2))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] != "--stdio":
        cli()
    else:
        main()
