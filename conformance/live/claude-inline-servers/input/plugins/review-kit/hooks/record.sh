#!/bin/sh
# Log one run of a hook: the marker of its entry, a tab, and the JSON that the host sent to it.
printf '%s\t%s\n' "$1" "$(tr -d '\n')" >> "$XCHG_LIVE_LOG"
