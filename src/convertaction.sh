#!/usr/bin/env bash
# The step of action.yml that runs xchg. Each input comes in a variable, so none of them is shell text.
set -euo pipefail

refuse() {
  echo "INVALID_INPUT: $1" >&2
  exit 2
}
[ -n "$FROM" ] || refuse "from is empty"
[ -n "$TO" ] || refuse "to is empty"
[ -n "$SOURCE" ] || refuse "source is empty"
[ -n "$OUT" ] || refuse "out is empty"

options=("--from=$FROM" "--to=$TO" "--source=$SOURCE" "--out=$OUT")
if [ -n "$HOST_VERSION" ]; then
  options+=("--host-version=$HOST_VERSION")
fi
case "$REQUIRE_VALIDATED" in
  true) options+=(--require-validated) ;;
  false) ;;
  *) refuse "require-validated is true or false" ;;
esac

# The steps before this one can set a variable that changes Python or uv, such as PYTHONPATH.
environment=()
for name in PATH HOME TMPDIR XDG_CACHE_HOME XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME \
  UV_NO_CONFIG UV_PYTHON UV_PYTHON_PREFERENCE UV_PYTHON_INSTALL_DIR \
  HTTPS_PROXY HTTP_PROXY NO_PROXY https_proxy http_proxy no_proxy SSL_CERT_FILE SSL_CERT_DIR; do
  if [ -n "${!name-}" ]; then
    environment+=("$name=${!name}")
  fi
done

# A restore takes the copy that was saved last, and a slow job can save an older one. No key is written
# twice, so the key also names the restored copy, and the newest copy can be saved again.
name_record() {
  local copy newest=0 restored=${RESTORED#xchg-host-record-}
  restored=${restored%%-*}
  [[ $restored =~ ^[0-9]{1,16}$ ]] || restored=none
  for copy in "$XDG_CACHE_HOME"/xchg/host-record-*.json; do
    copy=${copy##*/host-record-}
    copy=${copy%.json}
    if [[ $copy =~ ^[0-9]{1,16}$ ]] && ((10#$copy > newest)); then
      newest=$copy
    fi
  done
  if [ "$newest" != 0 ] && [ "$newest" != "$restored" ]; then
    echo "record=xchg-host-record-$newest-after-$restored" >>"$GITHUB_OUTPUT"
  fi
}

# Text of a marketplace can look like a command of the runner, so none counts until the token comes.
token=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
echo "::stop-commands::$token"
# Also after a refusal: the next run then has the record that refused.
trap '[ -z "$HOST_VERSION" ] || name_record; echo "::$token::"' EXIT

outcome=$(mktemp "$RUNNER_TEMP/xchg-outcome.XXXXXX")
env -i "${environment[@]}" "$GITHUB_ACTION_PATH/bin/xchg" convert "${options[@]}" 2>&1 >"$outcome"
cat "$outcome"
echo "outcome=$outcome" >>"$GITHUB_OUTPUT"
