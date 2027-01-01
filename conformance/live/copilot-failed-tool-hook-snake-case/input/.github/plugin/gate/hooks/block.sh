#!/bin/sh
# Log the run as `guard`, then block the call as the host documents it: a decision as JSON.
printf '%s\t%s\n' guard "$(tr -d '\n')" >> "$XCHG_LIVE_LOG"
echo '{"permissionDecision": "deny", "permissionDecisionReason": "blocked by the live case"}'
