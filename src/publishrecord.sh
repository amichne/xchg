#!/bin/sh
# What the job `publish` of the workflow "Host drift" does besides the push. It starts there, in the
# checkout, with the checkout of the record branch in host-record:
#
#   sh src/publishrecord.sh judge    judge the transcripts again and write the new files
#   sh src/publishrecord.sh commit   commit them, if they are new files of the record and nothing else
#   sh src/publishrecord.sh doubt    fail if a case is withheld or contradicts the record
#
# The transcripts come from a job that ran hostile code. GitHub reads the log for commands, so the log
# gets only codes, counts, and exact versions. The directory `publication` has the rest.
set -euf

RECORD=host-record
FILES="$RUNNER_TEMP/publication"
TAB=$(printf '\t')
# New plain files below two directories, and a change of the one file that can change.
NEW="000000 100644 [0-9a-f]+ [0-9a-f]+ A${TAB}v1/(runs|reports)/[A-Za-z0-9._/-]+"
CHANGED="100644 100644 [0-9a-f]+ [0-9a-f]+ M${TAB}v1/record\\.json"

stop() {
    echo "publish: outcome=$*" >&2
    exit 1
}

judge() {
    mkdir "$FILES"
    set --
    for version in $VERSIONS; do set -- "$@" --chosen "$version"; done
    transcripts=0
    for host in claude codex copilot; do
        file="$RUNNER_TEMP/transcripts/transcript-$host/$host.json"
        if [ -e "$file" ]; then
            set -- "$@" --transcript "$file"
            transcripts=$((transcripts + 1))
        else
            echo "publish: $host has no transcript"
        fi
    done
    [ "$transcripts" -gt 0 ] || stop NO_TRANSCRIPT
    status=0
    bin/drift publish --record "$RECORD" --out "$RECORD" --commit "$GITHUB_SHA" --now "$NOW" \
        --run "$RUN_URL" "$@" > "$FILES/publication.json" 2> "$FILES/publication.log" || status=$?
    sed -n 's/^drift: outcome=\([A-Z_]*\) .*/publish: outcome=\1/p' "$FILES/publication.log"
    return "$status"
}

commit() {
    git -C "$RECORD" add --all
    changes=$(git -C "$RECORD" diff --cached --raw --no-renames)
    if [ -z "$changes" ]; then
        echo "publish: outcome=UNCHANGED"
        echo "changed=false" >> "$GITHUB_OUTPUT"
        return
    fi
    # No `echo`: it would expand the escapes in a name that Git quoted.
    others=$(printf '%s\n' "$changes" | grep -Evc "^:($NEW|$CHANGED)\$" || true)
    [ "$others" -eq 0 ] || stop "NOT_THE_RECORD $others changes are no new file of the record"
    sequence=$(jq -er .sequence "$RECORD/v1/record.json")
    git -C "$RECORD" -c user.name='github-actions[bot]' \
        -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
        commit --quiet -m "record: sequence $sequence from run ${RUN_URL##*/}"
    echo "publish: outcome=COMMITTED sequence $sequence, $(printf '%s\n' "$changes" | grep -c '') files"
    echo "changed=true" >> "$GITHUB_OUTPUT"
}

doubt() {
    withheld=$(jq '[.hosts[].candidates[].cases[] | select(.outcome.type == "WITHHELD")] | length' \
        "$FILES/publication.json")
    echo "publish: withheld=$withheld contradicted=$CONTRADICTED"
    [ "$withheld" = 0 ] && [ "$CONTRADICTED" = 0 ] || stop IN_DOUBT
}

case "${1-}" in
    judge | commit | doubt) "$1" ;;
    *) stop "UNKNOWN_STEP ${1-}" ;;
esac
