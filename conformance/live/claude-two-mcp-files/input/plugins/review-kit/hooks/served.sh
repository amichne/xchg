#!/bin/sh
# Log one run of a hook if the server that its marker names started as the marker says. The script
# waits for the server. It logs nothing when the server started in another way, or not at all.
tries=0
until grep -q "^${1%%-*}-in-" "$XCHG_LIVE_LOG.served" 2>/dev/null; do
  tries=$((tries + 1))
  [ "$tries" -le 100 ] || exit 0
  sleep 0.1
done
if grep -qx "$1" "$XCHG_LIVE_LOG.served"; then
  printf '%s\t%s\n' "$1" "$(tr -d '\n')" >> "$XCHG_LIVE_LOG"
fi
