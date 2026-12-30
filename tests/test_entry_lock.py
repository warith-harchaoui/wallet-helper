"""The JSON ledger's lock file excludes another process, however long it holds it.

A child process takes the lock file with a bare ``fcntl.flock``, the lock older
releases took, so a store shared by an old and a new install stays exclusive.
The attempt length is cut short so the test also proves the wait never gives up.

Author
------
Warith HARCHAOUI, https://linkedin.com/in/warith-harchaoui
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from wallet_helper import ledger as ledger_module

_HOLDER = """
import fcntl, sys, time
handle = open(sys.argv[1], "a+")
fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(float(sys.argv[2]))
"""


@pytest.mark.skipif(sys.platform.startswith("win"), reason="the holder uses fcntl")
def test_entry_lock_waits_for_another_process(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ledger_module, "_LOCK_ATTEMPT_S", 0.2)
    hold_s = 1.5
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLDER, str(tmp_path / ".wallet-helper.lock"), str(hold_s)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "held"
        start = time.monotonic()
        with ledger_module._entry_lock(tmp_path):
            waited = time.monotonic() - start
            assert holder.poll() is not None, "entered while the other process held the lock"
    finally:
        holder.kill()
        holder.wait()
    assert waited >= hold_s - 0.5
