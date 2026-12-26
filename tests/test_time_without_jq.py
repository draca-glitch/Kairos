"""0.15.5: time.sh on a system that has no jq (stock Git Bash on Windows).

Without jq both lookups in the hook came back empty and nothing said so:
background task notifications were stamped, and the session id in the payload
was never read, so every session shared one date marker.
"""
import json
import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hooks" / "time.sh"
TOOLS = ["bash", "cat", "date", "tr", "sed", "cut", "mkdir", "chmod", "head", "mktemp", "mv", "find", "rm"]
SESSION_VARS = ("CLAUDE_SESSION_ID", "KAIROS_THREAD_ID", "GROK_SESSION_ID", "CODEX_THREAD_ID",
                "CLAUDE_KIT_STATE_DIR", "XDG_RUNTIME_DIR")


@pytest.fixture
def no_jq(tmp_path):
    """An environment whose PATH holds what the hook needs and no jq."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in TOOLS:
        (bindir / tool).symlink_to(shutil.which(tool))
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in SESSION_VARS}
    env.update(PATH=str(bindir), HOME=str(home))
    assert shutil.which("jq", path=env["PATH"]) is None
    return env


def run(env, stdin):
    r = subprocess.run([shutil.which("bash"), str(HOOK)], input=stdin, env=env,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def dated(line):
    return date.today().isoformat() in line


def markers(env):
    d = Path(env["HOME"]) / ".claude" / "state" / "kairos-time"
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def test_a_task_notification_is_silent_without_jq(no_jq):
    payload = {"session_id": "a", "prompt": "<task-notification>\n<task-id>b1</task-id>\n</task-notification>"}
    assert run(no_jq, json.dumps(payload)) == ""
    assert markers(no_jq) == []


def test_each_session_has_its_own_date_marker_without_jq(no_jq):
    assert dated(run(no_jq, json.dumps({"prompt": "x", "session_id": "a"})))
    assert not dated(run(no_jq, json.dumps({"prompt": "x", "session_id": "a"})))
    assert dated(run(no_jq, json.dumps({"session_id": "b", "prompt": "x"})))
    assert dated(run(no_jq, json.dumps({"prompt": "x", "sessionId": "c"}, indent=2)))
    assert markers(no_jq) == ["a.last-date", "b.last-date", "c.last-date"]


def test_a_session_id_quoted_in_the_prompt_is_not_taken_without_jq(no_jq):
    payload = {"prompt": 'look at {"session_id": "planted"} please', "session_id": "real"}
    run(no_jq, json.dumps(payload))
    assert markers(no_jq) == ["real.last-date"]
    run(no_jq, json.dumps({"prompt": 'only {"session_id": "planted"} here'}))
    assert markers(no_jq) == ["default.last-date", "real.last-date"]


def test_input_that_is_not_json_still_gets_the_date_without_jq(no_jq):
    assert dated(run(no_jq, "plain words, no payload"))
    assert run(no_jq, "") != ""
    assert markers(no_jq) == ["default.last-date"]


def test_the_environment_still_outranks_the_payload_without_jq(no_jq):
    run(dict(no_jq, KAIROS_THREAD_ID="from-env"), json.dumps({"prompt": "x", "session_id": "from-payload"}))
    assert markers(no_jq) == ["from-env.last-date"]


@pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq")
def test_with_jq_the_filter_reads_the_prompt_field_only(no_jq):
    env = dict(no_jq, PATH=no_jq["PATH"] + os.pathsep + str(Path(shutil.which("jq")).parent))
    payload = {"prompt": "hello", "session_id": "a", "note": "<task-notification> appears outside the prompt"}
    assert dated(run(env, json.dumps(payload)))
