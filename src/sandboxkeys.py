"""Separate the kernel keyrings of a command in the sandbox. `src/sandbox.sh` starts it as root.

`sandboxkeys.py mark COMMAND...` starts the command in a new session keyring that holds one key, the
marker. The sandbox starts in there, so no key of the caller is in reach, and the probe has one that
it must not find. `sandboxkeys.py enter UID GID COMMAND...` starts the command in a new user namespace
and in a new, empty session keyring. The kernel keeps the user keyrings of each user namespace apart,
and removes them with it. Only root and the named user exist in there, and the command still has every
capability in that namespace, so it must give them up.

It needs the standard library alone, because `keyctl` is no default package of Ubuntu.
"""

from __future__ import annotations

import ctypes
import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

SESSION = -3
"""The kernel's name for the session keyring of the process."""
MARKER = b"xchg-sandbox-outside"
_JOIN_SESSION = 1


@dataclass(frozen=True, slots=True)
class Calls:
    """The numbers of two system calls. The C library has no function for them."""

    add_key: int
    keyctl: int


CALLS = {"x86_64": Calls(248, 250), "aarch64": Calls(217, 219)}


def _call(number: int, *arguments: int | bytes | None) -> int:
    library = ctypes.CDLL(None, use_errno=True)
    library.syscall.restype = ctypes.c_long
    words = [ctypes.c_long(each) if isinstance(each, int) else each for each in arguments]
    result: int = library.syscall(ctypes.c_long(number), *words)
    if result < 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
    return result


def _calls() -> Calls:
    machine = platform.machine()
    if machine not in CALLS:
        raise OSError(f"the system calls of {machine} are not known")
    return CALLS[machine]


def keyctl(operation: int, *arguments: int | bytes | None) -> int:
    """Ask the kernel about keys. It raises `OSError` when the kernel refuses."""
    return _call(_calls().keyctl, operation, *arguments)


def _mark() -> None:
    _ = keyctl(_JOIN_SESSION, None)
    _ = _call(_calls().add_key, b"user", MARKER, b"outside", 7, SESSION)


def _map(process: int, user: int, group: int) -> None:
    for name, number in (("uid_map", user), ("gid_map", group)):
        _ = Path(f"/proc/{process}/{name}").write_text(f"0 0 1\n{number} {number} 1\n")


def _enter(user: int, group: int) -> None:
    """Only a process that stays outside may map another user than its own, so a child does it."""
    process = os.getpid()
    wait, ready = os.pipe()
    child = os.fork()
    if child == 0:
        code = 1
        try:
            os.close(ready)
            if os.read(wait, 1):
                _map(process, user, group)
                code = 0
        finally:
            os._exit(code)
    os.close(wait)
    os.unshare(os.CLONE_NEWUSER)
    _ = os.write(ready, b"x")
    os.close(ready)
    if os.waitpid(child, 0)[1]:
        raise OSError("the users of the new namespace have no map")
    _ = keyctl(_JOIN_SESSION, None)


def main(arguments: list[str]) -> NoReturn:
    try:
        match arguments:
            case ["mark", *command] if command:
                _mark()
            case ["enter", user, group, *command] if command:
                _enter(int(user), int(group))
            case _:
                sys.exit("usage: mark COMMAND... | enter UID GID COMMAND...")
    except OSError as error:
        print(f"sandbox: outcome=NO_KEYRINGS_OF_ITS_OWN {error}", file=sys.stderr)
        raise SystemExit(2) from error
    os.execvp(command[0], command)  # noqa: S606 - the command of the caller, without a shell.


if __name__ == "__main__":
    main(sys.argv[1:])
