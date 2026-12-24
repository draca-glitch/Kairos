"""0.15.4: numbers from the environment or the config that are not usable, and
session ids that are not plain names."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOKS = ROOT / "hooks"
sys.path.insert(0, str(HOOKS))
import temporal_lib  # noqa: E402

HUGE = "9" * 400


@pytest.fixture
def home(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith(("KAIROS_", "CLAUDE_KIT_", "MNEMOS_", "CLAUDE_SESSION", "GROK_", "CODEX_",
                           "XDG_")):
            monkeypatch.delenv(key)
    # One level down, so that an id with ".." in it stays inside tmp_path.
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("USERPROFILE", str(path))
    temporal_lib.reset_config_cache()
    yield path
    temporal_lib.reset_config_cache()


def run_hook(name: str, payload: dict, **env):
    return subprocess.run([sys.executable, str(HOOKS / name)], input=json.dumps(payload),
                          env=dict(os.environ, **env), capture_output=True, text=True, timeout=30)


def lib_value(expression: str, **env) -> str:
    r = subprocess.run([sys.executable, "-c", f"import temporal_lib; print({expression})"],
                       cwd=HOOKS, env=dict(os.environ, **env), capture_output=True, text=True,
                       timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


# --- the tracker's log rotation ---

def tracker_limits(**env) -> list[int]:
    code = ("import importlib.util as u; s = u.spec_from_file_location('t', 'temporal-routing-tracker.py'); "
            "m = u.module_from_spec(s); s.loader.exec_module(m); "
            "print(m.LOG_ROTATE_BYTES, m.LOG_KEEP_ROTATIONS)")
    r = subprocess.run([sys.executable, "-c", code], cwd=HOOKS, env=dict(os.environ, **env),
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return [int(v) for v in r.stdout.split()]


@pytest.mark.parametrize("name", ["CLAUDE_KIT_LOG_ROTATE_BYTES", "CLAUDE_KIT_LOG_KEEP_ROTATIONS"])
@pytest.mark.parametrize("raw", ["10MB", "", "1.5"])
def test_tracker_logs_with_a_bad_rotation_value(home, name, raw):
    r = run_hook("temporal-routing-tracker.py", {"tool_name": "Bash", "session_id": "s"},
                 **{name: raw})
    assert r.returncode == 0, r.stderr
    log = home / ".claude" / "state" / "temporal-routing-log.jsonl"
    assert json.loads(log.read_text())["tool"] == "Bash"
    assert tracker_limits(**{name: raw}) == [10 * 1024 * 1024, 3]


@pytest.mark.parametrize("raw, expected", [
    ("-1", [64 * 1024, 1]),
    ("0", [64 * 1024, 1]),
    (HUGE, [1024 ** 3, 100]),
])
def test_tracker_rotation_values_are_clamped(home, raw, expected):
    assert tracker_limits(CLAUDE_KIT_LOG_ROTATE_BYTES=raw,
                          CLAUDE_KIT_LOG_KEEP_ROTATIONS=raw) == expected


def test_tracker_rotation_values_in_range_are_used(home):
    assert tracker_limits(CLAUDE_KIT_LOG_ROTATE_BYTES="200000",
                          CLAUDE_KIT_LOG_KEEP_ROTATIONS="7") == [200000, 7]


# --- the other two numbers ---

@pytest.mark.parametrize("raw, expected", [("-5", "0"), (HUGE, str(3650 * 86400))])
def test_transcript_idle_seconds_are_clamped(home, raw, expected):
    assert lib_value("temporal_lib.TRANSCRIPT_MAX_IDLE_SECONDS",
                     CLAUDE_KIT_TRANSCRIPT_MAX_IDLE_SECONDS=raw) == expected


def test_huge_idle_seconds_do_not_break_the_state_line(home):
    (home / ".claude" / "projects" / "p").mkdir(parents=True)
    (home / ".claude" / "projects" / "p" / "other.jsonl").write_text("{}\n")
    r = run_hook("temporal-state.py", {"session_id": "new", "prompt": "hi"},
                 CLAUDE_KIT_TRANSCRIPT_MAX_IDLE_SECONDS=HUGE)
    assert r.returncode == 0 and "session-start" in r.stdout, r.stderr


@pytest.mark.parametrize("raw", ["-1", "0", HUGE])
def test_ring_stale_seconds_keep_the_rings_of_live_threads(home, monkeypatch, raw):
    monkeypatch.setenv("KAIROS_RING_STALE_SECONDS", raw)
    temporal_lib.ring_record("one")
    ring = next((home / ".claude" / "state" / "thread-rings").glob("*.json"))
    recent = time.time() - 60
    os.utime(ring, (recent, recent))
    temporal_lib.ring_record("two")
    assert len(temporal_lib.ring_load("one")) == 1


# --- session ids ---

def write_transcript(path: Path, session_id: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "type": "user", "message": {"role": "user", "content": "hello"},
        "timestamp": "2026-12-24T06:00:00Z", "sessionId": session_id}) + "\n")
    return path


@pytest.mark.parametrize("session_id", ["*", "?bc", "[a]bc", "a*", "**"])
def test_a_pattern_as_session_id_matches_no_other_session(home, session_id):
    write_transcript(home / ".claude" / "projects" / "p" / "abc.jsonl", "abc")
    assert temporal_lib.find_transcript({"session_id": session_id}) is None


def test_a_session_id_with_pattern_characters_finds_its_own_file(home):
    projects = home / ".claude" / "projects" / "p"
    write_transcript(projects / "a1.jsonl", "a1")
    own = write_transcript(projects / "a[1].jsonl", "a[1]")
    assert temporal_lib.find_transcript({"session_id": "a[1]"}) == own


def test_a_session_id_cannot_leave_the_projects_directory(home, tmp_path):
    (home / ".claude" / "projects" / "p").mkdir(parents=True)
    write_transcript(tmp_path / "outside.jsonl", "x")
    for session_id in ("../../../outside", str(tmp_path / "outside")):
        assert temporal_lib.find_transcript({"session_id": session_id}) is None


def test_tracker_keeps_the_configured_state_dir_beside_an_older_library(home, tmp_path):
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "temporal-routing-tracker.py").write_text((HOOKS / "temporal-routing-tracker.py").read_text())
    (hooks / "temporal_lib.py").write_text(
        f"from pathlib import Path\ndef state_dir(): return Path({str(tmp_path / 'state')!r})\n")
    r = subprocess.run([sys.executable, str(hooks / "temporal-routing-tracker.py")],
                       input='{"tool_name": "Bash"}', env=dict(os.environ), capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "state" / "temporal-routing-log.jsonl").exists()


def test_adapters_turn_a_non_string_session_id_into_text():
    import importlib.util
    for name in ("codex", "grok"):
        spec = importlib.util.spec_from_file_location(
            f"adapter_{name}", f"adapters/{name}/kairos-user-prompt.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert mod.resolve_session_id({"session_id": 12345}) == "12345"
