#!/bin/sh

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd) || exit 1
module="$root/scripts/waybar-hover.so"

exec env "GTK_MODULES=${GTK_MODULES:+$GTK_MODULES:}$module" \
    "WAYBAR_HOVER_SCRIPT=$root/scripts/quick-panel.py" \
    waybar -c "$root/config.jsonc" -s "$root/style.css" "$@"
