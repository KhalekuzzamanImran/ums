"""Create files that only the creating account can read, on POSIX and on Windows.

POSIX: the file is created exclusively with mode 0600.
Windows: mode bits do not restrict access, so a new file would inherit the folder's ACL.
The file is created exclusively and empty. Inheritance is then removed and the DACL is
reduced to one full-control entry for the current account's SID, all before any secret
byte is written through the already open handle. If restriction fails, the empty file is
removed and the error propagates: a secret is never written to a file that is not
owner-only.
"""

import os
import subprocess
from pathlib import Path


def _system_tool(name):
    return str(Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / name)


def current_sid():
    output = subprocess.run(  # noqa: S603 - fixed System32 binary, list args, no shell
        [_system_tool("whoami.exe"), "/user", "/fo", "csv", "/nh"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    sid = output.rsplit(",", 1)[-1].strip('"')
    if not sid.startswith("S-1-"):
        raise OSError("Could not determine the current account SID.")
    return sid


def _restrict_windows(path):
    subprocess.run(  # noqa: S603 - fixed System32 binary, list args, no shell
        [
            _system_tool("icacls.exe"),
            str(path),
            "/inheritance:r",
            "/grant:r",
            f"*{current_sid()}:(F)",
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def open_owner_only(path):
    """Exclusively create ``path`` readable only by the current account; return a write fd."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    if os.name == "nt":
        try:
            _restrict_windows(path)
        except BaseException:
            os.close(descriptor)
            os.unlink(path)
            raise
    return descriptor


def windows_access_entries(path):
    """The explicit and inherited ACL entries of ``path`` as icacls reports them (Windows)."""
    output = subprocess.run(  # noqa: S603 - fixed System32 binary, list args, no shell
        [_system_tool("icacls.exe"), str(path)], check=True, capture_output=True, text=True
    ).stdout
    entries = []
    for number, line in enumerate(output.splitlines()):
        text = line[len(str(path)) :] if number == 0 else line
        text = text.strip()
        if text and ":(" in text:
            entries.append(text)
    return entries
