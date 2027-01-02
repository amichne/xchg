#!/bin/sh
# Log the run as `guard`, then exit with the code of the first argument and without output.
printf '%s\t%s\n' guard "$(tr -d '\n')" >> "$XCHG_LIVE_LOG"
exit "$1"
