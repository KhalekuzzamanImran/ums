"""The owner-only guarantee for secret files, verified natively on each operating system."""

import os
import subprocess
from stat import S_IMODE

import pytest
from apps.common import secret_files
from apps.common.secret_files import current_sid, open_owner_only, windows_access_entries


def _current_account():
    return subprocess.run(  # noqa: S603 - fixed System32 binary, no shell
        [secret_files._system_tool("whoami.exe")], check=True, capture_output=True, text=True
    ).stdout.strip()


def assert_owner_only(path):
    if os.name == "nt":
        # NTFS ignores POSIX mode bits; the guarantee is an explicit, non-inherited DACL that
        # grants the creating account alone.
        entries = windows_access_entries(path)
        assert len(entries) == 1, entries
        account, rights = entries[0].rsplit(":", 1)
        assert account.lower() == _current_account().lower(), entries
        assert rights == "(F)" and "(I)" not in entries[0], entries
    else:
        assert S_IMODE(path.stat().st_mode) == 0o600


def test_secret_file_is_owner_only_and_exclusive(tmp_path):
    path = tmp_path / "secret.json"
    descriptor = open_owner_only(path)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write("token")
    assert_owner_only(path)
    assert path.read_text(encoding="utf-8") == "token"
    with pytest.raises(FileExistsError):
        open_owner_only(path)


@pytest.mark.skipif(os.name != "nt", reason="Windows DACL behaviour; POSIX uses mode 0600.")
def test_windows_failure_removes_the_file_before_any_secret_is_written(tmp_path, monkeypatch):
    path = tmp_path / "secret.json"

    def refuse(_):
        raise subprocess.CalledProcessError(5, "icacls")

    monkeypatch.setattr(secret_files, "_restrict_windows", refuse)
    with pytest.raises(subprocess.CalledProcessError):
        open_owner_only(path)
    assert not path.exists()
    assert current_sid().startswith("S-1-")
