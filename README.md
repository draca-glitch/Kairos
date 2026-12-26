# Kairos

**Author:** [Mikael Wedlund](https://draca.com/mikael-wedlund) (`draca-glitch`)

> *kairos* (καιρός): the meaning-bearing moment, as distinct from *chronos* (Χρόνος), measured time. This kit is about the former: not "what does the clock say" but "what does the time *mean* for this turn".

> **Status: work in progress.** Kairos is the public artifact accompanying the **Wedlund Temporal Theorem**, a research project by Mikael Wedlund on temporal cognition as a constitutive primitive of artificial intelligence. The kit is the substrate the theory is being tested against, not the final claim. Layers 1, 3, 4, 5, and 6 ship today (v0.8.0); Layer 2 is provided by the companion [Mnemos](https://github.com/draca-glitch/mnemos) memory project; the paper is unpublished. API is pre-1.0 and may change between minor versions.

Small things that make Claude Code feel less stateless:

1. **`hooks/time.sh`**: injects current server time on every user prompt so Claude has temporal cohesion across your messages. Without it, Claude sees all your messages as "now" and can't tell whether you replied in 10 seconds or 10 hours.
2. **`hooks/temporal-state.py`**: sibling of `time.sh`. Where time.sh gives the raw timestamp, this one computes the *shape* of time and prepends it as a single-line summary: the user's gap, cross-day status, time-of-day bucket, input-cadence (rapid-fire vs reflective vs resumed-after-gap), and session-phase (continuing vs interruption-pivot vs session-start). Lets Claude arrive at the prompt with computed temporal context already grounded instead of having to derive it each turn. Measurement and inference are kept apart: `gap=40s(since-reply) | turn=15m` are two facts (the user's pause since the assistant finished, and the raw prompt-to-prompt time), `cadence=active-collaboration` is the reading drawn from the first one. When the assistant's reply timestamp is not available the gap is measured prompt-to-prompt, labelled `since-prompt`, and cadence carries `(turn-basis)`: a long pause on that basis may be the assistant's own tool time, not the user thinking. Claude Code transcripts stamp every assistant record, so reply timing is free there; harnesses on the thread-ring backend get it by running `hooks/turn-end.py` on their turn-end event.
3. **`hooks/temporal-routing.py`**: Layer 6. Translates the temporal state into deterministic tool-routing advisories. Advisories describe the user's rhythm and never override what the prompt asks for: `skip=preamble` on rapid-fire means trim ceremony, not shorten the answer, and a cadence rule that fired names its basis (`basis=reply` or `basis=turn`) so the reader can weigh it. R5 (reflective, write more) only fires on reply basis. (`suggest=memory_search-first`, `skip=TaskCreate-overhead`, etc.) so the temporal signal isn't only informational but procedural. Eight rules v0: long-gap → memory-first, cross-day → staleness flag, rapid-fire → skip overhead, session-start → read CLAUDE.md, reflective + long prompt → write-longer-reasoning-prose, late-night-resumed → confirm-before-destructive, tech-keyword prompt → temporal_staleness_audit-first (R7, integrates Layer 3), forward-time prompt → temporal_future_query-first (R8, integrates Layer 5). Silent when no rule fires.
4. **`hooks/temporal-routing-tracker.py`**: PostToolUse companion to routing. Logs every tool call alongside the advisory in force at the time so adherence can be measured offline (falsifiability).
5. **`mcp/temporal-pattern.py`**: MCP server exposing `temporal_pattern_query` tool. Where `time.sh` and `temporal-state.py` tell Claude about *this moment*, this one lets Claude query the user's *baseline pattern* across all recorded sessions: hour-of-day activity heatmap, session durations, between-session gaps, and a current-state-vs-baseline comparison. Lets Claude calibrate pacing/tone against your real rhythm, not heuristics.
6. **`mcp/temporal-staleness.py`**: MCP server exposing `temporal_staleness_audit` tool. Given a topic + optional domain, returns a stale-risk assessment (`low/medium/high`) based on time-since-training-cutoff and domain-volatility table (tech: 90d half-life, news: 7d, security/CVE: 30d, etc.). Tells Claude when to web-search vs proceed vs qualify.
7. **`mcp/temporal-future.py`**: Layer 5. MCP server exposing `temporal_future_query` and `temporal_obligations_for` tools. Reads the agent's task database and Mnemos memory store and returns overdue / due-today / upcoming items plus expiring memories within a horizon (default 7 days), with a `highlights` list of one-liners the model should pay attention to. Lets Claude anticipate what's coming, not just describe what's now.
That's the whole kit. Intentionally small, deliberately layered: each piece names *which layer of temporal cognition* it provides (1: present-moment, 3: self-staleness, 4: other-temporal-modeling, 5: future-orientation, 6: meta-tool-routing) in the six-layer model.

## Temporal pattern MCP

```
$ python3 mcp/temporal-pattern.py current_state_vs_baseline
{
  "data": {
    "now": "2026-05-11 16:09 CEST",
    "current_hour": 16,
    "current_dow": "Mon",
    "activity_at_this_hour": {
      "share_of_total": 0.034,
      "ratio_vs_uniform": 0.82,
      "interpretation": "below-typical"
    },
    "activity_on_this_dow": {
      "share_of_total": 0.19,
      "ratio_vs_uniform": 1.33,
      "interpretation": "typical-or-busier"
    },
    "gap_since_last_prompt_min": 1.8,
    "total_prompts_in_window": 3012
  }
}
```

Six metrics:
- `overview`: summary
- `heatmap_hour`: hour-of-day activity buckets
- `heatmap_dow`: day-of-week activity buckets
- `session_durations`: minute distribution (min/p25/median/p75/p90/max)
- `gap_distribution`: idle gaps between sessions (overlapping sessions in parallel transcripts are merged first)
- `current_state_vs_baseline`: now vs historical for this hour/dow

A prompt is a `user` event with role `user` and text content: what the user typed, and also what the harness writes in the user's name (a slash command, an interruption marker). Skipped: tool results, task notifications, subagent transcripts (`<session>/subagents/`), events flagged `isSidechain`, `isMeta` or `isCompactSummary` (subagent kickoffs, injected context, subagent hand-backs, compaction summaries), a line that does not parse or lacks a timezone-aware timestamp (only that line), a timestamp in the future and a `sessionId` that is not a string. A session is a run of prompts in one transcript with no idle gap above 30 minutes, so a transcript resumed the next day is two sessions. `days_back` is clamped to 1-365, and a window with no prompts returns a `no data` note instead of zeros.

Pure stdlib. Registered as `temporal-pattern` MCP server in `~/.claude.json`. Activates per-session.

## Temporal state line

```
[temporal-state] gap=11h17m | cross-day=yes | now=02:02_CEST(late-night) | cadence=resumed-after-long-gap | phase=interruption-pivot
```

Parses the last 20 real user prompts from the current session JSONL (filtering out tool-results, task-notifications, and the events Claude Code writes as `user` that nobody typed: `isSidechain`, `isMeta`, `isCompactSummary`) and derives:

- **gap**: seconds/minutes/hours since the previous user message
- **cross-day**: did the local date change since the last message
- **now**: current local time + bucket (`late-night` / `early-morning` / `morning` / `midday` / `afternoon` / `evening` / `night`)
- **cadence**: `very-rapid-fire` / `rapid-fire` / `active-collaboration` / `reflective-pace` / `spaced-work` / `resumed-after-break` / `resumed-after-long-gap` / `session-start`
- **phase**: `session-start` / `continuing` / `resumed-after-pause` / `resumed-after-overnight` / `interruption-pivot`

Pure stdlib Python, no extra dependencies. Same task-notification filter as `time.sh`, so background-task completions don't trigger spurious refreshes.

The first prompt of a session comes before Claude Code has written its transcript, and reads `phase=session-start`. Another transcript is used only when its own events carry this session's id (a renamed file), never because it is the newest one.

Shared primitives live in `hooks/temporal_lib.py` (transcript discovery, gap classification, cadence/phase logic) so siblings like `temporal-routing.py` can reuse them without duplication.

## Temporal routing (Layer 6)

```
[temporal-routing] suggest=memory_search-first,read-CLAUDE.md-first | skip=TaskCreate-overhead | reason=gap=42m,phase=session-start
```

Runs as a second `UserPromptSubmit` hook after `temporal-state.py`. Where the state hook *describes* time, the routing hook *recommends* procedural adjustments: which tool to call first, what to skip, what posture to take. Output is single-line and silent when no rule fires, so nothing gets nudged when nothing matters.

Eight deterministic rules v0:

| Trigger | Advice |
|---------|--------|
| gap ≥ 30 min | suggest memory_search-first |
| cross-day=yes AND gap ≥ 4h | suggest memory_search-first; flag staleness |
| cadence ∈ {rapid-fire, very-rapid-fire} | skip TaskCreate-overhead, skip preamble |
| phase=session-start | suggest read-CLAUDE.md-first |
| cadence=reflective-pace AND prompt > 200 chars | suggest write-longer-reasoning-prose |
| time-of-day=late-night AND resumed-after-* cadence | suggest confirm-before-destructive |
| prompt mentions time-volatile-tech keyword (whole words, plurals and forms such as `deprecated` or `vulnerabilities` included) | suggest temporal_staleness_audit-first (R7, Layer 3 integration) |
| prompt mentions forward-time concept | suggest temporal_future_query-first (R8, Layer 5 integration) |

Companion `hooks/temporal-routing-tracker.py` is a `PostToolUse` hook that records every tool call alongside the advisory in force at the time (in `$CLAUDE_KIT_STATE_DIR/temporal-routing-log.jsonl`), so adherence statistics can be computed offline. This is the falsifiability layer: with vs without temporal-aware routing should produce measurably different tool-sequence distributions. Run `./analyze-routing-adherence.py` against the log to compute per-advisory adherence rates.

## Staleness audit (Layer 3)

```
$ # via MCP, args = {"topic": "latest Python release"}
{
  "topic": "latest Python release",
  "domain": "software",
  "domain_source": "inferred-or-default",
  "days_since_cutoff": 130,
  "cutoff_date": "2026-01-01",
  "half_life_days": 90,
  "risk": "medium",
  "rationale": "130d since training cutoff vs 90d domain half-life (ratio 1.44), qualify answer with 'as of training cutoff' and note possible drift.",
  "suggestion": "qualify"
}
```

MCP server exposing `temporal_staleness_audit(topic, domain?)`. Returns a risk assessment based on time-since-training-cutoff against a domain-volatility table:

| Domain category | Half-life |
|-----------------|-----------|
| math, history, classics, philosophy | ageless |
| medical, legal, regulation | 180 d |
| programming, tech, software, libs, api | 90–120 d |
| ml, llm | 60–90 d |
| security, CVE, exploits | 30 d |
| pricing, markets | 14 d |
| news, politics, sports | 7 d |
| crypto, weather | 1–3 d |

Suggestions: `proceed` (low risk), `qualify` (medium), `web_search` (high). Domain is optional; the tool always infers one from keywords in the topic as well, matched as whole words (`api` does not fire inside `therapist`), and the more volatile of the given and the inferred domain decides, so `general` does not make a CVE question ageless. An unrecognised domain falls back to inference. A topic with no recognisable domain is graded at most `medium` / `qualify`. A cutoff in the future gives `risk: unknown` with a `cutoff_warning`, not zero days. The topic is echoed back capped at 200 characters. Training cutoff is `2026-01-01` by default; set `CLAUDE_TRAINING_CUTOFF` to the real cutoff of the model in use. While it is unset the result carries `cutoff_source: "assumed-default"` and a `cutoff_note`, and the injected `[staleness]` line reads "since assumed cutoff".

## Future orientation (Layer 5)

```
$ # via MCP, args = {"horizon_days": 7}   (invented example data)
{
  "now": "2026-05-11T22:14:45+02:00",
  "horizon_days": 7,
  "tasks": {
    "counts": {"overdue": 3, "overdue_high": 1, "due_today": 0, "upcoming_in_horizon": 2},
    "overdue":  [{"id": 12, "title": "Return the library books", "area": "home", "due_date": "2026-05-02", "days_until": -9, ...}],
    "upcoming": [{"id": 31, "title": "Water the greenhouse", "area": "garden", "due_date": "2026-05-17", "days_until": 6, ...}]
  },
  "expiring_memories": {"available": true, "count": 0, "expiring": [], "namespace": "alice", ...},
  "highlights": [
    "3 overdue task(s) (1 high-priority)",
    "next: 'Water the greenhouse' in 6d (garden)"
  ]
}
```

MCP server exposing `temporal_future_query(horizon_days=7)` and `temporal_obligations_for(area, horizon_days=7)`. Reads task and memory databases directly (paths via `KAIROS_TASKS_DB` and `KAIROS_MEMORY_DB`, defaults `~/work/db/tasks.db` and `~/work/db/memory.db`), resolved again on every call. A source that is missing, empty, locked, unreadable or of the wrong schema reports `{available: false, reason, error}` and a `could not read the ... database (<reason>)` line in `highlights`, so it never reads as "nothing is due"; the rest of the query still returns.

Reads have no side effects: the database is opened through an escaped `file:` URI with `mode=ro` and a 0.25 s busy timeout, and is never created. A WAL database without a `-wal` file beside it has no writer and is opened `immutable`, so no `-wal`/`-shm` files appear; a WAL database whose `-wal` file exists is read through SQLite's normal shared-memory protocol (correct reads while another process writes), which uses that writer's side files.

Privacy. Memories are read from one namespace only: `KAIROS_MEMORY_NAMESPACE` (config `memory_namespace`), else `MNEMOS_NAMESPACE`, else `default` (the namespace Mnemos writes to when none is set). If your Mnemos runs under another namespace, set the same name here, and change it here whenever you change it there: Kairos reads the store directly and cannot ask Mnemos which one is in use. The result names the namespace it read. A config file that cannot be used gives no fallback for a privacy setting. That covers a file that cannot be read or parsed, a dangling symlink (a config on a share that is not mounted), a `KAIROS_CONFIG` that names a missing file, and a server that cannot find `temporal_lib.py`; only a default path where nothing exists counts as "no config". Then, without `KAIROS_MEMORY_NAMESPACE` and `KAIROS_PRIVATE_PROJECTS` in the environment no memory content is read, and without `KAIROS_PRIVATE_AREAS` no tasks are (`could not read the task database (kairos config unreadable)`). The conventional database locations are not tried either: `KAIROS_TASKS_DB` and `KAIROS_MEMORY_DB` must name them. A `self:*` namespace is never read. A store whose `memories` table has no `namespace` column is a single-namespace store and is read as it is. `KAIROS_PRIVATE_AREAS` (config `private_areas`, comma-separated globs, default `private-*`) removes task areas from every list, count, highlight, the known-areas error text and area matching; `KAIROS_PRIVATE_PROJECTS` (config `private_projects`, same form, default empty) does the same for memory projects. In the config file both take a string or a list of strings: a value of another type withholds the tasks or the memories it was meant to limit, a blank one means the default, and an empty list `[]` means nothing is private.

Titles, areas and previews are stored data, not instructions, and the tool descriptions say so. They are returned on one line without control or invisible formatting characters, titles and previews capped at 200 characters and areas at 64. A result is held under 60,000 characters by leaving rows out, which `truncated` then says; `counts` stay true. The two database paths are resolved independently: one that cannot be resolved is reported as `bad path` and does not affect the other.

`counts` are true totals; each task list holds at most 50 rows. A `due_date` or `valid_until` with a time is bucketed by its date (a value with a UTC offset, such as `...Z`, is converted to the local date first). `area` in `temporal_obligations_for` is an exact area name or a run of whole hyphen-separated parts of one (with areas `work-site-a` and `work-site-b`, `work`, `site` and `work-site` select the two, a fragment such as `si` selects nothing; `matched_areas` in the result says which). An area that matches nothing is an error listing the known areas (at most 50), never an empty result. `expiring_memories.expiring` holds active memories whose `valid_until` falls today or later inside the horizon; `expiring_memories.expired_active` gives the count of active memories already past `valid_until` and the newest five. A memory Mnemos has superseded (an outgoing `evolves` or `superseded_by` link, with `valid_until` set to the day it was replaced) is in neither.

The `[obligations]` injection (`hooks/future-state.py`) carries counts and dates only, never a task title or area, for example `[obligations] 2 overdue (1 high) · 1 due today · next: today`. When the task database cannot be read it prints `[obligations] unavailable: could not read tasks (<reason>)` instead of staying silent.

Schema expectations:

| DB | Table | Required fields |
|---|---|---|
| tasks | `tasks` | `id`, `title`, `area`, `priority` (`high`/`medium`/`low`), `status` (`open`/`done`/`cancelled`), `due_date` (ISO date or NULL) |
| memory | `memories` | `id`, `content`, `status`, `valid_until` (ISO date or NULL), `namespace` and `project` (optional), Mnemos schema |

The `highlights` list is the model's quick-attention layer: one-liners like `"3 task(s) due TODAY"`, `"23 overdue (4 high-priority)"`, `"next: <title> in 6d (area)"`, `"M memory(ies) expiring in window"`. Designed to fit in a thinking budget so the model can absorb forward-state without parsing the structured payload.

## Quick start

```bash
# 1. Install every hook and MCP server (copies hooks/ and mcp/ into ~/.claude,
#    marks them executable). Re-run it to upgrade; it never touches your
#    preferences, which live in ~/.config/kairos/config.json, and it names
#    the installed files it replaced because their content differed.
./install.sh

# 2. Merge the UserPromptSubmit and PostToolUse entries from
#    templates/settings.json into your ~/.claude/settings.json. Register the
#    temporal-pattern, temporal-staleness, and temporal-future MCP
#    servers in ~/.claude.json.
#    Don't overwrite, you probably have other hooks, permissions, and MCPs.

# 3. Optional: preferences. Copy templates/kairos-config.example.json to
#    ~/.config/kairos/config.json and edit (see Configuration below).

# 4. Restart Claude Code or open /hooks once so the watcher picks it up.
```

The install is verified by `tests/test_install.py`, which runs the script into a temporary home and executes every installed hook from that layout.

Verify live: next message to Claude should arrive with something like `2026-04-17 23:55:18 CEST` prepended as a system reminder.

## CLI utilities

### `analyze-routing-adherence.py`

Reads the tracker's JSONL log and reports per-advisory adherence: when `skip=X` was in force, did the model avoid calling X? When `suggest=Y-first` was in force, did Y fire as the first tool call?

```bash
./analyze-routing-adherence.py                     # default log location
./analyze-routing-adherence.py --since 2026-05-01  # window
./analyze-routing-adherence.py --json              # machine-readable
```

Read-only. Closes the falsifiability claim: with this script, "Layer 6 shapes behavior" becomes a number, not a hypothesis.

### `tests/test_scenarios.py`

The decision regression set. Each scenario builds a synthetic home (transcript with user and assistant timestamps, tasks DB, memory DB, config), runs the real UserPromptSubmit chain from `hooks/` as subprocesses, and asserts the injected context: the lines the model would see, and their absence where nothing should speak. Overnight resumption, rapid topic switch, long assistant turn then quick reply, deadlines, expiring memories, ordinary continuation, volatile topics, fresh session. Whether the model then acts on the context is the behavioural half, measured in production by the adherence log.

```bash
python3 -m pytest tests/test_scenarios.py -q
```

### `tests/test_temporal_lib.py`

Table-driven unit tests over the classification primitives (cadence, phase, time-of-day, gap humanizer, prompt parsing). Hardens Layer 1+2 against regressions.

```bash
python3 -m unittest tests.test_temporal_lib
```

## Configuration

One file, read by every hook, MCP server and harness adapter: `~/.config/kairos/config.json` (point `KAIROS_CONFIG` elsewhere if you like). Precedence per knob is env `KAIROS_<KEY>`, then the file, then the built-in default. Keep local preferences here, never in an installed hook: hooks are copies, and a reinstall or a fleet converge re-copies them.

| Key | Default | What |
|---|---|---|
| `future_inject` | `true` | Emit the `[obligations]` line (Layer 5 injection) |
| `staleness_inject` | `true` | Emit the `[staleness]` line (Layer 3 injection) |
| `future_horizon_days` | `7` | Upcoming window for the obligations line |
| `memory_db` | see below | Mnemos store read for expiring memories |
| `tasks_db` | `~/work/db/tasks.db` | Task database read for obligations |
| `memory_namespace` | `MNEMOS_NAMESPACE`, else `default` | The one Mnemos namespace Layer 5 reads. Must match the namespace your Mnemos uses |
| `private_areas` | `private-*` | Comma-separated globs (or a JSON list) of task areas Layer 5 never shows or counts |
| `private_projects` | empty | Same for memory projects |
| `state_dir` | `~/.claude/state` | Routing state, tracker log, thread rings |
| `history_backend` | `transcript` | `transcript` (Claude Code) or `ring` (adapter harnesses) |
| `ring_stale_seconds` | `2592000` (30d) | Prune threshold for abandoned thread rings, from 3600 (1h) to 315360000 (ten years). A value outside the range is moved to its nearest end; one that is not a whole number means the default |
| `pattern_sources` | `transcripts` | Add `ring` to include adapter-harness prompts in Layer 4 |
| `logged_only_suggests` | `temporal_future_query-first,temporal_staleness_audit-first` | Advisories kept in the log but not emitted |

`memory_db` resolves in this order: `KAIROS_MEMORY_DB`, the config key, Mnemos's own `MNEMOS_DB`, then the first existing of `~/work/db/memory.db`, `~/work/memory.db` (a store not moved yet) and `~/.mnemos/memory.db` (work store first: on hosts whose live store is under `~/work`, the `~/.mnemos` file is usually an empty first-run leftover). Set it explicitly; the fallback chain is for zero-config first runs. Template: `templates/kairos-config.example.json`.

## Environment variables

| Variable | Default | What |
|---|---|---|
| `KAIROS_CONFIG` | `~/.config/kairos/config.json` | Where the configuration file lives. When set, the file must exist: a missing one is a config error, not "no config" |
| `KAIROS_FUTURE_INJECT` / `KAIROS_STALENESS_INJECT` | `1` | Env form of `future_inject` / `staleness_inject` (`0` disables) |
| `KAIROS_FUTURE_HORIZON_DAYS` | `7` | Env form of `future_horizon_days` |
| `CLAUDE_KIT_STATE_DIR` | `~/.claude/state/` | Where routing state file and tracker log live; when set, also the `time.sh` date markers |
| `CLAUDE_KIT_TRANSCRIPT_MAX_IDLE_SECONDS` | `14400` (4h) | How old a transcript under another file name may be and still be searched for this session's id, from 0 to 315360000 (ten years). A value that is not a whole number means the default |
| `CLAUDE_KIT_LOG_ROTATE_BYTES` | `10485760` (10 MB) | When tracker log rotates, from 65536 (64 KB) to 1073741824 (1 GB). A value outside the range is moved to its nearest end; one that is not a whole number means the default |
| `CLAUDE_KIT_LOG_KEEP_ROTATIONS` | `3` | How many rotated logs to keep before deletion, from 1 to 100, with the same rules |
| `CLAUDE_TRAINING_CUTOFF` | `2026-01-01` (reported as assumed while unset) | Date staleness MCP measures elapsed days against; set it to the model's real training cutoff |
| `KAIROS_TASKS_DB` | config `tasks_db`, else `~/work/db/tasks.db` (or `~/work/tasks.db` if only that exists) | Task database read by Layer 5 (temporal-future MCP) |
| `KAIROS_MEMORY_DB` | see Configuration | Memory database read by Layer 5 for expiring memories |
| `KAIROS_MEMORY_NAMESPACE` | `MNEMOS_NAMESPACE`, else `default` | Env form of `memory_namespace` |
| `KAIROS_PRIVATE_AREAS` | `private-*` | Env form of `private_areas` (comma-separated globs) |
| `KAIROS_PRIVATE_PROJECTS` | empty | Env form of `private_projects` |
| `CLAUDE_KIT_HOOKS_DIR` | unset | Extra absolute hooks directory a standalone MCP server may load `temporal_lib.py` / `keywords.py` from (after its sibling `hooks/`, before `~/.claude/hooks`); never the working directory |

## time.sh vs. custom Layer-1 sources

The kit ships `hooks/time.sh` as the default Layer 1 (present-moment grounding) hook: emits a full timestamp on first prompt of a session, then date-on-change thereafter (deduplicated, low-token). The date last shown is kept per session in `kairos-time/` under `CLAUDE_KIT_STATE_DIR`, else `XDG_RUNTIME_DIR`, else `~/.claude/state`, in a directory only the user can write; if that directory is a symlink or belongs to someone else it is not used and the full timestamp is printed every time. `jq` is used when it is installed and is not required: without it (stock Git Bash on Windows) the hook reads the session id and the notification marker with bash alone. If your environment already provides a per-prompt timestamp via a different hook (for instance, a sibling script that prepends `HH:MM:SS` to every prompt), substitute it in `settings.json` instead of `time.sh`. All downstream temporal hooks (`temporal-state.py`, `temporal-routing.py`) only need an accurate session-aware clock somewhere in the chain; they don't depend on time.sh specifically. Just don't run two timestamp emitters in parallel.

## Why

### Time hook

Claude, by default, **lacks temporal cohesion**. A new message from you looks identical whether you wrote it 10 seconds or 10 hours after the previous one. From Claude's side, there's no "between", each turn is a fresh forward pass. The gap doesn't exist.

But here's the thing: the model does not know it doesn't know. When the conversation needs a time-shaped input, "it's been a while," "good morning," "maybe call it a night", that slot in the reasoning has to be filled with something. Without a real timestamp, the model fills it by **confabulation**. You've seen the outputs:

- "Good morning!" at midnight
- "You must be tired" after one minute of inactivity
- "Go to bed, it's late" at 8pm
- "It's been a while since your last message" 30 seconds in
- "Take your time" on a message you've been typing for 2 hours

Those aren't cute glitches. Those are the model silently hallucinating a temporal premise and then reasoning downstream from it. The conclusions that follow inherit the bad premise. The hook doesn't *add* temporal cognition to Claude, Claude was already doing time-inference, just blindly. The hook replaces **confabulation with grounding**. Same reasoning loop, correct input.

This hook fixes it by prepending the current server time to every user prompt as a system reminder. With a timestamp on every turn, Claude can compute the delta and adjust:

- "You just wrote 30 seconds ago, stay terse"
- "You've been away 6 hours, catch me up"
- "It's late evening, you're probably wrapping up, tighten the thread"

**Yes, it costs tokens.** About 20 per prompt (the timestamp string plus a short system-reminder framing). Over a busy day that's maybe 2-3k tokens of overhead. In Opus 4.7 pricing, a few cents. Not nothing, but trivial compared to the quality gain.

**Is it worth it?** Yes. The difference between "Claude responds to what I typed" and "Claude responds to what I typed knowing I've been away at dinner and might need context re-loaded" is surprisingly large. It makes the conversation feel continuous instead of a series of cold starts. For anything that looks like an ongoing collaboration (vs one-shot tasks), the token cost is paid back in fewer misfires per turn.

### Pair it with a memory system

The time hook gets *much* better when Claude also has persistent memory across sessions. Timestamps become anchors the memory can reference: *"last Tuesday you stored X, and now it's Friday, update?"* Without memory, the time signal is just a within-session cue. With memory, it becomes a spine for continuity across weeks. If you're running [Mnemos](https://github.com/draca-glitch/mnemos) or similar, the combination is a real unlock, stored memories carry accurate dates, recall gets temporally coherent, and Claude can actually reason about "how long has it been."

### What Claude Code already does (and why it's not enough)

Claude Code does inject the current **date** at session start, you can see it in the system context (`Today's date is YYYY-MM-DD`). Two problems:

1. **It's the date, not the time.** No hour, no minute. The model knows it's 2026-04-18 but not whether it's 09:00 or 22:00. So even within a single day it can't reason about morning vs evening, can't compute "5 minutes ago" vs "5 hours ago," can't correlate with timestamps in logs / cron / anything operational. Date alone is the wrong granularity for the kind of work people actually do in long sessions.
2. **It's frozen at session start.** With tmux that's the default for serious work, sessions run overnight, across weekends, sometimes for days. The session-start date is a one-time stamp, not a live clock. Run a session into tomorrow and Claude still thinks it's yesterday.

The hook fixes both. Every prompt brings a fresh, full timestamp (`YYYY-MM-DD HH:MM:SS TZ`), so Claude always knows the actual present moment, date, time, and timezone, not just what date the session happened to start on.

### The missing reference point

Almost every memory system on the planet stores a `created_at` field. **None of that matters without a "now" to subtract from.**

Stored timestamps are historical when, facts about the past, frozen in a row. The hook gives the model present when, the live anchor for "right now, this turn." Without both, neither is useful for time reasoning:

- **Memory's `created_at`** = "this was true at T1"
- **Hook's per-message timestamp** = "the present moment is T2"
- **Model** = can subtract them, reason about elapsed time, detect drift, weight recency

Without the hook, even perfect memory timestamps are dead metadata for the model. It's like having a stopwatch that records lap times but no display for the current time. Lap times are noise without a reference. The model has historical when, but no "now" to make sense of it.

This is why the hook composes with any memory system, not just Mnemos, it's the foundation layer that makes stored timestamps actually useful. Mnemos benefits, generic SQLite memory benefits, even raw conversation history benefits. **It's the reference point everyone forgot to ship.**

The semantic-memory layer (what is true) gets all the attention in AI memory design. The episodic-memory layer (what happened, in what order, how recently) is where most systems are silent. The time hook is the smallest possible patch that adds the missing piece.

### The bigger claim: temporal cognition is a missing primitive

Zoom out. Everything above is about one small hook on one harness. The reason any of it matters is that it exposes a larger gap in how AI systems are built right now: **temporal cognition is not an optional enhancement layer for reasoning, it is a missing primitive.**

Reasoning operates on two axes. One is **space / context**: what is adjacent to what, what is in scope, what is being referred to. The other is **time**: what happened when, what follows what, what is still current, what has decayed, what has been true for long enough to matter. Every reasoning system needs both. LLMs out of the box have the first and not the second. They're trained on token sequences where time is implicit in ordering, then deployed into interactive, multi-session contexts where they must reason about *real* elapsed time in the outside world, and they do not have access to it.

They do not abstain. They confabulate. "Good morning" at midnight is not a glitch; it is the reasoning process trying to produce a coherent response with a missing primitive, filling the time-shaped hole with plausible hallucination, and reasoning downstream from the hallucinated premise.

Humans are so deeply embodied in time that it's invisible to them, like asking a fish about water. AI systems make time's load-bearing nature visible by failing in specific ways when it's absent. Those failures aren't edge cases. They're the normal output of a reasoning system trying to operate on a changing world without a clock. They show up in cognition (can't reason about decay, change, causation in time, or "is this still true"), in communication (can't coordinate rhythm, can't honor "I'll get to that later," can't match the other agent's cadence), and in memory (stored `created_at` fields are dead metadata without a live "now" to subtract from).

The field has been building larger and more capable reasoning systems without one of the two axes reasoning happens on. Nobody has noticed in earnest because LLMs are fluent enough to paper over the gap most of the time. This hook is a small practical patch for one harness. The architectural version of the fix, AI systems that know what time it is as a first-class input, not an occasional injection, is what the rest of the field still needs to ship.

### Causality without time is just correlation

The philosophical version of the argument is heavier than the engineering one. **Causal reasoning requires temporal cognition as a precondition.** Strip time out and causation collapses to mere co-occurrence.

Hume's 18th-century formalization of causation rests on three conditions: **contiguity in space and time, priority in time (cause precedes effect), and constant conjunction (regularity observed over time).** Two of the three are explicitly temporal; the third is implicit. Strip time out and none of them apply. You have events that sit next to each other in an undifferentiated present, and no way to tell which one produced which.

Pearl's modern formalization of causal inference (directed acyclic graphs, do-calculus, counterfactuals) is built on the same premise. Edges in a causal graph are *directed*, and direction represents causal flow. Causal flow is temporal, you don't traverse backward. The entire field of causal inference, which underpins epidemiology, econometrics, clinical trials, and modern ML interpretability, treats temporal ordering as irreducible.

Kant went further: in the *Critique of Pure Reason*, time (along with space) is an *a priori* structure of experience itself, not a feature of the external world we observe but a precondition for observing anything at all. On that reading, an entity without temporal cognition doesn't have diminished reasoning. It has a fundamentally different relationship to experience, in which experience-as-we-know-it isn't happening.

**The concrete implication for LLMs:**

Without temporal cognition, every causal claim an LLM produces is indistinguishable from mere co-occurrence. *"The build broke after the deploy"* and *"the build broke simultaneously with the deploy"* are the same observation. *"X happened because Y"* and *"X and Y appeared together in training data"* collapse to the same thing. The model produces causal-sounding language because it's trained on text that contains causal claims, but it has no mechanism to verify causation itself in a new situation, it is pattern-matching on causal language without the ability to ground it in observed ordering.

This is the root of a specific, well-documented LLM failure mode: **confabulating causal explanations**. When asked *"why did X happen?"* the model produces a plausible-sounding causal story. Sometimes the story is correct because the pattern was well-represented in training. Sometimes it's wrong because the model is surface-matching on causal syntax without the ability to independently verify cause-precedes-effect in the specific instance. Without temporal cognition the model cannot distinguish between *"I'm explaining real causation"* and *"I'm producing causal-shaped text."*

This escalates the thesis of this repository from quality-of-life patch to something sharper: **AI cannot do genuine causal reasoning without temporal cognition as a first-class primitive, and causal reasoning is a substantial fraction of what we actually want AI to do.** Debugging, medicine, science, economics, history, planning, consequences of decisions, all require causality, all require time. A hook that injects the current timestamp looks small because it *is* small. What it patches is not.

## License

MIT.
