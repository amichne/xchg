#!/bin/sh
# Log the run as `guard`, then block the call as the host documents it: a reason and exit code 2.
printf '%s\t%s\n' guard "$(tr -d '\n')" >> "$XCHG_LIVE_LOG"
echo 'blocked by the live case' >&2
exit 2
