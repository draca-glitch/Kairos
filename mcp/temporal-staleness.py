#!/usr/bin/env python3
"""
Layer 3: MCP server exposing temporal_staleness_audit.

Where temporal-state.py tells Claude what time it is, and temporal-pattern.py
tells Claude what the user's rhythm looks like, this one tells Claude
"given current date and topic, is my answer likely to be stale?".

The model's training cutoff is fixed; the world moves forward. Without an
explicit check, Claude over-trusts knowledge from 4+ months ago in domains
where 4 months is forever (security CVEs, news, software libraries) and
under-trusts in domains where 4 months is nothing (mathematics, classics,
historical events).

Tool: temporal_staleness_audit
  topic:  the subject the answer would address (free text; echoed back
          capped at 200 characters)
  domain: optional category. Inference from the topic always runs as well:
          the more volatile of the two decides (domain_source
          "explicit+inferred" when inference raised it), so "general" does
          not make a CVE question ageless. An unrecognised domain falls back
          to inference (domain_note says so).

Returns:
  risk:               low | medium | high, or unknown when the configured
                      cutoff lies in the future (cutoff_warning then says so)
  days_since_cutoff:  integer, negative for a cutoff in the future
  cutoff_source:      env | assumed-default (CLAUDE_TRAINING_CUTOFF unset or
                      unreadable; cutoff_note then says the date is a guess)
  half_life_days:     domain volatility in days (null for ageless domains)
  rationale:          one-sentence why
  suggestion:         proceed | qualify | web_search

Domain inference matches keywords as whole words ("api" does not fire inside
"therapist"). A topic with no recognisable domain (none given or
recognised, none inferred) is graded at most medium / qualify: with no
volatility class there is no basis for demanding a search.

Pure stdlib. Newline-delimited JSON-RPC 2.0 over stdin/stdout.

Registration in ~/.claude.json (mcpServers):
    "temporal-staleness": {
      "type": "stdio",
      "command": "python3",
      "args": ["~/.claude/mcp/temporal-staleness.py"]
    }
"""

import importlib.util
import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path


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


def _import_keyword_map():
    """Reuse hooks/keywords.KEYWORD_TO_DOMAIN when reachable; the inline copy
    below serves a standalone MCP distribution."""
    mod = _load_hook_module("keywords")
    return getattr(mod, "KEYWORD_TO_DOMAIN", None) if mod is not None else None


_SHARED_KEYWORD_MAP = _import_keyword_map()


DEFAULT_CUTOFF = date(2026, 1, 1)
CUTOFF_STR = os.environ.get("CLAUDE_TRAINING_CUTOFF", "").strip()
try:
    CUTOFF_DATE = datetime.strptime(CUTOFF_STR, "%Y-%m-%d").date()
    CUTOFF_ASSUMED = False
except Exception:
    # The default is a guess about the model in use. Every verdict scales
    # with it, so the output has to say when it was not configured.
    CUTOFF_DATE = DEFAULT_CUTOFF
    CUTOFF_ASSUMED = True


# Domain volatility: half-life in days. None = ageless (knowledge does
# not decay materially with time). Values are deliberately conservative,
# Claude should err on the side of qualifying rather than overclaiming.
DOMAIN_HALF_LIFE = {
    "general": None,
    "concepts": None,
    "math": None,
    "mathematics": None,
    "history": None,
    "classics": None,
    "philosophy": None,
    "literature": None,
    "biology-basics": None,

    "tech": 90,
    "software": 90,
    "libraries": 90,
    "framework": 90,
    "api": 90,
    "programming": 120,

    "ai": 60,
    "llm": 60,
    "ml": 90,

    "medical": 180,
    "legal": 180,
    "regulation": 180,
    "policy": 180,

    "security": 30,
    "cve": 30,
    "exploit": 30,
    "vulnerability": 30,

    "politics": 7,
    "news": 7,
    "current-events": 7,
    "sports": 7,
    "weather": 1,

    "pricing": 14,
    "markets": 14,
    "stocks": 7,
    "crypto": 3,
}


# Placeholder half-life for a topic with no recognised domain. It decides
# only whether such a topic is still "fresh"; see the cap in assess().
UNKNOWN_HALF_LIFE = 60


def normalize_domain(domain: str | None) -> str:
    if not domain:
        return ""
    return domain.strip().lower().replace("_", "-")


# Keywords that are word beginnings by design ("vulnerab" covers vulnerable
# and vulnerability). Everything else must match as a whole word.
KEYWORD_STEMS = frozenset({"vulnerab", "diagnos"})

_KEYWORD_PATTERNS: dict[str, re.Pattern] = {}


def _keyword_pattern(needle: str) -> re.Pattern:
    """Whole-word pattern for one keyword.

    Substring matching put "api" inside "therapist" and "cost" inside
    "costume". A keyword now has to start a word and end one, allowing a
    plain inflection (apis, priced, libraries, claude's) and a trailing
    version number (python3). Stems and keywords that end in punctuation
    ("gpt-") stay open-ended on the right.
    """
    cached = _KEYWORD_PATTERNS.get(needle)
    if cached is not None:
        return cached
    start = r"(?<![a-z0-9])"
    if needle in KEYWORD_STEMS:
        pattern = start + re.escape(needle) + r"[a-z]*"
    elif not needle[-1:].isalnum():
        pattern = start + re.escape(needle)
    else:
        if needle.endswith("y"):
            body = re.escape(needle[:-1]) + r"(?:y|ies)"
        elif needle.endswith("e"):
            body = re.escape(needle[:-1]) + r"(?:e|es|ed|ing)"
        else:
            body = re.escape(needle) + r"(?:s|es|ed|ing)?"
        pattern = start + body + r"(?:'s)?(?![a-z])"
    compiled = re.compile(pattern)
    _KEYWORD_PATTERNS[needle] = compiled
    return compiled


def infer_domain_from_topic(topic: str) -> str:
    """Best-effort domain inference from topic keywords.

    Scoring rule: collect ALL keyword matches, then pick the domain with the
    SHORTEST half-life (most acute volatility). Ageless domains (half_life=None)
    only win when no time-sensitive match exists. Falls back to ''.
    """
    t = (topic or "").lower()
    keyword_map = _SHARED_KEYWORD_MAP if _SHARED_KEYWORD_MAP is not None else [
        # Inline fallback used only when hooks/keywords.py is unreachable.
        # Kept in lockstep with hooks/keywords.py:KEYWORD_TO_DOMAIN.
        ("cve", "security"), ("vulnerab", "security"), ("exploit", "security"),
        ("zero-day", "security"), ("0day", "security"),
        ("price", "pricing"), ("pricing", "pricing"), ("cost", "pricing"),
        ("stock", "stocks"), ("market", "markets"),
        ("crypto", "crypto"), ("cryptocurrency", "crypto"), ("bitcoin", "crypto"),
        ("election", "politics"), ("news", "news"),
        ("law", "legal"), ("statute", "legal"), ("regulation", "regulation"),
        ("medical", "medical"), ("treatment", "medical"), ("diagnos", "medical"), ("drug", "medical"),
        ("gpt-", "ai"), ("claude", "ai"), ("llm", "llm"), ("model", "ai"),
        ("library", "libraries"), ("package", "libraries"), ("framework", "framework"),
        ("api", "api"), ("software", "software"), ("python", "software"), ("node", "software"),
        ("react", "framework"),
        ("history", "history"), ("theorem", "math"), ("proof", "math"), ("equation", "math"),
    ]
    matches = [dom for needle, dom in keyword_map if _keyword_pattern(needle).search(t)]
    if not matches:
        return ""

    def acuity(dom: str) -> float:
        hl = DOMAIN_HALF_LIFE.get(dom)
        return float("inf") if hl is None else float(hl)

    return min(matches, key=acuity)


def days_since_cutoff() -> int:
    """Days from the training cutoff to today; negative when the configured
    cutoff lies in the future (a misconfiguration, reported by assess)."""
    return (date.today() - CUTOFF_DATE).days


TOPIC_ECHO_CHARS = 200


def _acuity(dom: str) -> float:
    hl = DOMAIN_HALF_LIFE.get(dom)
    return float("inf") if hl is None else float(hl)


def _choose_domain(topic: str, domain_in) -> tuple[str, str, str | None]:
    """(domain, domain_source, note). Inference always runs: an explicit
    domain is kept unless the topic's own words name a more volatile one
    ("general" does not make a CVE question ageless), and an explicit domain
    that is not recognised falls back to inference."""
    explicit = normalize_domain(domain_in) if isinstance(domain_in, str) else ""
    inferred = infer_domain_from_topic(topic)
    note = None
    if explicit and explicit not in DOMAIN_HALF_LIFE:
        note = f"unrecognised domain '{explicit[:40]}', inferred from the topic instead"
        explicit = ""
    if explicit:
        if inferred and _acuity(inferred) < _acuity(explicit):
            return inferred, "explicit+inferred", note
        return explicit, "explicit", note
    return inferred, "inferred-or-default", note


def assess(topic: str, domain_in: str | None) -> dict:
    domain, domain_source, domain_note = _choose_domain(topic, domain_in)
    days = days_since_cutoff()

    known_domain = True
    if not domain:
        domain = "general-unknown"
        half_life = UNKNOWN_HALF_LIFE
        known_domain = False
    else:
        half_life = DOMAIN_HALF_LIFE[domain]

    if days < 0:
        risk = "unknown"
        suggestion = "qualify"
        rationale = (
            f"The configured training cutoff {CUTOFF_DATE.isoformat()} is {-days}d in the "
            f"future, so staleness cannot be judged; qualify time-sensitive claims."
        )
    elif half_life is None:
        risk = "low"
        rationale = f"Domain '{domain}' is ageless: training cutoff does not materially affect this answer."
        suggestion = "proceed"
    else:
        ratio = days / half_life if half_life > 0 else float("inf")
        if ratio < 0.5:
            risk = "low"
            suggestion = "proceed"
            rationale = (
                f"{days}d since training cutoff vs {half_life}d domain half-life "
                f"(ratio {ratio:.2f}), well within freshness window."
            )
        elif ratio < 2.0:
            risk = "medium"
            suggestion = "qualify"
            rationale = (
                f"{days}d since training cutoff vs {half_life}d domain half-life "
                f"(ratio {ratio:.2f}), qualify answer with 'as of training cutoff' and "
                f"note possible drift."
            )
        elif not known_domain:
            # No volatility class: the placeholder half-life can say "fresh"
            # but must not escalate. Grading every unrecognised topic high
            # sent timeless questions to a web search.
            risk = "medium"
            suggestion = "qualify"
            rationale = (
                f"{days}d since training cutoff and no known volatility class for this "
                f"topic; qualify anything time-sensitive, timeless facts need no check."
            )
        else:
            risk = "high"
            suggestion = "web_search"
            rationale = (
                f"{days}d since training cutoff vs {half_life}d domain half-life "
                f"(ratio {ratio:.2f}), likely stale; verify with web search before answering."
            )

    verdict = {
        "topic": topic[:TOPIC_ECHO_CHARS],
        "domain": domain,
        "domain_source": domain_source,
        "days_since_cutoff": days,
        "cutoff_date": CUTOFF_DATE.isoformat(),
        "cutoff_source": "assumed-default" if CUTOFF_ASSUMED else "env",
        "half_life_days": half_life,
        "risk": risk,
        "rationale": rationale,
        "suggestion": suggestion,
    }
    if len(topic) > TOPIC_ECHO_CHARS:
        verdict["topic_truncated"] = True
    if domain_note:
        verdict["domain_note"] = domain_note
    if days < 0:
        verdict["cutoff_warning"] = (
            f"CLAUDE_TRAINING_CUTOFF ({CUTOFF_DATE.isoformat()}) is in the future; "
            f"set it to the model's real training cutoff."
        )
    if CUTOFF_ASSUMED:
        verdict["cutoff_note"] = (
            f"CLAUDE_TRAINING_CUTOFF is not set to a YYYY-MM-DD date, so {CUTOFF_DATE.isoformat()} "
            f"is an assumed default and days_since_cutoff may be wrong for this model; "
            f"set the variable to the model's real training cutoff."
        )
    return verdict


def tool_temporal_staleness_audit(args: dict) -> dict:
    raw = args.get("topic")
    topic = raw.strip() if isinstance(raw, str) else ""
    if not topic:
        return {"error": "topic is required (a string)"}
    return assess(topic, args.get("domain"))


# --- MCP protocol ---


TOOL_DEFINITIONS = [
    {
        "name": "temporal_staleness_audit",
        "description": (
            "Assess whether an answer about a given topic is likely to be stale due to time elapsed "
            "since the model's training cutoff. Returns risk level (low/medium/high), days since "
            "cutoff, domain half-life, rationale, and a procedural suggestion (proceed / qualify / "
            "web_search). Domains are categorized by volatility: news/sports are 7-day half-life, "
            "security/CVE 30-day, tech/software 90-day, medical/legal 180-day, math/history are "
            "ageless. The tool also infers a domain from whole-word keywords in the topic text and "
            "uses the more volatile of the given and the inferred one; an unrecognised domain "
            "falls back to inference. A topic with no recognisable domain is graded at most "
            "medium / qualify. A cutoff in the future gives risk 'unknown' with a cutoff_warning. "
            "cutoff_source says whether the cutoff date was configured (env) or is an assumed "
            "default; when assumed, cutoff_note is present and days_since_cutoff is a guess."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "description": "The subject the answer would address.",
                },
                "domain": {
                    "type": "string",
                    "description": "Optional category override. One of: general, tech, software, libraries, api, ai, llm, medical, legal, security, politics, news, pricing, markets, crypto, math, history, etc.",
                },
            },
            "required": ["topic"],
        },
    }
]


TOOLS = {"temporal_staleness_audit": tool_temporal_staleness_audit}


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


SERVER_NAME = "temporal-staleness"
SERVER_VERSION = "1.2.2"
SERVER_INSTRUCTIONS = "Audit whether time-volatile claims in context may be stale relative to the assistant's training cutoff."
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


if __name__ == "__main__":
    main()
