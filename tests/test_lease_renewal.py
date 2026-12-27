"""A memoized call keeps its claim alive for as long as it runs.

The contract
------------
On a claim-capable backend (``SqliteLedger``, ``RemoteLedger``), the caller
that wins the lease runs ``fn`` while the others poll ``claim``. A lease lasts
``lease_seconds``. Before this fix the leader never renewed it, so a call
running past the lease (a long transcription past 300 s) was claimed by the
first waiter to poll after it lapsed, which paid for the same call a second
time. ``Wallet`` now renews the lease every third of ``lease_seconds`` while
``fn`` runs, in a thread for :meth:`Wallet.call` or a task for
:meth:`Wallet.acall`, then stops that renewal before returning, whether ``fn``
returned, raised or was cancelled.

A lease of a fraction of a second stands in for the 300 s default, so no test
sleeps for minutes.

Author
------
Warith HARCHAOUI, https://linkedin.com/in/warith-harchaoui
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from wallet_helper.guard import Wallet
from wallet_helper.sqlite_ledger import SqliteLedger

LEASE = 0.3  # seconds; the job below runs for more than three leases
JOB = 1.0


@pytest.fixture()
def ledger(tmp_path: Path) -> SqliteLedger:
    return SqliteLedger(tmp_path / "ledger.db")


def _pending_rows(ledger: SqliteLedger) -> int:
    with sqlite3.connect(ledger.path) as conn:
        return conn.execute("SELECT COUNT(*) FROM pending").fetchone()[0]


def _renewal_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name.startswith("wallet-helper-lease")]


def test_a_call_longer_than_its_lease_is_paid_once(ledger: SqliteLedger) -> None:
    wallet = Wallet(ledger, lease_seconds=LEASE)
    runs: list[float] = []
    results: list[tuple] = []

    def slow() -> str:
        runs.append(time.monotonic())
        time.sleep(JOB)
        return "transcript"

    def caller() -> None:
        results.append(wallet.call("asr", {"file": "long.wav"}, slow))

    first = threading.Thread(target=caller)
    first.start()
    time.sleep(LEASE / 6)  # the second caller arrives while the first one runs
    second = threading.Thread(target=caller)
    second.start()
    first.join()
    second.join()

    assert len(runs) == 1, f"the same call was paid {len(runs)} times"
    assert sorted(hit for _, hit in results) == [False, True]
    assert all(value == "transcript" for value, _ in results)
    assert _pending_rows(ledger) == 0
    assert _renewal_threads() == []


def test_an_async_call_longer_than_its_lease_is_paid_once(ledger: SqliteLedger) -> None:
    wallet = Wallet(ledger, lease_seconds=LEASE)
    runs: list[float] = []

    async def slow() -> str:
        runs.append(time.monotonic())
        await asyncio.sleep(JOB)
        return "transcript"

    async def both() -> list[tuple]:
        first = asyncio.create_task(wallet.acall("asr", {"file": "long.wav"}, slow))
        await asyncio.sleep(LEASE / 6)
        second = asyncio.create_task(wallet.acall("asr", {"file": "long.wav"}, slow))
        return await asyncio.gather(first, second)

    results = asyncio.run(both())

    assert len(runs) == 1, f"the same call was paid {len(runs)} times"
    assert sorted(hit for _, hit in results) == [False, True]
    assert _pending_rows(ledger) == 0


def test_a_raising_call_releases_its_claim_and_stops_renewing(ledger: SqliteLedger) -> None:
    wallet = Wallet(ledger, lease_seconds=LEASE)

    def fails() -> str:
        time.sleep(LEASE * 2)  # long enough for several renewals
        raise RuntimeError("provider down")

    with pytest.raises(RuntimeError, match="provider down"):
        wallet.call("asr", {"file": "x.wav"}, fails)

    assert _pending_rows(ledger) == 0
    assert _renewal_threads() == []
    # The key is free at once for the next caller, no need to wait out a lease.
    assert ledger.claim("unrelated")["status"] == "leased"
    value, hit = wallet.call("asr", {"file": "x.wav"}, lambda: "second try")
    assert (value, hit) == ("second try", False)


def test_a_raising_async_call_releases_its_claim(ledger: SqliteLedger) -> None:
    wallet = Wallet(ledger, lease_seconds=LEASE)

    async def fails() -> str:
        await asyncio.sleep(LEASE * 2)
        raise RuntimeError("provider down")

    async def run() -> None:
        with pytest.raises(RuntimeError, match="provider down"):
            await wallet.acall("asr", {"file": "x.wav"}, fails)
        # Every task but this one has finished: the renewal task is gone too.
        others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert others == []

    asyncio.run(run())
    assert _pending_rows(ledger) == 0
    assert _renewal_threads() == []


def test_a_cancelled_async_call_releases_its_claim(ledger: SqliteLedger) -> None:
    wallet = Wallet(ledger, lease_seconds=LEASE)

    async def run() -> None:
        began = asyncio.Event()

        async def endless() -> str:
            began.set()
            await asyncio.sleep(60)
            return "never"

        task = asyncio.create_task(wallet.acall("asr", {"file": "x.wav"}, endless))
        await began.wait()
        await asyncio.sleep(LEASE)  # let at least one renewal happen
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert others == []

    asyncio.run(run())
    assert _pending_rows(ledger) == 0


def test_renewal_runs_at_a_fraction_of_the_lease(ledger: SqliteLedger) -> None:
    """The lease is renewed a few times per lease, never in a tight loop."""
    renewals: list[float] = []
    original = ledger.extend

    def counting_extend(key: str, token: str | None = None) -> bool:
        renewals.append(time.monotonic())
        return original(key, token)

    ledger.extend = counting_extend  # type: ignore[method-assign]
    wallet = Wallet(ledger, lease_seconds=LEASE)
    wallet.call("asr", {"file": "y.wav"}, lambda: time.sleep(JOB) or "done")

    # One renewal per third of a lease: about 3 for a job of 3.3 leases' length.
    assert 2 <= len(renewals) <= 2 * JOB / (LEASE / 3)
    gaps = [b - a for a, b in zip(renewals, renewals[1:], strict=False)]
    assert all(gap >= LEASE / 3 * 0.8 for gap in gaps)


def test_a_ledger_without_extend_still_works(tmp_path: Path) -> None:
    """A third-party claim backend without ``extend`` keeps the old behaviour."""

    class NoExtend:
        def __init__(self) -> None:
            self.inner = SqliteLedger(tmp_path / "ledger.db")

        def __getattr__(self, name: str):
            if name == "extend":
                raise AttributeError(name)
            return getattr(self.inner, name)

    wallet = Wallet(NoExtend(), lease_seconds=LEASE)  # type: ignore[arg-type]
    assert wallet.call("asr", {"file": "z.wav"}, lambda: "ok") == ("ok", False)
    assert wallet.call("asr", {"file": "z.wav"}, lambda: "again") == ("ok", True)
    assert _renewal_threads() == []
