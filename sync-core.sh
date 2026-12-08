#!/bin/sh
# Vendors the panel-control server-reference core at the tag in core.version into custom_components/panel_control/core/.
#   sh sync-core.sh            update core/ from the tag
#   sh sync-core.sh --check    fail when core/ differs from the tag (run in CI)
# CORE_SRC overrides the source repo (a local clone works too).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
ver=$(tr -d ' \n' < "$here/core.version")
dst="$here/custom_components/panel_control/core"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
git -c advice.detachedHead=false clone -q --depth 1 --branch "$ver" "${CORE_SRC:-git@github.com:panel-control/server-reference.git}" "$tmp/c"
src="$tmp/c/panel_control_server/core"
if [ "${1:-}" = --check ]; then
  diff -r -x __pycache__ "$src" "$dst" >/dev/null || { echo "core/ differs from $ver: run sh sync-core.sh"; exit 1; }
  echo "core/ matches $ver"
else
  mkdir -p "$dst"; rsync -a --delete --exclude __pycache__ "$src/" "$dst/"; echo "core/ synced to $ver"
fi
