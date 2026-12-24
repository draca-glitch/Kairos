"""0.15.0: Kairos reads Mnemos's `default` namespace when none is configured,
and says so when the namespace it reads is empty beside populated ones.

Kairos without Mnemos stays silent: no store is not a fault.
"""

import importlib.util
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hooks"))
import temporal_lib  # noqa: E402

KEYS = ("KAIROS_MEMORY_NAMESPACE", "MNEMOS_NAMESPACE", "KAIROS_MEMORY_DB", "MNEMOS_DB",
        "KAIROS_TASKS_DB")


def _store(path: Path, rows, namespaced=True):
    conn = sqlite3.connect(path)
    ns_col = "namespace TEXT, " if namespaced else ""
    conn.execute(f"CREATE TABLE memories (id INTEGER PRIMARY KEY, {ns_col}content TEXT, "
                 "project TEXT, type TEXT, status TEXT DEFAULT 'active', valid_until TEXT)")
    for namespace, status in rows:
        if namespaced:
            conn.execute("INSERT INTO memories(namespace, content, status) VALUES (?, 'x', ?)",
                         (namespace, status))
        else:
            conn.execute("INSERT INTO memories(content, status) VALUES ('x', ?)", (status,))
    conn.commit()
    conn.close()


@pytest.fixture
def env(tmp_path, monkeypatch):
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("KAIROS_CONFIG", str(tmp_path / "no-config.json"))
    monkeypatch.setenv("KAIROS_MEMORY_DB", str(tmp_path / "memory.db"))
    monkeypatch.setenv("HOME", str(tmp_path))
    temporal_lib.reset_config_cache()
    yield tmp_path
    temporal_lib.reset_config_cache()


def test_default_is_the_fallback_after_the_configured_names(env, monkeypatch):
    assert temporal_lib.memory_namespace() == "default"
    monkeypatch.setenv("MNEMOS_NAMESPACE", "bob")
    assert temporal_lib.memory_namespace() == "bob"
    monkeypatch.setenv("KAIROS_MEMORY_NAMESPACE", "alice")
    assert temporal_lib.memory_namespace() == "alice"


def test_no_store_is_nothing_to_report(env):
    assert temporal_lib.memory_namespace_check() is None


def test_an_empty_file_or_a_non_database_is_nothing_to_report(env):
    (env / "memory.db").write_bytes(b"")
    assert temporal_lib.memory_namespace_check() is None
    (env / "memory.db").write_bytes(b"not a database, just bytes" * 50)
    assert temporal_lib.memory_namespace_check() is None


def test_a_store_without_a_namespace_column_is_nothing_to_report(env):
    _store(env / "memory.db", [(None, "active")], namespaced=False)
    assert temporal_lib.memory_namespace_check() is None


def test_a_populated_namespace_is_nothing_to_report(env):
    _store(env / "memory.db", [("default", "active"), ("alice", "active")])
    assert temporal_lib.memory_namespace_check() is None


def test_an_empty_store_is_nothing_to_report(env):
    _store(env / "memory.db", [])
    assert temporal_lib.memory_namespace_check() is None


def test_an_empty_namespace_beside_populated_ones_is_reported(env):
    _store(env / "memory.db", [("alice", "active"), ("alice", "active"), ("bob", "active"),
                               ("default", "archived"), ("self:agent", "active")])
    found = temporal_lib.memory_namespace_check()
    assert found["namespace"] == "default"
    assert found["others"] == {"alice": 2, "bob": 1}


def test_only_self_namespaces_beside_it_is_nothing_to_report(env):
    _store(env / "memory.db", [("self:agent", "active")])
    assert temporal_lib.memory_namespace_check() is None


def test_the_check_leaves_no_files_behind(env):
    temporal_lib.memory_namespace_check()
    assert not (env / "memory.db").exists()


def _server():
    spec = importlib.util.spec_from_file_location("temporal_future", ROOT / "mcp" / "temporal-future.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_server_says_so_without_naming_the_other_namespaces(env):
    _store(env / "memory.db", [("alice", "active"), ("bob", "active")])
    result = _server().tool_temporal_future_query({"horizon_days": 7})
    mems = result["expiring_memories"]
    assert mems["available"] and mems["namespace"] == "default" and mems["count"] == 0
    line = next(h for h in result["highlights"] if "holds no active memories" in h)
    assert "2 other namespace(s)" in line
    assert "alice" not in line and "bob" not in line


def test_the_server_is_quiet_when_the_namespace_is_populated(env):
    _store(env / "memory.db", [("default", "active"), ("alice", "active")])
    result = _server().tool_temporal_future_query({"horizon_days": 7})
    assert "namespace_note" not in result["expiring_memories"]


def _install(home: Path, extra_env=None):
    environ = {k: v for k, v in os.environ.items() if k not in KEYS}
    environ.update(HOME=str(home), KAIROS_CONFIG=str(home / "no-config.json"))
    environ.update(extra_env or {})
    return subprocess.run([str(ROOT / "install.sh"), str(home / ".claude")],
                          capture_output=True, text=True, timeout=60, env=environ)


def test_install_without_mnemos_prints_no_note(tmp_path):
    result = _install(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "NOTE" not in result.stdout


def test_install_notes_a_namespace_that_holds_nothing(tmp_path):
    db = tmp_path / "memory.db"
    _store(db, [("alice", "active")])
    result = _install(tmp_path, {"KAIROS_MEMORY_DB": str(db)})
    assert result.returncode == 0, result.stderr
    assert "NOTE" in result.stdout and "'default'" in result.stdout and "alice (1)" in result.stdout
    assert "NOTE" not in _install(tmp_path, {"KAIROS_MEMORY_DB": str(db),
                                             "KAIROS_MEMORY_NAMESPACE": "alice"}).stdout


def test_install_survives_a_store_it_cannot_read(tmp_path):
    db = tmp_path / "memory.db"
    db.write_bytes(b"garbage" * 500)
    result = _install(tmp_path, {"KAIROS_MEMORY_DB": str(db)})
    assert result.returncode == 0, result.stderr
    assert "NOTE" not in result.stdout


# --- 0.15.1: a config file that cannot be read gives no fallback ---

def test_a_broken_config_gives_no_default_namespace(env, monkeypatch):
    broken = env / "config.json"
    broken.write_text("{ not json")
    monkeypatch.setenv("KAIROS_CONFIG", str(broken))
    temporal_lib.reset_config_cache()
    assert temporal_lib.config_error()
    assert temporal_lib.memory_namespace() is None
    _store(env / "memory.db", [("alice", "active")])
    assert temporal_lib.memory_namespace_check() is None
    result = _server().tool_temporal_future_query({"horizon_days": 7})
    mems = result["expiring_memories"]
    assert mems["withheld"] and not mems["available"] and "expiring" not in mems
    assert any("config file could not be read" in h for h in result["highlights"])


def test_a_config_that_is_not_an_object_is_broken_too(env, monkeypatch):
    odd = env / "config.json"
    odd.write_text('["default"]')
    monkeypatch.setenv("KAIROS_CONFIG", str(odd))
    temporal_lib.reset_config_cache()
    assert temporal_lib.memory_namespace() is None


def test_an_environment_namespace_still_wins_over_a_broken_config(env, monkeypatch):
    broken = env / "config.json"
    broken.write_text("{ not json")
    monkeypatch.setenv("KAIROS_CONFIG", str(broken))
    monkeypatch.setenv("KAIROS_MEMORY_NAMESPACE", "alice")
    temporal_lib.reset_config_cache()
    assert temporal_lib.memory_namespace() == "alice"


def test_a_missing_config_is_not_an_error(env):
    assert temporal_lib.config_error() is None
    assert temporal_lib.memory_namespace() == "default"


def test_install_does_not_import_a_module_planted_beside_it(tmp_path):
    work = tmp_path / "cwd"
    work.mkdir()
    (work / "sqlite3.py").write_text("raise SystemExit('planted module ran')\n")
    db = tmp_path / "memory.db"
    _store(db, [("alice", "active")])
    environ = {k: v for k, v in os.environ.items() if k not in KEYS}
    environ.update(HOME=str(tmp_path), KAIROS_CONFIG=str(tmp_path / "no-config.json"),
                   KAIROS_MEMORY_DB=str(db), PYTHONPATH=str(work))
    result = subprocess.run([str(ROOT / "install.sh"), str(tmp_path / ".claude")],
                            capture_output=True, text=True, timeout=60, env=environ, cwd=work)
    assert result.returncode == 0, result.stderr
    assert "planted" not in result.stdout + result.stderr
    assert "alice (1)" in result.stdout


# --- 0.15.2: private areas and projects, and MNEMOS_NAMESPACE, on a broken config ---

def _tasks(path: Path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, area TEXT, "
                 "status TEXT DEFAULT 'pending', priority TEXT DEFAULT 'normal', due_date TEXT, "
                 "category TEXT)")
    conn.execute("INSERT INTO tasks(title, area, due_date) VALUES ('t', 'secret-area', date('now','-1 day'))")
    conn.commit()
    conn.close()


def _break_config(env, monkeypatch):
    broken = env / "config.json"
    broken.write_text('{"private_areas": "secret-*", ')
    monkeypatch.setenv("KAIROS_CONFIG", str(broken))
    temporal_lib.reset_config_cache()


def test_mnemos_namespace_does_not_stand_in_for_a_broken_config(env, monkeypatch):
    _break_config(env, monkeypatch)
    monkeypatch.setenv("MNEMOS_NAMESPACE", "bob")
    assert temporal_lib.memory_namespace() is None
    _store(env / "memory.db", [("bob", "active")])
    mems = _server().tool_temporal_future_query({"horizon_days": 7})["expiring_memories"]
    assert mems["withheld"] and "expiring" not in mems


def test_a_broken_config_shows_no_tasks(env, monkeypatch):
    _tasks(env / "tasks.db")
    monkeypatch.setenv("KAIROS_TASKS_DB", str(env / "tasks.db"))
    _break_config(env, monkeypatch)
    server = _server()
    result = server.tool_temporal_future_query({"horizon_days": 7})
    assert result["tasks"]["available"] is False
    assert result["tasks"]["reason"] == "kairos config unreadable"
    assert "secret-area" not in str(result)
    assert "secret-area" not in str(server.tool_temporal_obligations_for({"area": "nope"}))


def test_a_broken_config_with_an_environment_namespace_still_hides_projects(env, monkeypatch):
    _break_config(env, monkeypatch)
    monkeypatch.setenv("KAIROS_MEMORY_NAMESPACE", "alice")
    _store(env / "memory.db", [("alice", "active")])
    mems = _server().tool_temporal_future_query({"horizon_days": 7})["expiring_memories"]
    assert mems["withheld"] and not mems["available"]
    monkeypatch.setenv("KAIROS_PRIVATE_PROJECTS", "diary")
    mems = _server().tool_temporal_future_query({"horizon_days": 7})["expiring_memories"]
    assert mems["available"] and mems["namespace"] == "alice"


def test_the_environment_can_name_private_areas_over_a_broken_config(env, monkeypatch):
    _tasks(env / "tasks.db")
    monkeypatch.setenv("KAIROS_TASKS_DB", str(env / "tasks.db"))
    _break_config(env, monkeypatch)
    monkeypatch.setenv("KAIROS_PRIVATE_AREAS", "secret-*")
    result = _server().tool_temporal_future_query({"horizon_days": 7})
    assert result["tasks"]["available"] is True
    assert result["tasks"]["counts"]["overdue"] == 0
