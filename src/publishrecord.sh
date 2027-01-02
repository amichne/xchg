#!/bin/sh
# What the job `publish` of the workflow "Host drift" does besides the push. It starts there, in the
# checkout, with the checkout of the record branch in host-record:
#
#   sh src/publishrecord.sh judge    judge the transcripts again and write the new files
#   sh src/publishrecord.sh commit   commit them, if they are new files of the record and nothing else
#   sh src/publishrecord.sh doubt    fail if a case is withheld or contradicts the record, or a
#                                    transcript was refused or did not arrive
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

# One host after the other, so a transcript that is refused holds back no other host. Each call judges on
# the record that the one before left.
judge() {
    mkdir "$FILES"
    transcripts=0
    for host in claude codex copilot; do
        file="$RUNNER_TEMP/transcripts/transcript-$host/$host.json"
        # Each job of `run` leaves one, also without a version to try. A download can fail after it wrote
        # the file, so the file alone does not count.
        arrived=false
        case " $DOWNLOADED " in *" $host=success "*) arrived=true ;; esac
        if [ "$arrived" = false ] || { [ ! -e "$file" ] && [ ! -L "$file" ]; }; then
            echo "publish: $host has no transcript"
            echo "$host" >> "$FILES/missing"
            continue
        fi
        transcripts=$((transcripts + 1))
        set --
        # A transcript about another host than its place says has no version that is named here.
        for version in $VERSIONS; do
            case "$version" in "$host="*) set -- "$@" --chosen "$version" ;; esac
        done
        status=0
        bin/drift publish --record "$RECORD" --out "$RECORD" --commit "$GITHUB_SHA" --now "$NOW" \
            --run "$RUN_URL" --transcript "$file" "$@" \
            > "$FILES/$host.json" 2> "$FILES/$host.log" || status=$?
        sed -n "s/^drift: outcome=\([A-Z_]*\).*/publish: $host outcome=\1/p" "$FILES/$host.log"
        # With 1 the transcript is refused and nothing is written. Anything else is no fault of a host.
        case "$status" in
            0)
                # One without a version has nothing that `--chosen` could refuse.
                if ! jq -e --arg host "$host" '[.hosts[].host] == [$host]' "$FILES/$host.json" > /dev/null; then
                    echo "publish: $host outcome=WRONG_HOST"
                    echo "$host" >> "$FILES/refused"
                fi
                ;;
            1)
                grep -q '^drift: outcome=' "$FILES/$host.log" || stop "NOT_JUDGED $host"
                echo "$host" >> "$FILES/refused"
                ;;
            *) stop "NOT_JUDGED $host" ;;
        esac
    done
    [ "$transcripts" -gt 0 ] || stop NO_TRANSCRIPT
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
    withheld=0
    for host in claude codex copilot; do
        if [ -s "$FILES/$host.json" ]; then
            found=$(jq '[.hosts[].candidates[].cases[] | select(.outcome.type == "WITHHELD")] | length' \
                "$FILES/$host.json")
            withheld=$((withheld + found))
        fi
    done
    refused=0
    if [ -e "$FILES/refused" ]; then refused=$(grep -c '' "$FILES/refused"); fi
    missing=0
    if [ -e "$FILES/missing" ]; then missing=$(grep -c '' "$FILES/missing"); fi
    echo "publish: withheld=$withheld contradicted=$CONTRADICTED refused=$refused missing=$missing"
    [ "$withheld$CONTRADICTED$refused$missing" = 0000 ] || stop IN_DOUBT
}

case "${1-}" in
    judge | commit | doubt) "$1" ;;
    *) stop "UNKNOWN_STEP ${1-}" ;;
esac
