#!/usr/bin/env bash
# The step of action.yml that runs xchg. Each input comes in a variable, so none of them is shell text.
set -euo pipefail

options=("--from=$FROM" "--to=$TO" "--source=$SOURCE" "--out=$OUT")
if [ -n "$HOST_VERSION" ]; then
  options+=("--host-version=$HOST_VERSION")
fi
case "$REQUIRE_VALIDATED" in
  true) options+=(--require-validated) ;;
  false) ;;
  *)
    echo "INVALID_INPUT: require-validated is true or false" >&2
    exit 2
    ;;
esac

# Also after a refusal, so that the next run has the record that refused.
name_record() {
  local copy newest=0
  for copy in "$XDG_CACHE_HOME"/xchg/host-record-*.json; do
    copy=${copy##*/host-record-}
    copy=${copy%.json}
    if [[ $copy =~ ^[0-9]{1,16}$ ]] && ((10#$copy > newest)); then
      newest=$copy
    fi
  done
  if [ "$newest" != 0 ]; then
    echo "record=xchg-host-record-$newest" >>"$GITHUB_OUTPUT"
  fi
}
trap name_record EXIT

outcome=$(mktemp "$RUNNER_TEMP/xchg-outcome.XXXXXX")
"$GITHUB_ACTION_PATH/bin/xchg" convert "${options[@]}" >"$outcome"
cat "$outcome"
echo "outcome=$outcome" >>"$GITHUB_OUTPUT"
