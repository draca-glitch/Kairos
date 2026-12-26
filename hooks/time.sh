#!/bin/bash
# UserPromptSubmit hook: inject current server time so Claude has temporal
# cohesion across messages (knows how long between your replies).
#
# v2 (2026-04-28): emit time on every real prompt, but include the date
# only when it differs from the previous fire in the same session. Saves
# tokens while keeping date awareness on session start, post-midnight,
# and resumed-next-day cases.
#
# Filters out automated task-notification events. The Claude Code harness
# routes background-task notifications (Bash completion, Monitor stream
# events) through the same UserPromptSubmit hook pipeline as real user
# prompts, with no env var or payload field to distinguish the two
# (verified via docs.claude.com 2026-04-18). Without this filter, every
# monitor event spams "UserPromptSubmit hook success: <timestamp>"
# prefixes, drowning real user prompts in noise during long-running
# background work.
#
# Detection signature: .prompt field contains the <task-notification> XML
# envelope the harness uses for automated events. Falls back to printing
# the timestamp on any jq failure (missing field, not-JSON input), since
# silent skip is worse than spurious output.
#
# jq is optional (stock Git Bash on Windows has none). Without it the
# envelope is looked for in the whole payload, not only in .prompt, and the
# session id is read with a bash pattern that an id quoted inside the prompt
# cannot satisfy, because its quotes arrive escaped.
#
# Marker file: <dir>/kairos-time/<session>.last-date, one per session, where
# <dir> is $CLAUDE_KIT_STATE_DIR, else $XDG_RUNTIME_DIR, else ~/.claude/state.
# Never /tmp: another local user could create the directory there first and
# plant a symlink. A directory that is a symlink or belongs to someone else is
# not used, and the full date is printed every time instead. Markers older
# than a week are removed.
#
# Usage in settings.json:
#   "UserPromptSubmit": [{
#     "hooks": [{
#       "type": "command",
#       "command": "~/.claude/hooks/time.sh",
#       "timeout": 2
#     }]
#   }]

PAYLOAD=$(cat)
if command -v jq >/dev/null 2>&1; then
    HAVE_JQ=1
    PROMPT_TEXT=$(echo "$PAYLOAD" | jq -r '.prompt // empty' 2>/dev/null)
else
    HAVE_JQ=""
    PROMPT_TEXT=$PAYLOAD
fi

case "$PROMPT_TEXT" in
    *"<task-notification>"*) exit 0 ;;
esac

# Session identity chain mirrors temporal_lib.resolve_thread_id: Claude env,
# then the kit var (set by adapters), then per-harness vars. Without this,
# every Grok/Codex session shared the "default" marker and date lines
# appeared or vanished depending on which harness fired last. The payload's
# own session id comes last, for a harness that sets none of them.
SESSION="${CLAUDE_SESSION_ID:-${KAIROS_THREAD_ID:-${GROK_SESSION_ID:-${CODEX_THREAD_ID:-}}}}"
if [ -z "$SESSION" ]; then
    if [ -n "$HAVE_JQ" ]; then
        SESSION=$(echo "$PAYLOAD" | jq -r '[.session_id, .sessionId] | map(strings | select(. != "")) | .[0] // empty' 2>/dev/null)
    else
        SESSION_RE='"session_?[iI]d"[[:space:]]*:[[:space:]]*"([^"\\]+)"'
        [[ $PAYLOAD =~ $SESSION_RE ]] && SESSION=${BASH_REMATCH[1]}
    fi
fi
SESSION=$(printf '%s' "$SESSION" | LC_ALL=C tr -c 'A-Za-z0-9._-' '_' | sed 's/^\.*//' | cut -c1-128)
SESSION="${SESSION:-default}"

if [ -n "$CLAUDE_KIT_STATE_DIR" ]; then
    MARKER_BASE="$CLAUDE_KIT_STATE_DIR"
elif [ -n "$XDG_RUNTIME_DIR" ] && [ -d "$XDG_RUNTIME_DIR" ] && [ -O "$XDG_RUNTIME_DIR" ]; then
    MARKER_BASE="$XDG_RUNTIME_DIR"
else
    MARKER_BASE="$HOME/.claude/state"
fi
MARKER_DIR="$MARKER_BASE/kairos-time"
mkdir -p "$MARKER_BASE" 2>/dev/null
mkdir -m 700 "$MARKER_DIR" 2>/dev/null
MARKER=""
if [ -d "$MARKER_DIR" ] && [ ! -L "$MARKER_DIR" ] && [ -O "$MARKER_DIR" ] \
    && chmod 700 "$MARKER_DIR" 2>/dev/null; then
    MARKER="$MARKER_DIR/${SESSION}.last-date"
fi

TODAY=$(date '+%Y-%m-%d')
LAST_DATE=""
if [ -n "$MARKER" ] && [ -f "$MARKER" ] && [ ! -L "$MARKER" ]; then
    LAST_DATE=$(head -c 10 "$MARKER" 2>/dev/null)
fi

if [ "$TODAY" != "$LAST_DATE" ]; then
    # First fire of session, or date crossed since last fire: full datetime
    # with weekday (LC_TIME=C pins English abbreviations across locales).
    LC_TIME=C date '+%a %Y-%m-%d %H:%M:%S %Z'
    if [ -n "$MARKER" ]; then
        # A rename replaces a symlink at the marker path; writing to the path
        # would follow it.
        TMP=$(mktemp "$MARKER_DIR/.tmp.XXXXXX" 2>/dev/null) \
            && echo "$TODAY" > "$TMP" \
            && { [ ! -L "$MARKER" ] || rm -f "$MARKER"; } \
            && mv -f "$TMP" "$MARKER" 2>/dev/null
        find "$MARKER_DIR" -type f -mtime +7 -delete 2>/dev/null
    fi
else
    # Same date as previous fire: time only.
    date '+%H:%M:%S %Z'
fi
exit 0
