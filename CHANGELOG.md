# Changelog

All notable changes to Kairos. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows [SemVer](https://semver.org/spec/v2.0.0.html).

The kit is pre-1.0: minor bumps may include incompatible changes when the cost of carrying compatibility shims would outweigh the value. Patch releases (0.x.y where y > 0) are bug-fix only.

## [Unreleased]

Next probable: a controlled with-vs-without-Kairos benchmark on time-shaped reasoning tasks to upgrade the paper's "constitutive" claim from architectural assertion to measured outcome.

## [0.15.5] - 2026-12-27 (time.sh without jq)

Found on Windows, where stock Git Bash has no `jq`.

### Fixed
- **`hooks/time.sh` lost two things when `jq` was missing, and said nothing.** Both lookups came back empty: a background task notification got a timestamp like a real prompt, and the session id in the payload was never read, so every session without a session variable shared the `default` date marker and a new session could start without the full date. The hook now checks for `jq` once. Without it, the notification envelope is looked for in the whole payload and the session id is read with a bash pattern; an id quoted inside the prompt is not taken, because its quotes arrive escaped. With `jq` nothing changes.

### Notes
- `jq` is optional from here on. The one difference without it: a payload that carries `<task-notification>` in a field other than the prompt is also treated as a notification.

## [0.15.4] - 2026-12-24 (bad numbers and odd session ids)

Two defects noticed during the 0.15.3 fixes, and the same two classes looked for everywhere else. Server versions bump to 1.3.2.

### Fixed
- **A bad log setting stopped the tracker.** `CLAUDE_KIT_LOG_ROTATE_BYTES=10MB`, or any other value of it or `CLAUDE_KIT_LOG_KEEP_ROTATIONS` that is not a whole number, raised at import, and no tool call was logged. Such a value means the default now. The size is kept between 64 KB and 1 GB and the number of rotated logs between 1 and 100: a size of zero or less rotated on every call and soon left only the last few records.
- **A session id was used as a file pattern.** `find_transcript` put it into a glob, so an id containing `*`, `?` or `[` matched the transcript of another session, `../` reached files outside `~/.claude/projects`, and an absolute path raised. The id is compared with the file names now.
- **`ring_stale_seconds` of zero or less deleted the rings of live threads** each time another thread recorded a prompt, and a very large value raised after the ring was written. It is kept between one hour and ten years.
- **A very large `CLAUDE_KIT_TRANSCRIPT_MAX_IDLE_SECONDS` broke the state line** of a new session. It is kept between zero and ten years.

- **A session id that is not text no longer stops the Codex and Grok adapters**, and an empty `CLAUDE_PROJECTS_DIR` means the default directory in `temporal-pattern` instead of the working directory.

## [0.15.3] - 2026-12-24 (fail closed, and only this session)

Eleven findings from an audit of 0.15.2. Server versions bump to 1.3.1.

### Changed
- **A config that was pointed at and is not there is an error.** A dangling symlink (the file or a directory above it) and a `KAIROS_CONFIG` that names a missing file counted as "no config", so a config kept on an unmounted share stopped hiding what it was written to hide. Only a default path where nothing exists is "no config" now. **If you set `KAIROS_CONFIG` to a path that does not exist to mean "no config", unset it or point it at a file holding `{}`.**
- **A new session no longer takes over another session's rhythm.** On the first prompt the session's transcript is not written yet, and the newest other transcript was used in its place: the state line said `continuing` or `very-rapid-fire`, the read-CLAUDE.md advisory was lost, and the adherence log recorded it. It is `session-start` now. Another file is used only when its own events carry this session's id.
- **`time.sh` keeps its date markers out of `/tmp`.** They live in `kairos-time/` (mode 0700) under `CLAUDE_KIT_STATE_DIR`, else `XDG_RUNTIME_DIR`, else `~/.claude/state`, because another local user could create the `/tmp` directory first and plant a symlink for the hook to overwrite. A directory that is a symlink or belongs to someone else is refused, a marker is written without following symlinks, the session name is reduced to `[A-Za-z0-9._-]`, and the payload's session id is used when the environment has none. Markers older than a week are removed.
- **Stored text in Layer 5 results is bounded.** Titles and previews are capped at 200 characters, areas and projects at 64, all on one line without control or invisible formatting characters; a result stays under 60,000 characters by leaving rows out (`truncated`, with `counts` still true), and an unknown-area error lists at most 50 areas. One long title could fill the context, and a newline in it could pose as a message. The tool descriptions say that titles are stored data, not instructions.
- **`install.sh` names the files it replaced** because their content differed, which is what overwriting a local edit looks like.

### Fixed
- **Layer 5 opened up when its library was missing.** Without `temporal_lib` the server applied defaults over a config it could not read; it now withholds unless the environment names the settings. `CLAUDE_KIT_TRANSCRIPT_MAX_IDLE_SECONDS=4h`, one way to get there, no longer raises at import: a value that is not a whole number means the default.
- **A broken config still read a memory store without a `namespace` column.** No memory content is read from any store then.
- **`private_areas` or `private_projects` of the wrong type dropped the protection**, the built-in `private-*` included. Such a value now withholds the tasks or memories it was meant to limit; a blank one means the default.
- **One bad database path discarded the other.** The two are resolved independently, a path that cannot be resolved is reported as `bad path`, and a broken config no longer leads to the conventional locations unless `KAIROS_TASKS_DB` / `KAIROS_MEMORY_DB` name them.
- **The `[obligations]` hook matched forward keywords on the raw JSON.** An escaped `n\u00e4sta vecka` or a keyword after a newline was missed, and a `cwd` containing "planning" widened the line. It reads the decoded prompt now.
- **The staleness stems never matched.** `deprecated`, `deprecation`, `vulnerable` and `vulnerabilities` now trigger, and so do the plurals of the listed nouns (`apis`, `libraries`, `breaking changes`). This also adds R7 records to the adherence log, so its trigger rate is not comparable across this version.
- **`install.sh`** made every script in the target executable, not only its own, and aborted on a dangling symlink there. Its namespace check left `-wal` and `-shm` files beside a store in WAL mode.

## [0.15.2] - 2026-12-24 (a broken config hides, it does not show)

The second half of 0.15.1, from the same review.

### Fixed
- **Private areas and projects fell back to the defaults on an unreadable config.** `private_areas` and `private_projects` written in a config file that could no longer be read were replaced by the built-in defaults, which would list what the file was written to hide. With a broken config file and no `KAIROS_PRIVATE_AREAS` in the environment, tasks are now unavailable (`could not read the task database (kairos config unreadable)`, which the `[obligations]` hook prints, so a broken file is noticed); without `KAIROS_PRIVATE_PROJECTS`, no memory content is read.
- **`MNEMOS_NAMESPACE` no longer stands in for a namespace in an unreadable config.** Only `KAIROS_MEMORY_NAMESPACE` outranks the file; with the file broken and that variable unset, the namespace is unknown and nothing is read.

## [0.15.1] - 2026-12-24 (a broken config is not "no config")

Two findings from a security review of 0.15.0.

### Fixed
- **The `default` fallback failed open on an unreadable config.** A config file that exists but cannot be read or parsed counted as "nothing configured", so a store whose namespace was named in that file would have been read as `default` in its place. `temporal_lib.config_error()` now tells a missing file (no error) from a broken one, and with a broken one and no namespace in the environment no memory content is read (`withheld: true`, with a note). The installer's namespace check stays silent in that case.
- **The installer's namespace check could import a planted module.** It ran `python3 -` with the hooks directory first on `sys.path`. It now runs `python3 -I` and loads `temporal_lib.py` by file path, so neither the working directory, `PYTHONPATH` nor the hooks directory shadows the standard library.
- Docs: the Codex and Grok adapter READMEs and the config template still said that no namespace means no memories are read.

## [0.15.0] - 2026-12-24 (Layer 5 follows Mnemos's default namespace)

Found while bringing a second machine up on 0.14.3: a stock Mnemos beside a
stock Kairos read no memories until a namespace was written into the config by
hand, and a machine with no task database got a failure line on every prompt.
Server versions bump to 1.3.0.

### Changed
- **The memory namespace falls back to `default`.** Order: `KAIROS_MEMORY_NAMESPACE` (config `memory_namespace`), `MNEMOS_NAMESPACE`, then `default`, the namespace Mnemos itself writes to when none is set. 0.14.3 read no memory content in that last case (`withheld: true`); a stock pair now works without configuration. `withheld` remains for a `self:*` namespace, which is never read. **If your Mnemos runs under another namespace, set the same name in Kairos, and change it in Kairos whenever you change it in Mnemos**: Kairos reads the store directly and cannot ask Mnemos which namespace is in use.
- **A namespace that holds nothing is pointed out.** When the namespace Kairos reads has no active memories while other namespaces in the same store do (a renamed or never-configured namespace), `expiring_memories` carries a `namespace_note` and `highlights` a line saying so, with the number of other namespaces and never their names. `install.sh` makes the same check after copying and prints a note that does name them, with their counts, for the person at the terminal. No store, an unreadable store or a store without a `namespace` column gives no note, and the check never fails an install: Kairos without Mnemos is a supported setup.
- **A task database that does not exist is "no tasks".** The `[obligations]` hook printed `unavailable: could not read tasks (missing)` on every prompt on a machine that keeps no task database. It is silent now, and expiring memories are still reported when the prompt looks ahead. A database that exists and cannot be read (locked, unreadable, wrong schema) still prints the line, and the MCP server still reports a missing database in `highlights` when it is asked.

### Added
- `temporal_lib.memory_namespace()` and `temporal_lib.memory_namespace_check()`, read-only and never creating the store.

### Fixed
- Tests: `test_temporal_future` no longer reads the caller's own `~/.config/kairos/config.json`; two namespace tests failed on a machine whose config set `memory_namespace`.

## [0.14.3] - 2026-12-10 (Layer 5 reads only what it should)

A review of the three MCP servers and the obligations hook. Layer 5 now reads
less and says more: one memory namespace, no private task areas, no titles in
the injected line, and a visible "could not read" where there used to be
silence. Server versions bump to 1.2.2.

### Changed
- **Layer 5 reads memories from one namespace only.** `KAIROS_MEMORY_NAMESPACE` (config `memory_namespace`), falling back to `MNEMOS_NAMESPACE`. With neither set, no memory content is read and `expiring_memories` carries `withheld: true` and a note (also a `highlights` line); a `self:*` namespace is never read. A store without a `namespace` column is read as before. **Callers that rely on expiring memories must set one of the two variables** (or the config key) in the environment of the MCP server and of the hook.
- **Private task areas and memory projects.** `KAIROS_PRIVATE_AREAS` (config `private_areas`, comma-separated globs, default `private-*`) removes matching areas from every list and count, from `highlights`, from the known-areas text of an unknown-area error and from area matching. `KAIROS_PRIVATE_PROJECTS` (config `private_projects`, default empty) does the same for memory projects.
- **`temporal_obligations_for(area)` matches whole parts.** An area is an exact name or a run of whole hyphen-separated parts of one (`work`, `site` and `work-site` select `work-site-a`); a fragment such as `w` or `si` no longer selects anything. The echoed area is capped at 64 characters, and the result carries `highlights` like the full query.
- **The `[obligations]` line carries counts and dates only.** `next:` names when (`today`, `in 3d`, `2d overdue`), never a task title or area. The Grok and Codex adapters forward the line unchanged, so the same holds there.
- **`temporal_staleness_audit` always runs inference.** The more volatile of the given and the inferred domain decides (`domain_source: "explicit+inferred"` when inference raised it), so `domain="general"` no longer makes a CVE question ageless; an unrecognised domain falls back to inference (`domain_note`). The echoed topic is capped at 200 characters (`topic_truncated`).
- **`gap_distribution` measures idle time.** Overlapping sessions (parallel transcripts) are merged before gaps are taken.

### Fixed
- **Read-only had side effects.** The task and memory databases are opened through an escaped `file:` URI with `mode=ro`, a 0.25 s busy timeout and never created. A WAL database without a `-wal` file is opened `immutable`, so no `-wal`/`-shm` files appear beside it; a WAL database whose writer is live is read through the normal shared-memory protocol for correct reads (that writer's side files are used, SQLite creates a `-shm` only if the writer left none). Paths are resolved again on every call instead of once at import.
- **An unreadable source looked like "nothing due".** A missing, empty, locked, unreadable or wrong-schema database now gives `available: false` with `reason` and `error`, and a `could not read the task|memory database (<reason>)` line in `highlights`. The hook prints `[obligations] unavailable: could not read tasks (<reason>)` instead of nothing (and the memory equivalent when the prompt looks ahead).
- **A `due_date` with a time** (`2026-12-10T15:00`) was never due today; dates are now compared by their calendar day. A `valid_until` with a UTC offset is converted to the local date before bucketing.
- **Standalone servers no longer import from the working directory.** `temporal_lib.py` and `keywords.py` are loaded by file path from the sibling `hooks/`, an absolute `CLAUDE_KIT_HOOKS_DIR`, or `~/.claude/hooks`; an unset `CLAUDE_KIT_HOOKS_DIR` used to become the current directory.
- **The request loop of all three servers** (one shared copy) answers invalid JSON with `-32700` and a batch array or bare value with `-32600` (id null) instead of silence, refuses a line over 1 MiB and drains it, treats invalid UTF-8, too-deep nesting and oversized integers as parse errors, treats a `_meta` that is not an object as the legacy case and a `protocolVersion` that is not a string as unsupported, refuses ids that are not strings or numbers, and no longer stops on any of them.
- **Layer 4 dropped a whole transcript after one bad line.** Each line is parsed on its own: an unparseable or naive timestamp, a non-object message or a `sessionId` that is not a string skips that line only. Prompts dated in the future are ignored. The docstring, tool description and README now say what counts as a prompt (user-role text events, including what the harness writes in the user's name).
- **A training cutoff in the future** read as zero days since cutoff. It now gives `risk: "unknown"`, a negative `days_since_cutoff` and a `cutoff_warning`, and the `[staleness]` line says the cutoff needs checking.
- Tests: `test_config` no longer fails when `CLAUDE_KIT_STATE_DIR` is set in the caller's environment, and the `gap=40s` scenario assertion tolerates a slow machine. Example data in the README and test fixtures is invented.

## [0.14.2] - 2026-11-10 (the layers count what they claim to count)

A code review of the three MCP servers found each one answering a slightly
different question from the one it advertises. No API was removed; results
gained fields.

### Fixed
- **Layer 4 counted agent traffic as user prompts.** Claude Code writes subagent kickoff prompts (`isSidechain`), injected context and subagent hand-backs (`isMeta`) and compaction summaries (`isCompactSummary`) as type `user`, and writes each subagent run as its own transcript under `<session>/subagents/`. `is_real_user_prompt()` checked none of the flags and `temporal-pattern.py` globbed every `*.jsonl`, so on a 60-day production corpus nearly half of the counted "prompts" were not typed by the user. Heatmaps, baseline ratios and `gap_since_last_prompt_min` tracked the agents. The flags are now rejected in `hooks/temporal_lib.py` (and in the server's own filter, so a new server beside an old library still excludes them), and `subagents/` paths are skipped.
- **The same events reached the state line.** `collect_turn_timestamps()` uses the same filter, so a burst of subagent hand-backs was read as a burst of prompts and the user's next real prompt could be classified `rapid-fire`. Hand-backs no longer count as prompts, assistant events from a sidechain no longer count as replies, and `find_transcript()` never returns a file under `subagents/` (neither by session id nor through the newest-file fallback).
- **"Session duration" measured the calendar.** A session was first-to-last prompt per transcript id, so a transcript resumed the next morning was one 20-hour session (the production average came out at about a day). A session is now a run of prompts in one transcript with no idle gap above 30 minutes (same corpus: about half an hour); `overview`, `session_durations` and `gap_distribution` share the definition and state it in `session_definition`.
- **An empty window looked like a finding.** With no prompts, `current_state_vs_baseline` reported `very-rare-for-this-hour`. Every metric now returns `total_prompts: 0` and a `no data` note. `days_back` is clamped to the 1-365 the schema always declared, and a non-numeric value falls back to 60.
- **`temporal_obligations_for(area)` returned an empty result for an area that does not exist.** The filter was an exact match with no validation, so a family name or a typo answered `available: true` with zero tasks, which reads as "nothing is due". `area` is now an exact area name or a prefix of any hyphen-separated part of one (with areas `work-site-a` and `work-site-b`, both `work` and `site` select the two; an exact name selects only itself), `matched_areas` reports the selection, and an area that matches nothing is an error that lists the known areas.
- **The expiring-memories half of Layer 5 was empty by construction.** The window was `valid_until > today`, and Mnemos sets `valid_until` to the current day when a memory is superseded, so nearly every dated memory sat on or before its own write date. The window now includes today, and a memory with an outgoing `evolves` or `superseded_by` link is treated as history and reported nowhere, which is what keeps a memory superseded today from showing up as "expiring today". Active memories already past `valid_until` and not superseded were never surfaced; they are now counted in `expiring_memories.expired_active` with the newest five listed. `valid_until` is compared by its date part, so a stored datetime no longer falls outside its own day. A store without a `memory_links` table answers as before.
- **Counts were the length of a capped list.** `counts` came from lists limited to 50 rows, oldest first, so past 50 overdue tasks the highlight under-reported and the high-priority count with it. Counts are now `SELECT COUNT(*)` (new `overdue_high`, which `future-state.py` uses for its "(N high)"), the lists stay capped and the result carries `list_limit`. Past the cap the overdue list keeps the most recently missed tasks and drops the longest dead, still oldest first, so the hook's "next" pick stays the least stale one. A `due_date` that is not a date (an empty string, free text) compares as a string and used to be overdue forever; overdue and upcoming now require a date. A non-numeric `horizon_days` falls back to 7.
- **The staleness verdict was saturated.** Three causes. Keywords matched as substrings, so `api` fired inside `therapist`, `cost` inside `costume` and `stock` inside `stockholm`; they now match as whole words, with plain inflections (`apis`, `priced`, `libraries`, `claude's`), a trailing version number (`python3`), the declared stems (`vulnerab`, `diagnos`) and punctuation-terminated prefixes (`gpt-`) still accepted, and `cryptocurrency` added to the map because `crypto` no longer reaches it. A topic with no recognisable domain was graded on a 60-day half-life and came out `high` / `web_search` ("boiling point of water"); it is now graded at most `medium` / `qualify`, since without a volatility class there is no basis for demanding a search. And the cutoff silently defaulted: when `CLAUDE_TRAINING_CUTOFF` is unset or unreadable the result now says `cutoff_source: "assumed-default"` with a `cutoff_note`, and the injected line reads `since assumed cutoff`. The default date itself is unchanged.
- **`staleness-state.py` handed the audit a slice that could start mid-word.** With whole-word matching a 60-character window beginning inside `flaw` would have invented the keyword `law`; the context is now cut at spaces.
- **One stray line on stdin ended a server.** A blank line or invalid JSON was read as end of input, and `"params": null` raised on the first lookup. All three servers now skip blank lines, invalid JSON and non-object payloads, treat a missing or non-object `params` / `arguments` as empty, and answer `ping`. Server versions bump to 1.2.1.

Known and left open: the bare keyword `model` still maps a car model or a data model to the `ai` domain (a whole-word match, so word boundaries do not help), and R7 triggers with no domain mapping (`sdk`, `release notes`, `breaking change`) now inject `medium` / `qualify` where they used to inject `high` / `web_search`. Both are taxonomy questions for `hooks/keywords.py`, to be settled against the adherence log.

86 new tests, 320 pass.

## [0.14.1] - 2026-10-12 (hook timeouts are seconds)

### Fixed
- **`templates/settings.json` and the hook docstrings said `"timeout": 2000` / `3000`.** Claude Code reads a hook
  `timeout` in SECONDS (measured 2026-10-06; the author's live settings were corrected then, the shipped template and
  the docstrings in `hooks/temporal-state.py`, `future-state.py`, `staleness-state.py` and `time.sh` were not), so a
  copied template gave each hook about 33 minutes where 2 seconds was meant. Now 2 and 3. Mikael 2026-10-12.

## [0.14.0] - 2026-10-06 (stores live in ~/work/db)

### Changed
- **The conventional store locations are now `~/work/db/memory.db` and `~/work/db/tasks.db`.** The work directory root is not a good home for live databases, so they get a directory of their own. `memory_db_path()` resolves explicit configuration, then `MNEMOS_DB`, then the first existing of `~/work/db/memory.db`, `~/work/memory.db` and `~/.mnemos/memory.db`; `tasks_db_path()` resolves the config key, then the first existing of `~/work/db/tasks.db` and `~/work/tasks.db`. A host whose stores have not been moved yet keeps working, because the old location is still found; when nothing exists the default is the `db/` path. Explicit `memory_db`, `tasks_db`, `KAIROS_MEMORY_DB`, `KAIROS_TASKS_DB` and `MNEMOS_DB` behave as before. Move a store with `mnemos move` (Mnemos 10.41.0), which refuses while the file is in use and leaves a symlink at the old path. An empty file in `~/work/db/` (what `sqlite3.connect()` leaves at a path that did not exist) does not shadow a real store in the old location. The standalone fallback in `mcp/temporal-future.py` (used only when `temporal_lib` is not installed next to it) applies the same `db/`-then-old rule; the README, the Codex adapter notes and the config template follow. 4 new tests, 234 pass.
- Public author identity is Mikael Wedlund (`CITATION.cff`, LICENSE, README). The GitHub account remains `draca-glitch`.

## [0.13.0] - 2026-09-07

Finding 6 of the external review: measure decisions, not only tool
adherence. The deterministic half is now a regression set; the behavioural
half (did the model act on the context) remains the adherence log's job.

### Added
- **Scenario regression set, `tests/test_scenarios.py`.** Each scenario
  builds a synthetic home (transcript with user and assistant timestamps,
  tasks DB, memory DB, config) and runs the real UserPromptSubmit chain
  from `hooks/` as subprocesses, asserting the injected lines and, just as
  much, their absence. Nine scenarios: overnight resumption, rapid topic
  switch, a long assistant turn followed by a quick reply, a deadline prompt
  with overdue and upcoming tasks, an overdue task with no forward keywords,
  an expiring memory, an ordinary continuation that must inject nothing
  beyond the state line, a time-volatile topic, and a fresh session.

### Fixed
- Two defects the set found on its first run. Routing labelled its basis
  only on cadence rules; R1 and R2 read the same user-side gap and now
  label it too (`reason=gap=25h55m,cross-day=yes,basis=reply`). The
  obligations gate never opened on memories alone: a prompt that looked
  ahead with an expiring memory and no tasks due produced no line. The
  widened gate now includes expiring memories, which are forward-looking
  state in exactly the same sense as upcoming tasks. 9 new tests, 230 pass.

## [0.12.0] - 2026-09-07

Findings 3 and 4 of the external review. The corpus is affected: every
`[temporal-state]` line and every tracker record before this release
measured the gap prompt-to-prompt, so a long assistant turn followed by a
quick user reply was recorded as a reflective user. Records from this
release on carry `gap_basis`, and analysis should treat the two eras
separately.

### Changed
- **Measured timing is separated from inferred human state.** The gap that
  cadence and phase classify on is now the user's own pause: measured from
  the assistant's last reply when that timestamp exists (Claude Code stamps
  every assistant transcript record, so this costs nothing there), else from
  the previous prompt. The state line names its basis, `gap=40s(since-reply)`
  or `gap=15m(since-prompt)`, shows the raw prompt-to-prompt time as `turn=`
  when the two differ in kind, and suffixes cadence with `(turn-basis)` when
  the reading could not exclude the assistant's own working time. Routing
  reasons carry `basis=reply|turn` whenever a cadence rule fired, and the
  state file and tracker records gain `gap_basis`, `reply_gap_str`,
  `turn_gap_str`. `compute_state` keeps `gap_seconds` as the classification
  gap and adds `turn_gap_seconds`, `reply_gap_seconds`, `gap_basis`.
- **R5 (reflective and long prompt, write more) requires reply basis.** On
  turn basis a "reflective" pause may be fourteen minutes of tool calls,
  which says nothing about the user. R3 (rapid-fire, trim ceremony) fires on
  either basis, since a short prompt-to-prompt time bounds the user's gap
  from above. Its comment now states what it always meant: trim preamble
  and task bookkeeping, never the substance the prompt asks for. Cadence is
  a reading of rhythm; content wins.

### Added
- **`hooks/turn-end.py`** for harnesses on the thread-ring backend. Claude
  Code needs no hook (transcripts carry the timestamps); Codex, Grok and
  anything using `adapters/` have no transcript, so until the harness runs
  this on its turn-end event their cadence stays on turn basis and is
  labelled as such. `ring_record_reply` / `ring_load_replies` store the
  timestamps alongside the prompt ring in the same file. 16 new tests,
  221 pass.

## [0.11.0] - 2026-09-07

Three of the six findings from an external review of the deployed kit (the
other three land in 0.12.0 and 0.13.0). All three are about the same thing:
a setting that lived in the wrong place.

### Added
- **Shared configuration file.** `~/.config/kairos/config.json` (or
  `KAIROS_CONFIG`) is read by every hook, MCP server and harness adapter
  through one resolver in `temporal_lib` (`setting`, `setting_bool`,
  `memory_db_path`, `tasks_db_path`, `state_dir`, `history_backend`).
  Precedence per knob: env `KAIROS_<KEY>`, then the file, then the built-in
  default. The reviewer had disabled the obligations banner by editing the
  installed `future-state.py`; the README install and the fleet converge
  both re-copy hooks from the checkout, so that preference was one upgrade
  away from silently coming back. It now lives in the file as
  `"future_inject": false` and survives any reinstall. Keys:
  `future_inject`, `staleness_inject`, `future_horizon_days`, `memory_db`,
  `tasks_db`, `state_dir`, `history_backend`, `ring_stale_seconds`,
  `pattern_sources`, `logged_only_suggests`. Template in
  `templates/kairos-config.example.json`.
- **`install.sh`.** Copies every file under `hooks/` and `mcp/` into a
  Claude home and marks them executable. The README quick start listed four
  of the seven hooks and omitted `keywords.py`, which `staleness-state.py`
  imports, so a clean install per the docs either lacked two injection
  layers or crashed one. `tests/test_install.py` runs the script into a
  temporary home and executes every installed hook from that layout, so the
  install cannot drift from the tree again. `templates/settings.json` now
  registers `staleness-state.py` and `future-state.py` too.

### Fixed
- **The memory database is resolved once, and no longer guessed per
  adapter.** Both harness adapters preferred `~/.mnemos/memory.db` whenever
  it existed. On a host whose live store is `~/work/memory.db`, the
  `~/.mnemos` file is typically an empty first-run leftover, so the Codex
  chain had been rendering its obligations line from a store with zero rows.
  The adapters no longer set DB paths; `memory_db_path()` takes
  `KAIROS_MEMORY_DB`, then config `memory_db`, then Mnemos's own
  `MNEMOS_DB`, then whichever of `~/work/memory.db` and `~/.mnemos/memory.db`
  exists, work store first. The temporal-future MCP server used a third,
  different default; it now calls the same resolver.
- Documentation said 122 tests; the suite was at 173. It is 204 after this
  release (31 new), and the count is no longer stated anywhere it can rot.


## [0.10.1] - 2026-08-20

### Fixed
- **`serverInfo` reported 1.1.0 on both 0.9.1 and 0.10.0.** Each server carried two version literals -- `SERVER_VERSION`, which `serverInfo` returns, and a second hardcoded copy in the startup banner. Both releases edited only the banner, so the version every client actually reads never moved, and 0.9.1 -- titled "version the intermediate-revision fix so deployments are identifiable" -- did not make deployments identifiable. Worse, the protocol gate's semantics changed twice in that window, so `serverInfo` could not distinguish an allowlist deployment from a range deployment, and a node that failed to pull looked identical to one that succeeded. The banner now derives from `SERVER_VERSION`, leaving exactly one version literal per file.
- **The test suite pinned the drift instead of catching it.** `test_mcp_dual_era.py` asserted `serverInfo["version"] == "1.1.0"`, so correcting the constant turned the suite red and the stale value looked load-bearing. The assertion now reads the announced version out of this CHANGELOG, which is the thing the code is supposed to match; a second test asserts each server file contains exactly one version literal, closing the duplicate-copy hole that caused the drift. Both were confirmed to fail against the bug before being trusted. 173 pass.

## [0.10.0] - 2026-08-20

### Changed
- **The protocol-version gate is a range, not an allowlist.** 0.9.0 shipped a hardcoded list of accepted revisions and 0.9.1 extended it; both were wrong, because such a list can only name the revisions its author happened to know about and refuses everything else with `-32022`. `2025-11-25` -- flagged as a known gap in 0.9.1 -- was the second working revision rejected that way. Every handshake-era revision shares one `tools/list`/`tools/call` wire format, so all three servers now accept any dated revision from `PROTOCOL_LEGACY` up to `PROTOCOL_MODERN` inclusive and serve the unnamed ones through the legacy path. Revisions newer than `PROTOCOL_MODERN` are still refused, with the known list attached so the client can downgrade; malformed and pre-legacy values are still refused. `KNOWN_VERSIONS` remains as what `server/discover` advertises -- documentation, not the gate. Server versions bump to 1.2.0. 18 new tests, 169 pass.

### Fixed
- The 0.9.1 known gap is closed: `2025-11-25` is served, and so is every other revision in the range whether or not this release has heard of it.

## [0.9.1] - 2026-08-20

### Fixed
- **The version gate no longer refuses revisions the servers can actually speak.** 0.9.0 introduced the protocol-version check with `SUPPORTED_VERSIONS = [2026-07-28, 2024-11-05]`, which made the published revisions between the two eras a hard `-32022` refusal. Before the gate existed no version was checked at all, so clients negotiating one of them worked -- the compatibility feature broke compatibility. `2025-06-18` and `2025-03-26` are now accepted: both still open with `initialize` and share the legacy `tools/list`/`tools/call` wire format, so the legacy path already serves them correctly. `server/discover` advertises every supported revision and `initialize` echoes an intermediate proposal instead of downgrading it. Server versions bump to 1.1.1. 6 new tests (3 servers x 2 revisions), 151 pass.

### Known gaps
- `2025-11-25` is a published handshake-based revision and is **not** yet accepted; it is still refused with `-32022`. Extending the allowlist one revision at a time means each future revision breaks working clients again, so the fix under consideration is to invert the rule -- serve any well-formed handshake-era version via the legacy path -- rather than to keep appending.

## [0.9.0] - 2026-08-20

### Added
- **Dual-era MCP protocol support in all three MCP servers** (temporal-pattern, temporal-staleness, temporal-future), serving spec revision 2026-07-28 alongside legacy 2024-11-05. The 2026-07-28 revision removed the initialize handshake in favor of per-request `_meta` versioning; each server now implements `server/discover` (MUST) advertising `supportedVersions`, capabilities, instructions, and cacheability; a per-request version gate returning `UnsupportedProtocolVersionError` (-32022) with the supported list as retry data; an additive result envelope (`resultType: "complete"` plus server identity in `_meta`) that legacy clients ignore; deterministic tool ordering with `ttlMs`/`cacheScope` on `tools/list`; and negotiated (not asserted) initialize, echoing a supported client proposal and answering legacy otherwise. Server versions bump to 1.1.0.
- 23 dual-era regression tests (tests/test_mcp_dual_era.py) covering discover, both eras of tools/list, legacy initialize negotiation, -32022 with retry data, and real tools/call under the modern envelope. Patch and tests contributed by the LinNuc triad node; verified against the published 2026-07-28 changelog before merge.

### Notes
- Grok adapter: current Grok CLI ignores UserPromptSubmit stdout, including
  `hookSpecificOutput.additionalContext`. Live-verified 2026-08-18. History
  and identity still work; ambient injection waits on a Grok product change.

## [0.8.0] - 2026-08-18 (Grok adapter; transcript-theft guard; harness identity)

### Added
- **Grok CLI adapter** (`adapters/grok/`): sibling of the Codex adapter. Normalizes Grok's camelCase payload (sessionId), selects the thread-ring backend, exports KAIROS_THREAD_ID for the chain, runs the injector hooks, and emits their collected output as the Claude hook JSON contract (`hookSpecificOutput.additionalContext`) because Grok treats plain UserPromptSubmit stdout as observe-only. If a Grok build does not deliver additionalContext either, that is a documented Grok product gap; the adapter still fixes history and identity. ring_record() once after the chain, same read-only-hooks contract as Codex. 11 tests.
- `mcp/temporal-pattern.py`: opt-in ring source. `KAIROS_PATTERN_SOURCES=transcripts,ring` folds thread-ring timestamps (adapter harnesses) into the activity analytics; default remains Claude transcripts only.

### Changed
- `temporal_lib.find_transcript(payload=None)`: the newest-mtime fallback now REQUIRES a Claude session identity (CLAUDE_SESSION_ID env or payload session_id). Without any identity the caller is most likely a foreign harness whose raw hooks would otherwise steal a concurrent Claude session's transcript and report its cadence as their own; session-start is the honest answer. A genuine Claude session with a rotated transcript file keeps the fallback (identity present, file missing). compute_state passes its payload through.
- `temporal_lib.resolve_thread_id`: also accepts payload `sessionId` (camelCase) and env `GROK_SESSION_ID` / `CODEX_THREAD_ID` / `CLAUDE_SESSION_ID`, in that order after the existing `session_id` / `KAIROS_THREAD_ID`.
- `hooks/time.sh`: session marker key follows the same identity chain instead of collapsing every non-Claude harness onto the shared "default" marker (date lines appeared or vanished depending on which harness fired last).
- Codex adapter: exports KAIROS_THREAD_ID for the hook chain (time.sh marker isolation), matching the Grok adapter.

## [0.7.0] - 2026-08-18 (Cross-harness history: thread-ring backend + Codex adapter)

### Added
- **Thread-ring history backend** (`hooks/temporal_lib.py`): prompt-history acquisition is now pluggable via `KAIROS_HISTORY_BACKEND`. The default (`transcript`) reads Claude Code transcripts exactly as before; `ring` reads per-thread timestamp rings under `<state dir>/thread-rings/` for harnesses that write no Claude transcripts. Thread identity comes from `payload["session_id"]` or `KAIROS_THREAD_ID`; ids are sha256-hashed before touching the filesystem; rings are capped at 20 entries, written atomically (`tmp` + `os.replace`), corrupt state degrades to session-start, and rings idle past `KAIROS_RING_STALE_SECONDS` (default 30 days) are pruned opportunistically. Hooks only read the ring: the harness adapter calls `ring_record()` exactly once per prompt AFTER the hook chain, so every hook in one prompt's chain sees identical prior state (an append-on-read design would make hook 2..n classify every prompt as very-rapid-fire). 14 tests.
- **Codex CLI adapter** (`adapters/codex/`): the previously unversioned bridge script is now a maintained artifact. It extracts prompt + thread id from Codex's hook payload, synthesizes the Claude-style payload, selects the ring backend, runs the injector chain (`time.sh`, `temporal-state`, `temporal-routing`, `future-state`, `staleness-state`), and records the prompt timestamp once. Fixes the production bug where every Codex prompt classified as `phase=session-start` because `find_transcript()` cannot see Codex threads. Machine-specific paths from the original bridge are replaced with env knobs (`KAIROS_HOOKS_DIR`, `CLAUDE_KIT_STATE_DIR`, `KAIROS_MEMORY_DB`, `KAIROS_TASKS_DB`); install and registration documented in `adapters/codex/README.md`. Grain coverage lesson for the paper: the temporal substrate is harness-agnostic, only history ACQUISITION is harness-bound, and isolating that seam is what makes the primitive portable.

- Weekday in Layer 1 injections. `temporal_lib.compute_state` now prefixes `now_str` with a deterministic English weekday abbreviation (`now=Tue_21:17_CEST(evening)`), via a fixed `DOW` tuple rather than locale-dependent `%a`. `hooks/time.sh` includes the weekday in its full-datetime form (`LC_TIME=C date '+%a %Y-%m-%d %H:%M:%S %Z'`). Motivated by a production incident (2026-08-04) where the assistant carried an off-by-one weekday label across three days of conversation; the injected timestamps contained dates but no weekday names, so the mislabeling had no ground truth to collide with. Grain coverage lesson for the paper: a temporal grain the model must derive (date to weekday) is a grain the injection layer should supply. 3 tests.

## [0.6.0] - 2026-06-10 (Layer 3 injection; session-clean adherence data)

### Added
- `hooks/staleness-state.py`: Layer 3 self-staleness delivered as **injection**, completing the migration 0.5.0 started for Layer 5. When the prompt mentions a time-volatile topic (the R7 trigger set, word-boundary matched) the hook runs the temporal-staleness audit in-process (reusing the MCP module, single source of truth) and injects one line, e.g. `[staleness] 'api' risk=high (160d since cutoff, 14d half-life): web_search`. The gate is keyword AND risk: low-risk verdicts stay silent, so fresh domains cost nothing, and keyword false positives are harmless because the line orients rather than commands. Domain inference receives a context window around the matched keyword, not the bare keyword. 5 tests.

### Changed
- `hooks/temporal-routing.py`: R7 (`temporal_staleness_audit-first`) demoted to logged-only, same treatment and same rationale as R8 in 0.5.0: measured adherence 0% fired-first / 7.7% fired-at-all. Still evaluated and written to the state file for continued measurement; suppressed from the emitted line. The logged-only reason stripping is now table-driven (`SUGGEST_REASON_PREFIX`) instead of hardcoded per advisory.
- **Session-scoped advisory attribution.** The routing state file now records the `session_id` of the prompt that produced the advisory; the PostToolUse tracker drops advisory fields (and marks `advisory_dropped: foreign-session`) when the tool call's session does not match, and `analyze-routing-adherence.py` groups turns by `(session_id, advisory_ts)`. Previously, with concurrent sessions, one session's tool calls were attributed to the other session's advisory through the shared global state file, interleaving two sessions' calls into one "turn" and corrupting first-tool adherence. Pre-fix log records without a session_id degrade to the old behavior. 3 tests.
- `hooks/future-state.py`: the `[obligations]` "next:" picker now surfaces the most actionable obligation (due today, else nearest upcoming whenever the horizon has one, else the most RECENTLY missed overdue task) instead of falling back to the most overdue. The old picker headlined the maximally-stale task forever (a 337-day-dead work order on the production box) while hiding the obligation actually nearest in time. Widening still only controls whether upcoming-only state produces a line at all. 2 tests.

## [0.5.0] - 2026-06-03 (Routing-to-injection migration)

### Added
- `hooks/future-state.py`: Layer 5 future-orientation delivered as **injection** instead of routing. Emits an ambient `[obligations]` line (overdue / due-today / next item / expiring memories) on UserPromptSubmit, reusing the temporal-future MCP's query logic (single source of truth). The gate is actual state (something overdue or due today), not keywords, so it is immune to the false-positive disease that gave R8 ~0% adherence; forward-time keywords in the prompt merely widen the gate to include upcoming-within-horizon items. 10 tests. Rationale: measured adherence showed that prescriptive "call this tool first" routing does not drive behavior even when the tool has real data behind it, whereas orienting injection (the Layer 1 mechanism) delivers the same signal without requiring compliance.

### Changed
- `analyze-routing-adherence.py`: suggest-adherence is now a three-way split (first / late / not-fired) instead of binary followed/violated. The old "fired first" bar scored a turn where the suggested tool ran second identically to one where it never ran, conflating "adhered, just not first" with "ignored" and understating real adherence. Legacy `followed`/`violated` keys are retained (followed == fired-first) so existing callers and tests are unaffected. On the current corpus this surfaces that read-CLAUDE.md-first adherence is ~26% (fired at all) versus 5% (strict first), while temporal_future_query-first remains a genuine 0/0/N. Three tests added.
- `hooks/temporal-routing.py`: R8 (`temporal_future_query-first`) demoted to logged-only. It still fires in `evaluate_rules` and is written to the routing state file so the adherence tracker keeps measuring it, but it is suppressed from the emitted `[temporal-routing]` line. R8 measured ~0% adherence and Layer 5 is now delivered by injection (`future-state.py`), so the advisory was redundant live noise. Env-overridable via `KAIROS_LOGGED_ONLY_SUGGESTS`. Three tests added.

## [0.4.0] - 2026-05-11

**Layer 5 ships.** Forward-orientation is now first-class. The kit now implements layers 1, 3, 4, 5, and 6 of the six-layer model (Layer 2 = Mnemos companion).

### Added

* `mcp/temporal-future.py`: Layer 5 future-orientation MCP. Tools `temporal_future_query(horizon_days=7)` and `temporal_obligations_for(area, horizon_days=7)` return overdue / due-today / upcoming items + expiring memories + a `highlights` list. Reads task and memory databases directly, env-configurable via `KAIROS_TASKS_DB` and `KAIROS_MEMORY_DB`. Gracefully degrades when either database is absent (returns `{available: false}` for that source).
* `tests/test_temporal_future.py`: 12 unit tests covering horizon filtering, done-status exclusion, days-until math, area filtering, expiring-memory window, both-DBs-absent fallback.
* `R8` routing rule: prompt mentions forward-time concepts (deadline, due, overdue, upcoming, schedule, tomorrow, snart, planera, this week, ...) → suggest `temporal_future_query-first`. Bilingual trigger set (English + Swedish, since user prompts mix both). Word-boundary regex, same pattern as R7.
* `R8_TRIGGER_KEYWORDS` in `hooks/keywords.py`, sibling to `R7_TRIGGER_KEYWORDS`.
* `analyze-routing-adherence.py` learns the R8 target (`mcp__temporal-future__temporal_future_query`) so adherence is measurable from day one.
* `hooks/keywords.py`: single source-of-truth for `KEYWORD_TO_DOMAIN` (staleness MCP) and `R7_TRIGGER_KEYWORDS` / `R8_TRIGGER_KEYWORDS` (routing). Eliminates the silent two-list drift between Layers 3, 5, and 6.
* `tests/test_adherence.py`: 17 unit tests covering `analyze-routing-adherence.py`. The first run surfaced a real `--since` filter bug (see Fixed).
* `tests/test_routing.py`: 14 unit tests covering the rule engine including R7 word-boundary regression guards.
* `analyze-routing-adherence.py --session-id` flag to filter records to a single session, useful for isolating concurrent runs.

### Changed

* README rule count 6 → 8 (R7 + R8 added), R5 text reworded `extended-thinking-ok` → `write-longer-reasoning-prose` (the old advisory was unactionable). Layer 5 section added with payload example + schema expectations + env vars. Status banner updated: layers shipped is now `1, 3, 4, 5, 6`.
* `templates/settings.json` hook timeouts corrected from `2` to `2000` (milliseconds). The old value caused every hook to time out immediately for adopters using the template verbatim.
* README expanded with sections on environment variables (`CLAUDE_KIT_STATE_DIR`, `KAIROS_TASKS_DB`, `CLAUDE_TRAINING_CUTOFF`, etc.), CLI utilities (`analyze-routing-adherence.py`, `tests/test_*.py`), and the time.sh-vs-custom-Layer-1 substitution note.
* `mcp/temporal-pattern.py` now reuses `is_real_user_prompt` from `hooks/temporal_lib.py` via path-injected import (with inline fallback). Removes silent duplication.
* MCP server docstrings: example registration paths changed from absolute `/root/.claude/mcp/...` to tilde-relative `~/.claude/mcp/...` so adopters can copy verbatim.
* Layer 6 docstring: now lists eight rules.

### Fixed

* R7 substring matching produced false positives: `"api"` matched inside `"rapid"`, `"new in"` matched inside `"knew in"`, etc. Trigger detection now uses a word-boundary regex (`\bapi\b`). True positives ("graphics api", "release notes for X") still fire; false positives no longer.
* `analyze-routing-adherence.py --since` filter was silently broken. `datetime.fromisoformat("2026-05-01")` yields a timezone-naive datetime, comparison against the tracker's timezone-aware log timestamps raised `TypeError`, the broad `except Exception: pass` swallowed it, and the filter no-op'd without complaint. Naive `--since` values now normalize to UTC midnight; aware values pass through unchanged.

## [0.3.0] - 2026-05-11

**Project renamed from `claude-kit` to `Kairos`.** Greek καιρός (meaning-bearing moment) names the kit's thesis directly: time-as-meaning, not time-as-clock-reading. Sibling-named with the Mnemos memory project (μνήμη).

The GitHub URL is now `github.com/draca-glitch/Kairos`; the old URL redirects forever per GitHub policy.

### Added

* `mcp/temporal-staleness.py`: Layer 3 MCP server. Tool `temporal_staleness_audit(topic, domain?)` returns risk/days-since-cutoff/half-life/rationale/suggestion. Domain-volatility table covers 30+ categories (math/history = ageless; medical/legal = 180d; tech/software = 90d; security/CVE = 30d; news/sports = 7d; crypto = 3d; weather = 1d). Domain optional, inferred from topic keywords when omitted.
* `hooks/temporal-routing.py`: Layer 6 hook. Translates temporal state to deterministic tool-routing advisories. Seven rules v0: long-gap → memory_search-first; cross-day → flag staleness; rapid-fire → skip TaskCreate-overhead/preamble; session-start → read-CLAUDE.md-first; reflective+long-prompt → write-longer-reasoning-prose; late-night-resumed → confirm-before-destructive; **R7** time-volatile-tech keywords → temporal_staleness_audit-first (integrates Layer 3).
* `hooks/temporal-routing-tracker.py`: PostToolUse companion. Logs every tool call against the advisory in force at the time, enabling offline adherence measurement.
* `hooks/temporal_lib.py`: shared classification primitives consolidated from `temporal-state.py`. Single source of truth for cadence, phase, time-of-day, gap formatting, and real-user-prompt filter.
* `hooks/keywords.py`: single source for `KEYWORD_TO_DOMAIN` (staleness MCP) and `R7_TRIGGER_KEYWORDS` (routing R7). Both consumers fall back to inline copies if unreachable.
* `analyze-routing-adherence.py`: falsifiability analyzer. Joins tracker JSONL by `advisory_ts` and reports skip-adherence and suggest-first-adherence per advisory class. Supports `--since`, `--json`, `--log`.
* `tests/test_temporal_lib.py`: 26 table-driven unit tests covering `classify_cadence`, `classify_phase`, `tod_bucket`, `humanize_gap`, payload parsing, real-user-prompt filter.

### Changed

* Staleness MCP keyword inference changed from first-match-wins to **shortest-half-life-wins** scoring. Previously `"bitcoin price today"` resolved to `pricing` (14d); now resolves to `crypto` (3d). `"pricing"` and `"cost"` added as explicit keywords (`"price"` is not a substring of `"pricing"`).
* `temporal_lib.collect_user_prompt_timestamps` now sorts timestamps before slicing; previously assumed file order equaled chronological order.
* `temporal-routing-tracker` records `session_id` (from payload or `CLAUDE_SESSION_ID` env) so concurrent sessions can be disentangled in offline analysis.
* `find_transcript` idle-cutoff extended from 5 minutes to 4 hours (`CLAUDE_KIT_TRANSCRIPT_MAX_IDLE_SECONDS` override). Old cutoff silently degraded the pipeline after any ordinary work pause.
* R5 reformulated from `extended-thinking-ok` (unactionable, extended thinking is a request-level setting) to `write-longer-reasoning-prose` (handlingsbar).
* State file and log file paths moved from hardcoded `/root/work/` to env-configurable `~/.claude/state/` (`CLAUDE_KIT_STATE_DIR` override).
* `mcp/temporal-pattern.py` now imports `is_real_user_prompt` from `hooks/temporal_lib.py` via path injection, with inline fallback for standalone distribution. Removes silent code duplication.
* README: rule count corrected (6 → 7), R5 advisory text updated, env vars and CLI utilities documented, time.sh-vs-custom Layer-1 substitution clarified.

### Fixed

* `templates/settings.json` hook timeouts changed from `2` to `2000` (milliseconds). The old value caused every hook to time out immediately for adopters using the template verbatim.

### Infrastructure

* Size-based log rotation in tracker. Defaults: 10 MB rollover, 3 archives retained. Override via `CLAUDE_KIT_LOG_ROTATE_BYTES` / `CLAUDE_KIT_LOG_KEEP_ROTATIONS`.

## [0.2.0] - earlier

* `hooks/time.sh` v2: smart date emission. Full timestamp on first prompt of a session, date-on-change thereafter; reduces token overhead on long sessions where every prompt previously got a redundant date prefix.

## [0.1.0] - baseline

* `hooks/time.sh` v1: full timestamp on every user prompt.
* `hooks/statusline.sh`: Linux status line with host, load, memory, disk, uptime.
* `hooks/statusline-windows.sh` + `hooks/statusline.ps1`: Windows-native status line variant for Git Bash / WSL users. 30s cache to absorb PowerShell startup latency.
