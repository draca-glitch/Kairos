#!/usr/bin/env bash
# Install or update the Kairos hooks and MCP servers into a Claude Code home.
#
# Usage: ./install.sh [CLAUDE_HOME]        default: ~/.claude
#
# Copies every file under hooks/ and mcp/ (the hooks import each other by
# path, so a partial copy breaks silently), marks the copies executable, and
# clears stale bytecode. An installed file whose content differs is replaced
# and named in the output. Local preferences are not touched: they live in
# ~/.config/kairos/config.json (see templates/kairos-config.example.json),
# which is exactly why a reinstall cannot revert them.
#
# Ends with a look at the Mnemos store, if there is one: a note is printed when
# the namespace Kairos reads is empty while others are not. No store, no note;
# the check never fails the install.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
dst=${1:-$HOME/.claude}

mkdir -p "$dst/hooks" "$dst/mcp"
hooks=0; servers=0; replaced=""

install_file() {
    local src=$1 target=$2/${1##*/}
    if [ -L "$target" ] && [ ! -e "$target" ]; then
        rm -f "$target"
    elif [ "$src" -ef "$target" ]; then
        return 0
    elif [ -e "$target" ] && ! cmp -s "$src" "$target"; then
        replaced="$replaced ${2##*/}/${1##*/}"
    fi
    cp "$src" "$target"
    chmod +x "$target"
}

for f in "$here"/hooks/*.py "$here"/hooks/*.sh; do
    [ -f "$f" ] || continue
    install_file "$f" "$dst/hooks"; hooks=$((hooks + 1))
done
for f in "$here"/mcp/*.py; do
    [ -f "$f" ] || continue
    install_file "$f" "$dst/mcp"; servers=$((servers + 1))
done
rm -rf "$dst/hooks/__pycache__" "$dst/mcp/__pycache__"

echo "kairos: installed $hooks hooks and $servers MCP servers into $dst"
[ -z "$replaced" ] || echo "kairos: replaced files whose content differed (an older version or a local edit):$replaced"
echo "kairos: register them from templates/settings.json; preferences go in ~/.config/kairos/config.json"

if command -v python3 >/dev/null 2>&1; then
    # -I and a load by file path: neither the working directory nor PYTHONPATH
    # nor the hooks directory can put a module in front of the standard library.
    python3 -I - "$dst/hooks/temporal_lib.py" <<'PY' || true
import importlib.util
import sys
try:
    spec = importlib.util.spec_from_file_location("temporal_lib", sys.argv[1])
    temporal_lib = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(temporal_lib)
    found = temporal_lib.memory_namespace_check()
except Exception:
    found = None
if found:
    others = ", ".join(f"{name} ({count})" for name, count in sorted(found["others"].items()))
    print(f"kairos: NOTE: Layer 5 reads Mnemos namespace '{found['namespace']}', which holds no "
          f"active memories in {found['path']}. That store has: {others}.")
    print('kairos: set "memory_namespace" in ~/.config/kairos/config.json to the namespace your '
          "Mnemos uses, and change it there whenever you change it in Mnemos.")
PY
fi
