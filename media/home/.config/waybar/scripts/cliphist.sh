#!/bin/sh

case "$1" in
    watch)
        exec flock -n -F "$XDG_RUNTIME_DIR/mirror-clipboard-$WAYLAND_DISPLAY.lock" \
            wl-paste --type text --watch "$0" store
        ;;
    store)
        exec cliphist store
        ;;
    clear)
        exec cliphist wipe
        ;;
    *)
        exec python3 "$(dirname "$0")/quick-panel.py" clipboard
        ;;
esac
