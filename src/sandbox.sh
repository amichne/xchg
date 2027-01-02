#!/bin/sh
# Run one command that starts code of a host, in a sandbox of its own. Root starts it on Linux:
#
#   sudo sh src/sandbox.sh CHECKOUT HOSTS PYTHON PATH USER MODE COMMAND...
#
#   CHECKOUT  the directory of this repository. The command starts there and can only read it.
#   HOSTS     the directory of the host binaries
#   PYTHON    the directory of the Pythons that uv installed, or an empty one. It is read-only.
#   PATH      the PATH of the command
#   USER      the user that runs the command. It must not be root.
#   MODE      run: the command can only read HOSTS. prepare: it can also write there.
#
# The command gets the loopback interface alone, no process besides its own, and a new empty home.
# src/sandboxprobe.py runs first, and the command starts only when every check of it holds. When the
# command ends, each process that it left ends too, and its home, shared memory, semaphores,
# message queues, and keys are gone. docs/evaluation.md says what this does not prove.
set -eu

PLACE=/run/xchg-live # Everything that the command gets is here, in a /run of its own.

stop() {
    echo "sandbox: outcome=$*" >&2
    exit 2
}

# A mount that stays writable could pass the probe, which does not look everywhere. So only the old
# /proc and what systemd mounts below it may stay as they are: `inside` removes both. Images leave /opt
# and /usr/share writable for everybody, and later steps run node and uv from /opt.
# `-n` keeps `mount` from a note in /run/mount, which fails for a snap after /run became read-only.
every_mount_read_only() {
    targets=$(findmnt -rno TARGET)
    echo "$targets" | while read -r target; do
        case "$target" in
            /proc | /proc/sys/fs/binfmt_misc) ;;
            *) mount -n -o remount,bind,ro "$target" || stop "NOT_READ_ONLY $target" ;;
        esac
    done
}

# As root, in the new namespaces. This shell is process 1 and stays, so a signal of the command
# cannot reach it, and the kernel ends every other process when it ends.
inside() {
    outer=$1 checkout=$2 hosts=$3 python=$4 path=$5 user=$6 mode=$7
    shift 7
    ip link set lo up
    ip -o link >&2
    if ip route get 192.0.2.1; then stop "WAY_OUT there is a route to the outside"; fi

    # A mount of this type still shows the message queues outside. A new queue needs no mount.
    findmnt -rn -t mqueue -o TARGET | while read -r target; do umount "$target"; done

    every_mount_read_only

    # The new /run hides the sockets of the system, because a network namespace does not separate a
    # socket that has a path. The probe needs facts from outside, and /proc still shows them.
    mount -t tmpfs -o mode=755,nosuid,nodev tmpfs /run
    mkdir -p "$PLACE/checkout" "$PLACE/hosts" "$PLACE/python" "$PLACE/home" "$PLACE/outside"
    cat "/proc/$outer/net/unix" > "$PLACE/outside/sockets"
    readlink "/proc/$outer/ns/ipc" > "$PLACE/outside/ipc"
    readlink "/proc/$outer/ns/user" > "$PLACE/outside/user"
    : > "$PLACE/outside/net"
    mount --bind "/proc/$outer/ns/net" "$PLACE/outside/net"

    # The old /proc shows every process outside. A process writes about itself in the new one.
    umount -l /proc
    mount -t proc -o nosuid,nodev,noexec proc /proc

    mount --bind "$checkout" "$PLACE/checkout"
    mount --bind "$hosts" "$PLACE/hosts"
    mount --bind "$python" "$PLACE/python"
    mount -o remount,bind,ro "$PLACE/checkout"
    mount -o remount,bind,ro "$PLACE/python"
    case "$mode" in
        run) mount -o remount,bind,ro,nosuid,nodev "$PLACE/hosts" ;;
        prepare) mount -o remount,bind,rw,nosuid,nodev "$PLACE/hosts" ;;
    esac
    mount -t tmpfs -o "mode=700,uid=$(id -u "$user"),gid=$(id -g "$user"),size=25%,nosuid,nodev" \
        tmpfs "$PLACE/home"
    mount -o remount,bind,ro,nosuid,nodev /run
    mount -t tmpfs -o mode=1777,size=25%,nosuid,nodev tmpfs /tmp
    mount -t tmpfs -o mode=1777,size=25%,nosuid,nodev tmpfs /dev/shm
    cd "$PLACE/checkout"

    as_user /usr/bin/python3 -I src/sandboxprobe.py "$mode" >&2
    umount "$PLACE/outside/net"
    status=0
    as_user "$@" || status=$?
    exit "$status"
}

# uv keeps its cache in the new home. It needs no network: the scripts have no dependencies.
# The keyrings come first, because setpriv gives up what the new user namespace needs.
as_user() {
    /usr/bin/python3 -I src/sandboxkeys.py enter "$(id -u "$user")" "$(id -g "$user")" \
        setpriv --reuid "$user" --regid "$(id -g "$user")" --clear-groups --inh-caps=-all \
        --bounding-set=-all --no-new-privs \
        env -i HOME="$PLACE/home" PATH="$path" XCHG_LIVE_HOSTS="$PLACE/hosts" UV_OFFLINE=1 \
        UV_PYTHON_INSTALL_DIR="$PLACE/python" "$@"
}

# Only the call below is process 1 of its namespace.
if [ "${1-}" = --inside ] && [ "$$" -eq 1 ]; then
    shift
    inside "$@"
fi

need() {
    [ -n "$2" ] || stop "ARGUMENT_MISSING $1"
}

need_directory() {
    need "$1" "$2"
    case "$2" in
        /*) [ -d "$2" ] || stop "NO_DIRECTORY $1 $2" ;;
        *) stop "NO_DIRECTORY $1 $2" ;;
    esac
}

need_directory CHECKOUT "${1-}"
need_directory HOSTS "${2-}"
need_directory PYTHON "${3-}"
need PATH "${4-}"
need USER "${5-}"
case "$(id -u "$5" 2> /dev/null)" in
    "" | 0) stop "UNPRIVILEGED_USER_NEEDED $5" ;;
esac
need MODE "${6-}"
case "$6" in
    run | prepare) ;;
    *) stop "UNKNOWN_MODE $6" ;;
esac
need COMMAND "${7-}"

hosts=$2 user=$5 mode=$6
owner=$(stat -c %u:%g "$hosts")
# The files belong to USER only while the command runs. Later steps and the cache need the owner back.
if [ "$mode" = prepare ]; then chown -RPh "$(id -u "$user"):$(id -g "$user")" "$hosts"; fi
status=0
/usr/bin/python3 -I "$1/src/sandboxkeys.py" mark \
    unshare --net --mount --ipc --pid --fork --kill-child sh "$0" --inside "$$" "$@" || status=$?
if [ "$mode" = prepare ]; then chown -RPh "$owner" "$hosts"; fi
exit "$status"
