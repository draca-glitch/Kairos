"""
Shared temporal-state primitives for kairos hooks.

Used by:
  - temporal-state.py  (emits [temporal-state] summary line)
  - temporal-routing.py (emits [temporal-routing] advisories based on same state)
  - future Layer 3/4/5 hooks

Single source of truth for: transcript discovery, real-user-prompt filter,
gap/cadence/phase classification, time-of-day bucketing. Pure stdlib.
"""

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path


TEN_YEARS_SECONDS = 3650 * 86400


def _bounded_int(raw: str | None, default: int, low: int, high: int) -> int:
    """`raw` as a whole number within [low, high], or `default` when it is
    not a whole number."""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(low, min(value, high))


def env_int(name: str, default: int, low: int, high: int) -> int:
    return _bounded_int(os.environ.get(name), default, low, high)


# How old a transcript under another file name may be and still be searched
# for this session's id (see find_transcript). Defaults to 4h so an ordinary
# work pause does not degrade to "session-start". Override via env when
# running headless/long-idle sessions.
TRANSCRIPT_MAX_IDLE_SECONDS = env_int("CLAUDE_KIT_TRANSCRIPT_MAX_IDLE_SECONDS", 14400,
                                      0, TEN_YEARS_SECONDS)

# Fixed English tuple; strftime %a is locale-dependent and the injected line
# must be stable for downstream parsing regardless of server locale.
DOW = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


# --- Shared configuration ----------------------------------------------------
#
# Precedence for every knob: KAIROS_<NAME> env, then the config file, then the
# built-in default. The file is ~/.config/kairos/config.json (override the
# path with KAIROS_CONFIG). Local preferences belong in the file: hooks are
# COPIES under ~/.claude/hooks and a reinstall or fleet converge re-copies
# them, so a preference edited into a hook does not survive; a preference in
# the file does, and every harness adapter reads the same file.

_CONFIG_CACHE: dict | None = None
_CONFIG_ERROR: str | None = None


def _config_override() -> str:
    return os.environ.get("KAIROS_CONFIG", "").strip()


def config_path() -> Path:
    override = _config_override()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "kairos" / "config.json"


def _config_is_absent() -> bool:
    """True only when nobody ever pointed at a config: KAIROS_CONFIG is unset
    and neither the default path nor a directory above it is a symlink whose
    target is gone (a config kept on a share that is not mounted)."""
    if _config_override():
        return False
    path = config_path()
    if os.path.lexists(path):
        return False
    return not any(p.is_symlink() and not p.exists() for p in path.parents)


def reset_config_cache() -> None:
    global _CONFIG_CACHE, _CONFIG_ERROR
    _CONFIG_CACHE = None
    _CONFIG_ERROR = None


def load_config() -> dict:
    global _CONFIG_CACHE, _CONFIG_ERROR
    if _CONFIG_CACHE is None:
        _CONFIG_ERROR = None
        try:
            data = json.loads(config_path().read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _CONFIG_CACHE = data
            else:
                _CONFIG_CACHE, _CONFIG_ERROR = {}, "not a JSON object"
        except FileNotFoundError:
            _CONFIG_CACHE = {}
            if not _config_is_absent():
                _CONFIG_ERROR = "FileNotFoundError"
        except Exception as e:
            _CONFIG_CACHE, _CONFIG_ERROR = {}, type(e).__name__
    return _CONFIG_CACHE


def config_error() -> str | None:
    """Why the config file could not be used, or None. No file at the default
    path is not an error. A file that cannot be read or parsed is, and so is
    a dangling symlink or a KAIROS_CONFIG that names a missing file; a caller that would fall back to a default for a privacy setting
    must not do so on top of it."""
    load_config()
    return _CONFIG_ERROR


def setting(name: str, default: str | None = None) -> str | None:
    """Resolve one knob as a string: env KAIROS_<NAME>, else config key
    <name>, else default. Booleans in the file come back as "1"/"0" so
    callers can treat env and file values identically."""
    env = os.environ.get(f"KAIROS_{name.upper()}")
    if env is not None and env.strip() != "":
        return env.strip()
    value = load_config().get(name.lower())
    if value is None:
        return default
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def setting_bool(name: str, default: bool) -> bool:
    raw = setting(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _first_existing(candidates) -> Path:
    """First candidate that holds data, else the first that exists, else the
    first. A 0-byte file is what sqlite3.connect() leaves at a path that did
    not exist, so it must not shadow a real store further down the list."""
    existing = [c for c in candidates if c.exists()]
    for candidate in existing:
        if candidate.stat().st_size > 0:
            return candidate
    return existing[0] if existing else candidates[0]


def memory_db_path() -> Path:
    """The Mnemos store Layer 5 reads. Explicit configuration first, then
    Mnemos's own MNEMOS_DB, then the first existing conventional location:
    ~/work/db (the layout since 0.14.0), ~/work (a store that has not been
    moved yet), then the ~/.mnemos default. The work locations come first
    because on a host whose live store is under ~/work, ~/.mnemos/memory.db
    tends to be an empty leftover from a first run, and preferring it reads
    nothing, silently."""
    explicit = setting("memory_db") or os.environ.get("MNEMOS_DB", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    home = Path.home()
    return _first_existing((home / "work" / "db" / "memory.db",
                            home / "work" / "memory.db",
                            home / ".mnemos" / "memory.db"))


# What Mnemos calls DEFAULT_NAMESPACE: where it writes when no namespace is set.
DEFAULT_MEMORY_NAMESPACE = "default"


def memory_namespace() -> str | None:
    """The one Mnemos namespace Layer 5 reads: KAIROS_MEMORY_NAMESPACE, config
    `memory_namespace`, MNEMOS_NAMESPACE, else Mnemos's own default. None
    when the config file exists and cannot be read: the namespace it names
    is unknown then, and reading `default` or MNEMOS_NAMESPACE in its place
    would be a guess. Only KAIROS_MEMORY_NAMESPACE outranks the file."""
    explicit = os.environ.get("KAIROS_MEMORY_NAMESPACE", "").strip()
    if explicit:
        return explicit
    if config_error():
        return None
    ns = setting("memory_namespace") or os.environ.get("MNEMOS_NAMESPACE", "").strip()
    return ns or DEFAULT_MEMORY_NAMESPACE


def memory_namespace_check() -> dict | None:
    """Does the namespace Kairos reads hold anything in the store it reads?

    Returns None when there is nothing to say: no memory store (Kairos runs
    fine without Mnemos), a store that cannot be read, a store without a
    namespace column, or a namespace that holds active memories. Otherwise
    {"namespace", "path", "others": {name: active count}} for a namespace
    that is empty while other namespaces are not, which is what a renamed
    or never-configured namespace looks like. self:* namespaces are never
    counted. Opens the store read-only, never creates it and leaves no
    -wal/-shm files beside it.
    """
    import sqlite3
    from urllib.parse import quote
    namespace = memory_namespace()
    if namespace is None:
        return None
    if config_error() and not os.environ.get("KAIROS_MEMORY_DB", "").strip():
        return None
    try:
        path = memory_db_path().expanduser().resolve()
        if not path.is_file():
            return None
        with open(path, "rb") as f:
            header = f.read(20)
        if len(header) < 20 or not header.startswith(b"SQLite format 3\x00"):
            return None
        uri = f"file:{quote(str(path))}?mode=ro"
        # A WAL store with no -wal file has no writer; without immutable,
        # SQLite would create -wal and -shm just to read it.
        if header[18] == 2 and header[19] == 2 and not Path(f"{path}-wal").exists():
            uri += "&immutable=1"
        conn = sqlite3.connect(uri, uri=True, timeout=0.25)
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        return None
    try:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(memories)").fetchall()}
        if "namespace" not in columns:
            return None
        active = " WHERE status='active'" if "status" in columns else ""
        counts = {str(r[0]): r[1] for r in conn.execute(
            f"SELECT namespace, COUNT(*) FROM memories{active} GROUP BY namespace").fetchall()
            if r[0] is not None and not str(r[0]).lower().startswith("self:")}
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if counts.get(namespace, 0) > 0:
        return None
    others = {k: v for k, v in counts.items() if k != namespace}
    if not others:
        return None
    return {"namespace": namespace, "path": str(path), "others": others}


def tasks_db_path() -> Path:
    explicit = setting("tasks_db")
    if explicit:
        return Path(explicit).expanduser()
    home = Path.home()
    return _first_existing((home / "work" / "db" / "tasks.db",
                            home / "work" / "tasks.db"))


def parse_payload(raw: str) -> dict:
    try:
        return json.loads(raw)
    except Exception:
        return {}


def is_task_notification(payload: dict) -> bool:
    prompt = payload.get("prompt") or ""
    return "<task-notification>" in prompt


def is_subagent_transcript(path: Path, root: Path | None = None) -> bool:
    """Subagent runs are written to <session>/subagents/*.jsonl. They hold an
    agent's working history, not the user's, so nothing here reads them.
    With `root`, only the directories below it are considered."""
    try:
        parts = path.relative_to(root).parts if root is not None else path.parts
    except ValueError:
        parts = path.parts
    return "subagents" in parts[:-1]


# Bounds for the search by content in find_transcript, which runs on the
# first prompt of every new session.
FALLBACK_FILES = 20
FALLBACK_TAIL_BYTES = 65536


def _tail_belongs_to(path: Path, session_id: str) -> bool:
    """True when the last event in the transcript that names a session names
    this one."""
    try:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - FALLBACK_TAIL_BYTES))
            lines = f.read().splitlines()
    except OSError:
        return False
    for line in reversed(lines):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("sessionId"):
            return event["sessionId"] == session_id
    return False


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def find_transcript(payload: dict | None = None) -> Path | None:
    """This session's transcript, or None. None is the normal answer on the
    first prompt of a session, whose file is not written yet, and callers
    read it as session-start."""
    home = Path.home() / ".claude" / "projects"
    if not home.exists():
        return None

    session_id = (
        os.environ.get("CLAUDE_SESSION_ID", "").strip()
        or str((payload or {}).get("session_id") or "").strip()
    )
    # Without a session identity we are most likely a foreign harness (Grok,
    # Codex without adapter); no transcript here is known to be its own.
    if not session_id:
        return None
    # The id comes from outside: it is compared with file names, never put
    # into a glob pattern or a path.
    transcripts = [p for p in home.rglob("*.jsonl") if not is_subagent_transcript(p, home)]
    for jsonl in transcripts:
        if jsonl.name == f"{session_id}.jsonl":
            return jsonl

    # The file may have been renamed or rotated. Another file counts only if
    # its own events carry this session id: being the newest proves nothing,
    # and a new session would take over the cadence of a concurrent one.
    cutoff = time.time() - TRANSCRIPT_MAX_IDLE_SECONDS
    recent = [(m, p) for p in transcripts if (m := _mtime(p)) > cutoff]
    recent.sort(key=lambda item: item[0], reverse=True)
    for _, candidate in recent[:FALLBACK_FILES]:
        if _tail_belongs_to(candidate, session_id):
            return candidate
    return None


# --- Thread-ring history backend -------------------------------------------
#
# Claude Code writes transcripts under ~/.claude/projects, so the transcript
# backend above can read prompt history for free. Other harnesses (Codex CLI
# via adapters/codex/) have no such transcripts; for them, prompt timestamps
# are kept in a small per-thread ring under the kit state dir. Hooks only READ
# the ring (all hooks in one prompt's chain must see identical prior state);
# the harness adapter calls ring_record() exactly once per prompt, after the
# hook chain has run.
#
# Select with KAIROS_HISTORY_BACKEND=ring (default: transcript, unchanged).
# Thread identity comes from payload["session_id"] or KAIROS_THREAD_ID.

RING_LIMIT = 20
RING_DIR_NAME = "thread-rings"


def ring_stale_seconds() -> int:
    # At least an hour: zero or less would prune the rings of live threads.
    return _bounded_int(setting("ring_stale_seconds"), 30 * 86400, 3600, TEN_YEARS_SECONDS)


def history_backend() -> str:
    return (setting("history_backend", "transcript") or "transcript").strip().lower()


def state_dir() -> Path:
    legacy = os.environ.get("CLAUDE_KIT_STATE_DIR", "").strip()
    if legacy:
        return Path(legacy).expanduser()
    return Path(setting("state_dir", str(Path.home() / ".claude" / "state"))).expanduser()


def resolve_thread_id(payload: dict | None) -> str:
    # Payload first (session_id, then Grok's camelCase sessionId), then env:
    # the explicit kit var, then per-harness session vars.
    candidates = [
        (payload or {}).get("session_id"),
        (payload or {}).get("sessionId"),
        os.environ.get("KAIROS_THREAD_ID"),
        os.environ.get("GROK_SESSION_ID"),
        os.environ.get("CODEX_THREAD_ID"),
        os.environ.get("CLAUDE_SESSION_ID"),
    ]
    for value in candidates:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _ring_path(thread_id: str) -> Path:
    # Hash the thread id: external harnesses control its content, so it never
    # touches the filesystem as a raw name.
    digest = hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:16]
    return state_dir() / RING_DIR_NAME / f"{digest}.json"


def _ring_read(thread_id: str) -> dict:
    try:
        data = json.loads(_ring_path(thread_id).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _parse_stamps(raw, limit: int) -> list[datetime]:
    stamps = []
    for item in raw if isinstance(raw, list) else []:
        try:
            dt = datetime.fromisoformat(str(item))
        except Exception:
            continue
        if dt.tzinfo is not None:
            stamps.append(dt)
    stamps.sort()
    return stamps[-limit:]


def ring_load(thread_id: str, limit: int = RING_LIMIT) -> list[datetime]:
    """Prior prompt timestamps for a thread, oldest first. Corrupt or missing
    state degrades to an empty list (session-start)."""
    if not thread_id:
        return []
    return _parse_stamps(_ring_read(thread_id).get("timestamps"), limit)


def ring_load_replies(thread_id: str, limit: int = RING_LIMIT) -> list[datetime]:
    """Assistant turn-end timestamps for a thread, oldest first. Empty unless
    the harness runs hooks/turn-end.py, in which case cadence can classify on
    the user's own gap instead of prompt-to-prompt."""
    if not thread_id:
        return []
    return _parse_stamps(_ring_read(thread_id).get("replies"), limit)


def _ring_append(thread_id: str, key: str, when: datetime | None) -> None:
    if not thread_id:
        return
    when = when or datetime.now(timezone.utc)
    path = _ring_path(thread_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = _ring_read(thread_id)
        stamps = _parse_stamps(data.get(key), RING_LIMIT)
        stamps.append(when)
        data[key] = [t.isoformat() for t in stamps[-RING_LIMIT:]]
        tmp = path.parent / f"{path.name}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        return
    _prune_stale_rings(path.parent, keep=path)


def ring_record(thread_id: str, when: datetime | None = None) -> None:
    """Append one prompt timestamp to the thread ring, atomically. Call ONCE
    per prompt, after the hook chain has read the previous state."""
    _ring_append(thread_id, "timestamps", when)


def ring_record_reply(thread_id: str, when: datetime | None = None) -> None:
    """Append one assistant turn-end timestamp. Called by hooks/turn-end.py."""
    _ring_append(thread_id, "replies", when)


def _prune_stale_rings(ring_dir: Path, keep: Path | None = None) -> None:
    cutoff = time.time() - ring_stale_seconds()
    try:
        for f in ring_dir.glob("*.json"):
            if keep is not None and f == keep:
                continue
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except FileNotFoundError:
                continue
    except Exception:
        return


# Claude Code writes several things as type "user" that the user never typed:
# subagent kickoff prompts (isSidechain), injected context and subagent
# hand-backs (isMeta), and compaction summaries (isCompactSummary). Counting
# them made a hand-back look like a prompt sent seconds after the last one.
NON_PROMPT_FLAGS = ("isSidechain", "isMeta", "isCompactSummary")


def is_real_user_prompt(event: dict) -> bool:
    if event.get("type") != "user":
        return False
    if any(event.get(flag) for flag in NON_PROMPT_FLAGS):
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


def _event_time(event: dict) -> datetime | None:
    ts = event.get("timestamp")
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except Exception:
        return None


def collect_turn_timestamps(transcript: Path, limit: int = 20) -> tuple[list[datetime], list[datetime]]:
    """(prompts, replies): real user prompts and every assistant event, each
    oldest first. Claude Code stamps every assistant record, so the last
    assistant event before a prompt is when the previous turn ended, which is
    what the user's own gap is measured from. Replies are trimmed to those
    since the oldest kept prompt."""
    prompts, replies = [], []
    try:
        with open(transcript, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if not isinstance(e, dict):
                    continue
                if is_real_user_prompt(e):
                    dt = _event_time(e)
                    if dt is not None:
                        prompts.append(dt)
                elif e.get("type") == "assistant" and not e.get("isSidechain"):
                    dt = _event_time(e)
                    if dt is not None:
                        replies.append(dt)
    except FileNotFoundError:
        return [], []
    prompts.sort()
    prompts = prompts[-limit:]
    replies.sort()
    if prompts:
        replies = [r for r in replies if r >= prompts[0]]
    return prompts, replies


def collect_user_prompt_timestamps(transcript: Path, limit: int = 20) -> list[datetime]:
    return collect_turn_timestamps(transcript, limit)[0]


def humanize_gap(seconds: float) -> str:
    if seconds < 60:
        return f"{int(seconds)}s"
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    return f"{h}h{m:02d}m" if m else f"{h}h"


def tod_bucket(local_dt: datetime) -> str:
    h = local_dt.hour
    if 0 <= h < 5:
        return "late-night"
    if 5 <= h < 9:
        return "early-morning"
    if 9 <= h < 12:
        return "morning"
    if 12 <= h < 14:
        return "midday"
    if 14 <= h < 18:
        return "afternoon"
    if 18 <= h < 22:
        return "evening"
    return "night"


def user_gaps(prompts: list[datetime], replies: list[datetime], now: datetime
              ) -> tuple[list[float], str | None, float | None]:
    """Gaps for classification, newest first, measured from the user's side.

    Entry 0 is the gap before the prompt being submitted now; entry i is the
    gap before prompt -i. Each gap runs from the assistant's last reply in
    that interval when one exists, else from the previous prompt. The basis
    ("reply" or "turn") describes entry 0 only: it is the honest label for
    whether the current cadence reading is the user's own pause or includes
    the assistant's working time. The third value is the raw prompt-to-prompt
    gap for display. Empty history returns ([], None, None)."""
    if not prompts:
        return [], None, None
    replies = sorted(replies)
    turn_gap = (now - prompts[-1]).total_seconds()
    last_reply = replies[-1] if replies else None
    if last_reply is not None and last_reply > prompts[-1]:
        gaps = [(now - last_reply).total_seconds()]
        basis = "reply"
    else:
        gaps = [turn_gap]
        basis = "turn"
    for i in range(len(prompts) - 1, 0, -1):
        prev_prompt, this_prompt = prompts[i - 1], prompts[i]
        between = [r for r in replies if prev_prompt < r < this_prompt]
        anchor = max(between) if between else prev_prompt
        gaps.append((this_prompt - anchor).total_seconds())
    return gaps, basis, turn_gap


def classify_cadence(gaps_seconds: list[float]) -> str:
    if not gaps_seconds:
        return "session-start"
    last = gaps_seconds[0]
    if last >= 6 * 3600:
        return "resumed-after-long-gap"
    if last >= 2 * 3600:
        return "resumed-after-break"
    if last < 30:
        return "very-rapid-fire"
    if last < 90 and len(gaps_seconds) >= 3 and sum(gaps_seconds[:3]) / 3 < 120:
        return "rapid-fire"
    if last < 300:
        return "active-collaboration"
    if last < 1800:
        return "reflective-pace"
    return "spaced-work"


def classify_phase(gaps_seconds: list[float], cross_day: bool) -> str:
    if not gaps_seconds:
        return "session-start"
    last = gaps_seconds[0]
    if cross_day and last >= 4 * 3600:
        return "resumed-after-overnight"
    if last >= 6 * 3600:
        return "interruption-pivot"
    if last >= 60 * 60:
        return "resumed-after-pause"
    return "continuing"


def compute_state(payload: dict | None = None) -> dict:
    """Return canonical state dict consumed by all temporal hooks.

    Keys: transcript_available, prompts_count, now_utc, now_local, now_str,
    tod, gap_seconds, gap_str, gap_basis, reply_gap_seconds, reply_gap_str,
    turn_gap_seconds, turn_gap_str, cross_day, cadence, phase, gaps_seconds,
    prompt_text.

    gap_seconds is the user's gap (since the assistant's last reply when that
    timestamp exists, else since the previous prompt) and is what cadence and
    phase classify on; gap_basis says which. turn_gap_seconds is always the
    raw prompt-to-prompt measurement.
    """
    now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone()
    state = {
        "transcript_available": False,
        "prompts_count": 0,
        "now_utc": now_utc,
        "now_local": now_local,
        "now_str": f"{DOW[now_local.weekday()]}_{now_local.strftime('%H:%M_%Z')}",
        "tod": tod_bucket(now_local),
        "gap_seconds": None,
        "gap_str": None,
        "gap_basis": None,
        "reply_gap_seconds": None,
        "reply_gap_str": None,
        "turn_gap_seconds": None,
        "turn_gap_str": None,
        "cross_day": False,
        "cadence": "session-start",
        "phase": "session-start",
        "gaps_seconds": [],
        "prompt_text": (payload or {}).get("prompt") or "",
    }

    if history_backend() == "ring":
        # The ring is available by construction; an empty one is session-start.
        state["transcript_available"] = True
        thread_id = resolve_thread_id(payload)
        prompts = ring_load(thread_id)
        state["prompts_count"] = len(prompts)
        if not prompts:
            return state
        return _apply_prompt_history(state, prompts, ring_load_replies(thread_id), now_utc, now_local)

    transcript = find_transcript(payload)
    if not transcript:
        return state
    state["transcript_available"] = True

    prompts, replies = collect_turn_timestamps(transcript)
    state["prompts_count"] = len(prompts)
    if not prompts:
        return state
    return _apply_prompt_history(state, prompts, replies, now_utc, now_local)


def _apply_prompt_history(
    state: dict, prompts: list[datetime], replies: list[datetime],
    now_utc: datetime, now_local: datetime,
) -> dict:
    gaps, basis, turn_gap = user_gaps(prompts, replies, now_utc)

    last_gap = gaps[0]
    last_prompt_local = prompts[-1].astimezone()
    cross_day = last_prompt_local.date() != now_local.date()

    state["gap_seconds"] = last_gap
    state["gap_str"] = humanize_gap(last_gap)
    state["gap_basis"] = basis
    state["turn_gap_seconds"] = turn_gap
    state["turn_gap_str"] = humanize_gap(turn_gap)
    if basis == "reply":
        state["reply_gap_seconds"] = last_gap
        state["reply_gap_str"] = state["gap_str"]
    state["cross_day"] = cross_day
    state["cadence"] = classify_cadence(gaps)
    state["phase"] = classify_phase(gaps, cross_day)
    state["gaps_seconds"] = gaps
    return state
