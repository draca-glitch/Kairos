#!/usr/bin/env python3
"""
Unit tests for mcp/temporal-future.py (Layer 5).

Strategy: build a temporary sqlite tasks database with rows at known
relative-to-today dates, then exercise the query functions. Memory DB
is left absent in most tests to verify graceful degradation; one case
exercises both DBs together.

Run:
  python3 -m unittest tests.test_temporal_future
"""

import importlib.util
import os
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "temporal_future", REPO_ROOT / "mcp" / "temporal-future.py"
)


_SAVED_CONFIG = None
_CONFIG_DIR = None


def setUpModule():
    # The caller's own ~/.config/kairos/config.json must not decide a test.
    global _SAVED_CONFIG, _CONFIG_DIR
    _SAVED_CONFIG = os.environ.get("KAIROS_CONFIG")
    _CONFIG_DIR = tempfile.TemporaryDirectory()
    config = Path(_CONFIG_DIR.name) / "config.json"
    config.write_text("{}")
    os.environ["KAIROS_CONFIG"] = str(config)


def tearDownModule():
    _CONFIG_DIR.cleanup()
    if _SAVED_CONFIG is None:
        os.environ.pop("KAIROS_CONFIG", None)
    else:
        os.environ["KAIROS_CONFIG"] = _SAVED_CONFIG


def _load_module(tasks_db: Path, memory_db: Path):
    """Reload the module with env vars pointing at fresh sqlite paths."""
    os.environ["KAIROS_TASKS_DB"] = str(tasks_db)
    os.environ["KAIROS_MEMORY_DB"] = str(memory_db)
    mod = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(mod)
    return mod


def _make_tasks_db(path: Path, rows: list[dict]) -> None:
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            area TEXT NOT NULL,
            priority TEXT DEFAULT 'medium',
            status TEXT DEFAULT 'open',
            due_date TEXT
        )
    """)
    for r in rows:
        conn.execute(
            "INSERT INTO tasks(title, area, priority, status, due_date) VALUES (?, ?, ?, ?, ?)",
            (r["title"], r["area"], r.get("priority", "medium"), r.get("status", "open"), r.get("due_date")),
        )
    conn.commit()
    conn.close()


def _make_memory_db(path: Path, rows: list[dict]) -> None:
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content TEXT,
            project TEXT,
            type TEXT DEFAULT 'fact',
            status TEXT DEFAULT 'active',
            valid_until TEXT
        )
    """)
    for r in rows:
        conn.execute(
            "INSERT INTO memories(content, project, type, status, valid_until) VALUES (?, ?, ?, ?, ?)",
            (r["content"], r.get("project", "personal"), r.get("type", "fact"),
             r.get("status", "active"), r.get("valid_until")),
        )
    conn.commit()
    conn.close()


def _iso_offset(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


class TestFutureQueryWithRealTasks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tasks_db = Path(self.tmp.name) / "tasks.db"
        self.memory_db = Path(self.tmp.name) / "missing.db"  # intentionally absent
        _make_tasks_db(self.tasks_db, [
            {"title": "Overdue high", "area": "club", "priority": "high", "due_date": _iso_offset(-10)},
            {"title": "Overdue med", "area": "club", "priority": "medium", "due_date": _iso_offset(-3)},
            {"title": "Due today",  "area": "club", "priority": "medium", "due_date": _iso_offset(0)},
            {"title": "Tomorrow",   "area": "club", "priority": "medium", "due_date": _iso_offset(1)},
            {"title": "In 5 days",  "area": "work-site-b", "priority": "low", "due_date": _iso_offset(5)},
            {"title": "Out of horizon", "area": "club", "priority": "low", "due_date": _iso_offset(30)},
            {"title": "Closed",     "area": "club", "status": "done", "due_date": _iso_offset(-5)},
        ])
        self.mod = _load_module(self.tasks_db, self.memory_db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_horizon_filters_correctly(self):
        result = self.mod.tool_temporal_future_query({"horizon_days": 7})
        counts = result["tasks"]["counts"]
        self.assertEqual(counts["overdue"], 2)
        self.assertEqual(counts["due_today"], 1)
        self.assertEqual(counts["upcoming_in_horizon"], 2)

    def test_done_tasks_excluded(self):
        result = self.mod.tool_temporal_future_query({"horizon_days": 60})
        all_titles = (
            [t["title"] for t in result["tasks"]["overdue"]]
            + [t["title"] for t in result["tasks"]["due_today"]]
            + [t["title"] for t in result["tasks"]["upcoming"]]
        )
        self.assertNotIn("Closed", all_titles)

    def test_days_until_computed(self):
        result = self.mod.tool_temporal_future_query({"horizon_days": 7})
        for t in result["tasks"]["overdue"]:
            self.assertLess(t["days_until"], 0)
        for t in result["tasks"]["due_today"]:
            self.assertEqual(t["days_until"], 0)
        for t in result["tasks"]["upcoming"]:
            self.assertGreater(t["days_until"], 0)

    def test_highlights_include_overdue_count(self):
        result = self.mod.tool_temporal_future_query({"horizon_days": 7})
        joined = " ".join(result["highlights"])
        self.assertIn("overdue", joined)
        self.assertIn("high-priority", joined)

    def test_highlights_include_due_today(self):
        result = self.mod.tool_temporal_future_query({"horizon_days": 7})
        joined = " ".join(result["highlights"])
        self.assertIn("TODAY", joined)

    def test_memory_db_absent_degrades_gracefully(self):
        result = self.mod.tool_temporal_future_query({"horizon_days": 7})
        self.assertFalse(result["expiring_memories"]["available"])

    def test_horizon_clamped(self):
        # horizon_days=999 should clamp to 90
        result = self.mod.tool_temporal_future_query({"horizon_days": 999})
        self.assertEqual(result["horizon_days"], 90)


class TestObligationsFor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tasks_db = Path(self.tmp.name) / "tasks.db"
        self.memory_db = Path(self.tmp.name) / "missing.db"
        _make_tasks_db(self.tasks_db, [
            {"title": "Club task", "area": "club", "due_date": _iso_offset(-1)},
            {"title": "Work task", "area": "work-site-b", "due_date": _iso_offset(-1)},
            {"title": "House task", "area": "private-house", "due_date": _iso_offset(2)},
        ])
        self.mod = _load_module(self.tasks_db, self.memory_db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_area_filter_isolates_club(self):
        result = self.mod.tool_temporal_obligations_for({"area": "club", "horizon_days": 7})
        all_titles = (
            [t["title"] for t in result["tasks"]["overdue"]]
            + [t["title"] for t in result["tasks"]["upcoming"]]
        )
        self.assertIn("Club task", all_titles)
        self.assertNotIn("Work task", all_titles)
        self.assertNotIn("House task", all_titles)

    def test_missing_area_returns_error(self):
        result = self.mod.tool_temporal_obligations_for({"area": "", "horizon_days": 7})
        self.assertIn("error", result)


class TestExpiringMemories(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tasks_db = Path(self.tmp.name) / "missing-tasks.db"  # absent
        self.memory_db = Path(self.tmp.name) / "memory.db"
        _make_memory_db(self.memory_db, [
            {"content": "Memory that expires soon", "valid_until": _iso_offset(3)},
            {"content": "Memory expired yesterday", "valid_until": _iso_offset(-1)},
            {"content": "Memory far out", "valid_until": _iso_offset(60)},
            {"content": "Memory with no expiry", "valid_until": None},
            {"content": "Archived memory", "valid_until": _iso_offset(3), "status": "archived"},
        ])
        self.mod = _load_module(self.tasks_db, self.memory_db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_in_window_active_memories_returned(self):
        result = self.mod.tool_temporal_future_query({"horizon_days": 14})
        mems = result["expiring_memories"]
        self.assertTrue(mems["available"])
        self.assertEqual(mems["count"], 1)
        self.assertIn("expires soon", mems["expiring"][0]["preview"])

    def test_tasks_db_absent_degrades(self):
        result = self.mod.tool_temporal_future_query({"horizon_days": 7})
        self.assertFalse(result["tasks"]["available"])


class TestBothDbsAbsent(unittest.TestCase):
    def test_both_missing_is_reported_not_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = _load_module(Path(tmp) / "no-tasks.db", Path(tmp) / "no-memory.db")
            result = mod.tool_temporal_future_query({})
            self.assertFalse(result["tasks"]["available"])
            self.assertFalse(result["expiring_memories"]["available"])
            self.assertEqual(result["highlights"], [
                "could not read the task database (missing)",
                "could not read the memory database (missing)",
            ])
            self.assertEqual(sorted(os.listdir(tmp)), [])


def _add_memory_links(path: Path, links: list[tuple[int, int, str]]) -> None:
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE memory_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER NOT NULL,
            target_id INTEGER NOT NULL,
            relation_type TEXT NOT NULL DEFAULT 'related'
        )
    """)
    conn.executemany(
        "INSERT INTO memory_links(source_id, target_id, relation_type) VALUES (?, ?, ?)", links)
    conn.commit()
    conn.close()


class TestAreaMatching(unittest.TestCase):
    """An area is an exact name or a prefix of one hyphen-separated part; an
    area that selects nothing is an error, never an empty result."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tasks_db = Path(self.tmp.name) / "tasks.db"
        _make_tasks_db(self.tasks_db, [
            {"title": "Site A late", "area": "work-site-a", "due_date": _iso_offset(-2)},
            {"title": "Site B late", "area": "work-site-b", "due_date": _iso_offset(-1)},
            {"title": "Site B soon", "area": "work-site-b", "due_date": _iso_offset(3)},
            {"title": "Depot late", "area": "work-depot", "due_date": _iso_offset(-4)},
            {"title": "Home late", "area": "home", "due_date": _iso_offset(-1)},
            {"title": "Home ext late", "area": "home-garden", "due_date": _iso_offset(-1)},
            {"title": "Archive only", "area": "archive", "status": "done", "due_date": _iso_offset(-9)},
        ])
        self.mod = _load_module(self.tasks_db, Path(self.tmp.name) / "missing.db")

    def tearDown(self):
        self.tmp.cleanup()

    def _titles(self, result):
        tasks = result["tasks"]
        return sorted(t["title"] for t in tasks["overdue"] + tasks["due_today"] + tasks["upcoming"])

    def test_leading_part_selects_the_family(self):
        result = self.mod.tool_temporal_obligations_for({"area": "work"})
        self.assertEqual(result["matched_areas"], ["work-depot", "work-site-a", "work-site-b"])
        self.assertEqual(result["tasks"]["counts"]["overdue"], 3)
        self.assertEqual(result["tasks"]["counts"]["upcoming_in_horizon"], 1)

    def test_inner_part_selects_across_the_family(self):
        result = self.mod.tool_temporal_obligations_for({"area": "site"})
        self.assertEqual(result["matched_areas"], ["work-site-a", "work-site-b"])
        self.assertEqual(self._titles(result), ["Site A late", "Site B late", "Site B soon"])

    def test_multi_part_prefix(self):
        result = self.mod.tool_temporal_obligations_for({"area": "work-site"})
        self.assertEqual(result["matched_areas"], ["work-site-a", "work-site-b"])

    def test_exact_area_wins_over_its_longer_siblings(self):
        result = self.mod.tool_temporal_obligations_for({"area": "home"})
        self.assertEqual(result["matched_areas"], ["home"])
        self.assertEqual(self._titles(result), ["Home late"])

    def test_match_is_case_insensitive_and_trimmed(self):
        result = self.mod.tool_temporal_obligations_for({"area": "  SITE "})
        self.assertEqual(result["matched_areas"], ["work-site-a", "work-site-b"])

    def test_mid_word_fragment_does_not_match(self):
        result = self.mod.tool_temporal_obligations_for({"area": "ork"})
        self.assertIn("error", result)

    def test_unknown_area_is_an_error_listing_known_areas(self):
        result = self.mod.tool_temporal_obligations_for({"area": "nowhere"})
        self.assertIn("error", result)
        self.assertNotIn("tasks", result)
        self.assertIn("work-site-a", result["error"])
        self.assertEqual(result["known_areas"],
                         ["archive", "home", "home-garden", "work-depot", "work-site-a", "work-site-b"])

    def test_area_with_only_closed_tasks_is_known_and_empty(self):
        result = self.mod.tool_temporal_obligations_for({"area": "archive"})
        self.assertNotIn("error", result)
        self.assertEqual(result["tasks"]["counts"]["overdue"], 0)

    def test_unknown_area_is_flagged_as_error_on_the_wire(self):
        import json
        import subprocess
        import sys
        env = {**os.environ, "KAIROS_TASKS_DB": str(self.tasks_db),
               "KAIROS_MEMORY_DB": str(Path(self.tmp.name) / "missing.db")}
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "temporal_obligations_for", "arguments": {"area": "nowhere"}}}
        proc = subprocess.run([sys.executable, str(REPO_ROOT / "mcp" / "temporal-future.py")],
                              input=json.dumps(call) + "\n", capture_output=True, text=True,
                              timeout=60, env=env)
        result = json.loads(proc.stdout.splitlines()[0])["result"]
        self.assertTrue(result["isError"])


class TestCountsAreTotals(unittest.TestCase):
    """Lists stop at LIST_LIMIT; counts and the highlight must not."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tasks_db = Path(self.tmp.name) / "tasks.db"
        rows = [{"title": f"Late {i}", "area": "a", "due_date": _iso_offset(-(i + 1)),
                 "priority": "high" if i % 2 == 0 else "medium"} for i in range(60)]
        # Not dates: these compare as strings and used to count as overdue forever.
        rows += [{"title": "Empty date", "area": "a", "due_date": ""},
                 {"title": "Text date", "area": "a", "due_date": "0-soon"}]
        _make_tasks_db(self.tasks_db, rows)
        self.mod = _load_module(self.tasks_db, Path(self.tmp.name) / "missing.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_count_exceeds_the_list_cap(self):
        tasks = self.mod.tool_temporal_future_query({})["tasks"]
        self.assertEqual(len(tasks["overdue"]), self.mod.LIST_LIMIT)
        self.assertEqual(tasks["counts"]["overdue"], 60)
        self.assertEqual(tasks["counts"]["overdue_high"], 30)

    def test_the_cap_drops_the_longest_dead_and_keeps_oldest_first_order(self):
        overdue = self.mod.tool_temporal_future_query({})["tasks"]["overdue"]
        self.assertEqual(overdue[-1]["title"], "Late 0")       # missed yesterday
        self.assertEqual(overdue[0]["title"], "Late 49")
        days = [t["days_until"] for t in overdue]
        self.assertEqual(days, sorted(days))

    def test_highlight_reports_the_total(self):
        highlights = self.mod.tool_temporal_future_query({})["highlights"]
        self.assertIn("60 overdue task(s) (30 high-priority)", highlights)

    def test_non_date_due_dates_are_not_overdue(self):
        tasks = self.mod.tool_temporal_future_query({"horizon_days": 90})["tasks"]
        titles = [t["title"] for t in tasks["overdue"] + tasks["due_today"] + tasks["upcoming"]]
        self.assertNotIn("Empty date", titles)
        self.assertNotIn("Text date", titles)

    def test_horizon_tolerates_garbage(self):
        self.assertEqual(self.mod.tool_temporal_future_query({"horizon_days": "soon"})["horizon_days"], 7)
        self.assertEqual(self.mod.tool_temporal_future_query({"horizon_days": None})["horizon_days"], 7)


class TestMemoryValidity(unittest.TestCase):
    """Expiring = today or later inside the window. Expired-but-active is a
    separate capped list. A superseded memory is in neither."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.memory_db = Path(self.tmp.name) / "memory.db"
        rows = [
            {"content": "expires today", "valid_until": _iso_offset(0)},               # 1
            {"content": "expires in window", "valid_until": _iso_offset(5)},           # 2
            {"content": "superseded today", "valid_until": _iso_offset(0)},            # 3
            {"content": "superseded last week", "valid_until": _iso_offset(-7)},       # 4
            {"content": "marked superseded_by", "valid_until": _iso_offset(-3)},       # 5
            {"content": "archived and expired", "valid_until": _iso_offset(-2), "status": "archived"},  # 6
            {"content": "successor, no expiry", "valid_until": None},                  # 7
            {"content": "datetime expiry in window", "valid_until": _iso_offset(2) + " 09:30:00"},  # 8
            {"content": "only related-linked, expired", "valid_until": _iso_offset(-1)},  # 9
        ]
        rows += [{"content": f"stale {i}", "valid_until": _iso_offset(-(10 + i))} for i in range(8)]  # 10-17
        _make_memory_db(self.memory_db, rows)
        _add_memory_links(self.memory_db, [
            (3, 7, "evolves"), (4, 7, "evolves"), (5, 7, "superseded_by"),
            (9, 7, "related"),
            (7, 2, "evolves"),          # incoming to 2: being a successor is not being superseded
        ])
        self.mod = _load_module(Path(self.tmp.name) / "missing-tasks.db", self.memory_db)
        self.mems = self.mod.tool_temporal_future_query({"horizon_days": 14})["expiring_memories"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_window_includes_today_and_excludes_superseded(self):
        previews = [m["preview"] for m in self.mems["expiring"]]
        self.assertEqual(previews, ["expires today", "datetime expiry in window", "expires in window"])
        self.assertEqual(self.mems["count"], 3)
        self.assertEqual(self.mems["expiring"][0]["days_until"], 0)

    def test_expired_active_is_counted_and_capped_newest_first(self):
        expired = self.mems["expired_active"]
        self.assertEqual(expired["count"], 9)          # memory 9 plus the eight stale ones
        self.assertEqual(len(expired["newest"]), self.mod.EXPIRED_ACTIVE_SHOWN)
        self.assertEqual(expired["newest"][0]["preview"], "only related-linked, expired")
        days = [m["days_until"] for m in expired["newest"]]
        self.assertEqual(days, sorted(days, reverse=True))
        self.assertTrue(all(d < 0 for d in days))

    def test_superseded_and_archived_are_reported_nowhere(self):
        seen = [m["preview"] for m in self.mems["expiring"] + self.mems["expired_active"]["newest"]]
        for gone in ("superseded today", "superseded last week", "marked superseded_by",
                     "archived and expired"):
            self.assertNotIn(gone, seen)

    def test_highlight_counts_only_the_window(self):
        result = self.mod.tool_temporal_future_query({"horizon_days": 14})
        self.assertIn("3 memory(ies) expiring in window", result["highlights"])

    def test_store_without_a_links_table_still_answers(self):
        plain = Path(self.tmp.name) / "plain.db"
        _make_memory_db(plain, [{"content": "old", "valid_until": _iso_offset(-1)},
                                {"content": "soon", "valid_until": _iso_offset(1)}])
        mod = _load_module(Path(self.tmp.name) / "missing-tasks.db", plain)
        mems = mod.tool_temporal_future_query({})["expiring_memories"]
        self.assertTrue(mems["available"])
        self.assertEqual(mems["count"], 1)
        self.assertEqual(mems["expired_active"]["count"], 1)



# --- 0.14.3: read-only without side effects, privacy, unreadable sources ---


def _make_ns_memory_db(path: Path, rows: list[dict]) -> None:
    """A Mnemos-shaped store: memories carry a namespace."""
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            namespace TEXT NOT NULL DEFAULT 'default',
            content TEXT,
            project TEXT,
            type TEXT DEFAULT 'fact',
            status TEXT DEFAULT 'active',
            valid_until TEXT
        )
    """)
    for r in rows:
        conn.execute(
            "INSERT INTO memories(namespace, content, project, status, valid_until) VALUES (?, ?, ?, ?, ?)",
            (r.get("namespace", "default"), r["content"], r.get("project", "general"),
             r.get("status", "active"), r.get("valid_until")))
    conn.commit()
    conn.close()


class _EnvCase(unittest.TestCase):
    KEYS = ("KAIROS_MEMORY_NAMESPACE", "MNEMOS_NAMESPACE", "KAIROS_PRIVATE_AREAS",
            "KAIROS_PRIVATE_PROJECTS", "KAIROS_TASKS_DB", "KAIROS_MEMORY_DB")

    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in self.KEYS}
        for k in self.KEYS:
            os.environ.pop(k, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()


class TestReadOnlyOpen(_EnvCase):
    def test_wal_database_without_a_writer_leaves_no_side_files(self):
        db = self.dir / "tasks.db"
        _make_tasks_db(db, [{"title": "t", "area": "a", "due_date": _iso_offset(-1)}])
        conn = sqlite3.connect(db)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.close()
        self.assertEqual(sorted(os.listdir(self.dir)), ["tasks.db"])
        mod = _load_module(db, self.dir / "none.db")
        self.assertEqual(mod.tool_temporal_future_query({})["tasks"]["counts"]["overdue"], 1)
        self.assertEqual(sorted(os.listdir(self.dir)), ["tasks.db"])

    def test_wal_database_with_a_live_writer_reads_uncheckpointed_rows(self):
        db = self.dir / "tasks.db"
        _make_tasks_db(db, [{"title": "t", "area": "a", "due_date": _iso_offset(-1)}])
        writer = sqlite3.connect(db)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO tasks(title, area, due_date) VALUES ('w', 'a', ?)", (_iso_offset(-2),))
        writer.commit()
        try:
            mod = _load_module(db, self.dir / "none.db")
            self.assertEqual(mod.tool_temporal_future_query({})["tasks"]["counts"]["overdue"], 2)
        finally:
            writer.close()

    def test_uri_characters_in_the_path_neither_break_mode_ro_nor_create_files(self):
        odd = self.dir / "we#ird?dir %41"
        odd.mkdir()
        db = odd / "tasks.db"
        _make_tasks_db(db, [{"title": "t", "area": "a", "due_date": _iso_offset(0)}])
        mod = _load_module(db, odd / "none?.db")
        result = mod.tool_temporal_future_query({})
        self.assertEqual(result["tasks"]["counts"]["due_today"], 1)
        self.assertEqual(sorted(os.listdir(odd)), ["tasks.db"])
        self.assertEqual(sorted(os.listdir(self.dir)), ["we#ird?dir %41"])

    def test_a_locked_database_answers_quickly_and_says_so(self):
        import time
        db = self.dir / "tasks.db"
        _make_tasks_db(db, [{"title": "t", "area": "a", "due_date": _iso_offset(-1)}])
        holder = sqlite3.connect(db, isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
        try:
            mod = _load_module(db, self.dir / "none.db")
            started = time.monotonic()
            result = mod.tool_temporal_future_query({})
            self.assertLess(time.monotonic() - started, 2.0)
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        self.assertFalse(result["tasks"]["available"])
        self.assertIn("could not read the task database (locked)", result["highlights"])

    def test_empty_and_wrong_schema_databases_are_reported(self):
        empty = self.dir / "empty.db"
        empty.write_bytes(b"")
        other = self.dir / "other.db"
        sqlite3.connect(other).execute("CREATE TABLE unrelated (x)").connection.close()
        mod = _load_module(empty, other)
        highlights = mod.tool_temporal_future_query({})["highlights"]
        self.assertIn("could not read the task database (empty)", highlights)
        self.assertIn("could not read the memory database (wrong schema)", highlights)

    def test_paths_are_resolved_per_call(self):
        first = self.dir / "a.db"
        second = self.dir / "b.db"
        _make_tasks_db(first, [{"title": "one", "area": "a", "due_date": _iso_offset(0)}])
        _make_tasks_db(second, [{"title": "x", "area": "a", "due_date": _iso_offset(0)},
                                {"title": "y", "area": "a", "due_date": _iso_offset(0)}])
        mod = _load_module(first, self.dir / "none.db")
        self.assertEqual(mod.tool_temporal_future_query({})["tasks"]["counts"]["due_today"], 1)
        os.environ["KAIROS_TASKS_DB"] = str(second)
        self.assertEqual(mod.tool_temporal_future_query({})["tasks"]["counts"]["due_today"], 2)


class TestMemoryNamespace(_EnvCase):
    def setUp(self):
        super().setUp()
        self.memory_db = self.dir / "memory.db"
        _make_ns_memory_db(self.memory_db, [
            {"namespace": "alice", "content": "alice soon", "valid_until": _iso_offset(2)},
            {"namespace": "alice", "content": "alice hidden project", "project": "diary",
             "valid_until": _iso_offset(2)},
            {"namespace": "bob", "content": "bob soon", "valid_until": _iso_offset(2)},
            {"namespace": "self:agent", "content": "agent soon", "valid_until": _iso_offset(2)},
            {"namespace": "default", "content": "default soon", "valid_until": _iso_offset(2)},
        ])
        self.mod = _load_module(self.dir / "none.db", self.memory_db)

    def _mems(self):
        return self.mod.tool_temporal_future_query({"horizon_days": 7})

    def test_no_namespace_configured_reads_the_default_namespace_only(self):
        mems = self._mems()["expiring_memories"]
        self.assertTrue(mems["available"])
        self.assertEqual(mems["namespace"], "default")
        self.assertEqual([m["preview"] for m in mems["expiring"]], ["default soon"])

    def test_configured_namespace_only(self):
        os.environ["KAIROS_MEMORY_NAMESPACE"] = "alice"
        mems = self._mems()["expiring_memories"]
        self.assertEqual(sorted(m["preview"] for m in mems["expiring"]),
                         ["alice hidden project", "alice soon"])
        self.assertEqual(mems["count"], 2)

    def test_mnemos_namespace_is_the_fallback(self):
        os.environ["MNEMOS_NAMESPACE"] = "bob"
        mems = self._mems()["expiring_memories"]
        self.assertEqual([m["preview"] for m in mems["expiring"]], ["bob soon"])

    def test_self_namespace_is_never_read(self):
        os.environ["KAIROS_MEMORY_NAMESPACE"] = "self:agent"
        mems = self._mems()["expiring_memories"]
        self.assertFalse(mems["available"])
        self.assertNotIn("expiring", mems)

    def test_private_projects_are_excluded_from_lists_and_counts(self):
        os.environ["KAIROS_MEMORY_NAMESPACE"] = "alice"
        os.environ["KAIROS_PRIVATE_PROJECTS"] = "dia*"
        mems = self._mems()["expiring_memories"]
        self.assertEqual([m["preview"] for m in mems["expiring"]], ["alice soon"])
        self.assertEqual(mems["count"], 1)

    def test_utc_valid_until_is_bucketed_by_local_date(self):
        import time
        from datetime import datetime, timezone
        saved_tz = os.environ.get("TZ")
        os.environ["TZ"] = "KST-5"  # UTC+5: local 02:00 tomorrow is 21:00 UTC today
        time.tzset()
        try:
            os.environ["KAIROS_MEMORY_NAMESPACE"] = "alice"
            local_early_tomorrow = datetime.combine(date.today() + timedelta(days=1),
                                                    datetime.min.time()).replace(hour=2).astimezone()
            stamp = local_early_tomorrow.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.assertEqual(stamp[:10], date.today().isoformat())
            _make_ns_memory_db(self.dir / "utc.db", [
                {"namespace": "alice", "content": "utc stamped", "valid_until": stamp}])
            mod = _load_module(self.dir / "none.db", self.dir / "utc.db")
            mems = mod.tool_temporal_future_query({"horizon_days": 7})["expiring_memories"]
            self.assertEqual(mems["expiring"][0]["days_until"], 1)
        finally:
            if saved_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = saved_tz
            time.tzset()


class TestPrivateAreas(_EnvCase):
    def setUp(self):
        super().setUp()
        self.tasks_db = self.dir / "tasks.db"
        _make_tasks_db(self.tasks_db, [
            {"title": "secret late", "area": "private-garden", "priority": "high",
             "due_date": _iso_offset(-1)},
            {"title": "secret soon", "area": "private-garden", "due_date": _iso_offset(1)},
            {"title": "lab late", "area": "lab", "due_date": _iso_offset(-1)},
            {"title": "lab soon", "area": "lab-north", "due_date": _iso_offset(2)},
        ])
        self.mod = _load_module(self.tasks_db, self.dir / "none.db")

    def test_default_private_glob_hides_lists_counts_and_highlights(self):
        result = self.mod.tool_temporal_future_query({"horizon_days": 7})
        tasks = result["tasks"]
        titles = [t["title"] for t in tasks["overdue"] + tasks["due_today"] + tasks["upcoming"]]
        self.assertNotIn("secret late", titles)
        self.assertNotIn("secret soon", titles)
        self.assertEqual(tasks["counts"]["overdue"], 1)
        self.assertEqual(tasks["counts"]["overdue_high"], 0)
        self.assertEqual(tasks["counts"]["upcoming_in_horizon"], 1)
        self.assertNotIn("secret", " ".join(result["highlights"]))

    def test_private_area_is_not_known_and_not_matchable(self):
        for query in ("private-garden", "private", "garden", "p"):
            result = self.mod.tool_temporal_obligations_for({"area": query})
            self.assertIn("error", result, query)
            self.assertNotIn("private", result["error"].replace(f"'{query}'", ""))
            self.assertEqual(result["known_areas"], ["lab", "lab-north"])

    def test_custom_private_globs(self):
        os.environ["KAIROS_PRIVATE_AREAS"] = "lab-*, nothing"
        result = self.mod.tool_temporal_future_query({"horizon_days": 7})
        titles = [t["title"] for t in result["tasks"]["overdue"] + result["tasks"]["upcoming"]]
        self.assertEqual(sorted(titles), ["lab late", "secret late", "secret soon"])

    def test_single_letters_and_fragments_select_nothing(self):
        for query in ("l", "la", "nort"):
            self.assertIn("error", self.mod.tool_temporal_obligations_for({"area": query}), query)
        self.assertEqual(self.mod.tool_temporal_obligations_for({"area": "north"})["matched_areas"],
                         ["lab-north"])

    def test_echoed_area_is_capped(self):
        result = self.mod.tool_temporal_obligations_for({"area": "z" * 5000})
        self.assertLess(len(result["error"]), 300)

    def test_unreadable_db_for_one_area_reports_could_not_read(self):
        os.environ["KAIROS_TASKS_DB"] = str(self.dir / "gone.db")
        result = self.mod.tool_temporal_obligations_for({"area": "lab"})
        self.assertFalse(result["tasks"]["available"])
        self.assertIn("could not read the task database (missing)", result["highlights"])


class TestDueDateWithTime(_EnvCase):
    def test_due_date_with_a_time_is_due_today(self):
        db = self.dir / "tasks.db"
        _make_tasks_db(db, [
            {"title": "at three", "area": "a", "due_date": _iso_offset(0) + "T15:00:00"},
            {"title": "spaced", "area": "a", "due_date": _iso_offset(0) + " 08:00"},
            {"title": "tomorrow noon", "area": "a", "due_date": _iso_offset(1) + "T12:00"},
        ])
        mod = _load_module(db, self.dir / "none.db")
        tasks = mod.tool_temporal_future_query({})["tasks"]
        self.assertEqual(sorted(t["title"] for t in tasks["due_today"]), ["at three", "spaced"])
        self.assertEqual(tasks["counts"]["overdue"], 0)
        self.assertEqual([t["days_until"] for t in tasks["upcoming"]], [1])


class TestStandaloneImport(_EnvCase):
    def test_cwd_and_empty_hooks_dir_are_never_import_sources(self):
        import shutil
        import subprocess
        import sys
        standalone = self.dir / "standalone"
        standalone.mkdir()
        for name in ("temporal-future.py", "temporal-pattern.py", "temporal-staleness.py"):
            shutil.copy(REPO_ROOT / "mcp" / name, standalone / name)
        trap = self.dir / "cwd"
        trap.mkdir()
        for mod in ("temporal_lib", "keywords"):
            (trap / f"{mod}.py").write_text(
                "import pathlib\npathlib.Path(__file__).with_suffix('.imported').write_text('x')\n"
                "raise SystemExit('imported from cwd')\n")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("KAIROS_", "CLAUDE_KIT_", "MNEMOS_"))}
        env.update({"HOME": str(self.dir / "home"), "USERPROFILE": str(self.dir / "home"),
                    "CLAUDE_KIT_HOOKS_DIR": "", "PYTHONPATH": ""})
        ping = '{"jsonrpc": "2.0", "id": 1, "method": "ping"}\n'
        for name in ("temporal-future.py", "temporal-pattern.py", "temporal-staleness.py"):
            proc = subprocess.run([sys.executable, str(standalone / name)], input=ping,
                                  capture_output=True, text=True, timeout=60, cwd=trap, env=env)
            self.assertIn('"id": 1', proc.stdout, (name, proc.stderr))
        self.assertEqual(sorted(p.name for p in trap.iterdir()), ["keywords.py", "temporal_lib.py"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
